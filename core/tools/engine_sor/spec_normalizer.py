"""
spec_normalizer.py — extract a structured config fingerprint from a tender
item description string.

STANDALONE module: imports only the Python standard library. It does NOT
import any code from the original CivicAudit repo (which is present in
../repo/ read-only and is not executed by this rebuild).

Why this exists (verified gap, 2026-12-06): real e-GP BoQs list
CONFIGURATION ONLY, never brand names. The original MarketVerifier is
config-blind — every laptop matches one hardcoded $950 benchmark whether
it is Core i3/4GB or Core i9/32GB. This module turns a free-text
description into a fingerprint (category + typed attributes + unit) so
that same-category, different-config items get DIFFERENT benchmarks.

Fingerprint shape:
    {
      "category": "laptop",
      "attributes": {"cpu_series": "i5", "cpu_gen": 12, "ram_gb": 8,
                     "ssd_gb": 512, "screen_in": 14.0},
      "unit": "nos",          # canonical unit, or None if not detectable
      "unit_raw": "Nos",
      "currency": "BDT",      # BDT | USD | None
      "fingerprint": "laptop|cpu=i5-12|ram=8|ssd=512|screen=14|unit=nos",
    }

v2 (spec-coverage build, 2026-12-06, overnight/work/spec/):
  * New categories: plumbing/sanitary (low_down, commode, wash_basin,
    flush_valve, tap), pipe (GI/MS/uPVC/PVC/HDPE/CI), door, window,
    window_grill, tile, flooring, coating (water repellent / sealer),
    electrical (MCB/MCCB/busbar/distribution board/switch board/socket),
    cable (generic power cable, sqmm/NYY/BYA), vehicle, packaged_goods.
  * Paint split out of _civil_attrs into _paint_attrs (type/grade/
    interior-exterior/coats/finish); _civil_attrs no longer grabs the
    first "N mm" as dia_mm — dia_mm is only set when a dia/diameter
    marker is present, and "N mm thick" is now thickness_mm.
  * Spelled-out numbers ("eight GB", "fifty six inch", "five hundred
    twelve") and Bengali number words (আট, ছাপ্পান্ন, দুই হাজার) are
    expanded to digits before extraction; common Bengali unit/item
    words (জিবি, ইঞ্চি, মিলিমিটার, পাইপ, দরজা, ...) are mapped to
    their Latin tokens so the same extractors work on Bengali text.
  * Misclassification guards for UCEP round-1 false positives:
    "fibre glass" is not cable_fiber; "piano switch board" /
    "switch socket" are not network_switch; incidental "paint" in a
    fan / GI-pipe line does not re-route the category (fan, pipe,
    grill and door/window rules now run before paint).
  * Fixed a latent crash in _ram: "RAM 512GB" (RAM before the number)
    raised TypeError because the code read group(2) (the DDR group)
    instead of group(3).
"""

import re
from typing import Dict, Any, Optional

# ---------------------------------------------------------------------------
# Bengali digits -> ASCII (real BoQs mix Bengali numerals, e.g. ৫০০)
# ---------------------------------------------------------------------------
_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def to_ascii_digits(s: str) -> str:
    return (s or "").translate(_BN_DIGITS)


# ---------------------------------------------------------------------------
# Spelled-out numbers -> digits ("eight GB", "fifty six inch",
# "five hundred twelve", Bengali আট / ছাপ্পান্ন / দুই হাজার).
# A token-run parser: maximal runs of number words (with "and"/"ও" as
# connectors and hundred/thousand/শত/হাজার as multipliers) are replaced
# by one number. Single-token Bengali compounds (ছাপ্পান্ন = 56,
# পাঁচশত = 500) live in the same table.
# ---------------------------------------------------------------------------
_EN_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "single": 1, "double": 2, "triple": 3,
    "hundred": ("mul", 100), "thousand": ("mul", 1000),
    "lakh": ("mul", 100000), "crore": ("mul", 10000000),
}

_BN_NUMBER_WORDS = {
    "শূন্য": 0, "এক": 1, "দুই": 2, "তিন": 3, "চার": 4, "পাঁচ": 5,
    "ছয়": 6, "সাত": 7, "আট": 8, "নয়": 9, "দশ": 10,
    "এগারো": 11, "বারো": 12, "তেরো": 13, "চৌদ্দ": 14, "পনেরো": 15,
    "ষোলো": 16, "সতেরো": 17, "আঠারো": 18, "ঊনিশ": 19, "উনিশ": 19,
    "বিশ": 20, "একুশ": 21, "বাইশ": 22, "তেইশ": 23, "চব্বিশ": 24,
    "পঁচিশ": 25, "ছাব্বিশ": 26, "সাতাশ": 27, "আটাশ": 28, "ঊনত্রিশ": 29,
    "ত্রিশ": 30, "একত্রিশ": 31, "বত্রিশ": 32, "তেত্রিশ": 33, "চৌত্রিশ": 34,
    "পঁয়ত্রিশ": 35, "ছত্রিশ": 36, "সাঁইত্রিশ": 37, "আটত্রিশ": 38,
    "ঊনচল্লিশ": 39, "চল্লিশ": 40, "একচল্লিশ": 41, "বিয়াল্লিশ": 42,
    "তেতাল্লিশ": 43, "চুয়াল্লিশ": 44, "পঁয়তাল্লিশ": 45, "ছেচল্লিশ": 46,
    "সাতচল্লিশ": 47, "আটচল্লিশ": 48, "ঊনপঞ্চাশ": 49, "পঞ্চাশ": 50,
    "একান্ন": 51, "বায়ান্ন": 52, "তিপ্পান্ন": 53, "চুয়ান্ন": 54,
    "পঞ্চান্ন": 55, "ছাপ্পান্ন": 56, "সাতান্ন": 57, "আটান্ন": 58,
    "ঊনষাট": 59, "ষাট": 60, "একষট্টি": 61, "বাষট্টি": 62, "তেষট্টি": 63,
    "চৌষট্টি": 64, "পঁয়ষট্টি": 65, "ছেষট্টি": 66, "সাতষট্টি": 67,
    "আটষট্টি": 68, "ঊনসত্তর": 69, "সত্তর": 70, "একাত্তর": 71,
    "বাহাত্তর": 72, "তিয়াত্তর": 73, "চুয়াত্তর": 74, "পঁচাত্তর": 75,
    "ছিয়াত্তর": 76, "সাতাত্তর": 77, "আটাত্তর": 78, "ঊনআশি": 79,
    "আশি": 80, "একাশি": 81, "বিরাশি": 82, "তিরাশি": 83, "চুরাশি": 84,
    "পঁচাশি": 85, "ছিয়াশি": 86, "সাতাশি": 87, "আটাশি": 88, "ঊননব্বই": 89,
    "নব্বই": 90, "একানব্বই": 91, "বিরানব্বই": 92, "তিরানব্বই": 93,
    "চুরানব্বই": 94, "পঁচানব্বই": 95, "ছিয়ানব্বই": 96, "সাতানব্বই": 97,
    "আটানব্বই": 98, "নিরানব্বই": 99,
    "একশত": 100, "দুইশত": 200, "তিনশত": 300, "চারশত": 400,
    "পাঁচশত": 500, "ছয়শত": 600, "সাতশত": 700, "আটশত": 800, "নয়শত": 900,
    "একশ": 100, "দুইশ": 200, "তিনশ": 300, "চারশ": 400, "পাঁচশ": 500,
    "ছয়শ": 600, "সাতশ": 700, "আটশ": 800, "নয়শ": 900,
    "একটি": 1, "দুটি": 2, "তিনটি": 3, "চারটি": 4, "পাঁচটি": 5,
    "ছয়টি": 6, "সাতটি": 7, "আটটি": 8, "নয়টি": 9, "দশটি": 10,
    "শত": ("mul", 100), "শ": ("mul", 100),
    "হাজার": ("mul", 1000), "লক্ষ": ("mul", 100000),
    "কোটি": ("mul", 10000000),
}

