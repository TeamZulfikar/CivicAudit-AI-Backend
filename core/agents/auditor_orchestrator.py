import json
import time
import logging
from typing import List, Dict, Any, Callable, Optional
from core.models import ProcurementLineItem, AnomalyFinding, AuditDossier, AgentDebateTurn
from core.tools.procurement_parser import ProcurementParserTool
from core.tools.market_verifier import MarketVerifierTool
from core.tools.anomaly_engine import AnomalyEngineTool
from core.tools.dossier_generator import DossierGeneratorTool
from core.agents.consensus_council import MultiAgentPriceCouncil
from core.tools.domain_skills import classify_domain, normalize_unit, check_boq_arithmetic
from config import AuditConfig

logger = logging.getLogger("CivicAudit.Orchestrator")

class CivicAuditOrchestrator:
    """
    Lead Forensic Agent Orchestrator.
    Manages autonomous multi-step investigation, multi-agent price debate councils,
    real-time live web inquiries, state reflection, and dossier synthesis.
    (Operates with Zero Cached Prices to uphold legal, fresh evidentiary standards).
    """
    def __init__(
        self,
        step_callback: Optional[Callable[..., None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None
    ):
        self.step_callback = step_callback or (lambda *args, **kwargs: None)
        self.is_cancelled = is_cancelled or (lambda: False)
        self.parser = ProcurementParserTool()
        self.verifier = MarketVerifierTool()
        self.anomaly_engine = AnomalyEngineTool()
        self.dossier_generator = DossierGeneratorTool()

    def _record_finding_and_log(
        self,
        idx: int,
        total_items: int,
        line_items: List[ProcurementLineItem],
        item: ProcurementLineItem,
        raw_benchmark: Any,
        consensus_price: float,
        debate_transcript: List[AgentDebateTurn],
        findings: List[AnomalyFinding],
    ) -> None:
        """Evaluates finding, excludes UNVERIFIED from anomaly counts, and emits consistent logs."""
        finding = self.anomaly_engine.evaluate_item(
            item=item,
            benchmark=raw_benchmark,
            consensus_price=consensus_price,
            debate_transcript=debate_transcript,
        )
        findings.append(finding)

        pct_end = int(18 + (idx / total_items) * 72)
        anomalies_updated = len(
            [f for f in findings if f.risk_level in ("CRITICAL_RED_FLAG", "SUSPICIOUS_WARNING")]
        )
        cur_sym = "৳" if getattr(item, "currency", "USD") == "BDT" else "$"

        if finding.risk_level == "UNVERIFIED":
            self.log(
                "DEBATE",
                f"⚖️ [Unverified Item '{item.name}']: NO_BENCHMARK -> Classified as UNVERIFIED (excluded from gouging).",
                debate_transcript,
                progress={
                    "percentage": pct_end,
                    "stage": 2,
                    "stage_name": "Benchmark Unverified (Excluded)",
                    "step": f"'{item.name}' marked UNVERIFIED (NO_BENCHMARK)",
                    "current_item_index": idx,
                    "total_items": len(line_items),
                    "current_item_name": item.name,
                    "consensus_price": 0.0,
                    "quoted_price": item.quoted_unit_price,
                    "anomalies_count": anomalies_updated,
                },
            )
            return

        self.log(
            "DEBATE",
            f"🏛️ [Agent Debate on '{item.name}']: Floor {cur_sym}{raw_benchmark.fair_market_unit_price:,.2f} -> "
            f"Council Consensus Established at {cur_sym}{consensus_price:,.2f}",
            debate_transcript,
            progress={
                "percentage": pct_end,
                "stage": 2,
                "stage_name": "Tribunal Consensus Established",
                "step": f"Consensus price: {cur_sym}{consensus_price:,.2f} (Quoted: {cur_sym}{item.quoted_unit_price:,.2f})",
                "current_item_index": idx,
                "total_items": len(line_items),
                "current_item_name": item.name,
                "consensus_price": consensus_price,
                "quoted_price": item.quoted_unit_price,
                "anomalies_count": anomalies_updated,
            },
        )

        if debate_transcript and isinstance(debate_transcript, list):
            for turn in debate_transcript:
                logger.info(f"   {turn.avatar} {turn.agent_name}: {turn.argument}")

        if finding.risk_level == "CRITICAL_RED_FLAG":
            self.log(
                "ALERT",
                f"⚠️ CRITICAL GOUGING CONFIRMED on '{item.name}': "
                f"Quoted {cur_sym}{item.quoted_unit_price:,.2f} vs Consensus {cur_sym}{consensus_price:,.2f} "
                f"(+{finding.gouging_percentage:.1f}%)",
                finding,
                progress={
                    "percentage": pct_end,
                    "stage": 2,
                    "stage_name": "Critical Anomaly Detected",
                    "step": f"Flagged +{finding.gouging_percentage:.1f}% markup on '{item.name}'",
                    "current_item_index": idx,
                    "total_items": len(line_items),
                    "current_item_name": item.name,
                    "anomalies_count": anomalies_updated,
                },
            )

    def check_cancel(self):
        if self.is_cancelled and self.is_cancelled():
            logger.warning("Audit pipeline cancellation detected. Halting further LLM calls to preserve tokens.")
            raise InterruptedError("Audit operation cancelled by user or client disconnect.")

    def log(self, phase: str, message: str, data: Any = None, progress: Optional[Dict[str, Any]] = None):
        self.check_cancel()
        logger.info(f"[{phase}] {message}")
        if self.step_callback:
            try:
                self.step_callback(phase, message, data, progress)
            except TypeError:
                self.step_callback(phase, message, data)

    def audit_tender(
        self,
        tender_id: str,
        title: str,
        procuring_entity: str,
        tender_source_data: Dict[str, Any]
    ) -> AuditDossier:
        """
        Executes the autonomous forensic audit pipeline with Multi-Agent Price Consensus
        and 100% fresh, contemporaneous live web market evaluations.
        """
        self.log(
            "INIT",
            f"Initializing CivicAudit Special Investigation for Tender #{tender_id}",
            progress={
                "percentage": 5,
                "stage": 1,
                "stage_name": "Initialization",
                "step": f"Setting up evidentiary workspace for Tender #{tender_id}"
            }
        )
        time.sleep(0.1)

        # STAGE 1: INGESTION & DECOMPOSITION
        self.log(
            "STAGE_1",
            "Parsing Bill of Quantities (BOQ) and extracting line-items...",
            progress={
                "percentage": 10,
                "stage": 1,
                "stage_name": "Document Decomposition",
                "step": "Extracting structured line-items and procurement specifications"
            }
        )
        explicit_cur = str(tender_source_data.get("currency") or "").strip().upper()
        if explicit_cur not in ("BDT", "USD"):
            explicit_cur = ""

        if tender_source_data.get("boq_rows"):
            meta_ctx = f"{tender_id} {title} {procuring_entity} {tender_source_data.get('filename', '')}"
            detected_cur = explicit_cur or self.parser.detect_currency(
                tender_source_data.get("raw_text", ""),
                boq_rows=tender_source_data.get("boq_rows"),
                metadata_text=meta_ctx,
            )
            line_items = self.parser.parse_from_boq_rows(tender_source_data["boq_rows"], currency=detected_cur)
            if not line_items and tender_source_data.get("raw_text"):
                line_items = self.parser.parse_from_text(tender_source_data["raw_text"])
        elif "items" in tender_source_data or any(k in tender_source_data for k in ["line_items", "boq_items"]):
            line_items = self.parser.parse_from_json(tender_source_data)
        else:
            raw_text = tender_source_data.get("raw_text", "")
            clean_raw = (raw_text or "").strip()
            if clean_raw.startswith("{") or clean_raw.startswith("["):
                try:
                    parsed_json = json.loads(clean_raw)
                    if isinstance(parsed_json, dict) and any(k in parsed_json for k in ["items", "line_items", "boq_items"]):
                        line_items = self.parser.parse_from_json(parsed_json)
                    elif isinstance(parsed_json, list):
                        line_items = self.parser.parse_from_json({"items": parsed_json})
                    else:
                        line_items = self.parser.parse_from_text(raw_text)
                except Exception:
                    line_items = self.parser.parse_from_text(raw_text)
            else:
                line_items = self.parser.parse_from_text(raw_text)

        # Enforce explicit currency mode (BDT or USD) selected by user when provided
        if explicit_cur:
            for item in line_items:
                item.currency = explicit_cur
        elif line_items and tender_source_data.get("raw_text"):
            inferred_cur = self.parser.detect_currency(tender_source_data.get("raw_text", ""))
            if inferred_cur == "BDT":
                for item in line_items:
                    item.currency = "BDT"

        total_items = max(1, len(line_items))
        domain_counts: Dict[str, int] = {}
        math_warnings = 0
        for item in line_items:
            if getattr(item, "unit", ""):
                item.unit = normalize_unit(item.unit)
            dom = classify_domain(item.name, item.specification, getattr(item, "unit", ""))
            domain_counts[dom] = domain_counts.get(dom, 0) + 1
            math_ok, _ = check_boq_arithmetic(item.quoted_unit_price, item.quantity, item.quoted_total_price)
            if not math_ok:
                math_warnings += 1

        dom_summary = ", ".join(f"{k}:{v}" for k, v in domain_counts.items()) or "none"
        math_status = f"⚠️ {math_warnings} Qty×Rate mismatch(es)" if math_warnings else "OK (0 mismatches)"
        self.log(
            "STAGE_1",
            f"Successfully extracted {len(line_items)} line items [Skills: {dom_summary} | BOQ Math Check: {math_status}].",
            line_items,
            progress={
                "percentage": 15,
                "stage": 1,
                "stage_name": "Document Decomposition",
                "step": f"Parsed {len(line_items)} items (BOQ Math: {math_status})",
                "total_items": len(line_items)
            }
        )
        time.sleep(0.1)

        # STAGE 2: MULTI-AGENT MARKET INTELLIGENCE & DEBATE
        self.log(
            "STAGE_2",
            "Convening Multi-Agent Price Deliberation Council...",
            progress={
                "percentage": 18,
                "stage": 2,
                "stage_name": "Multi-Agent Deliberation",
                "step": "Empaneling Scout, Advocate, and Arbiter personas",
                "total_items": len(line_items)
            }
        )
        findings: List[AnomalyFinding] = []
        configured_batch = getattr(AuditConfig, "COUNCIL_BATCH_SIZE", 1)
        # Dynamic batch routing:
        # If explicitly set > 1, use that batch size.
        # Otherwise auto-adapt: if tender is large (> 50 items), batch to 20 to protect API token limits;
        # otherwise batch_size = 1 for immediate real-time item-by-item council deliberation.
        if configured_batch > 1:
            batch_size = configured_batch
        elif len(line_items) > 50:
            batch_size = 20
            logger.info(f"Large tender detected ({len(line_items)} items > 50). Auto-activating Micro-Batching (batch_size=20) to prevent token rate limits.")
        else:
            batch_size = 1

        if batch_size == 1:
            # Per-Item Real-Time Stream (Default): Immediate live inquiry -> immediate Council deliberation
            for idx, item in enumerate(line_items, 1):
                self.check_cancel()
                pct_start = int(18 + ((idx - 1) / total_items) * 72)
                anomalies_so_far = len([f for f in findings if f.risk_level in ("CRITICAL_RED_FLAG", "SUSPICIOUS_WARNING")])

                cur_sym = "৳" if getattr(item, "currency", "USD") == "BDT" else "$"
                self.log(
                    "STAGE_2",
                    f"[{idx}/{len(line_items)}] Conducting Fresh Live Inquiry on '{item.name}' (Quoted: {cur_sym}{item.quoted_unit_price:,.2f})...",
                    progress={
                        "percentage": pct_start,
                        "stage": 2,
                        "stage_name": "Market Telemetry Inquiry",
                        "step": f"Inquiring wholesale benchmark for '{item.name}'",
                        "current_item_index": idx,
                        "total_items": len(line_items),
                        "current_item_name": item.name,
                        "quoted_price": item.quoted_unit_price,
                        "anomalies_count": anomalies_so_far
                    }
                )
                raw_benchmark = self.verifier.query_benchmark(
                    item.name,
                    item.specification,
                    item.quoted_unit_price,
                    unit=getattr(item, "unit", ""),
                    currency=getattr(item, "currency", "USD"),
                )

                self.check_cancel()
                if (raw_benchmark.price_source or "").startswith("NO_BENCHMARK") or raw_benchmark.fair_market_unit_price <= 0:
                    consensus_price = 0.0
                    debate_transcript = [
                        AgentDebateTurn(
                            agent_name="Chief Auditor (Arbiter)",
                            role="Public Integrity Officer",
                            avatar="⚖️",
                            argument="NO_BENCHMARK -> UNVERIFIED: No authoritative PWD SoR or live market match found; excluded from gouging metrics pending manual verification.",
                        )
                    ]
                else:
                    consensus_price, debate_transcript, _ = MultiAgentPriceCouncil.deliberate(item, raw_benchmark)

                self._record_finding_and_log(
                    idx, total_items, line_items, item, raw_benchmark, consensus_price, debate_transcript, findings
                )
        else:
            # Micro-Batching & Map-Reduce mode (for large tenders > 50 items or when batching is explicitly configured)
            for batch_start in range(0, len(line_items), batch_size):
                self.check_cancel()
                batch_slice = line_items[batch_start:batch_start + batch_size]
                batch_num = (batch_start // batch_size) + 1
                total_batches = (len(line_items) + batch_size - 1) // batch_size
                logger.info(f"📦 [Batch {batch_num}/{total_batches}] Gathering benchmarks for items {batch_start + 1} to {min(batch_start + batch_size, len(line_items))}...")

                # Step A: Query wholesale benchmarks for all items in this micro-batch
                batch_benchmarks = []
                for sub_idx, item in enumerate(batch_slice):
                    self.check_cancel()
                    idx = batch_start + sub_idx + 1
                    pct_start = int(18 + ((idx - 1) / total_items) * 72)
                    anomalies_so_far = len([f for f in findings if f.risk_level in ("CRITICAL_RED_FLAG", "SUSPICIOUS_WARNING")])

                    cur_sym = "৳" if getattr(item, "currency", "USD") == "BDT" else "$"
                    self.log(
                        "STAGE_2",
                        f"[{idx}/{len(line_items)}] Conducting Fresh Live Inquiry on '{item.name}' (Quoted: {cur_sym}{item.quoted_unit_price:,.2f})...",
                        progress={
                            "percentage": pct_start,
                            "stage": 2,
                            "stage_name": "Market Telemetry Inquiry",
                            "step": f"Inquiring wholesale benchmark for '{item.name}'",
                            "current_item_index": idx,
                            "total_items": len(line_items),
                            "current_item_name": item.name,
                            "quoted_price": item.quoted_unit_price,
                            "anomalies_count": anomalies_so_far
                        }
                    )
                    raw_benchmark = self.verifier.query_benchmark(
                        item.name,
                        item.specification,
                        item.quoted_unit_price,
                        unit=getattr(item, "unit", ""),
                        currency=getattr(item, "currency", "USD"),
                    )
                    batch_benchmarks.append(raw_benchmark)

                # Step B: Convene Micro-Batch Multi-Agent Council (skip UNVERIFIED NO_BENCHMARK items)
                self.check_cancel()
                verified_indices = [
                    i for i, bm in enumerate(batch_benchmarks)
                    if not (bm.price_source or "").startswith("NO_BENCHMARK") and bm.fair_market_unit_price > 0
                ]
                batch_deliberations = [None] * len(batch_slice)
                if verified_indices:
                    verified_tuples = [(batch_slice[i], batch_benchmarks[i]) for i in verified_indices]
                    logger.info(f"🏛️ [Batch {batch_num}/{total_batches} Tribunal] Deliberating {len(verified_tuples)} verified items in parallel cognitive council session...")
                    verified_results = MultiAgentPriceCouncil.deliberate_batch(verified_tuples)
                    for i, res in zip(verified_indices, verified_results):
                        batch_deliberations[i] = res

                for i in range(len(batch_slice)):
                    if batch_deliberations[i] is None:
                        unv_turns = [
                            AgentDebateTurn(
                                agent_name="Chief Auditor (Arbiter)",
                                role="Public Integrity Officer",
                                avatar="⚖️",
                                argument="NO_BENCHMARK -> UNVERIFIED: Excluded from gouging calculations pending manual verification.",
                            )
                        ]
                        batch_deliberations[i] = (0.0, unv_turns, "NO_BENCHMARK -> UNVERIFIED")

                # Step C: Evaluate Anomaly Findings & Stream Deliberation Logs Per Item
                for sub_idx, (item, raw_benchmark, (consensus_price, debate_transcript, _)) in enumerate(
                    zip(batch_slice, batch_benchmarks, batch_deliberations)
                ):
                    idx = batch_start + sub_idx + 1
                    self._record_finding_and_log(
                        idx, total_items, line_items, item, raw_benchmark, consensus_price, debate_transcript, findings
                    )

        time.sleep(0.1)

        # STAGE 4: SYNTHESIS & DOSSIER GENERATION
        self.check_cancel()
        total_anomalies = len([f for f in findings if f.risk_level in ("CRITICAL_RED_FLAG", "SUSPICIOUS_WARNING")])
        self.log(
            "STAGE_4",
            "Synthesizing multi-agent council evidence and compiling final Audit Dossier...",
            progress={
                "percentage": 94,
                "stage": 3,
                "stage_name": "Dossier Synthesis",
                "step": "Synthesizing legal memorandum and statutory clawback recommendations",
                "total_items": len(line_items),
                "anomalies_count": total_anomalies
            }
        )
        dossier = self.dossier_generator.compile_dossier(
            tender_id=tender_id,
            title=title,
            procuring_entity=procuring_entity,
            findings=findings,
            currency=getattr(line_items[0], "currency", "USD") if line_items else (explicit_cur or "USD"),
        )

        cur_sym = "৳" if getattr(dossier, "currency", "USD") == "BDT" else "$"
        self.log(
            "COMPLETED",
            f"Audit Complete! Overall Risk Score: {dossier.risk_score}/100. "
            f"Total Taxpayer Funds at Risk: {cur_sym}{dossier.potential_taxpayer_loss:,.2f}",
            dossier,
            progress={
                "percentage": 100,
                "stage": 4,
                "stage_name": "Audit Finalized",
                "step": f"Docket risk score: {dossier.risk_score}/100",
                "risk_score": dossier.risk_score,
                "total_items": len(line_items),
                "anomalies_count": total_anomalies
            }
        )

        return dossier
