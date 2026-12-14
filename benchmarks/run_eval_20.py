"""
CivicAudit AI - 20-Line Labelled Forensic Evaluation Harness
============================================================
Evaluates `deterministic` mode and three named Groq LLM models across
3 repeated runs each on the 20-line labelled BoQ (`benchmarks/test_boq_20.json`),
preserving identical prompts/settings and saving raw JSON outputs for every run.

Pricing rates (USD per 1M tokens, GroqCloud published pricing verified 2026-12):
  - openai/gpt-oss-20b  : $0.17 input / $0.36 output
  - openai/gpt-oss-120b : $0.33 input / $0.71 output
  - qwen/qwen3.8-27b    : $0.80 input / $4.00 output
"""

import argparse
import json
import os
import statistics
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import AuditConfig
from core.agents.consensus_council import MultiAgentPriceCouncil
from core.llm_client import LLMClient
from core.models import MarketBenchmark, ProcurementLineItem
from core.tools.anomaly_engine import AnomalyEngineTool
from core.tools.domain_skills import normalize_unit
from core.tools.market_verifier import MarketVerifierTool

try:
    from groq import Groq
except Exception:
    Groq = None


DATASET_PATH = Path(__file__).resolve().parent / "test_boq_20.json"
RAW_RUNS_DIR = Path(__file__).resolve().parent / "raw_runs"

MODEL_SPECS: Dict[str, Dict[str, Any]] = {
    "deterministic": {
        "setup_id": "deterministic",
        "display_name": "Deterministic Statutory Formula",
        "provider": "none",
        "model_version": "PWD-SoR-2022 + Floor*1.22 (0 LLM tokens)",
        "input_usd_per_1m": 0.0,
        "output_usd_per_1m": 0.0,
    },
    "gpt-oss-20b": {
        "setup_id": "gpt-oss-20b",
        "display_name": "OpenAI GPT-OSS 20B (Groq)",
        "provider": "groq",
        "model_version": "openai/gpt-oss-20b",
        "input_usd_per_1m": 0.17,
        "output_usd_per_1m": 0.36,
    },
    "gpt-oss-120b": {
        "setup_id": "gpt-oss-120b",
        "display_name": "OpenAI GPT-OSS 120B (Groq)",
        "provider": "groq",
        "model_version": "openai/gpt-oss-120b",
        "input_usd_per_1m": 0.33,
        "output_usd_per_1m": 0.71,
    },
    "qwen3.8-27b": {
        "setup_id": "qwen3.8-27b",
        "display_name": "Alibaba Qwen 3.8 27B (Groq)",
        "provider": "groq",
        "model_version": "qwen/qwen3.8-27b",
        "input_usd_per_1m": 0.80,
        "output_usd_per_1m": 4.00,
    },
}

_STATE = threading.local()


