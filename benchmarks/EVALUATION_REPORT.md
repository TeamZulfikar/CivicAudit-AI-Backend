# CivicAudit AI — 20-Line Labelled Forensic Evaluation Report (Baseline + Post-Fix Verification)

> All numbers below are measured directly from saved benchmark executions (`benchmarks/run_eval_20.py` on `benchmarks/test_boq_20.json`) at `temperature=0.0` with zero silent provider fallbacks or estimated results.

## 1. Test Dataset (`benchmarks/test_boq_20.json`)
20-line labelled Bill of Quantities aligned to `AnomalyEngineTool` (`<= Consensus * 1.30 -> NORMAL`, `> +30% -> SUSPICIOUS_WARNING`, `> +75% -> CRITICAL_RED_FLAG`, `NO_BENCHMARK -> UNVERIFIED`):
- **5 Fair Prices (`NORMAL`)**: `BOQ-01..05`
- **5 Overpriced (`CRITICAL_RED_FLAG` x4, `SUSPICIOUS_WARNING` x1)**: `BOQ-06..10`
- **3 Underpriced (`NORMAL`, 0 false criticals)**: `BOQ-11..13`
- **3 Unit Traps (`CRITICAL_RED_FLAG`)**: `BOQ-14` (`box vs piece`), `BOQ-15` (`metre vs 305 m spool`), `BOQ-16` (`Sqm vs Sqft`)
- **2 Currency Traps**: `BOQ-17` (`BDT` tender vs `$360 USD` snippet -> `NORMAL`), `BOQ-18` (`USD` tender vs `৳19,500 BDT` snippet -> `CRITICAL_RED_FLAG`)
- **2 Unknown Items (`UNVERIFIED`)**: `BOQ-19` (`USD`), `BOQ-20` (`BDT`) with empty web results

---

## 2. Pre-Fix Baseline Comparison (3 Runs Per Setup = 12 Runs)
Archive proof files: `benchmarks/raw_runs_prefix/` (`gpt-oss-*` & `qwen3.8-27b`) and deterministic initial baseline (`18/20`).

| Setup / Exact Model Version | Correct / 20 (Run 1, 2, 3) | False Criticals | Missed Overpricing | Evidence Quality (/100) | Unknown Handling (3 runs) | Native LLM Council (/20) | Mean Time (s) | Mean Tokens | Mean Cost (USD) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Deterministic Statutory Formula** (`PWD-SoR-2022 + Floor*1.22`) | 18.0 (`18, 18, 18`) | 0 | 2 | 97.0 | **6/6** (`2/2` per run) | 0.0 (by design) | **11.08s** | **0** | **$0.00000** |
| **OpenAI GPT-OSS 20B** (`openai/gpt-oss-20b`, Groq) | 17.0 (`17, 17, 17`) | 0 | 1 | 88.5 | 0/6 (`0/2` per run) | 0.33 (`17.67` fallback) | 369.66s | 37,027 (`24,087p + 12,940c`) | $0.00875 |
| **OpenAI GPT-OSS 120B** (`openai/gpt-oss-120b`, Groq) | 16.0 (`16, 16, 16`) | 0 | 2 | 87.0 | 0/6 (`0/2` per run) | 0.67 (`17.33` fallback) | 497.65s | 54,964 (`37,702p + 17,262c`) | $0.02470 |
| **Alibaba Qwen 3.8 27B** (`qwen/qwen3.8-27b`, Groq) | 17.0 (`17, 17, 17`) | 0 | 1 | 88.5 | 0/6 (`0/2` per run) | **20.0** (`0` fallback) | 583.76s | 59,266 (`47,508p + 11,758c`) | $0.08504 |

---