_NUMBER_WORDS = dict(_EN_NUMBER_WORDS)
_NUMBER_WORDS.update(_BN_NUMBER_WORDS)
_CONNECTORS = {"and", "ও"}


def _parse_number_run(values):
    """values: list of ints / ("mul", n). Standard hundred/thousand fold."""
    result, current = 0, 0
    for v in values:
        if isinstance(v, tuple):  # multiplier
            current = (current or 1) * v[1]
            if v[1] >= 1000:
                result += current
                current = 0
        else:
            current += v
    return result + current


_WORD_RE = re.compile(r"[A-Za-z]+|[\u0980-\u09FF]+")


def _expand_number_words(text: str) -> str:
    tokens = [(m.group(0), m.start(), m.end()) for m in _WORD_RE.finditer(text)]
    if not tokens:
        return text
    out, i, last = [], 0, 0
    n = len(tokens)
    while i < n:
        word = tokens[i][0]
        key = word.lower()
        if key in _NUMBER_WORDS or key in _CONNECTORS:
            # collect a maximal run of number words / connectors
            j, run, run_start = i, [], tokens[i][1]
            saw_number = False
            while j < n:
                w, s, e = tokens[j]
                k = w.lower()
                if k in _NUMBER_WORDS:
                    run.append(_NUMBER_WORDS[k])
                    saw_number = True
                    run_end = e
                    j += 1
                elif k in _CONNECTORS and saw_number and j + 1 < n \
                        and tokens[j + 1][0].lower() in _NUMBER_WORDS:
                    j += 1  # skip the connector, keep the run going
                else:
                    break
            if saw_number:
                out.append(text[last:run_start])
                out.append(str(_parse_number_run(run)))
                last = run_end
                i = j
                continue
        i += 1
    out.append(text[last:])
    return "".join(out)


# ---------------------------------------------------------------------------
# Bengali item/unit words -> Latin tokens, so the same category rules
# and extractors work on Bengali descriptions. Whole-word only (Bengali
# letter lookarounds), so রং never fires inside রংপুর.
# ---------------------------------------------------------------------------
_BN_WORD_MAP = {
    "জিবি": "GB", "টিবি": "TB", "মেগাবাইট": "MB",
    "ইঞ্চি": "inch", "মিলিমিটার": "mm", "সেন্টিমিটার": "cm",
    "ওয়াট": "watt", "ভোল্ট": "volt", "অ্যাম্পিয়ার": "amp",
    "কিলোওয়াট": "kW", "কেভিএ": "kVA",
    "কেজি": "kg", "গ্রাম": "gm", "লিটার": "litre", "টন": "tonne",
    "ব্যাস": "dia",
    "ল্যাপটপ": "laptop", "ডেস্কটপ": "desktop", "মনিটর": "monitor",
    "প্রিন্টার": "printer", "র‍্যাম": "RAM", "এসএসডি": "SSD",
    "পাইপ": "pipe", "দরজা": "door", "জানালা": "window",
    "টাইলস": "tile", "টাইল": "tile",
    "সিমেন্ট": "cement", "ইট": "brick", "রড": "rebar",
    "রং": "paint", "পেইন্ট": "paint",
    "সুইপ": "sweep", "সিলিং": "ceiling", "ফ্যান": "fan",
    "কেবল": "cable", "সুইচ": "switch", "বাল্ব": "bulb",
    "মোটরসাইকেল": "motorcycle", "সাবান": "soap", "তেল": "oil",
}
_BN_LETTER = r"[\u0980-\u09FF]"


def _map_bengali_words(text: str) -> str:
    for bn, lat in _BN_WORD_MAP.items():
        text = re.sub(rf"(?<!{_BN_LETTER}){re.escape(bn)}(?!{_BN_LETTER})",
                      lat, text)
    return text


def _normalize_text(raw: str) -> str:
    """Digits + Bengali words + spelled-out numbers, for matching."""
    text = to_ascii_digits(raw or "")
    # "M.S." / "G.I." / "C.I." -> ms / gi / ci (mild steel, galvanised,
    # cast iron) so \bms\b / \bgi\b patterns fire.
    text = re.sub(r"\bm\s*\.\s*s\s*\.", "ms", text, flags=re.I)
    text = re.sub(r"\bg\s*\.\s*i\s*\.", "gi", text, flags=re.I)
    text = re.sub(r"\bc\s*\.\s*i\s*\.", "ci", text, flags=re.I)
    text = _map_bengali_words(text)
    text = _expand_number_words(text)
    return text


# ---------------------------------------------------------------------------
# Unit detection — canonical unit + raw token
# Order matters: check multi-word / specific units before generic ones.
# ---------------------------------------------------------------------------
_UNIT_PATTERNS = [
    # Bengali units first (a Bengali BoQ may say "মিটার", "টি", "কেজি")
    (r"বর্গ\s*মিটার|বর্গমিটার", "sqm"),
    (r"ঘন\s*মিটার|ঘনমিটার", "cum"),
    (r"মিটার|মি\.", "metre"),
    (r"কেজি|কিলোগ্রাম", "kg"),
    (r"লিটার", "litre"),
    (r"বস্তা", "bag"),
    (r"জোড়া", "pair"),
    (r"সেট", "set"),
    (r"টি\b|টা\b|খানা|পিস", "nos"),
    # English units
    (r"sq\.?\s*ft|square\s*feet|sft\b", "sqft"),
    (r"cu\.?\s*ft|cubic\s*feet|cft\b", "cuft"),
    (r"\bpoints?\b", "point"),
    (r"sq\.?\s*m(?:eter|etre)?s?|sqm", "sqm"),
    (r"cu\.?\s*m(?:eter|etre)?s?|cum", "cum"),
    (r"running\s*(?:feet|foot)|rft|r\.?ft", "rft"),
    (r"\bfeet\b|\bfoot\b|\bft\b", "rft"),
    (r"drums?|rolls?|spools?|coils?|reels?", "drum"),
    (r"metres?|meters?|mtrs?|rm\b", "metre"),
    (r"kilograms?|kgs?|kilo", "kg"),
    (r"metric\s*tons?|tonnes?|m\.?t\.?", "tonne"),
    (r"litres?|liters?|ltrs?", "litre"),
    (r"bags?|sacks?", "bag"),
    (r"boxes?|cartons?|ctns?", "box"),
    (r"pairs?", "pair"),
    (r"sets?", "set"),
    (r"numbers?|nos?\.?|pieces?|pcs?|units?|each|job|lot|ls", "nos"),
]

# Standalone short unit tokens that appear in a BoQ "Unit" column, e.g. "M",
# "Kg", "No", "Ltr", "Set", "Rft", "Sqm", "Cum", "Bag", "Drum".
_UNIT_COLUMN_MAP = {
    "m": "metre", "mtr": "metre", "meter": "metre", "metre": "metre",
    "no": "nos", "nos": "nos", "pc": "nos", "pcs": "nos",
    "piece": "nos", "pieces": "nos", "unit": "nos", "units": "nos",
    "each": "nos", "job": "nos", "lot": "nos", "ls": "nos",
    "kg": "kg", "kgs": "kg", "gm": "g", "g": "g",
    "ltr": "litre", "litre": "litre", "liter": "litre", "l": "litre",
    "drum": "drum", "roll": "drum", "spool": "drum", "coil": "drum",
    "bag": "bag", "bags": "bag", "box": "box", "set": "set",
    "pair": "pair", "sqm": "sqm", "sqmtr": "sqm", "cum": "cum",
    "sqft": "sqft", "sft": "sqft", "sf": "sqft",
    "cuft": "cuft", "cft": "cuft",
    "point": "point", "points": "point",
    "rft": "rft", "ft": "rft", "ton": "tonne", "tonne": "tonne",
    "mt": "tonne", "m.t": "tonne",
}