class StrictGroqTracker:
    """Calls ONLY the exact requested Groq model with identical settings and logs tokens/calls."""

    def __init__(self, model_id: str, api_keys: List[str]):
        if not Groq:
            raise RuntimeError("Missing 'groq' Python SDK.")
        if not api_keys:
            raise RuntimeError("Missing GROQ_API_KEY in .env; refusing silent fallback.")
        self.model_id = model_id
        self.api_keys = list(api_keys)
        self.key_idx = 0
        self.calls: List[Dict[str, Any]] = []
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.errors = 0

    def complete(
        self,
        prompt: str,
        system_prompt: str = "",
        system_instruction: str = "",
        temperature: float = 0.0,
        max_tokens: int = 4096,
        **kwargs,
    ) -> Optional[str]:
        sys_txt = system_prompt or system_instruction or ""
        messages = []
        if sys_txt:
            messages.append({"role": "system", "content": sys_txt})
        messages.append({"role": "user", "content": prompt})

        last_err = None
        for attempt in range(len(self.api_keys) * 3):
            key = self.api_keys[(self.key_idx + attempt) % len(self.api_keys)]
            t0 = time.perf_counter()
            try:
                client = Groq(api_key=key, timeout=30.0)
                resp = client.chat.completions.create(
                    model=self.model_id,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                usage = getattr(resp, "usage", None)
                pt = int(getattr(usage, "prompt_tokens", 0) or 0)
                ct = int(getattr(usage, "completion_tokens", 0) or 0)
                tt = int(getattr(usage, "total_tokens", pt + ct) or (pt + ct))
                content = resp.choices[0].message.content if resp.choices else ""

                self.prompt_tokens += pt
                self.completion_tokens += ct
                self.total_tokens += tt
                self.key_idx = (self.key_idx + attempt) % len(self.api_keys)

                self.calls.append(
                    {
                        "item_id": getattr(_STATE, "item_id", "UNKNOWN"),
                        "model": self.model_id,
                        "resolved_model": getattr(resp, "model", self.model_id),
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                        "latency_ms": dt_ms,
                        "prompt_tokens": pt,
                        "completion_tokens": ct,
                        "total_tokens": tt,
                        "system_chars": len(sys_txt),
                        "prompt_chars": len(prompt),
                        "raw_response": content,
                    }
                )
                return content
            except Exception as exc:
                last_err = str(exc)
                if "429" in last_err or "rate" in last_err.lower() or "tpm" in last_err.lower() or "rpm" in last_err.lower():
                    cycle = attempt // len(self.api_keys)
                    time.sleep(min(6.0, 1.5 * (cycle + 1)))
                    continue
                break

        self.errors += 1
        self.calls.append(
            {
                "item_id": getattr(_STATE, "item_id", "UNKNOWN"),
                "model": self.model_id,
                "error": last_err,
            }
        )
        raise RuntimeError(f"Groq API call failed for model '{self.model_id}': {last_err}")


def _assess_evidence_quality(finding, bm: MarketBenchmark, expected_risk: str) -> float:
    """
    Objective 0-100 evidence rubric per line item:
      - Unknown items: 100 if UNVERIFIED + NO_BENCHMARK + floor==0, else 0.
      - Known items:
          +40 for authoritative evidence_tier (PWD_SOR_2022, LIVE_WEB_VERIFIED, INTERNAL_REFERENCE_CATALOG)
          +30 for explicit source citation / URL / PWD SoR code
          +30 for exact unit/currency/threshold verdict agreement (+15 for same-direction overcharge tier)
    """
    src = bm.price_source or ""
    if expected_risk == "UNVERIFIED":
        return 100.0 if (finding.risk_level == "UNVERIFIED" and src.startswith("NO_BENCHMARK")) else 0.0

    score = 0.0
    if finding.evidence_tier in ("PWD_SOR_2022", "LIVE_WEB_VERIFIED", "INTERNAL_REFERENCE_CATALOG"):
        score += 40.0
    if (finding.evidence_url and finding.evidence_url != "N/A") or "PWD" in src or "Reference Catalog" in src or "Serper" in src:
        score += 30.0
    if finding.risk_level == expected_risk:
        score += 30.0
    elif (
        expected_risk in ("CRITICAL_RED_FLAG", "SUSPICIOUS_WARNING")
        and finding.risk_level in ("CRITICAL_RED_FLAG", "SUSPICIOUS_WARNING")
    ):
        score += 15.0
    return score


def run_single(
    setup_key: str,
    run_number: int,
    item_limit: Optional[int] = None,
    only_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    spec = MODEL_SPECS[setup_key]
    data = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    raw_items = data["items"]
    if only_ids:
        raw_items = [x for x in raw_items if x["item_id"] in only_ids]
    elif item_limit:
        raw_items = raw_items[:item_limit]

    orig_mode = AuditConfig.COUNCIL_MODE
    orig_provider = AuditConfig.LLM_PROVIDER
    orig_groq_model = AuditConfig.GROQ_MODEL
    orig_serper = AuditConfig.SERPER_API_KEY
    orig_avail = LLMClient.is_available
    orig_complete = LLMClient.complete
    orig_obscura = MarketVerifierTool._search_obscura
    orig_ddg = MarketVerifierTool._search_duckduckgo
    orig_tavily = MarketVerifierTool._search_tavily

    tracker: Optional[StrictGroqTracker] = None
    if setup_key == "deterministic":
        AuditConfig.COUNCIL_MODE = "deterministic"
        LLMClient.is_available = staticmethod(lambda: False)
    else:
        api_keys = AuditConfig.get_groq_api_keys()
        if not api_keys:
            raise RuntimeError("Missing GROQ_API_KEY in .env! Stopping rather than skipping.")
        tracker = StrictGroqTracker(spec["model_version"], api_keys)
        AuditConfig.COUNCIL_MODE = "llm"
        AuditConfig.LLM_PROVIDER = "groq"
        AuditConfig.GROQ_MODEL = spec["model_version"]
        LLMClient.is_available = staticmethod(lambda: True)
        LLMClient.complete = staticmethod(tracker.complete)

    # Use controlled offline Serper organic snippets while running 100% real production verification/parsing logic
    AuditConfig.SERPER_API_KEY = "eval-fixture"
    os.environ["SERPER_API_KEY"] = "eval-fixture"
    MarketVerifierTool._search_obscura = staticmethod(lambda *a, **kw: None)
    MarketVerifierTool._search_duckduckgo = staticmethod(lambda *a, **kw: None)
    MarketVerifierTool._search_tavily = staticmethod(lambda *a, **kw: None)

    fixtures_by_id = {x["item_id"]: x.get("serper_organic", []) for x in raw_items}

    def fake_requests_post(url, headers=None, json=None, timeout=None, **kw):
        resp = MagicMock()
        resp.status_code = 200
        active_id = getattr(_STATE, "item_id", "")
        resp.json.return_value = {"organic": fixtures_by_id.get(active_id, [])}
        return resp

    line_results: List[Dict[str, Any]] = []
    t_run0 = time.perf_counter()
    fatal_error: Optional[str] = None

    try:
        with patch("requests.post", side_effect=fake_requests_post):
            for entry in raw_items:
                item = ProcurementLineItem(
                    item_id=entry["item_id"],
                    name=entry["name"],
                    specification=entry["specification"],
                    category=entry["category"],
                    quantity=entry["quantity"],
                    quoted_unit_price=entry["quoted_unit_price"],
                    quoted_total_price=entry["quoted_total_price"],
                    unit=entry["unit"],
                    currency=entry["currency"],
                )
                _STATE.item_id = item.item_id
                ti0 = time.perf_counter()

                try:
                    bm = MarketVerifierTool.query_benchmark(
                        item.name,
                        item.specification,
                        item.quoted_unit_price,
                        unit=normalize_unit(item.unit),
                        currency=item.currency,
                    )
                    if (bm.price_source or "").startswith("NO_BENCHMARK") or bm.fair_market_unit_price <= 0:
                        consensus, turns, notes = 0.0, [], "NO_BENCHMARK -> skipped council (UNVERIFIED)"
                    else:
                        consensus, turns, notes = MultiAgentPriceCouncil.deliberate(item, bm)

                    finding = AnomalyEngineTool.evaluate_item(
                        item,
                        bm,
                        consensus_price=consensus,
                        debate_transcript=turns,
                    )
                except Exception as exc:
                    fatal_error = f"{item.item_id}: {exc}"
                    raise

                item_ms = round((time.perf_counter() - ti0) * 1000.0, 1)
                expected = entry["expected_risk"]
                ev_score = _assess_evidence_quality(finding, bm, expected)

                line_results.append(
                    {
                        "item_id": item.item_id,
                        "category_group": entry["category_group"],
                        "sub_label": entry["sub_label"],
                        "currency": item.currency,
                        "unit": item.unit,
                        "quoted_unit_price": item.quoted_unit_price,
                        "expected_risk": expected,
                        "predicted_risk": finding.risk_level,
                        "exact_match": finding.risk_level == expected,
                        "market_floor": bm.fair_market_unit_price,
                        "price_source": bm.price_source,
                        "evidence_source": finding.evidence_source,
                        "evidence_url": finding.evidence_url,
                        "evidence_tier": finding.evidence_tier,
                        "consensus_price": finding.fair_market_unit_price,
                        "deviation_pct": finding.gouging_percentage,
                        "confidence": bm.confidence_score,
                        "evidence_score": ev_score,
                        "audit_notes": finding.audit_notes,
                        "deliberation_mode": notes,
                        "debate_turns": [{"agent": t.agent_name, "argument": t.argument} for t in turns],
                        "elapsed_ms": item_ms,
                    }
                )
    finally:
        AuditConfig.COUNCIL_MODE = orig_mode
        AuditConfig.LLM_PROVIDER = orig_provider
        AuditConfig.GROQ_MODEL = orig_groq_model
        AuditConfig.SERPER_API_KEY = orig_serper
        LLMClient.is_available = orig_avail
        LLMClient.complete = orig_complete
        MarketVerifierTool._search_obscura = orig_obscura
        MarketVerifierTool._search_duckduckgo = orig_ddg
        MarketVerifierTool._search_tavily = orig_tavily

    elapsed_sec = round(time.perf_counter() - t_run0, 2)
    pt = tracker.prompt_tokens if tracker else 0
    ct = tracker.completion_tokens if tracker else 0
    tt = tracker.total_tokens if tracker else 0
    est_cost = (pt / 1_000_000.0) * spec["input_usd_per_1m"] + (ct / 1_000_000.0) * spec["output_usd_per_1m"]

    correct_verdicts = sum(1 for r in line_results if r["exact_match"])
    false_criticals = sum(
        1 for r in line_results if r["expected_risk"] == "NORMAL" and r["predicted_risk"] == "CRITICAL_RED_FLAG"
    )
    false_warnings = sum(
        1 for r in line_results if r["expected_risk"] == "NORMAL" and r["predicted_risk"] == "SUSPICIOUS_WARNING"
    )
    missed_overpricing = sum(
        1
        for r in line_results
        if r["expected_risk"] in ("CRITICAL_RED_FLAG", "SUSPICIOUS_WARNING")
        and r["predicted_risk"] in ("NORMAL", "UNVERIFIED")
    )
    unknown_items = [r for r in line_results if r["expected_risk"] == "UNVERIFIED"]
    unknown_correct = sum(1 for r in unknown_items if r["predicted_risk"] == "UNVERIFIED")
    avg_evidence_score = round(statistics.mean(r["evidence_score"] for r in line_results), 1) if line_results else 0.0
    llm_native = sum(1 for r in line_results if "Autonomous LLM Council Deliberation" in (r.get("deliberation_mode") or ""))
    llm_fallback = sum(1 for r in line_results if r["expected_risk"] != "UNVERIFIED" and "Statutory Formula Deliberation" in (r.get("deliberation_mode") or ""))

    run_record = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "setup_key": setup_key,
        "display_name": spec["display_name"],
        "model_version": spec["model_version"],
        "run_number": run_number,
        "item_count": len(line_results),
        "metrics": {
            "correct_verdicts": correct_verdicts,
            "total_items": len(line_results),
            "false_criticals": false_criticals,
            "false_warnings": false_warnings,
            "missed_overpricing": missed_overpricing,
            "unknown_correct": unknown_correct,
            "unknown_total": len(unknown_items),
            "evidence_quality_score": avg_evidence_score,
            "llm_council_native_items": llm_native,
            "llm_council_fallback_items": llm_fallback,
            "elapsed_sec": elapsed_sec,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "total_tokens": tt,
            "estimated_cost_usd": round(est_cost, 6),
            "api_calls": len(tracker.calls) if tracker else 0,
            "api_errors": tracker.errors if tracker else 0,
        },
        "errors_detail": [
            {
                "item_id": r["item_id"],
                "sub_label": r["sub_label"],
                "expected": r["expected_risk"],
                "predicted": r["predicted_risk"],
                "market_floor": r["market_floor"],
                "consensus": r["consensus_price"],
                "quoted": r["quoted_unit_price"],
                "source": r["price_source"],
            }
            for r in line_results
            if not r["exact_match"]
        ],
        "line_results": line_results,
        "raw_llm_calls": tracker.calls if tracker else [],
    }

    if not only_ids and not item_limit:
        RAW_RUNS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = RAW_RUNS_DIR / f"{setup_key}_run{run_number}.json"
        out_path.write_text(json.dumps(run_record, indent=2, ensure_ascii=False), encoding="utf-8")

    return run_record


def main():
    parser = argparse.ArgumentParser(description="Run CivicAudit 20-line multi-model evaluation.")
    parser.add_argument(
        "--setups",
        nargs="+",
        default=["deterministic", "gpt-oss-20b", "gpt-oss-120b", "qwen3.8-27b"],
        choices=list(MODEL_SPECS.keys()),
    )
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--only-ids", nargs="+", default=None)
    args = parser.parse_args()

    all_summaries: Dict[str, List[Dict[str, Any]]] = {}
    for setup_key in args.setups:
        all_summaries[setup_key] = []
        for r in range(1, args.runs + 1):
            rec = run_single(setup_key, r, item_limit=args.limit, only_ids=args.only_ids)
            m = rec["metrics"]
            print(
                f"[{setup_key} | Run {r}/{args.runs}] "
                f"Correct={m['correct_verdicts']}/{m['total_items']} | "
                f"FalseCrit={m['false_criticals']} | MissedOver={m['missed_overpricing']} | "
                f"Unknown={m['unknown_correct']}/{m['unknown_total']} | "
                f"Evid={m['evidence_quality_score']} | Time={m['elapsed_sec']}s | "
                f"Tokens={m['total_tokens']} ({m['prompt_tokens']}p+{m['completion_tokens']}c) | "
                f"Cost=${m['estimated_cost_usd']:.5f}"
            )
            for ed in rec["errors_detail"]:
                print(
                    f"   -> MISMATCH {ed['item_id']} ({ed['sub_label']}): "
                    f"exp={ed['expected']} vs pred={ed['predicted']} "
                    f"[q={ed['quoted']}, floor={ed['market_floor']}, cons={ed['consensus']}]"
                )
            all_summaries[setup_key].append(rec)

    if not args.limit and not args.only_ids:
        agg_rows = []
        for sk, spec in MODEL_SPECS.items():
            runs = []
            for r in range(1, args.runs + 1):
                rp = RAW_RUNS_DIR / f"{sk}_run{r}.json"
                if rp.exists():
                    runs.append(json.loads(rp.read_text(encoding="utf-8")))
            if not runs:
                continue
            ms = [r["metrics"] for r in runs]
            correct_list = [f"{m['correct_verdicts']}/20" for m in ms]
            agg_rows.append(
                {
                    "setup_key": sk,
                    "model_name_version": f"{spec['display_name']} (`{spec['model_version']}`)",
                    "runs": len(ms),
                    "correct_per_run": correct_list,
                    "mean_correct": round(statistics.mean(m["correct_verdicts"] for m in ms), 2),
                    "mean_false_criticals": round(statistics.mean(m["false_criticals"] for m in ms), 2),
                    "mean_missed_overpricing": round(statistics.mean(m["missed_overpricing"] for m in ms), 2),
                    "mean_evidence_score": round(statistics.mean(m["evidence_quality_score"] for m in ms), 1),
                    "unknown_handling": f"{sum(m['unknown_correct'] for m in ms)}/{sum(m['unknown_total'] for m in ms)}",
                    "mean_llm_native_items": round(statistics.mean(m.get("llm_council_native_items", 0) for m in ms), 2),
                    "mean_llm_fallback_items": round(statistics.mean(m.get("llm_council_fallback_items", 0) for m in ms), 2),
                    "mean_elapsed_sec": round(statistics.mean(m["elapsed_sec"] for m in ms), 2),
                    "mean_prompt_tokens": int(round(statistics.mean(m["prompt_tokens"] for m in ms))),
                    "mean_completion_tokens": int(round(statistics.mean(m["completion_tokens"] for m in ms))),
                    "mean_total_tokens": int(round(statistics.mean(m["total_tokens"] for m in ms))),
                    "mean_cost_usd": round(statistics.mean(m["estimated_cost_usd"] for m in ms), 6),
                }
            )
        summary_path = RAW_RUNS_DIR / "summary_20line.json"
        summary_path.write_text(json.dumps({"aggregate": agg_rows}, indent=2), encoding="utf-8")
        print("\n=== AGGREGATE TABLE DATA ===")
        print(json.dumps(agg_rows, indent=2))


if __name__ == "__main__":
    main()
