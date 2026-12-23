import re
from typing import Dict, List, Optional, Tuple


DOMAIN_CIVIL = "civil_works"
DOMAIN_IT = "it_electronics"
DOMAIN_MEDICAL = "medical_machinery"
DOMAIN_GENERAL = "general_goods"

_UNIT_CANONICAL_MAP: Dict[str, str] = {
    "sqm": "Sqm",
    "sq.m": "Sqm",
    "m2": "Sqm",
    "sq meter": "Sqm",
    "sq. meter": "Sqm",
    "sqft": "Sqft",
    "sft": "Sqft",
    "sq.ft": "Sqft",
    "cum": "Cum",
    "cu.m": "Cum",
    "m3": "Cum",
    "cu meter": "Cum",
    "cft": "Cft",
    "cu.ft": "Cft",
    "kg": "Kg",
    "kgs": "Kg",
    "ton": "MT",
    "mt": "MT",
    "each": "Each",
    "nos": "Each",
    "no": "Each",
    "no.": "Each",
    "pcs": "Each",
    "pc": "Each",
    "unit": "Each",
    "units": "Each",
    "box": "Box",
    "roll": "Roll",
    "spool": "Spool",
    "drum": "Drum",
    "set": "Set",
    "lot": "Lot",
    "bag": "Bag",
    "ltr": "Ltr",
    "liter": "Ltr",
    "liters": "Ltr",
    "litre": "Ltr",
    "litres": "Ltr",
    "gallon": "Gallon",
    "gal": "Gallon",
    "ream": "Ream",
    "reem": "Ream",
    "dozen": "Dozen",
    "doz": "Dozen",
    "quintal": "Quintal",
    "1000 nos": "1000 Nos",
    "per 1000": "1000 Nos",
    "per 1000 nos": "1000 Nos",
    "100 sft": "100 Sqft",
    "100 sqft": "100 Sqft",
    "per 100 sft": "100 Sqft",
    "ls": "LS",
    "l/s": "LS",
    "lump sum": "LS",
    "m": "m",
    "meter": "m",
    "meters": "m",
    "metre": "m",
    "metres": "m",
    "ft": "ft",
    "feet": "ft",
    "rm": "RM",
    "rft": "Rft",
}

_CIVIL_UOMS = {"Sqm", "Sqft", "Cum", "Cft", "RM", "Rft", "Bag", "MT"}

_CIVIL_RE = re.compile(
    r"\b(?:brick|soling|jhama|concrete|rcc|cc|rebar|deformed\s+bar|ms\s+rod|steel\s+rod|"
    r"shuttering|formwork|plaster|mortar|cmu|masonry|sand\s+filling|earth\s+filling|"
    r"bitumen|asphalt|paving\s+block|tiles|ceramic\s+tile|plastic\s+paint|distemper|"
    r"emulsion|ms\s+grill|window\s+grill|aluminum\s+(?:sliding\s+)?window|wooden\s+door|"
    r"polythene|cement|excavation|foundation|roofing|waterproofing|plumbing|gi\s+pipe|"
    r"upvc\s+pipe|fan\s+hook)\b",
    re.IGNORECASE,
)

_IT_RE = re.compile(
    r"\b(?:laptop|notebook|thinkpad|macbook|ultrabook|desktop|workstation|core\s*i[3579]|"
    r"xeon|monitor|display|windows\s*1[01]|nvme|ssd|ram|server|firewall|fortigate|"
    r"network\s+switch|gigabit\s+switch|rackmount\s+switch|cisco|mikrotik|router|access\s+point|"
    r"cat6|cat5e|patch\s+cord|patch\s+cable|utp\s+cable|optical\s+mouse|usb\s+mouse|keyboard|"
    r"photocopier|multifunction\s+copier|laser\s+printer|scanner|smart\s+board|"
    r"interactive\s+flat\s+panel|projector|ups|cctv|ptz\s+camera|ip\s+camera)\b",
    re.IGNORECASE,
)

_MEDICAL_MACHINERY_RE = re.compile(
    r"\b(?:ventilator|ultrasound|sonography|x[\s-]?ray|radiography|defibrillator|aed|"
    r"patient\s+monitor|hospital\s+bed|icu\s+bed|ecg|analyzer|autoclave|centrifuge|"
    r"excavator|road\s+roller|compactor|dump\s+truck|tipper|water\s+tanker|bucket\s+truck|"
    r"asphalt\s+paver|bulldozer|forklift|crane|ambulance|diesel\s+generator|transformer|substation)\b",
    re.IGNORECASE,
)


def normalize_unit(unit: str = "") -> str:
    """Normalizes common procurement UoM strings without altering unknown labels."""
    clean = (unit or "").strip()
    if not clean:
        return ""
    return _UNIT_CANONICAL_MAP.get(clean.lower(), clean)