def detect_unit(text: str, unit_column: Optional[str] = None) -> Optional[str]:
    """Detect the canonical unit. A dedicated Unit-column value wins."""
    if unit_column:
        u = to_ascii_digits(unit_column).strip().lower().strip(".,")
        if u in _UNIT_COLUMN_MAP:
            return _UNIT_COLUMN_MAP[u]
        # fall through to pattern search on the raw column value
        text = unit_column + " " + (text or "")
    t = to_ascii_digits(text or "").lower()
    for pat, canon in _UNIT_PATTERNS:
        if re.search(pat, t):
            return canon
    return None


def detect_currency(text: str) -> Optional[str]:
    t = text or ""
    if re.search(r"[৳]|BDT|Taka|TK\.?\b|টাকা", t, re.IGNORECASE):
        return "BDT"
    if re.search(r"\$|USD|US\s*\$", t, re.IGNORECASE):
        return "USD"
    return None


# ---------------------------------------------------------------------------
# Category detection — ordered; first match wins. Keyword lists are
# deliberately generic (config words), NOT brand names.
#
# Order is load-bearing: specific categories run before generic ones
# whose words appear incidentally inside them (electrical before door
# — "distribution board ... hinged door"; fan/pipe/grill/window
# before paint — "powder coated paint", "enamel paint" finishing
# mentions; commode before low_down — a commode set "including
# low-down"; window_grill before window — "window grills"; cable
# before pipe — a cable "through PVC pipe"; brick before cement —
# "brick works with cement mortar"; tile/flooring before cement).
# ---------------------------------------------------------------------------
_CATEGORY_RULES = [
    ("laptop", [r"\blaptop\b", r"\bnotebook\b"]),
    ("desktop", [r"\bdesktop\b", r"\btower\s*pc\b", r"\bworkstation\b"]),
    ("server", [r"\bserver\b", r"\brack\b.*\bserver\b", r"\b\d+u\s*server\b"]),
    ("monitor", [r"\bmonitor\b", r"\bdisplay\b", r"\bled\s*tv\b", r"\btft\b"]),
    ("printer", [r"\bprinter\b", r"\bphotocop", r"\bscanner\b"]),
    ("cctv", [r"\bcctv\b", r"\bip\s*camera\b", r"\bsurveillance\s*camera\b",
              r"\bdome\s*camera\b", r"\bbullet\s*camera\b"]),
    # Electrical accessories & switchgear (before network_switch: a
    # "switch board" is switchgear, not a network switch).
    ("electrical", [r"\bmcb\b", r"\bmccb\b", r"\brccb\b", r"\belcb\b",
                    r"\bbus[\s-]*bar\b", r"\bdistribution\s*board\b",
                    r"\bswitch\s*board\b", r"\bpiano\s*switch\b",
                    r"\bswitch\s*gear\b", r"\bsocket\b", r"\boutlet\b",
                    r"\bbreaker\b"]),
    # "switch board" / "switch socket" / "light switch" are NOT network
    # switches — the lookahead/lookbehind keeps those out.
    ("network_switch", [r"(?<!light\s)\bswitch\b(?!\s+(board|socket|gear))",
                        r"\bswitching\b"]),
    ("router", [r"\brouter\b"]),
    ("firewall", [r"\bfirewall\b", r"\bsecurity\s*appliance\b"]),
    ("cable_cat6", [r"\bcat\s*6", r"\bcat6\b", r"\butp\s*cable\b", r"\bnetwork\s*cable\b"]),
    # "fibre glass" (a board material) must NOT match: fibre/fiber only
    # counts with optic/cable next to it.
    ("cable_fiber", [r"\bfibre?\s*opti[ck]", r"\boptical\s*(fibre|fiber)\b",
                     r"\bfibre?\s*cable\b", r"\bfiber\s*cable\b",
                     r"\bofc\b"]),
    ("patch_cord", [r"\bpatch\s*cord\b", r"\bpatch\s*cable\b", r"\brj45\b"]),
    ("cable", [r"\bnyy\b", r"\b2xy\b",
               r"\bbya\b.{0,20}\bcable\b", r"\bcable\b.{0,20}\bsqmm\b",
               r"\bsqmm\b.{0,20}\bcable\b", r"\b\d+\s*x\s*\d+\s*sqmm\b"]),
    ("ups", [r"\bups\b", r"\buninterruptible\b"]),
    ("generator", [r"\bgenerator\b", r"\bgenset\b"]),
    ("ac", [r"\bair\s*condition", r"\bsplit\s*ac\b", r"\binverter\s*ac\b"]),
    ("fan", [r"\bceiling\s*fan\b", r"\bexhaust\s*fan\b",
             r"\bpedestal\s*fan\b", r"\btable\s*fan\b", r"\bstand\s*fan\b",
             r"\bfan\b.{0,25}\bsweep\b", r"\bsweep\b.{0,25}\bfan\b"]),
    ("light", [r"\bstreet\s*light\b", r"\bled\s*(bulb|light|tube)\b",
               r"\bled\s*luminaire\b", r"\bbulb\b", r"\blamp\b",
               r"\btube\s*light\b"]),
    # Sanitary ware. Commode first: a "commode set including low-down"
    # is a commode, and a low-down "directly over water closet" is a
    # low-down (only "water closet set" counts as commode).
    ("commode", [r"\bcommode\b", r"\bcombi[ -]?closet\b",
                 r"\beuropean\s*(type\s*)?closet\b",
                 r"\bwater\s*closet\s*set\b"]),
    ("low_down", [r"low[\s-]*down", r"\bcistern\b"]),
    ("wash_basin", [r"wash\s*basin", r"\bbasin\b"]),
    ("flush_valve", [r"flush\s*valve\b"]),
    ("tap", [r"\bbib\s*tap\b", r"\bbib\s*cock\b", r"\bpillar\s*cock\b",
             r"\bpillar\s*tap\b", r"\btap\b"]),
    ("pipe", [r"\bgi\s*pipe\b", r"\bms\s*pipe\b", r"\bupvc\s*pipe\b",
              r"\bpvc\s*pipe\b", r"\bhdpe\s*pipe\b", r"\bci\s*pipe\b",
              r"\bpipe\b"]),
    ("window_grill", [r"\bgrills?\b", r"\bgrilles?\b"]),
    ("window", [r"\bwindow\b"]),
    ("door", [r"\bdoor\b"]),
    ("tile", [r"\btiles?\b"]),
    ("flooring", [r"\bflooring\b", r"\bpatent\s*stone\b", r"\bmosaic\b",
                  r"\bterrazzo\b"]),
    ("sheet", [r"\bcorrugated\b", r"\bci\s*sheet\b", r"\bgi\s*sheet\b",
               r"\biron\s*sheet\b", r"\bgalvan\w*\s*(iron\s*)?sheet\b"]),
    ("paint", [r"\bpaint\b", r"\bemulsion\b", r"\bdistemper\b",
               r"\bweather\s*coat\b"]),
    ("coating", [r"water\s*repellent", r"\bsealer\b"]),
    ("rebar", [r"\brebar\b", r"\breinforcing\s*steel\b",
               r"\breinforc\w*\s*bar\b", r"\bms\s*rod\b",
               r"\bdeformed\s*bar\b", r"\bribbed\s*(or\s+\w+\s*)?bar\b",
               r"\bb\d{3}[od]?\s*wr\b", r"\bb500\b", r"\bb420\b",
               r"\btmt\b", r"\bsteel\s*bar\b"]),
    # Concrete before brick: "reinforced cement concrete ... brick
    # chips" is RCC, not brickwork; "plain concrete" is concrete.
    ("concrete", [r"\brcc\b", r"\breinforced\s*cement\s*concrete\b",
                  r"\bconcrete\b"]),
    ("brick", [r"\bbrick\b"]),
    ("cement", [r"\bcement\b"]),
    ("vehicle", [r"\bmotorcycle\b", r"\bmotor\s*cycle\b",
                 r"\bmotorbike\b", r"\bscooter\b", r"\bjeep\b",
                 r"\bcar\b", r"\bpickup\b", r"\btruck\b"]),
    ("packaged_goods", [r"\bsoap\b", r"\bdetergent\b",
                         r"\bedible\s*oil\b", r"\bsoybean\s*oil\b",
                         r"\brice\s*bran\s*oil\b", r"\bsugar\b"]),
    ("chair", [r"\bchair\b"]),
    ("table", [r"\btable\b", r"\bdesk\b"]),
]

