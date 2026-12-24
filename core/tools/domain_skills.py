import re
from typing import Dict, List, Optional, Tuple


DOMAIN_CIVIL = "civil_works"
DOMAIN_IT = "it_electronics"
DOMAIN_HVAC_ELECTRICAL = "hvac_electrical"
DOMAIN_FURNITURE_OFFICE = "furniture_office"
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
    r"shuttering|formwork|plaster|mortar|cmu|masonry|sand\s+filling|earth\s+filling|stone\s+chips|"
    r"bitumen|asphalt|paving\s+block|tiles|ceramic\s+tile|plastic\s+paint|distemper|"
    r"emulsion|ms\s+grill|window\s+grill|aluminum\s+(?:sliding\s+)?window|wooden\s+door|"
    r"polythene|cement|excavation|foundation|roofing|waterproofing|plumbing|gi\s+pipe|"
    r"upvc\s+pipe|pvc\s+pipe|fan\s+hook|culvert|sanitary|commode|wash\s+basin|gypsum|false\s+ceiling|"
    r"tempered\s+glass|plywood|timber)\b",
    re.IGNORECASE,
)

_IT_RE = re.compile(
    r"\b(?:laptop|notebook|thinkpad|macbook|ultrabook|desktop|workstation\s+pc|core\s*i[3579]|"
    r"xeon|monitor|display|windows\s*1[01]|nvme|ssd|hdd|hard\s+drive|ram|server|nas|firewall|fortigate|"
    r"network\s+switch|gigabit\s+switch|rackmount\s+switch|poe\s+switch|cisco|mikrotik|router|access\s+point|wifi|"
    r"cat6a?|cat5e|patch\s+cord|patch\s+cable|utp\s+cable|optical\s+fiber|fiber\s+optic|sfp|media\s+converter|"
    r"hdmi|displayport|usb[\s-]c\s+hub|docking\s+station|optical\s+mouse|usb\s+mouse|keyboard|"
    r"photocopier|multifunction\s+copier|laser\s+printer|inkjet\s+printer|scanner|barcode|smart\s+board|"
    r"interactive\s+flat\s+panel|projector|cctv|ptz\s+camera|ip\s+(?:\w+\s+){0,2}camera|bullet\s+camera|"
    r"dome\s+camera|nvr|dvr|biometric|access\s+control|toner|cartridge|webcam|tablet|software\s+license)\b",
    re.IGNORECASE,
)

_HVAC_ELECTRICAL_RE = re.compile(
    r"\b(?:air\s+conditioner|split\s+ac|inverter\s+ac|window\s+ac|cassette\s+ac|vrf|chiller|hvac|\bbtu\b|"
    r"online\s+(?:double[\s-]conversion\s+|smart\s+)?ups|smart\s+ups|line[\s-]interactive\s+ups|\bups\b|\bkva\b|"
    r"voltage\s+stabilizer|avr|solar\s+panel|solar\s+inverter|mppt|vrla|lithium\s+battery|inverter\s+battery|"
    r"circuit\s+breaker|mcb|mccb|rccb|switchgear|distribution\s+board|db\s+box|submersible\s+pump|water\s+pump|"
    r"ceiling\s+fan|exhaust\s+fan|pedestal\s+fan|led\s+(?:street|flood|panel|tube|high\s*bay)\s+light|"
    r"street\s+lamp|geyser|water\s+heater)\b",
    re.IGNORECASE,
)

_FURNITURE_OFFICE_RE = re.compile(
    r"\b(?:office\s+chair|ergonomic\s+(?:\w+\s+)?chair|executive\s+chair|mesh\s+(?:\w+\s+)?chair|"
    r"swivel\s+chair|visitor\s+chair|conference\s+table|meeting\s+table|office\s+desk|executive\s+table|"
    r"modular\s+workstation|office\s+workstation|filing\s+cabinet|steel\s+almirah|almirah|bookshelf|"
    r"cupboard|locker|office\s+sofa|reception\s+desk|whiteboard|notice\s+board|water\s+dispenser|"
    r"a4\s+paper|paper\s+ream|photocopy\s+paper|stationery)\b",
    re.IGNORECASE,
)