def classify_domain(item_name: str, specification: str = "", unit: str = "") -> str:
    """
    Zero-token deterministic domain classifier.
    Routes each item cleanly into one of 4 coarse audit domains without extra LLM calls.
    """
    text = f"{item_name or ''} {specification or ''}".strip()
    norm_u = normalize_unit(unit)

    has_it = bool(_IT_RE.search(text))
    has_med = bool(_MEDICAL_MACHINERY_RE.search(text))
    has_civil = bool(_CIVIL_RE.search(text)) or (norm_u in _CIVIL_UOMS)

    if has_med:
        return DOMAIN_MEDICAL
    if has_it and not (norm_u in {"Sqm", "Sqft", "Cum", "Cft"} and has_civil):
        return DOMAIN_IT
    if has_civil:
        return DOMAIN_CIVIL
    return DOMAIN_GENERAL


def get_domain_skill_brief(domain: str, unit: str = "", currency: str = "USD") -> str:
    """
    Returns a compact, domain-focused skill instruction (only what is needed for that item).
    Keeps token consumption low by omitting irrelevant rules for other domains.
    """
    norm_u = normalize_unit(unit) or "single unit"
    cur = (currency or "USD").upper()
    law = "BD PPA 2006/PPR 2008 & PWD SoR" if cur == "BDT" else "UNCITRAL/FAR public procurement"

    if domain == DOMAIN_CIVIL:
        conv_note = ""
        if norm_u == "Sqm":
            conv_note = " If source quotes per Sqft, convert via x10.764 to 1 Sqm."
        elif norm_u == "Sqft":
            conv_note = " If source quotes per Sqm, divide by 10.764 to get 1 Sqft."
        elif norm_u == "Cum":
            conv_note = " If source quotes per Cft, convert via x35.315 to 1 Cum."
        elif norm_u == "Cft":
            conv_note = " If source quotes per Cum, divide by 35.315 to get 1 Cft."
        return (
            f"[SKILL: CIVIL & CONSTRUCTION] Verify strictly per 1 {norm_u} (NEVER whole wall, full window assembly, or project lump sum). "
            f"Prevent Metric/Imperial mix-up (1 Sqm = 10.764 Sqft; 1 Cum = 35.315 Cft).{conv_note} Apply {law} rules."
        )

    if domain == DOMAIN_IT:
        return (
            f"[SKILL: IT & HARDWARE BUNDLES] Verify strictly per 1 {norm_u}. "
            "If the line item is a multi-component bundle (e.g., PC + Monitor + OS) or bulk spool/box (e.g., 305m Cat6 Box), "
            "evaluate the combined market price of the ENTIRE bundle/box—never a standalone monitor or single short cable. "
            f"Divide multi-pack listings ONLY when tender requests 1 loose piece. Apply {law} rules."
        )

    if domain == DOMAIN_MEDICAL:
        return (
            f"[SKILL: MEDICAL & HEAVY MACHINERY] Verify strictly per 1 {norm_u} for full industrial/clinical-grade equipment matching capacity/tonnage. "
            f"Reject spare-part kits, consumables, or toy/miniature models. Apply {law} rules."
        )

    return (
        f"[SKILL: GENERAL GOODS] Verify strictly per 1 {norm_u} commercial wholesale floor. "
        f"Normalize bulk pack counts only when tender specifies a single piece. Apply {law} rules."
    )


def get_batch_skill_preamble(domains: List[str], currency: str = "USD") -> str:
    """
    Builds a deduplicated skill header for micro-batched council calls so batches stay small
    while preserving domain accuracy across mixed tenders.
    """
    unique = []
    for d in domains:
        if d not in unique:
            unique.append(d)
    lines = [get_domain_skill_brief(d, unit="requested unit", currency=currency) for d in unique]
    return "\n".join(lines)


def check_boq_arithmetic(
    quoted_unit_price: float,
    quantity: float,
    quoted_total_price: float,
    tolerance_pct: float = 0.025,
) -> Tuple[bool, Optional[str]]:
    """
    Zero-token deterministic BOQ math audit.
    Returns (is_consistent, warning_note_or_None) when Qty * Rate differs materially from Quoted Total.
    """
    if quoted_unit_price <= 0 or quantity <= 0 or quoted_total_price <= 0:
        return True, None
    expected = round(quoted_unit_price * quantity, 2)
    diff = abs(expected - quoted_total_price)
    threshold = max(2.0, quoted_total_price * tolerance_pct)
    if diff > threshold:
        return (
            False,
            f"BOQ Arithmetic Mismatch: {quantity:g} x {quoted_unit_price:,.2f} = {expected:,.2f}, "
            f"but quoted total is {quoted_total_price:,.2f} (delta {diff:,.2f}).",
        )
    return True, None