_GENERIC_CATEGORY = "general_goods"


def detect_category(text: str) -> str:
    t = to_ascii_digits(text or "").lower()
    for cat, patterns in _CATEGORY_RULES:
        for pat in patterns:
            if re.search(pat, t):
                return cat
    return _GENERIC_CATEGORY


# ---------------------------------------------------------------------------
# Shared dimension helpers
# ---------------------------------------------------------------------------
def _thickness_mm(text: str) -> Optional[float]:
    """'12 mm thick' / 'thickness of 3 mm' / 'thickness= 4"' (inch).
    'thich' is an OCR misspelling of 'thick' seen in real BoQs.
    Numbers may be leading-dot decimals ('.70 mm' = 0.70 mm)."""
    m = re.search(r"(\d*\.?\d+)\s*mm\s*(?:thick|thk|thich)", text, re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"thick(?:ness)?\s*(?:of\s*)?(\d*\.?\d+)\s*mm", text, re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"thick(?:ness)?\s*=\s*(\d*\.?\d+)\s*(?:\"|″|inch|in\b)",
                  text, re.I)
    if m:
        return round(float(m.group(1)) * 25.4, 1)
    return None


def _dia_mm(text: str) -> Optional[float]:
    """Diameter, ONLY when a dia/diameter marker is present (OCR 'Oia'
    counts). Inch values are converted to mm. The old code grabbed the
    first 'N mm' in the text, which mislabelled wall thickness (125 mm
    brick wall), plaster thickness (12 mm) and aggregate size (20 mm
    RCC) as diameters."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:dia(?:meter)?|oia)", text, re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"(?:dia(?:meter)?|oia|Ø)\s*(?:of\s*)?(\d+(?:\.\d+)?)\s*mm",
                  text, re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"(?:dia(?:meter)?|oia|Ø)\s*(?:of\s*)?(\d+(?:\.\d+)?)"
                  r"\s*(?:inch|in\b|\"|″)", text, re.I)
    if m:
        return round(float(m.group(1)) * 25.4, 1)
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:inch|in\b|\"|″)\s*(?:dia(?:meter)?|oia)",
                  text, re.I)
    if m:
        return round(float(m.group(1)) * 25.4, 1)
    # "12mm bar / rod" — bar diameter with no explicit 'dia' word.
    m = re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:tmt\s*)?(?:bar|rod)\b", text, re.I)
    if m:
        return float(m.group(1))
    return None


def _dims_mm(text: str):
    """Width x height [x depth] in mm. Handles '600 mm x 600 mm',
    ranges ('665-704 X 360-390 mm' -> first of each range, 665/360)
    and feet-inch ('7'-0" x 3'-2"'). Returns (w, h, d|None) or None."""
    m = re.search(r"(\d+)\s*['′]\s*(?:-)?\s*(\d*)\s*(?:\"|″)?\s*[x×]\s*"
                  r"(\d+)\s*['′]\s*(?:-)?\s*(\d*)\s*(?:\"|″)?", text)
    if m:
        w = int(m.group(1)) * 304.8 + (int(m.group(2) or 0) * 25.4)
        h = int(m.group(3)) * 304.8 + (int(m.group(4) or 0) * 25.4)
        return (round(w, 1), round(h, 1), None)
    m = re.search(r"(\d+(?:\.\d+)?)\s*[-–]\s*\d+(?:\.\d+)?\s*[x×]\s*"
                  r"(\d+(?:\.\d+)?)\s*[-–]\s*\d+(?:\.\d+)?\s*mm", text, re.I)
    if m:
        return (float(m.group(1)), float(m.group(2)), None)
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm\s*)?[x×]\s*(\d+(?:\.\d+)?)"
                  r"\s*(?:mm\s*)?(?:[x×]\s*(\d+(?:\.\d+)?)\s*mm)?",
                  text, re.I)
    if m and "mm" in text[m.start():m.end() + 3].lower():
        w, h = float(m.group(1)), float(m.group(2))
        d = float(m.group(3)) if m.group(3) else None
        return (w, h, d)
    return None


def _mix_ratio(text: str) -> Optional[str]:
    m = re.search(r"(\d+(?:\.\d+)?\s*:\s*\d+(?:\.\d+)?\s*:\s*\d+(?:\.\d+)?)",
                  text)
    if m:
        return re.sub(r"\s+", "", m.group(1))
    return None


# ---------------------------------------------------------------------------
# Attribute extractors — one function per category family. Each returns a
# dict of typed attributes (numbers as int/float, flags as bool/str).
# ---------------------------------------------------------------------------
def _cpu(text: str, attrs: dict) -> None:
    m = re.search(r"core\s*i([3579])\s*[- ]?(\d{3,5})", text, re.I)
    if m:
        attrs["cpu_series"] = "i" + m.group(1)
        model = m.group(2)
        # Intel gen: 4-digit 12xx/13xx/14xx -> first two digits; 3-digit
        # 8xx/9xx -> first digit; 5-digit 13xxx -> first two digits.
        if len(model) >= 4:
            gen = int(model[:2])
            attrs["cpu_gen"] = gen if 8 <= gen <= 15 else int(model[0])
        else:
            attrs["cpu_gen"] = int(model[0])
        return
    # Alder Lake-N: Core i3-N305 / i3-N100 (13th-gen era, model starts N)
    m = re.search(r"core\s*i([3579])\s*[- ]?n\d{3}", text, re.I)
    if m:
        attrs["cpu_series"] = "i" + m.group(1)
        attrs["cpu_gen"] = 13
        return
    # "Nth Gen" phrasing — how real tenders usually write it:
    # "Core i7 12th Gen", "Core i5 11th Generation", "i7 12th Gen"
    # (no model number, so the 3-5-digit rule above cannot fire:
    # "12th" is only 2 digits). The ordinal IS the generation.
    m = re.search(
        r"(?:core\s*)?i([3579])\s*(?:[-\u2013]\s*)?(\d{1,2})"
        r"(?:st|nd|rd|th)[\s\-]*gen(?:eration)?\b", text, re.I)
    if m:
        gen = int(m.group(2))
        if 1 <= gen <= 15:
            attrs["cpu_series"] = "i" + m.group(1)
            attrs["cpu_gen"] = gen
            return
    # Bare series, no generation and no model number: record the
    # series but NEVER guess a generation ("Core i7" alone).
    m = re.search(r"core\s*i([3579])\b", text, re.I)
    if m:
        attrs["cpu_series"] = "i" + m.group(1)
    m = re.search(r"ryzen\s*([3579])\s*(\d{4})", text, re.I)
    if m:
        attrs["cpu_series"] = "ryzen" + m.group(1)
        attrs["cpu_gen"] = int(m.group(2)[0])
        return
    if re.search(r"\bpentium\b", text, re.I):
        attrs["cpu_series"] = "pentium"
    elif re.search(r"\bceleron\b", text, re.I):
        attrs["cpu_series"] = "celeron"
    m = re.search(r"(\d+(?:\.\d+)?)\s*ghz", text, re.I)
    if m:
        attrs["cpu_ghz"] = float(m.group(1))


def _ram(text: str, attrs: dict) -> None:
    m = re.search(r"(\d+)\s*gb\s*(ddr\d)?\s*ram|ram\s*(?:of\s*)?(\d+)\s*gb", text, re.I)
    if m:
        # FIX (v2): the old code read group(2) — the DDR group — for the
        # second alternative, so "RAM 512GB" crashed with TypeError.
        # Groups are (1) digits-before-GB, (2) DDR type, (3) digits
        # after RAM.
        attrs["ram_gb"] = int(m.group(1) or m.group(3))
    m = re.search(r"\b(ddr[345])\b", text, re.I)
    if m:
        attrs["ram_type"] = m.group(1).upper()


