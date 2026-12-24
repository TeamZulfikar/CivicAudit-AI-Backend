from typing import List, Optional
from config import AuditConfig
from core.models import ProcurementLineItem, MarketBenchmark, AnomalyFinding, AgentDebateTurn
from core.tools.domain_skills import check_boq_arithmetic, normalize_unit

class AnomalyEngineTool:
    """
    Forensic mathematical engine that assesses price-gouging variance,
    incorporates multi-agent debate transcripts, and calculates public fiscal loss.
    """
    name: str = "anomaly_engine"
    description: str = "Computes statistical gouging indexes, risk tiers, and potential taxpayer loss based on agent consensus."

    @staticmethod
    def _classify_evidence_tier(price_source: str) -> str:
        src = (price_source or "").lower()
        if not src or src.startswith("no_benchmark") or "unverified" in src and "llm heuristic" not in src:
            return "UNVERIFIED"
        if "pwd sor 2022" in src:
            return "PWD_SOR_2022"
        if "llm heuristic" in src:
            return "LLM_HEURISTIC_ESTIMATE"
        if "reference catalog" in src or "[reference" in src:
            return "INTERNAL_REFERENCE_CATALOG"
        if any(k in src for k in (
            "obscura", "serper", "tavily", "duckduckgo",
            "live browser", "fresh web", "fresh ai google",
            "fresh ai tavily", "fresh ai web", "google intel",
        )):
            return "LIVE_WEB_VERIFIED"
        return "INTERNAL_REFERENCE_CATALOG"

    @staticmethod
    def evaluate_item(
        item: ProcurementLineItem,
        benchmark: MarketBenchmark,
        consensus_price: Optional[float] = None,
        debate_transcript: Optional[List[AgentDebateTurn]] = None
    ) -> AnomalyFinding:
        quoted_unit = item.quoted_unit_price
        norm_unit = normalize_unit(getattr(item, "unit", ""))
        math_ok, math_note = check_boq_arithmetic(quoted_unit, item.quantity, item.quoted_total_price)
        math_suffix = f" [{math_note}]" if (not math_ok and math_note) else ""

        if (benchmark.price_source or "").startswith("NO_BENCHMARK") or benchmark.fair_market_unit_price <= 0:
            return AnomalyFinding(
                item_id=item.item_id,
                item_name=item.name,
                quantity=item.quantity,
                quoted_unit_price=quoted_unit,
                quoted_total_price=item.quoted_total_price,
                fair_market_unit_price=0.0,
                fair_market_total_price=0.0,
                variance_unit=0.0,
                variance_total=0.0,
                gouging_percentage=0.0,
                risk_level="UNVERIFIED",
                audit_notes="Unverified (NO_BENCHMARK): No authoritative PWD SoR or live market benchmark found; excluded from gouging calculations." + math_suffix,
                evidence_source="NO_BENCHMARK (UNVERIFIED - Excluded from Gouging Metrics)",
                evidence_url="",
                evidence_tier="UNVERIFIED",
                unit=norm_unit,
                currency=getattr(item, "currency", "USD"),
                debate_transcript=debate_transcript or []
            )

        # Use consensus price if deliberated by the Multi-Agent Council
        fair_unit = consensus_price if consensus_price is not None else benchmark.fair_market_unit_price
        fair_total = fair_unit * item.quantity
        
        variance_unit = quoted_unit - fair_unit
        unit_variance_total = variance_unit * item.quantity

        # Catch line-total padding fraud (unit rate looks fair while billed quoted_total_price is inflated)
        expected_quoted_total = round(quoted_unit * item.quantity, 2)
        total_padded = (
            not math_ok
            and item.quoted_total_price > expected_quoted_total + max(2.0, item.quoted_total_price * 0.025)
        )
        effective_variance_total = (
            max(unit_variance_total, item.quoted_total_price - fair_total)
            if total_padded
            else unit_variance_total
        )
        
        # Gouging Percentage formula: ((Quoted - Fair) / Fair) * 100
        gouging_pct = ((quoted_unit - fair_unit) / fair_unit) * 100 if fair_unit > 0 else 0.0
        total_gouging_pct = ((item.quoted_total_price - fair_total) / fair_total) * 100 if (total_padded and fair_total > 0) else gouging_pct
        eval_gouging_pct = max(gouging_pct, total_gouging_pct)
        
        # Risk Classification
        if eval_gouging_pct > AuditConfig.CRITICAL_THRESHOLD_PERCENT:
            risk_level = "CRITICAL_RED_FLAG"
            if total_padded and total_gouging_pct > gouging_pct:
                audit_notes = (
                    f"Severe line-total padding anomaly: Billed total exceeds consensus total by {total_gouging_pct:.1f}% "
                    f"despite unit rate appearing compliant."
                )
            else:
                audit_notes = (
                    f"Severe anomaly: Quoted rate exceeds multi-agent consensus benchmark by {gouging_pct:.1f}%. "
                    f"Potential budget siphoning or vendor collusive pricing detected."
                )
        elif eval_gouging_pct > AuditConfig.WARNING_THRESHOLD_PERCENT:
            risk_level = "SUSPICIOUS_WARNING"
            if total_padded and total_gouging_pct > gouging_pct:
                audit_notes = (
                    f"Line-total discrepancy warning: Billed total is {total_gouging_pct:.1f}% above consensus total. "
                    f"Verify arithmetic and invoice total."
                )
            else:
                audit_notes = (
                    f"Moderate markup: Quoted rate is {gouging_pct:.1f}% above multi-agent consensus ceiling. "
                    f"Requires detailed cost breakdown from supplier."
                )
        else:
            risk_level = "NORMAL"
            audit_notes = f"Compliant: Pricing is within statutory public procurement tolerance ({gouging_pct:+.1f}% vs consensus ceiling)."
            if gouging_pct <= -50.0 and fair_unit > 0:
                audit_notes += " [Notice: Abnormally low bid (>50% below benchmark); verify specs/front-loading.]"

        tier = AnomalyEngineTool._classify_evidence_tier(benchmark.price_source)
        src_clean = benchmark.price_source
        if tier in ("LIVE_WEB_VERIFIED", "PWD_SOR_2022", "INTERNAL_REFERENCE_CATALOG"):
            src_label = f"{src_clean} [Multi-Agent Consensus]"
        else:
            src_label = src_clean

        bm_spread_ratio = float(getattr(benchmark, "spread_ratio", 1.0) or 1.0)
        bm_high_spread = bool(getattr(benchmark, "high_spread", False))
        bm_urls = list(getattr(benchmark, "evidence_urls", None) or [])
        bm_url = getattr(benchmark, "evidence_url", "") or ""
        if bm_url and bm_url.startswith(("http://", "https://")) and bm_url not in bm_urls:
            bm_urls.insert(0, bm_url)
        bm_source_count = max(1, int(getattr(benchmark, "source_count", 1) or 1))
        spread_suffix = (
            f" [Market Spread Warning: Independent sources differed widely ({bm_spread_ratio:.1f}x); verify exact brand/spec before award.]"
            if bm_high_spread
            else ""
        )

        return AnomalyFinding(
            item_id=item.item_id,
            item_name=item.name,
            quantity=item.quantity,
            quoted_unit_price=quoted_unit,
            quoted_total_price=item.quoted_total_price,
            fair_market_unit_price=fair_unit,
            fair_market_total_price=fair_total,
            variance_unit=variance_unit,
            variance_total=max(0.0, effective_variance_total),
            gouging_percentage=eval_gouging_pct,
            risk_level=risk_level,
            audit_notes=audit_notes + math_suffix + spread_suffix,
            evidence_source=src_label,
            evidence_url=bm_url,
            evidence_urls=bm_urls[:4],
            source_count=bm_source_count,
            spread_ratio=bm_spread_ratio,
            high_spread=bm_high_spread,
            evidence_tier=tier,
            unit=norm_unit,
            currency=getattr(item, "currency", "USD"),
            debate_transcript=debate_transcript or []
        )

    @staticmethod
    def calculate_overall_risk_score(findings: List[AnomalyFinding]) -> int:
        if not findings:
            return 0
            
        total_quoted = sum(f.quoted_total_price for f in findings)
        verified_quoted = sum(f.quoted_total_price for f in findings if f.risk_level != "UNVERIFIED" and f.fair_market_total_price > 0)
        total_variance = sum(f.variance_total for f in findings if f.risk_level != "UNVERIFIED")
        denom = verified_quoted if verified_quoted > 0 else total_quoted
        loss_ratio = min(1.0, (total_variance / denom)) if denom > 0 else 0.0

        # Separate material losses (>= 1% of tender budget or >= 50 currency units) from trivial small-item flags
        mat_crit_thresh = max(50.0, total_quoted * 0.01)
        mat_warn_thresh = max(25.0, total_quoted * 0.005)
        material_critical = sum(1 for f in findings if f.risk_level == "CRITICAL_RED_FLAG" and f.variance_total >= mat_crit_thresh)
        minor_critical = sum(1 for f in findings if f.risk_level == "CRITICAL_RED_FLAG" and f.variance_total < mat_crit_thresh)
        material_warning = sum(1 for f in findings if f.risk_level == "SUSPICIOUS_WARNING" and f.variance_total >= mat_warn_thresh)
        minor_warning = sum(1 for f in findings if f.risk_level == "SUSPICIOUS_WARNING" and f.variance_total < mat_warn_thresh)
        
        score = (
            (material_critical * 30)
            + (minor_critical * 5)
            + (material_warning * 12)
            + (minor_warning * 2)
            + int(loss_ratio * 60)
        )
        return min(100, max(0, score))