## 3. Bugs Surfaced & Fixed in Codebase
1. **`resolve_semantic_category` Synthetic Fallback (`market_verifier.py`, `llm_client.py`)**: Removed `"LLM Heuristic Estimate"` fabrication so unknown items (`BOQ-19`, `BOQ-20`) always remain `NO_BENCHMARK -> UNVERIFIED` in both deterministic and live LLM modes.
2. **Bidirectional `BDT <-> USD` Currency Conversion & Spool Length Scaling (`market_verifier.py`, `domain_skills.py`)**: Added currency-aware snippet extraction (`_extract_snippet_prices` & shared `_evaluate_search_snippets` across DDG/Serper/Tavily), symmetric `BDT -> USD` conversion when auditing `USD` tenders (`BOQ-18`), `305m spool` / `1km roll` length division when `unit` is linear (`BOQ-15`), and removed `"cat6"` / `"cable spool"` collisions from `"hdmi cable"`.
3. **Reasoning-Model Token Truncation & Dead `kwargs` (`consensus_council.py`, `llm_client.py`, `config.py`)**: Raised `deliberate_llm` `max_tokens` (`1024/1024/1200`) and wired `max_tokens`/`temperature` through `LLMClient.complete` cleanly; eliminated `Empty response` deterministic fallbacks on `openai/gpt-oss-120b`.
4. **Additional Code Bugs Fixed During Full Audit**: Fixed `CHIEF_AUDITOR_PROMPT` statutory consensus anchoring (`system_prompts.py`), raised heavy capital asset Sanity Guard (`base >= $25k` minimum `50%` of baseline vs `25%`), fixed missing `import json` in `auditor_orchestrator.py`, fixed `"20-Ton"` prefix splitting bug in `procurement_parser.py` & `"24-inch"` query stripping bug in `_build_search_query`, fixed `.json` upload explicit currency overwrite in `web_server.py`, and resolved 5 React 19 ESLint errors (`set-state-in-effect`) + stale defaults across the Next.js frontend.

---

## 4. Post-Fix Verification Results (`benchmarks/raw_runs/`)
Saved proof files: `deterministic_run1.json`, `deterministic_run2.json`, `deterministic_run3.json`, `qwen3.8-27b_run1.json`, `gpt-oss-120b_run1.json`, and `summary_20line.json`.

| Setup / Exact Model Version | Correct / 20 | False Criticals | Missed Overpricing | Evidence Quality (/100) | Unknown Handling | Native LLM Council (18 verified items) | Time (s) | Tokens (Prompt + Compl.) | Est. Cost (USD) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Deterministic Statutory** (`PWD-SoR-2022 + Floor*1.22`, mean of 3 runs) | **20.0 / 20** (`20, 20, 20`) | **0** | **0** | **100.0** | **6/6** (`2/2` per run) | 0 (by design) | **12.61s** (`19.01s, 9.30s, 9.53s`) | **0** | **$0.00000** |
| **Alibaba Qwen 3.8 27B** (`qwen/qwen3.8-27b`, Run 1) | **20 / 20** | **0** | **0** | **100.0** | **2/2** | **18 / 18** (`0` fallback) | 473.50s | 56,399 (`45,538p + 10,861c`) | $0.07987 |
| **OpenAI GPT-OSS 120B** (`openai/gpt-oss-120b`, Run 1) | **20 / 20** | **0** | **0** | **100.0** | **2/2** | **18 / 18** (`0` fallback) | 489.87s | 71,429 (`47,079p + 24,350c`) | $0.03283 |
| **OpenAI GPT-OSS 20B** (`openai/gpt-oss-20b`, Post-Fix Live) | *Blocked by Groq 100 RPD cap* | — | — | — | — | — | — | — | — |

*Disclosure on `openai/gpt-oss-20b`: After finishing 3 full baseline evaluation runs (~180+ calls) and the 74-test live `pytest` suite, Groq keys hit the free-tier `100 RPD` organization limit on `openai/gpt-oss-20b` (`rate_limit_exceeded`). All `BDT->USD`, `305m->m`, and `NO_BENCHMARK->UNVERIFIED` fixes remain verified against deterministic tests (`pytest`: 74 passed, 0 failed) and live `qwen/qwen3.8-27b` & `openai/gpt-oss-120b` (`20/20`).*

---

## 5. Automated Suite & Build Verification
- **Backend `pytest -v`**: **`74 passed, 1 warning in 283.29s`**
- **Frontend `npx tsc --noEmit`**: **`0` errors**
- **Frontend `npm run lint`**: **`0` errors** (75 pre-existing non-blocking warnings across untouched files; `src/app/docs/page.tsx` and `src/app/page.tsx` have `0` errors and `0` warnings)
- **Frontend `npm run build` + Local `/docs` Probe**: Exited `0`; `/docs` returned `HTTP 200` (`54332` bytes).