def _storage(text: str, attrs: dict) -> None:
    m = re.search(r"(\d+)\s*gb\s*(ssd|nvme|m\.?2)", text, re.I)
    if m:
        attrs["ssd_gb"] = int(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*tb\s*(ssd|nvme|hdd)?", text, re.I)
    if m:
        attrs["ssd_gb" if (m.group(2) or "").lower() != "hdd" else "hdd_gb"] = (
            int(float(m.group(1)) * 1024)
        )
    m = re.search(r"(\d+)\s*gb\s*hdd", text, re.I)
    if m:
        attrs["hdd_gb"] = int(m.group(1))


def _screen(text: str, attrs: dict) -> None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:inch|\"|″|in\b)", text, re.I)
    if m and 7 <= float(m.group(1)) <= 100:
        attrs["screen_in"] = float(m.group(1))
    if re.search(r"\b4k\b|2160p|3840", text, re.I):
        attrs["resolution"] = "4K"
    elif re.search(r"1080p|1920\s*x\s*1080|full\s*hd|\bfhd\b", text, re.I):
        attrs["resolution"] = "1080p"


def _it_attrs(text: str, attrs: dict) -> None:
    _cpu(text, attrs)
    _ram(text, attrs)
    _storage(text, attrs)
    _screen(text, attrs)


def _cable_attrs(text: str, attrs: dict) -> None:
    m = re.search(r"cat\s*(6a?|5e?)", text, re.I)
    if m:
        attrs["cable_cat"] = "Cat" + m.group(1).upper()
    m = re.search(r"(\d+)\s*awg", text, re.I)
    if m:
        attrs["gauge_awg"] = int(m.group(1))
    m = re.search(r"(\d+)\s*m\b", text, re.I)
    if m:
        attrs["length_m"] = int(m.group(1))
    if re.search(r"\blszh\b|\blsoh\b", text, re.I):
        attrs["jacket"] = "LSZH"
    elif re.search(r"\bpvc\b", text, re.I):
        attrs["jacket"] = "PVC"
    if re.search(r"\butp\b", text, re.I):
        attrs["cable_type"] = "UTP"
    elif re.search(r"\bftp\b", text, re.I):
        attrs["cable_type"] = "FTP"
    elif re.search(r"\bstp\b", text, re.I):
        attrs["cable_type"] = "STP"
    # Conductor material matters more than brand: CCA (copper-clad
    # aluminium) 305m drums sell for ~half the price of pure copper.
    if re.search(r"\bcca\b|copper.clad", text, re.I):
        attrs["conductor"] = "CCA"
    elif re.search(r"pure\s*copper|solid\s*copper|bare\s*copper|100%\s*copper",
                   text, re.I):
        attrs["conductor"] = "copper"
    m = re.search(r"(\d+)\s*(?:pair|core)", text, re.I)
    if m:
        attrs["pairs"] = int(m.group(1))


def _power_cable_attrs(text: str, attrs: dict) -> None:
    """Generic power cable (BYA / NYY / 2XY): cross-section in sqmm,
    core count, standard. '1C-4x10 sqmm' -> 4 cores of 10 sqmm
    (the '4x' wins over the '1C' prefix, which is a conductor-count
    notation in the same line). OCR sometimes splits the section
    ('4x1 0 sqmm' for 4x10) — the split digits are rejoined.
    A zero section ('0 sqmm', also OCR fallout) is ignored, never
    recorded as a real 0.0 attribute."""
    m = re.search(r"(\d+)\s*x\s*(\d+)\s+(\d)\s*sqmm", text, re.I)
    if m:
        attrs["cores"] = int(m.group(1))
        attrs["sqmm"] = float(m.group(2) + m.group(3))
    else:
        m = re.search(r"(\d+)\s*x\s*(\d+(?:\.\d+)?)\s*sqmm", text, re.I)
        if m:
            attrs["cores"] = int(m.group(1))
            if float(m.group(2)) > 0:
                attrs["sqmm"] = float(m.group(2))
        else:
            m = re.search(r"(\d+(?:\.\d+)?)\s*sqmm", text, re.I)
            if m and float(m.group(1)) > 0:
                attrs["sqmm"] = float(m.group(1))
            m = re.search(r"(\d+)\s*c\b", text, re.I)
            if m:
                attrs["cores"] = int(m.group(1))
    m = re.search(r"\b(bya|nyy|2xy)\b", text, re.I)
    if m:
        attrs["cable_std"] = m.group(1).upper()


def _power_attrs(text: str, attrs: dict) -> None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*kva", text, re.I)
    if m:
        attrs["kva"] = float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*kw\b", text, re.I)
    if m:
        attrs["kw"] = float(m.group(1))
    if re.search(r"\bonline\b", text, re.I):
        attrs["ups_type"] = "online"
    elif re.search(r"\bline.interactive\b", text, re.I):
        attrs["ups_type"] = "line-interactive"
    if re.search(r"\bdiesel\b", text, re.I):
        attrs["fuel"] = "diesel"
    elif re.search(r"\bpetrol\b", text, re.I):
        attrs["fuel"] = "petrol"


def _ac_attrs(text: str, attrs: dict) -> None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*ton", text, re.I)
    if m:
        attrs["ton"] = float(m.group(1))
    if re.search(r"\bsplit\b", text, re.I):
        attrs["ac_type"] = "split"
    elif re.search(r"\bwindow\b", text, re.I):
        attrs["ac_type"] = "window"
    if re.search(r"\binverter\b", text, re.I):
        attrs["inverter"] = True


def _cctv_attrs(text: str, attrs: dict) -> None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*mp\b", text, re.I)
    if m:
        attrs["mp"] = float(m.group(1))
    for kind in ("dome", "bullet", "ptz"):
        if re.search(rf"\b{kind}\b", text, re.I):
            attrs["camera_type"] = kind
            break


def _fan_attrs(text: str, attrs: dict) -> None:
    for kind in ("ceiling", "exhaust", "pedestal", "table", "stand"):
        if re.search(rf"\b{kind}\s*fan\b", text, re.I):
            attrs["fan_type"] = kind
            break
    if re.search(r"\bsweep\b", text, re.I):
        pos = re.search(r"\bsweep\b", text, re.I).start()
        # Numbers usually sit BEFORE "sweep" ("1442 mm (56\") sweep");
        # spelled-out specs sometimes put them after ("sweep fifty six
        # inch" -> "sweep 56 inch"). Prefer the before-window, fall
        # back to the after-window.
        before = text[max(0, pos - 60):pos]
        after = text[pos:pos + 40]
        m = re.findall(r"(\d+(?:\.\d+)?)\s*mm", before, re.I)
        if not m:
            m = re.findall(r"(\d+(?:\.\d+)?)\s*mm", after, re.I)
        if m:
            attrs["sweep_mm"] = float(m[-1])
        m = re.findall(r"(\d+(?:\.\d+)?)\s*(?:\"|″|inch|in\b)", before, re.I)
        if not m:
            m = re.findall(r"(\d+(?:\.\d+)?)\s*(?:\"|″|inch|in\b)", after, re.I)
        if m:
            attrs["sweep_in"] = float(m[-1])
    m = re.search(r"(\d+(?:\.\d+)?)\s*watt", text, re.I)
    if m:
        attrs["watt"] = float(m.group(1))
    m = re.search(r"(\d+)\s*rpm", text, re.I)
    if m:
        attrs["rpm"] = int(m.group(1))
    # No "sweep" word at all ("Exhaust Fan-24\""): the inch size IS
    # the sweep. Only a fallback — never overrides a real sweep.
    if "sweep_in" not in attrs and "sweep_mm" not in attrs:
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:\"|″|inch|in\b)", text, re.I)
        if m:
            attrs["sweep_in"] = float(m.group(1))


def _light_attrs(text: str, attrs: dict) -> None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*watt", text, re.I)
    if m:
        attrs["watt"] = float(m.group(1))
    m = re.search(r"(\d+)\s*(?:lm|lumen)", text, re.I)
    if m:
        attrs["lumen"] = int(m.group(1))
    for kind in ("bulb", "tube", "street", "panel"):
        if re.search(rf"\b{kind}\b", text, re.I):
            attrs["light_type"] = kind
            break