_MEDICAL_MACHINERY_RE = re.compile(
    r"\b(?:ventilator|ultrasound|sonography|x[\s-]?ray|radiography|mri|ct\s+scan|dialysis|defibrillator|aed|"
    r"patient\s+monitor|hospital\s+bed|icu\s+bed|ecg|analyzer|autoclave|centrifuge|microscope|spectrophotometer|"
    r"surgical|syringe|diagnostic\s+kit|reagent|excavator|road\s+roller|compactor|dump\s+truck|tipper|"
    r"water\s+tanker|bucket\s+truck|asphalt\s+paver|bulldozer|forklift|crane|ambulance|tractor|harvester|"
    r"diesel\s+generator|generator|transformer|substation|pickup\s+truck|suv|sedan|microbus)\b",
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
    Routes each item cleanly into one of 6 coarse audit domains without extra LLM calls.
    """
    text = f"{item_name or ''} {specification or ''}".strip()
    norm_u = normalize_unit(unit)

    has_med = bool(_MEDICAL_MACHINERY_RE.search(text))
    has_hvac = bool(_HVAC_ELECTRICAL_RE.search(text))
    has_it = bool(_IT_RE.search(text))
    has_furniture = bool(_FURNITURE_OFFICE_RE.search(text))
    has_civil = bool(_CIVIL_RE.search(text)) or (norm_u in _CIVIL_UOMS)

    if has_med:
        return DOMAIN_MEDICAL
    if has_hvac and not (norm_u in {"Sqm", "Sqft", "Cum", "Cft"} and has_civil):
        return DOMAIN_HVAC_ELECTRICAL
    if has_it and not (norm_u in {"Sqm", "Sqft", "Cum", "Cft"} and has_civil):
        return DOMAIN_IT
    if has_furniture and not (norm_u in {"Sqm", "Sqft", "Cum", "Cft"} and has_civil):
        return DOMAIN_FURNITURE_OFFICE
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
            f"Match mix ratio/grade/thickness (1:2:4 != 1:3:6; Grade 500 != 300). Prevent Metric/Imperial mix-up (1 Sqm = 10.764 Sqft; 1 Cum = 35.315 Cft).{conv_note} Apply {law} rules."
        )

    if domain == DOMAIN_IT:
        return (
            f"[SKILL: IT & HARDWARE BUNDLES] Verify BRAND-NEW price strictly per 1 {norm_u}. "
            "Reject used/refurbished/EMI/parts/accessories/bags. Match CPU/gen/RAM/SSD/resolution/PoE specs strictly. "
            "If the line item is a multi-component bundle (e.g., PC + Monitor + OS) or bulk spool/box (e.g., 305m Cat6 Box), "
            "evaluate the combined market price of the ENTIRE bundle/box—never a standalone monitor or single short cable. "
            f"Divide multi-pack listings ONLY when tender requests 1 loose piece. Apply {law} rules."
        )

    if domain == DOMAIN_HVAC_ELECTRICAL:
        return (
            f"[SKILL: HVAC & ELECTRICAL] Verify BRAND-NEW price strictly per 1 {norm_u}. "
            "Match exact capacity/topology (e.g., 2.0 Ton != 1.5 Ton; Online Double-Conversion 2 kVA UPS != offline/line-interactive UPS; wattage/voltage/phase). "
            "Include copper pipe, AVR, battery, or installation when specified in tender scope; reject brackets, remotes, or repair fees. "
            f"Apply {law} rules."
        )

    if domain == DOMAIN_FURNITURE_OFFICE:
        return (
            f"[SKILL: FURNITURE & OFFICE] Verify BRAND-NEW commercial-grade price strictly per 1 {norm_u}. "
            "Match material & tier (ergonomic high-back mesh/hydraulic != plastic stool; solid/laminated board dimensions; ream 500-sheet GSM count). "
            f"Reject spare wheels/arms, rental rates, or used office lots. Apply {law} rules."
        )

    if domain == DOMAIN_MEDICAL:
        return (
            f"[SKILL: MEDICAL & HEAVY MACHINERY] Verify BRAND-NEW price strictly per 1 {norm_u} for full industrial/clinical-grade equipment matching capacity/tonnage/model class. "
            f"Reject spare-part kits, consumables, rentals, refurbished units, or toy/miniature models. Apply {law} rules."
        )

    return (
        f"[SKILL: GENERAL GOODS] Verify BRAND-NEW commercial wholesale floor strictly per 1 {norm_u}. "
        "Match exact pack size/weight/volume/grade and reject used, EMI, rental, or accessory-only listings. "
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
