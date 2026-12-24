import hashlib
import json
from collections import Counter
from typing import List, Dict, Any
from datetime import datetime
from config import AuditConfig
from core.models import AnomalyFinding, AuditDossier
from core.tools.anomaly_engine import AnomalyEngineTool


def _currency_symbol(code: str) -> str:
    c = (code or "USD").strip().upper()
    if c == "BDT":
        return "৳"
    if c == "USD":
        return "$"
    return c if len(c) <= 2 else f"{c} "

class DossierGeneratorTool:
    """
    Synthesizes audit findings into an official oversight memorandum and audit dossier.
    """
    name: str = "dossier_generator"
    description: str = "Generates formalized forensic audit reports, executive memorandums, and compliance advisories."

    @staticmethod
    def compile_dossier(
        tender_id: str,
        title: str,
        procuring_entity: str,
        findings: List[AnomalyFinding],
        currency: str = "USD",
    ) -> AuditDossier:
        present_currencies = [getattr(f, "currency", "USD") for f in findings if getattr(f, "currency", None)]
        unique_currencies = sorted(set(present_currencies))
        mixed_currencies = len(unique_currencies) > 1
        if findings and present_currencies:
            counts = Counter(present_currencies)
            if len(counts) == 1:
                currency = present_currencies[0]
            else:
                # Choose majority currency (tie-break toward caller-supplied currency)
                currency = max(counts.keys(), key=lambda c: (counts[c], 1 if c == currency else 0))
        curr_sym = _currency_symbol(currency)

        total_quoted = sum(f.quoted_total_price for f in findings)
        total_fair = sum(f.fair_market_total_price for f in findings)
        taxpayer_loss = sum(f.variance_total for f in findings)

        verified_quoted = sum(f.quoted_total_price for f in findings if f.risk_level != "UNVERIFIED" and f.fair_market_total_price > 0)
        verified_fair = sum(f.fair_market_total_price for f in findings if f.risk_level != "UNVERIFIED" and f.fair_market_total_price > 0)
        overall_gouging = ((verified_quoted - verified_fair) / verified_fair * 100) if verified_fair > 0 else 0.0
        risk_score = AnomalyEngineTool.calculate_overall_risk_score(findings)
        
        if risk_score >= 70:
            risk_tier = "CRITICAL / HIGH FRAUD RISK"
        elif risk_score >= 40:
            risk_tier = "ELEVATED CONCERN"
        else:
            risk_tier = "ACCEPTABLE / LOW RISK"

        # Generate calibrated statutory notices (avoid accusing minor reference-catalog diffs of criminal offenses)
        violations = []
        if risk_score > 50:
            violations.append("Violation of Public Procurement Fair Market Competition Directives.")
            violations.append("Failure of Due Diligence in Independent Price Estimate (IPE).")
        material_criminal_thresh = max(500.0, total_quoted * 0.02)
        if any(
            f.gouging_percentage > 100
            and f.risk_level == "CRITICAL_RED_FLAG"
            and getattr(f, "evidence_tier", "") not in ("UNVERIFIED", "INTERNAL_REFERENCE_CATALOG")
            and f.variance_total >= material_criminal_thresh
            and (
                getattr(f, "evidence_tier", "") == "PWD_SOR_2022"
                or (int(getattr(f, "source_count", 1) or 1) >= 2 and not bool(getattr(f, "high_spread", False)))
            )
            for f in findings
        ):
            violations.append("Possible Offense under Section 409/420 - Criminal Breach of Public Trust via Bid Siphoning (subject to formal verification).")

        math_mismatch_count = sum(1 for f in findings if "BOQ Arithmetic Mismatch" in getattr(f, "audit_notes", ""))
        if math_mismatch_count > 0:
            violations.append(
                f"BOQ Arithmetic Integrity Warning: {math_mismatch_count} line item(s) exhibit Qty * Unit Rate != Quoted Total discrepancies."
            )
        if mixed_currencies:
            violations.append(
                f"Mixed-Currency Docket Warning: Findings span multiple currencies ({', '.join(unique_currencies)}); totals require FX reconciliation."
            )

        unverified_count = sum(1 for f in findings if f.risk_level == "UNVERIFIED")
        verified_count = len(findings) - unverified_count
        critical_count = sum(1 for f in findings if f.risk_level == "CRITICAL_RED_FLAG")
        has_pwd_sor = any(getattr(f, "evidence_tier", "") == "PWD_SOR_2022" for f in findings)

        # Risk-tier-aware recommendations
        if risk_score >= 70:
            actions = [
                "Halt contract execution pending independent Technical Evaluation Committee (TEC) review.",
                "Issue formal Request for Explanation (RFE) to primary bidder regarding flagged unit line items.",
                "Re-benchmark Bill of Quantities (BOQ) against current authoritative procurement schedules.",
                "Refer procurement dossier to Anti-Corruption / Audit Oversight Authority if overcharges remain unjustified.",
            ]
        elif risk_score >= 40:
            actions = [
                "Request itemized cost breakdowns and supplier quotes for flagged warning/critical line items before award.",
                "Verify technical specifications, delivery terms, and warranty allowances with the TEC.",
                "Confirm BOQ arithmetic and resolve any UNVERIFIED items against current market rates.",
            ]
        else:
            actions = [
                "Proceed with standard award clearance checks (no material price gouging detected).",
            ]
            if unverified_count > 0:
                actions.append(f"Manually verify {unverified_count} UNVERIFIED item(s) with no authoritative benchmark before contract signing.")
            if math_mismatch_count > 0:
                actions.append(f"Reconcile {math_mismatch_count} BOQ Qty*Rate arithmetic discrepancy(ies) with the bidder before award.")
            if any("Abnormally low bid" in getattr(f, "audit_notes", "") for f in findings):
                actions.append("Inspect abnormally low-bid item(s) (>50% below benchmark) for spec compliance or front-loading risk.")

        unverified_note = (
            f" {unverified_count} item(s) had no authoritative market benchmark (NO_BENCHMARK -> UNVERIFIED) and were excluded from gouging variance."
            if unverified_count > 0
            else ""
        )
        extra_notes = ""
        if math_mismatch_count > 0:
            extra_notes += f" {math_mismatch_count} item(s) had BOQ Qty*Rate arithmetic mismatches."
        if mixed_currencies:
            extra_notes += f" Caution: mixed currencies detected ({', '.join(unique_currencies)})."
        if has_pwd_sor:
            extra_notes += " Note: PWD SoR 2022 rates are 2022 baseline schedules; apply official escalation/market index review where applicable."
        summary = (
            f"The forensic audit of tender '{title}' (ID: {tender_id}) conducted by CivicAudit AI reveals "
            f"an overall price inflation index of {overall_gouging:.1f}% across {verified_count} benchmark-verified item(s) (of {len(findings)} total). "
            f"{critical_count} items were flagged as CRITICAL PRICE GOUGING.{unverified_note}{extra_notes} "
            f"The total potential loss to public funds is estimated at {curr_sym}{taxpayer_loss:,.2f}."
        )

        return AuditDossier(
            tender_id=tender_id,
            title=title,
            procuring_entity=procuring_entity,
            submission_date=datetime.now().strftime("%Y-%m-%d %H:%M"),
            currency=currency,
            total_quoted_budget=total_quoted,
            fair_market_estimated_budget=total_fair,
            potential_taxpayer_loss=taxpayer_loss,
            overall_gouging_index=overall_gouging,
            risk_score=risk_score,
            risk_tier=risk_tier,
            findings=findings,
            executive_summary=summary,
            legal_statutory_violations=violations,
            immediate_actions_recommended=actions
        )

    @staticmethod
    def render_markdown(dossier: AuditDossier) -> str:
        curr = _currency_symbol(getattr(dossier, "currency", "USD"))
        overall_sign = "+" if dossier.overall_gouging_index > 0 else ""

        # Tamper-evident canonical SHA-256 across metadata, totals, AND every line item
        canonical_payload = {
            "tender_id": dossier.tender_id,
            "title": dossier.title,
            "procuring_entity": dossier.procuring_entity,
            "submission_date": dossier.submission_date,
            "currency": dossier.currency,
            "total_quoted_budget": round(dossier.total_quoted_budget, 2),
            "fair_market_estimated_budget": round(dossier.fair_market_estimated_budget, 2),
            "potential_taxpayer_loss": round(dossier.potential_taxpayer_loss, 2),
            "risk_score": dossier.risk_score,
            "findings": [
                {
                    "item_id": f.item_id,
                    "item_name": f.item_name,
                    "quantity": round(f.quantity, 4),
                    "unit": getattr(f, "unit", ""),
                    "currency": getattr(f, "currency", dossier.currency),
                    "quoted_unit_price": round(f.quoted_unit_price, 2),
                    "quoted_total_price": round(f.quoted_total_price, 2),
                    "fair_market_unit_price": round(f.fair_market_unit_price, 2),
                    "variance_total": round(f.variance_total, 2),
                    "risk_level": f.risk_level,
                    "evidence_tier": getattr(f, "evidence_tier", ""),
                    "evidence_source": f.evidence_source,
                    "evidence_url": getattr(f, "evidence_url", ""),
                }
                for f in dossier.findings
            ],
        }
        hash_payload = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        forensic_sha256 = hashlib.sha256(hash_payload.encode("utf-8")).hexdigest()

        unverified_total = sum(f.quoted_total_price for f in dossier.findings if f.risk_level == "UNVERIFIED")
        fair_note = " (Verified items only; UNVERIFIED excluded)" if unverified_total > 0 else ""

        md = f"""# 🏛️ FORENSIC AUDIT DOSSIER
**CIVICAUDIT AI - SPECIAL INVESTIGATION UNIT**
*Report Reference: AUDIT-{dossier.tender_id} | Date: {dossier.submission_date}*

---

### 1. Procurement Metadata
- **Tender Reference:** `{dossier.tender_id}`
- **Title:** {dossier.title}
- **Procuring Authority:** {dossier.procuring_entity}
- **Integrity Assessment:** **{dossier.risk_tier} (Score: {dossier.risk_score}/100)**

---

### 2. Executive Financial Summary
| Metric | Value |
| :--- | :--- |
| **Total Quoted Bid Amount** | **{curr}{dossier.total_quoted_budget:,.2f}** |
| **Estimated Fair Market Value{fair_note}** | **{curr}{dossier.fair_market_estimated_budget:,.2f}** |
| **Taxpayer Exposure / Fiscal Drain** | **⚠️ {curr}{dossier.potential_taxpayer_loss:,.2f}** |
| **Aggregate Gouging Percentage** | **{overall_sign}{dossier.overall_gouging_index:.1f}%** |

**Forensic Finding:**
> {dossier.executive_summary}

---

### 3. Detailed Line-Item Audit & Discrepancy Matrix
| Item ID | Description | Qty | Quoted Unit | Market Fair | Variance / Loss | Gouging % | Evidence Tier & Source | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
"""
        for f in dossier.findings:
            row_curr = _currency_symbol(getattr(f, "currency", dossier.currency))
            tier_label = getattr(f, "evidence_tier", "") or ("UNVERIFIED" if f.risk_level == "UNVERIFIED" else "VERIFIED_MARKET")
            if f.risk_level == "UNVERIFIED":
                flag_icon = "⚪ UNVERIFIED"
                fair_disp = "N/A (No Benchmark)"
                loss_disp = "N/A"
                g_disp = "N/A"
            else:
                flag_icon = "🔴 CRITICAL" if f.risk_level == "CRITICAL_RED_FLAG" else ("🟡 WARNING" if f.risk_level == "SUSPICIOUS_WARNING" else "🟢 NORMAL")
                fair_disp = f"{row_curr}{f.fair_market_unit_price:,.2f}"
                loss_disp = f"{row_curr}{f.variance_total:,.2f}"
                g_sign = "+" if f.gouging_percentage > 0 else ""
                g_disp = f"**{g_sign}{f.gouging_percentage:.1f}%**"
            unit_disp = f"{f.quantity} {f.unit}".strip() if getattr(f, "unit", "") else f"{f.quantity}"
            src_urls = [u for u in (getattr(f, "evidence_urls", None) or []) if str(u).startswith(("http://", "https://"))][:3]
            links_md = (
                " (" + ", ".join(f"[Source {i}]({u})" for i, u in enumerate(src_urls, 1)) + ")"
                if src_urls
                else ""
            )
            md += f"| `{f.item_id}` | {f.item_name} | {unit_disp} | {row_curr}{f.quoted_unit_price:,.2f} | {fair_disp} | {loss_disp} | {g_disp} | `{tier_label}`: {f.evidence_source}{links_md} | {flag_icon} |\n"

        md += f"""
---

### 4. Statutory Violations & Compliance Red Flags
"""
        for v in dossier.legal_statutory_violations:
            md += f"- ❌ **{v}**\n"

        md += f"""
### 5. Immediate Remedial Actions Required
"""
        for a in dossier.immediate_actions_recommended:
            md += f"1. {a}\n"

        md += f"""
---
*Generated by CivicAudit Autonomous Forensic Engine v{AuditConfig.VERSION}*  
*Timestamp: {datetime.now().isoformat()} | SHA-256 Audit Verification Hash: `{forensic_sha256}`*
"""
        return md