_HEAD_STOPWORDS = frozenset(
    "supply supplying fixing fix providing provide of the for following "
    "and with at to from in on by a an is are was were be been it its "
    "this that these those as per or".split())


def _head_text(text: str, n: int = 10) -> str:
    """First `n` content words of the text (stopwords dropped).

    BoQ descriptions name the item first; the tail is specification
    and context. Used to classify the item kind from its head.
    """
    toks = re.findall(r"[A-Za-z0-9]+", text or "")
    words = [t for t in toks
             if len(t) >= 2 and t.lower() not in _HEAD_STOPWORDS]
    return " ".join(words[:n])


def _electrical_attrs(text: str, attrs: dict) -> None:
    # Amps: a range "32-63 Amps" takes the top of the range.
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)\s*amps?",
                  text, re.I)
    if m:
        attrs["amps"] = float(m.group(2))
    else:
        m = re.search(r"(\d+(?:\.\d+)?)\s*amps?", text, re.I)
        if m:
            attrs["amps"] = float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)\s*v(?:olt)?\b",
                  text, re.I)
    if m:
        attrs["volts"] = float(m.group(2))
    else:
        m = re.search(r"(\d+(?:\.\d+)?)\s*v(?:olt)?\b", text, re.I)
        if m:
            attrs["volts"] = float(m.group(1))
    if re.search(r"\btp\b|triple\s*pole", text, re.I):
        attrs["poles"] = 3
    elif re.search(r"\bdp\b|double\s*pole", text, re.I):
        attrs["poles"] = 2
    elif re.search(r"\bsp\b|single\s*pole", text, re.I):
        attrs["poles"] = 1
    else:
        m = re.search(r"(\d+)\s*pole", text, re.I)
        if m:
            attrs["poles"] = int(m.group(1))
    # The kind phrase must come from the item HEAD (first 10 content
    # words), not the whole text: BoQ descriptions name the item first
    # and mention other boards as locations afterwards. Whole-text
    # scanning misread point wiring as a switch board because its tail
    # says "point looping at the switch board" / "From SOB to
    # Switchboard" (UCEP p3-4(a)) — the item is wiring, not a board.
    # The head window keeps the genuine board (p5-12: "10 Hole Piano
    # Switch Board" is content words 4-5 after stopwords) while the
    # wiring line's "switch board" sits at content words 12-13.
    head = _head_text(text, 10)
    for kind in ("distribution board", "switch board", "mccb", "mcb",
                 "rccb", "busbar", "socket"):
        if re.search(rf"\b{kind}\b", head, re.I) or \
                (kind == "busbar" and re.search(r"bus[\s-]*bar", head, re.I)):
            attrs["elec_type"] = kind.replace(" ", "_")
            break


def _civil_attrs(text: str, attrs: dict) -> None:
    d = _dia_mm(text)
    if d is not None:
        attrs["dia_mm"] = d
    t = _thickness_mm(text)
    if t is None and re.search(r"\bbrick\b|\bplaster\b", text, re.I) \
            and not re.search(r"\bdown\b|\bgraded\b|\baggregate\b|\bchips\b",
                              text, re.I):
        # "125 mm brick works" / "12 mm plaster" state a thickness
        # with no 'thick' word. (No such fallback for RCC: "20 mm
        # down well graded ... brick chips" is aggregate size, and
        # the aggregate words above are the tell.)
        m = re.search(r"(\d+(?:\.\d+)?)\s*mm", text, re.I)
        if m:
            t = float(m.group(1))
    if t is not None:
        attrs["thickness_mm"] = t
    mix = _mix_ratio(text)
    if mix:
        attrs["mix_ratio"] = mix
    if re.search(r"\bopc\b", text, re.I):
        attrs["cement_type"] = "OPC"
    elif re.search(r"\bpcc\b", text, re.I):
        attrs["cement_type"] = "PCC"
    m = re.search(r"grade\s*[- ]?(\d+)", text, re.I)
    if m:
        attrs["grade"] = int(m.group(1))
    else:
        m = re.search(r"(\d+)\s*[- ]?grade", text, re.I)
        if m:
            attrs["grade"] = int(m.group(1))
    # B420DWR = 60-grade, B500DWR = 500W (Bangladesh TMT grading).
    # OCR often reads the D as O: B500oWR.
    if re.search(r"b500[od]?\s*wr\b", text, re.I):
        attrs["grade"] = 500
    elif re.search(r"b420[od]?\s*wr\b", text, re.I):
        attrs["grade"] = 60
    if re.search(r"first\s*class", text, re.I):
        attrs["class"] = "1st"
    elif re.search(r"second\s*class", text, re.I):
        attrs["class"] = "2nd"
    m = re.search(r"(\d+)\s*ppm", text, re.I)
    if m:
        attrs["ppm"] = int(m.group(1))


def _switch_attrs(text: str, attrs: dict) -> None:
    m = re.search(r"(\d+)\s*[- ]?port", text, re.I)
    if m:
        attrs["ports"] = int(m.group(1))
    if re.search(r"10\s*g|10g\b", text, re.I):
        attrs["speed"] = "10G"
    elif re.search(r"\bgigabit\b", text, re.I):
        attrs["speed"] = "1G"
    if re.search(r"poe\+?", text, re.I):
        attrs["poe"] = True
    if re.search(r"\bmanaged\b", text, re.I):
        attrs["managed"] = True


def _plumbing_attrs(text: str, attrs: dict) -> None:
    if re.search(r"low[\s-]*down|cistern", text, re.I):
        attrs["sanitary_type"] = "low-down"
    elif re.search(r"\bcommode\b|combi[ -]?closet|european\s*(type\s*)?closet",
                   text, re.I):
        attrs["sanitary_type"] = "commode"
    elif re.search(r"wash\s*basin|\bbasin\b", text, re.I):
        attrs["sanitary_type"] = "wash-basin"
    elif re.search(r"flush\s*valve", text, re.I):
        attrs["sanitary_type"] = "flush-valve"
    elif re.search(r"\bbib\s*tap\b|\bbib\s*cock\b", text, re.I):
        attrs["sanitary_type"] = "bib-tap"
    elif re.search(r"\bpillar\s*cock\b|\bpillar\s*tap\b", text, re.I):
        attrs["sanitary_type"] = "pillar-cock"
    elif re.search(r"\burinal\b", text, re.I):
        attrs["sanitary_type"] = "urinal"
    elif re.search(r"\blong\s*pan\b", text, re.I):
        attrs["sanitary_type"] = "long-pan"
    if re.search(r"\burinal\b", text, re.I):
        attrs["fixture"] = "urinal"
    dims = _dims_mm(text)
    if dims:
        attrs["length_mm"], attrs["width_mm"], _d = dims
        if _d is not None:
            attrs["height_mm"] = _d
    else:
        # BoQ dimension format "L-1210 mm B-100 mm H-90mm".
        m = re.search(r"\bL\s*[-–]\s*(\d*\.?\d+)\s*mm\s*B\s*[-–]\s*"
                      r"(\d*\.?\d+)\s*mm(?:\s*\.?\s*H\s*[-–]\s*"
                      r"(\d*\.?\d+)\s*mm)?", text, re.I)
        if m:
            attrs["length_mm"] = float(m.group(1))
            attrs["width_mm"] = float(m.group(2))
            if m.group(3):
                attrs["height_mm"] = float(m.group(3))
    m = re.search(r"(\d+(?:\.\d+)?)\s*kg(?:\s*of\s*weight)?", text, re.I)
    if m:
        attrs["weight_kg"] = float(m.group(1))
    d = _dia_mm(text)
    if d is not None:
        attrs["dia_mm"] = d
    if re.search(r"\bplastic\b", text, re.I):
        attrs["material"] = "plastic"
    elif re.search(r"vitreous\s*china|ceramic", text, re.I):
        attrs["material"] = "ceramic"
    elif re.search(r"\bbrass\b", text, re.I):
        attrs["material"] = "brass"
    elif re.search(r"stainless\s*steel", text, re.I):
        attrs["material"] = "stainless-steel"
    if re.search(r"\bforeign\b", text, re.I):
        attrs["origin"] = "foreign"
    elif re.search(r"\blocal\b|country\s*made", text, re.I):
        attrs["origin"] = "local"


def _pipe_attrs(text: str, attrs: dict) -> None:
    if re.search(r"\bgi\b", text, re.I):
        attrs["material"] = "gi"
    elif re.search(r"\bms\b", text, re.I):
        attrs["material"] = "ms"
    elif re.search(r"\bupvc\b", text, re.I):
        attrs["material"] = "upvc"
    elif re.search(r"\bhdpe\b", text, re.I):
        attrs["material"] = "hdpe"
    elif re.search(r"\bpvc\b", text, re.I):
        attrs["material"] = "pvc"
    elif re.search(r"\bci\b", text, re.I):
        attrs["material"] = "ci"
    d = _dia_mm(text)
    if d is not None:
        attrs["dia_mm"] = d
    t = _thickness_mm(text)
    if t is not None:
        attrs["thickness_mm"] = t
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:metres?|meters?|m)\s*long", text, re.I)
    if m:
        attrs["length_m"] = float(m.group(1))


def _door_window_common(text: str, attrs: dict) -> None:
    if re.search(r"alumini?um", text, re.I):
        attrs["material"] = "aluminium"
    elif re.search(r"\bms\b|mild\s*steel", text, re.I):
        attrs["material"] = "ms"
    elif re.search(r"\bupvc\b", text, re.I):
        attrs["material"] = "upvc"
    elif re.search(r"\bpvc\b", text, re.I):
        attrs["material"] = "pvc"
    elif re.search(r"wood|wooden|teak|garjan|champ|chapalish", text, re.I):
        attrs["material"] = "wood"
    elif re.search(r"\bsteel\b", text, re.I):
        attrs["material"] = "steel"
    dims = _dims_mm(text)
    if dims:
        attrs["width_mm"], attrs["height_mm"], _d = dims
        if _d is not None:
            attrs["depth_mm"] = _d
    t = _thickness_mm(text)
    if t is not None:
        attrs["thickness_mm"] = t
    m = re.search(r"(\d+(?:\.\d+)?)\s*mm\s*(?:thick\s*)?glass", text, re.I)
    if m:
        attrs["glass_mm"] = float(m.group(1))


def _door_attrs(text: str, attrs: dict) -> None:
    _door_window_common(text, attrs)
    if re.search(r"\bflush\b", text, re.I):
        attrs["door_type"] = "flush"
    elif re.search(r"\bpanel\b", text, re.I):
        attrs["door_type"] = "panel"
    elif re.search(r"\bglazed\b", text, re.I):
        attrs["door_type"] = "glazed"
    elif re.search(r"\bshutter\b", text, re.I):
        attrs["door_type"] = "shutter"
    m = re.search(r"(teak|garjan|champ|chapalish)", text, re.I)
    if m:
        attrs["wood_species"] = m.group(1).lower()
    m = re.search(r"(\d*\.?\d+)\s*mm\s*thic\w*(?:\s*(?:plain|plein))?\s*sheet",
                  text, re.I)
    if m:
        attrs["sheet_mm"] = float(m.group(1))


def _window_attrs(text: str, attrs: dict) -> None:
    _door_window_common(text, attrs)
    for kind in ("sliding", "fixed", "casement", "top-hung", "hung"):
        if re.search(rf"\b{kind}\b", text, re.I):
            attrs["open_type"] = kind
            break
    # "shutter top / shutter bottom" are aluminium window SECTION
    # names, not a shutter-type window — only "window shutter(s)"
    # as a phrase counts (SoR 12.15.1 steel glazed window shutters).
    if re.search(r"window\s*shutters?", text, re.I):
        attrs["window_type"] = "shutter"


def _sheet_attrs(text: str, attrs: dict) -> None:
    t = _thickness_mm(text)
    if t is not None:
        attrs["thickness_mm"] = t
    m = re.search(r"(\d+(?:\.\d+)?)\s*kg", text, re.I)
    if m:
        attrs["weight_kg"] = float(m.group(1))
    if re.search(r"\bcorrugated\b", text, re.I):
        attrs["sheet_type"] = "corrugated"
    elif re.search(r"\bgalvan\w*\b", text, re.I):
        attrs["sheet_type"] = "galvanized"
    else:
        attrs["sheet_type"] = "plain"


def _grill_attrs(text: str, attrs: dict) -> None:
    # Bar section is a MILLIMETRE WxT ("20 mm x 5 mm"). Feet-inch
    # WxH ("5'-0\" x 4'-0\"") is the OPENING size, not the bar — the
    # old _dims_mm call misread the opening as a 1524x1219 mm bar.
    m = re.search(r"(\d+(?:\.\d+)?)\s*mm\s*[x×]\s*(\d+(?:\.\d+)?)\s*mm",
                  text, re.I)
    if m:
        attrs["bar_w_mm"], attrs["bar_t_mm"] = float(m.group(1)), float(m.group(2))
    d = _dia_mm(text)
    if d is not None:
        attrs["rod_dia_mm"] = d
    m = re.search(r"@\s*(\d+(?:\.\d+)?)\s*mm\s*c/c", text, re.I)
    if m:
        attrs["spacing_mm"] = float(m.group(1))
    for kind in ("window", "veranda", "verandah", "boundary"):
        if re.search(rf"\b{kind}\b", text, re.I):
            attrs["grill_type"] = kind
            break


def _tile_attrs(text: str, attrs: dict) -> None:
    dims = _dims_mm(text)
    if dims:
        attrs["tile_w_mm"], attrs["tile_l_mm"], _ = dims
    t = _thickness_mm(text)
    if t is not None:
        attrs["thickness_mm"] = t
    if re.search(r"\bwall\b", text, re.I):
        attrs["tile_type"] = "wall"
    elif re.search(r"\bdecor\b", text, re.I):
        attrs["tile_type"] = "decor"
    elif re.search(r"\bborder\b", text, re.I):
        attrs["tile_type"] = "border"
    elif re.search(r"\bfloor\b", text, re.I):
        attrs["tile_type"] = "floor"


def _flooring_attrs(text: str, attrs: dict) -> None:
    t = _thickness_mm(text)
    if t is not None:
        attrs["thickness_mm"] = t
    mix = _mix_ratio(text)
    if mix:
        attrs["mix_ratio"] = mix
    if re.search(r"patent\s*stone", text, re.I):
        attrs["flooring_type"] = "patent-stone"
    elif re.search(r"\bmosaic\b", text, re.I):
        attrs["flooring_type"] = "mosaic"
    elif re.search(r"\bterrazzo\b", text, re.I):
        attrs["flooring_type"] = "terrazzo"


def _paint_attrs(text: str, attrs: dict) -> None:
    if re.search(r"\bemulsion\b", text, re.I):
        attrs["paint_type"] = "emulsion"
    elif re.search(r"\benamel\b", text, re.I):
        attrs["paint_type"] = "enamel"
    elif re.search(r"\bdistemper\b", text, re.I):
        attrs["paint_type"] = "distemper"
    elif re.search(r"\bepoxy\b", text, re.I):
        attrs["paint_type"] = "epoxy"
    elif re.search(r"weather\s*coat", text, re.I):
        attrs["paint_type"] = "weather-coat"
    elif re.search(r"plastic\s*(paint|finish)", text, re.I):
        attrs["paint_type"] = "plastic"
    if re.search(r"super\s*premium", text, re.I):
        attrs["paint_grade"] = "super-premium"
    elif re.search(r"\bpremium\b", text, re.I):
        attrs["paint_grade"] = "premium"
    elif re.search(r"\bstandard\b", text, re.I):
        attrs["paint_grade"] = "standard"
    if re.search(r"\binterior\b", text, re.I):
        attrs["location"] = "interior"
    elif re.search(r"\bexterior\b", text, re.I):
        attrs["location"] = "exterior"
    m = re.search(r"(\d+)\s*coats?", text, re.I)
    if m:
        attrs["coats"] = int(m.group(1))
    m = re.search(r"(plastic|matt|silky|odorless|gloss\w*)\s*finish", text, re.I)
    if m:
        attrs["finish"] = m.group(1).lower()
    if re.search(r"metallic", text, re.I):
        attrs["surface"] = "metallic"
    elif re.search(r"wooden", text, re.I):
        attrs["surface"] = "wooden"
    elif re.search(r"\bwall\b", text, re.I):
        attrs["surface"] = "wall"


def _coating_attrs(text: str, attrs: dict) -> None:
    if re.search(r"water\s*repellent", text, re.I):
        attrs["coating_type"] = "water-repellent"
    elif re.search(r"\bsealer\b", text, re.I):
        attrs["coating_type"] = "sealer"
    m = re.search(r"(\d+)\s*coats?", text, re.I)
    if m:
        attrs["coats"] = int(m.group(1))


def _vehicle_attrs(text: str, attrs: dict) -> None:
    m = re.search(r"(\d+)\s*c\.?\s*c\.?", text, re.I)
    if m:
        attrs["engine_cc"] = int(m.group(1))
    for kind in ("motorcycle", "motorbike", "scooter", "car", "jeep",
                 "pickup", "truck"):
        if re.search(rf"\b{kind}\b", text, re.I) or \
                (kind == "motorcycle" and re.search(r"motor\s*cycle", text, re.I)):
            attrs["vehicle_type"] = kind
            break
    if re.search(r"\bpetrol\b", text, re.I):
        attrs["fuel"] = "petrol"
    elif re.search(r"\bdiesel\b", text, re.I):
        attrs["fuel"] = "diesel"


def _packaged_attrs(text: str, attrs: dict) -> None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:gm|grams?|g\b)", text, re.I)
    if m:
        attrs["weight_g"] = float(m.group(1))
    else:
        m = re.search(r"(\d+(?:\.\d+)?)\s*kg", text, re.I)
        if m:
            attrs["weight_kg"] = float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*lit(?:re|er)", text, re.I)
    if m:
        attrs["volume_l"] = float(m.group(1))
    if re.search(r"\bsoap\b", text, re.I):
        attrs["goods_type"] = "soap"
    elif re.search(r"\bdetergent\b", text, re.I):
        attrs["goods_type"] = "detergent"
    elif re.search(r"\boil\b", text, re.I):
        attrs["goods_type"] = "oil"
    elif re.search(r"\bsugar\b", text, re.I):
        attrs["goods_type"] = "sugar"


def _generic_attrs(text: str, attrs: dict) -> None:
    """Fallback for general_goods: whatever dimensions the text states.
    Keeps a line from being a total blank when it does state a size,
    a weight or a mix — without claiming a category we cannot prove."""
    dims = _dims_mm(text)
    if dims:
        attrs["length_mm"], attrs["width_mm"], _d = dims
        if _d is not None:
            attrs["height_mm"] = _d
    else:
        # BoQ dimension format "L-1210 mm B-100 mm H-90mm".
        m = re.search(r"\bL\s*[-–]\s*(\d*\.?\d+)\s*mm\s*B\s*[-–]\s*"
                      r"(\d*\.?\d+)\s*mm(?:\s*\.?\s*H\s*[-–]\s*"
                      r"(\d*\.?\d+)\s*mm)?", text, re.I)
        if m:
            attrs["length_mm"] = float(m.group(1))
            attrs["width_mm"] = float(m.group(2))
            if m.group(3):
                attrs["height_mm"] = float(m.group(3))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:metres?|meters?|mtrs?|মিটার|m\b)",
                  text, re.I)
    if m:
        attrs["length_m"] = float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*kg", text, re.I)
    if m:
        attrs["weight_kg"] = float(m.group(1))
    d = _dia_mm(text)
    if d is not None:
        attrs["dia_mm"] = d
    t = _thickness_mm(text)
    if t is None and not re.search(r"\b[LBH]\s*[-–]\s*\d+\s*mm", text, re.I):
        # Bare "N mm" is usually a thickness (5mm insulation, 0.457mm
        # sheet) — UNLESS the line is dimensioned as L-/B-/H- values,
        # where the first mm number is a length, not a thickness,
        # and UNLESS the mm number is a depth ("depth 228mm").
        for m in re.finditer(r"(\d*\.?\d+)\s*mm", text, re.I):
            if "depth" not in text[max(0, m.start() - 12):m.start()].lower():
                t = float(m.group(1))
                break
    if t is not None:
        attrs["thickness_mm"] = t
    m = re.search(r"depth\s*(?:of\s*)?(\d+(?:\.\d+)?)\s*mm", text, re.I)
    if m:
        attrs["depth_mm"] = float(m.group(1))
    m = re.search(r"(\d+)\s*swg", text, re.I)
    if m:
        attrs["gauge_swg"] = int(m.group(1))
    mix = _mix_ratio(text)
    if mix:
        attrs["mix_ratio"] = mix


_ATTRIBUTE_EXTRACTORS = {
    "laptop": _it_attrs,
    "desktop": _it_attrs,
    "server": _it_attrs,
    "monitor": _screen,
    "printer": _civil_attrs,   # ppm lives here
    "electrical": _electrical_attrs,
    "network_switch": _switch_attrs,
    "router": _switch_attrs,
    "firewall": _switch_attrs,
    "cable_cat6": _cable_attrs,
    "cable_fiber": _cable_attrs,
    "patch_cord": _cable_attrs,
    "cable": _power_cable_attrs,
    "ups": _power_attrs,
    "generator": _power_attrs,
    "ac": _ac_attrs,
    "cctv": _cctv_attrs,
    "fan": _fan_attrs,
    "light": _light_attrs,
    "low_down": _plumbing_attrs,
    "commode": _plumbing_attrs,
    "wash_basin": _plumbing_attrs,
    "flush_valve": _plumbing_attrs,
    "tap": _plumbing_attrs,
    "pipe": _pipe_attrs,
    "window_grill": _grill_attrs,
    "window": _window_attrs,
    "door": _door_attrs,
    "tile": _tile_attrs,
    "flooring": _flooring_attrs,
    "sheet": _sheet_attrs,
    "paint": _paint_attrs,
    "coating": _coating_attrs,
    "cement": _civil_attrs,
    "concrete": _civil_attrs,
    "rebar": _civil_attrs,
    "brick": _civil_attrs,
    "vehicle": _vehicle_attrs,
    "packaged_goods": _packaged_attrs,
    _GENERIC_CATEGORY: _generic_attrs,
}


def _fingerprint(category: str, attrs: dict, unit: Optional[str]) -> str:
    parts = [category]
    for key in sorted(attrs):
        parts.append(f"{key}={attrs[key]}")
    parts.append(f"unit={unit or '?'}")
    return "|".join(parts)


def normalize_spec(description: str, unit_column: Optional[str] = None,
                   extra_text: str = "") -> Dict[str, Any]:
    """
    Turn one BoQ description into a structured fingerprint.

    `extra_text` is an optional specification column (concatenated with the
    description for attribute extraction). `unit_column` is the BoQ Unit
    column value when present — it wins over in-text unit guesses.
    """
    raw = " ".join(p for p in [description or "", extra_text or ""] if p).strip()
    text = _normalize_text(raw)
    category = detect_category(text)
    attrs: Dict[str, Any] = {}
    extractor = _ATTRIBUTE_EXTRACTORS.get(category)
    if extractor:
        extractor(text, attrs)
    unit = detect_unit(text, unit_column)
    currency = detect_currency(raw)
    return {
        "category": category,
        "attributes": attrs,
        "unit": unit,
        "unit_raw": unit_column,
        "currency": currency,
        "fingerprint": _fingerprint(category, attrs, unit),
        "description_clean": re.sub(r"\s+", " ", text).strip(),
    }
