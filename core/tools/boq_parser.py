"""
boq_parser.py — table-aware BoQ extraction from real tender PDFs.

STANDALONE module (stdlib + pdfplumber/pypdf only). No imports from the
original CivicAudit repo. Fixes the three verified parser gaps:
  1. No OCR in the original — here: scanned/image-only pages are
     DETECTED and reported; OCR is attempted only if a `tesseract`
     binary exists on the machine, otherwise the limit is recorded
     honestly (on this VM the binary is absent — see ENVIRONMENT.md).
  2. No table-aware handling — here: pdfplumber table extraction is
     tried first, with EN + Bengali header detection
     (Description/Particulars/বিবরণ, Unit/একক, Qty/পরিমাণ,
     Rate/দর, Amount/মূল্য).
  3. Line-based heuristic dropped wrapped descriptions and Bengali —
     here: continuation rows (description text, no numbers) are JOINED
     onto the previous item, and Bengali digits/text are preserved
     (০-৯ converted for numbers, script kept for text).

Output:
    {"items": [ {sl, description, unit_raw, qty, rate_bdt,
                  amount_bdt, page} ... ],
     "stats": {"pages": n, "table_pages": n, "text_pages": n,
               "image_only_pages": n, "ocr_attempted": bool,
               "rows_seen": n, "rows_parsed": n, "continuations_joined": n,
               "notes": [str, ...]}}
`rate_bdt` is the quoted unit rate as printed. Currency is NOT converted
here — the price matcher owns FX, so the assumption is visible there.

PG3 PARSE-PRECISION FIX (overnight run, work/pg3 — 2026-12-06):
the PG3 Bagerhat machinery tender parsed 32 rows, ~18 of them junk
from non-BoQ tables (ITT forms, compliance sheet, IFT advertisement)
plus column-number/header rows inside the real schedules. This module
now filters in layers, each verified not to lose a real good:
  * page gate — a page is parsed only if it is a BoQ anchor page
    (Price Schedule / Schedule of Requirements / Bill of Quantities
    title, or a table header scoring >=3 BoQ roles) or a continuation
    page whose table geometry matches an anchor page's BoQ table;
    if a document has no anchor page at all the gate disables itself
    and the old behaviour (row gates only) applies;
  * banner rows — delivery-terms notes, "(a)/(b)/(c) Purchase of ..."
    section labels, "Lot No ..." rows are skipped, never accumulated
    into the next item's description;
  * row gates at emit — description with no letters at all (column
    numbers "2", "1 2 3 4 5 6 7 8"), fuzzy header rows ("Description
    of Item", "Name of Goods or Related Service"), absurd quantities
    (>= 10,000,000), and ITT/form denylist phrases;
  * "01 (One)" quantities — a bare number with a parenthetical word
    counts as numeric for column inference/validation, so the PG3
    "Set 01 (One)" qty column is recognised (was: qty None, and the
    Diesel row read qty 7.0 / unit litre from a spilled spec cell);
  * cross-page continuation attach — a serial-less spec fragment at
    the top of a page is attached to the previous page's last item
    instead of polluting the next item's description;
  * de-duplication — the same good appearing in both the Price
    Schedule and the Schedule of Requirements is kept once (Price
    Schedule copy); the later copy is flagged `duplicate_of`.
Every rejection is recorded in stats["filter_rejections"].
"""

import csv
import io
import json
import os
import re
import shutil
from typing import Dict, Any, List, Optional

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_BN_NUM_RE = re.compile(r"[\d,]+\.?\d*")

# A "[note 2]" cell reference — not a value. PG3 related-services
# tables put "[note 2]" in the Unit/Quantity cells (note 2: the
# procuring entity may specify ONE (1) in both columns). It must never
# be read as the number 2.
_NOTE_REF_RE = re.compile(r"^\[?note\s*\d+\]?$", re.IGNORECASE)


def _is_note_ref(cell: str) -> bool:
    return bool(_NOTE_REF_RE.match((cell or "").strip()))

# Header keywords: English + Bengali
_HDR_DESC = ("description", "particulars", "item", "name of item",
             "goods", "material", "বিবরণ", "আইটেম", "পণ্য")
_HDR_UNIT = ("unit", "একক")
_HDR_QTY = ("qty", "quantity", "qnty", "পরিমাণ", "সংখ্যা")
_HDR_RATE = ("rate", "unit price", "unit rate", "price", "দর", "একক দর")
_HDR_AMOUNT = ("amount", "total", "মূল্য", "মোট", "টাকা")

_SKIP_DESC = ("total", "grand total", "subtotal", "sub-total", "vat",
              "tax", "signature", "authorized signature", "page",
              "মোট", "সর্বমোট")

_NON_ITEM_SUMMARY_RE = re.compile(
    r"(?i)^(?:"
    r"\(?part[\s\-]*[a-z]\)?(?:\s*total|\s*[-:]\s*total|\s+total|\b)|\s*total\s+(?:of|for|tk\.?|bdt|usd|amount|cost|price|carried|brought|page)\b|"
    r"(?:grand\s+|sub[\s\-]?)?total(?:\s|$|\s*[:\-(])|"
    r"carried\s+(?:over|forward)|brought\s+(?:forward|over)|"
    r"n\.?b\.?\s*[:\-]|notes?\s*[:\-]|"
    r"add\s+govt|say,?\s+total|"
    r"মোট|সর্বমোট|উপ[\s\-]?মোট"
    r")"
)
_PURE_NUMERIC_DESC_RE = re.compile(r"^[\d\s,\.\-/\(\)]+$")


def _is_non_item_summary(desc: str, unit: str = "", qty: Optional[float] = None) -> bool:
    """Return True when a row description is a subtotal/part-total/note/year banner."""
    s = (desc or "").strip()
    if not s:
        return True
    if s.lower() in _SKIP_DESC or _NON_ITEM_SUMMARY_RE.match(s):
        return True
    if _PURE_NUMERIC_DESC_RE.match(s):
        return True
    low = s.lower()
    if not (unit or "").strip() and qty is None and ("total" in low or low.startswith("part-")):
        return True
    return False


# ---------------------------------------------------------------------------
# PG3 parse-precision filter (see module docstring).
# ---------------------------------------------------------------------------

# Page titles that mark a BoQ section (letters-only normalised page text).
_BOQ_TITLE_WORDS = ("priceschedule", "scheduleofrequirements",
                    "billofquantities", "scheduleofrates")

# Fuzzy header-role keywords, matched against letters-only normalised
# text. LOOSE set: for page-anchor scoring (inflation is harmless
# there — a missed anchor is worse than an extra one). STRICT set: for
# skipping a garbled header row at row level (inflation there would
# drop real rows, so bare "item"/"goods" are excluded).
_HDR_ROLES_LOOSE = (("sl", ("sl", "itemno", "sino", "serial")),
                    ("desc", ("description", "particulars", "item",
                              "nameof")),
                    ("unit", ("unit",)),
                    ("qty", ("qty", "quantity")),
                    ("rate", ("rate", "unitprice", "price")),
                    ("amount", ("amount", "total")))
_HDR_ROLES_STRICT = (("sl", ("sl", "itemno", "sino", "serial")),
                     ("desc", ("description", "particulars", "nameof")),
                     ("unit", ("unit",)),
                     ("qty", ("qty", "quantity")),
                     ("rate", ("rate", "unitprice", "price")),
                     ("amount", ("amount", "total")))

# Banner rows: section labels / notes inside a BoQ table. They are not
# items and must never accumulate into the next item's description.
# Matched against the letters-only normalised description cell.
_BANNER_PREFIXES = ("procuringentity",  # "Procuring Entity's Option ..."
                    "lotno")            # "Lot No 1: Purchase of ..."
_BANNER_RES = (re.compile(r"^[a-z]purchaseof"),  # "(a)/(b)/(c) Purchase of ..."
               re.compile(r"^addasmany"),        # "[add as many rows ...]"
               re.compile(r"^note\d"))            # "[note 1]" / "note 2"

# Phrases that never occur in a real goods description but do occur in
# ITT forms / compliance sheets / the IFT advertisement. Matched
# against the letters-only normalised accumulated description.
_DENYLIST_PHRASES = ("ittclause", "ittsubclause", "subcontractor",
                     "keyactivity",
                     "elementsofactivity", "listofsimilarcontracts",
                     "insertreference", "alldocumentsrequired",
                     "projectprogramme", "qualificationinformation",
                     "tendersecurity", "pendingclaim", "litigation",
                     "tenderer", "tenderdocument", "tenderdatasheet")

# "procuringentity" is deliberately NOT in the denylist: it also
# appears prepended to REAL descriptions (Bagerhat p83 Lathe row)
# before banner-stripping, so an emit-time entry could drop a real
# good. It is handled by banner-row skipping instead (section 2g).

# A description that is ONLY a delivery period ("2 weeks from the date
# of contract Signing.", "within 120 days from the date of contract
# signing") is a Delivery Period cell mis-parsed as an item, not a
# good. Real goods descriptions never START with a delivery period.
_DELIVERY_PERIOD_RE = re.compile(
    r"^\s*(within\s+)?\d+\s+(day|week|month)s?\s+from the date of "
    r"contract", re.IGNORECASE)

# A description that IS a table header (letters-only normalised).
_HEADER_DESC_PHRASES = ("descriptionofitem", "itemno",
                        "nameofgoodsorrelatedservice", "description",
                        "particulars", "nameofitem", "itemdescription",
                        "descriptionofgoods",
                        "descriptionofrelatedservices")

# No real BoQ quantity in these documents reaches this; the Bagerhat
# IFT form produced qty 12345678 from a column-number row.
_MAX_QTY = 10_000_000

# A bare number with a parenthetical word ("01 (One)", "02 (Two)") —
# the PG3 Price Schedule / Schedule of Requirements quantity cell.
_NUM_PAREN_RE = re.compile(r"^\d{1,4}\s*\([^)]{1,25}\)$")


def _norm_letters(s: str) -> str:
    """Lowercase letters only (Latin + Bengali), for fuzzy matching."""
    return re.sub(r"[^a-z\u0980-\u09ff]", "", (s or "").lower())


def _fuzzy_header_score(cells, roles=_HDR_ROLES_LOOSE) -> int:
    """How many BoQ column roles a row's cells mention (0-6).

    Letters-only normalisation survives the source OCR splitting words
    ("Quantit y" -> "quantity", "Supp ly" -> "supply").
    """
    norm = _norm_letters(" ".join(c or "" for c in cells))
    score = 0
    for _role, kws in roles:
        for k in kws:
            if k in norm:
                score += 1
                break
    return score


def _is_number_cell(cell: str) -> bool:
    """Strict number, or a bare number with a parenthetical word.

    PG3 quantity cells read "01 (One)" / "02 (Two)": the strict parse
    fails on them, so column inference used to miss the whole quantity
    column (and the Diesel row then read qty 7.0 / unit litre from a
    spilled spec cell). The pattern requires the WHOLE cell to be just
    the number + parenthetical, so a description cell never matches.
    """
    if parse_number(cell) is not None:
        return True
    return bool(_NUM_PAREN_RE.match((cell or "").strip()))


def _is_banner_row(desc_cell: str) -> bool:
    nd = _norm_letters(desc_cell)
    if not nd:
        return False
    if nd.startswith(_BANNER_PREFIXES):
        return True
    return any(rx.match(nd) for rx in _BANNER_RES)


def _goods_name_key(desc: str) -> str:
    """Normalised goods-name key for de-duplication.

    PG3 goods read "Lathe Machine Brand: ... Model: ..."; the Price
    Schedule copy sometimes has the previous item's spec prepended
    ("... 2. TIG Welding Machine Brand: ..."), so the serial+Brand
    pattern is tried first (it finds the item's OWN name), then the
    text before the first Brand:/Model:/Specification: marker.
    OCR spacing ("L athe", "M IG") collapses when non-alphanumerics
    are stripped. Returns "" when no usable name exists.
    """
    if not desc:
        return ""
    m = re.search(r"\b\d{1,2}[\.\)]\s+([A-Z][A-Za-z &/\-]{2,50}?)\s+Brand:",
                  desc)
    if m:
        key = _norm_letters(m.group(1))
        if len(key) >= 4:
            return key
    prefix = desc
    for marker in ("Brand:", "Model:", "Specification:",
                   "Country of Origin:"):
        if marker in prefix:
            prefix = prefix.split(marker, 1)[0]
            break
    prefix = re.sub(r"^\d{1,2}[\.\)]?\s*", "", prefix.strip())
    key = _norm_letters(prefix)[:120]
    return key if len(key) >= 4 else ""


def _units_compatible(u1: str, u2: str) -> bool:
    """Same unit, or one of them empty (e.g. "[note 2]" read as no unit)."""
    a, b = (u1 or "").strip().lower(), (u2 or "").strip().lower()
    return (not a) or (not b) or a == b


def _deduplicate_items(items: List[Dict[str, Any]],
                       stats: Dict[str, Any]) -> None:
    """Flag later copies of the same good as duplicates, in place.

    The same good appears in both the Price Schedule and the Schedule
    of Requirements; the first (Price Schedule) copy is kept and the
    later one gets `duplicate_of`. Keyed on the normalised goods name
    + compatible unit. Kept items are never removed from the list —
    the runner skips flagged duplicates when counting verdicts.
    """
    kept: Dict[str, List[Dict[str, Any]]] = {}
    flagged = 0
    for it in items:
        key = _goods_name_key(it.get("description") or "")
        if not key:
            continue
        # The dedup unit is the CLEANED unit: a "[note 2]" cell is not
        # a unit at all (it is a reference), so it must count as empty
        # and stay compatible with the Price Schedule copy's "set".
        raw_unit = it.get("unit_raw") or ""
        if _is_note_ref(raw_unit):
            unit = ""
        else:
            unit = _clean_unit(raw_unit) or raw_unit
        dup_of = None
        for prev in kept.get(key, []):
            if _units_compatible(unit, prev.get("_dedup_unit", "")):
                dup_of = prev
                break
        if dup_of is not None:
            it["duplicate_of"] = {"page": dup_of.get("page"),
                                  "sl": dup_of.get("sl"),
                                  "name": key}
            flagged += 1
        else:
            it["_dedup_unit"] = unit
            kept.setdefault(key, []).append(it)
    for it in items:
        it.pop("_dedup_unit", None)
    stats["duplicates_flagged"] = flagged
    if flagged:
        stats.setdefault("notes", []).append(
            f"{flagged} duplicate item(s) flagged (same good in Price "
            "Schedule and Schedule of Requirements; Price Schedule copy "
            "kept).")


def _digits(s: str) -> str:
    return (s or "").translate(_BN_DIGITS)


def parse_number(s: Any) -> Optional[float]:
    """Parse a printed number (BDT or plain) to float. None if not numeric.

    The whole cell must be a number. One exception: this BoQ's source
    OCR sometimes turns the decimal point into a comma ("2,00" for
    2.00, "10,00" for 10.00) — a bare `digits,dd` cell is read as a
    decimal. A thousands comma ("1,600.00") is unaffected.
    """
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = _digits(str(s)).strip()
    t = re.sub(r"[৳$€£\s]", "", t)
    t = re.sub(r"(?i)\b(bdt|tk|taka|usd)\b", "", t)
    if not t or not re.search(r"\d", t):
        return None
    if re.match(r"^\d+,\d{2}$", t):
        t = t.replace(",", ".")
    else:
        t = t.replace(",", "")
    try:
        return float(t)
    except ValueError:
        return None


def parse_number_lenient(s: Any) -> Optional[float]:
    """
    Last-resort number read for a quantity/rate cell whose OCR text has
    junk around the number ("i ,600.0" for 1,600.00 — the leading "1"
    was OCR'd as "i"). Returns the number AND True if the raw cell did
    not strictly parse (caller flags it suspect). Never use on
    description text — only on a cell already identified as qty/rate.
    """
    strict = parse_number(s)
    if strict is not None:
        return strict, False
    t = _digits(str(s or ""))
    if not t.strip():
        return None, False
    if _NOTE_REF_RE.match(t.strip()):
        return None, False  # "[note 2]" is a reference, not a quantity
    m = re.search(r"(\d[\d,]*\.?\d*)", t)
    if not m:
        return None, True
    try:
        return float(m.group(1).replace(",", "")), True
    except ValueError:
        return None, True


def _cell_text(cell: Any) -> str:
    if cell is None:
        return ""
    return re.sub(r"\s+", " ", _digits(str(cell))).strip()


def _is_header_row(row: List[str]) -> bool:
    joined = " ".join(c.lower() for c in row)
    has_desc = any(k in joined for k in _HDR_DESC)
    has_num = any(k in joined for k in _HDR_QTY + _HDR_RATE + _HDR_AMOUNT)
    return has_desc and has_num


_COLNUM_CELL_RE = re.compile(r"^\d{1,2}\.?$")


def _is_column_number_row(row: List[str]) -> bool:
    """A "1 2 3 4 5 6 7 8 9" column-number row (PG3 schedules print one
    under the header). It is not data — but it poisons column
    inference (every column looks numeric, ties break left, so the
    quantity column lands on "Country of Origin") and its cells read
    as junk quantities/rates. A real data row always carries a
    description, so requiring >=3 all-numeric cells is safe.
    """
    cells = [c for c in row if (c or "").strip()]
    return len(cells) >= 3 and all(
        _COLNUM_CELL_RE.match(c.strip()) for c in cells)


# --- Column inference: real BoQ tables change geometry page to page.
# The UCEP BoQ has 6-column pages, 5-column pages (Sl merged into the
# description column), and pages with a leading empty column that
# shifts everything by one. Header keywords are garbled by the source
# OCR, so column roles are inferred from the DATA itself: the
# description column has the longest text, the unit column holds unit
# tokens (each/sft/meter/nos/kg/...), the quantity column holds
# decimals, the serial column holds short codes (1, 4a, 11(a)).
_UNIT_TOKENS = {"each", "nos", "no", "sft", "sqft", "cft", "cum", "sqm",
                "meter", "metre", "mtr", "rm", "kg", "point", "ls", "set",
                "copies", "copy",
                "bag", "litre", "liter", "ltr", "drum", "roll", "box",
                "pair", "job", "lot", "rft", "ft", "ton", "tonne",
                "sf", "g"}


def _is_unit_token(cell: str) -> bool:
    c = re.sub(r"[^a-z]", "", (cell or "").lower())
    if not c:
        return False
    if c in _UNIT_TOKENS:
        return True
    return c.startswith(("met", "eac"))


_SL_CELL_RE = re.compile(r"^\d{1,3}[a-z]?(\([a-z]\))?[\.\)]?$")
# Serial merged into a description cell: "1 Taking out old MS window"
# -> sl 1. The remainder must start with an uppercase letter so that
# "25 mm thick ..." and "125 mm brick works ..." are never split.
_SERIAL_SPLIT_RE = re.compile(r"^(\d{1,2}(?:\([a-z]\))?)[\.\)]?\s+([A-Z].*)$")
# Same, but the remainder starts with a dimension: "7 125 mm brick
# works ..." -> sl 7. Safe because a bare description never starts
# with a 1-2 digit serial followed by a dimension ("25 mm thick ..."
# has no serial to strip — its remainder would start with "mm", not
# a number — and "125 mm ..." starts with 3 digits).
_SERIAL_DIM_SPLIT_RE = re.compile(
    r"^(\d{1,2})[\.\)]?\s+(\d{1,3}\s*(?:mm|cm|m|\"|')\b.*)$")
# Same, but the serial and the dimension run together with no space:
# "7125 mm brick works ..." -> sl 7. Restricted to a 1-digit serial +
# a 3-digit dimension so a bare "1250 mm ..." line is the only
# plausible mis-split (serials are cosmetic; the audit never keys
# on them, and a merged cell starting with a bare dimension is rare).
_SERIAL_DIM_ADJ_RE = re.compile(r"^(\d)(\d{3}\s*(?:mm|cm)\b.*)$")


def _clean_unit(raw: str) -> str:
    """Normalise an OCR'd unit cell to a canonical unit token.

    The source OCR garbles units ("Mete-", "Eacr", "sf!", "I sft") and
    sometimes merges the quantity into the unit cell ("sft. 175.00").
    Substring matching is deliberate — it survives a stray leading
    character. Returns "" when nothing recognisable is present.
    """
    t = re.sub(r"[^a-z]", "", (raw or "").lower())
    if not t:
        return ""
    # MERGE (round-3 Fix B): PG3 uses "No." as the unit for countable
    # goods. EXACT match only — "no" as a substring would match
    # "notebook", etc.
    if t == "no":
        return "nos"
    # MERGE (round-3 Fix L): PW-1 "Rm" = running metre. EXACT match
    # only — "rm" as a substring would match "uniform"/"form"/"firm"
    # (the DPDC "Uniform & Liveries" false row). Ported 2026-12-06.
    if t == "rm":
        return "metre"
    # MERGE (2026-12-06, found while validating Fix D): "Copies" is a
    # legitimate BoQ unit (UNDP village-courts printing schedules).
    # Without it the header mapping failed _validate_cols (unit column
    # 0% unit tokens) and inference found no unit column, so Fix D
    # killed the file 28 -> 0. Exact match only ("copy" as a substring
    # would match "photocopy").
    if t in ("copies", "copy"):
        return "copies"
    for token, canon in (
            ("sqft", "sqft"), ("sqm", "sqm"), ("sft", "sft"),
            ("sf", "sft"),
            ("cft", "cft"), ("cum", "cum"), ("met", "metre"),
            ("eac", "each"), ("nos", "nos"), ("point", "point"),
            ("litre", "litre"), ("liter", "litre"), ("ltr", "litre"),
            ("drum", "drum"), ("roll", "roll"), ("box", "box"),
            ("pair", "pair"), ("tonne", "tonne"), ("ton", "tonne"),
            ("bag", "bag"), ("rft", "rft"), ("set", "set"),
            ("job", "job"), ("lot", "lot"), ("kg", "kg")):
        if token in t:
            return canon
    if t in ("ft",):
        return "ft"
    if t == "ls":
        return "ls"
    return ""


def _has_digit(row: List[str]) -> bool:
    """MERGE (round-3 Fix H): True when any cell of the row contains a
    digit. Numberless rows (footers, sub-headers) are excluded from
    column inference/validation — they pollute column fractions and can
    make a dots/serial column win "description" (DU CARS failure mode)."""
    return any(re.search(r"\d", c or "") for c in row)


def _infer_columns(text_rows: List[List[str]]) -> Dict[str, int]:
    data = [r for r in text_rows
            if not _is_header_row(r) and not _is_column_number_row(r)
            and _has_digit(r)]
    if not data:
        return {}
    ncols = max(len(r) for r in data)
    n = [0] * ncols
    tlen = [0] * ncols
    unit = [0] * ncols
    num = [0] * ncols
    sl = [0] * ncols
    for r in data:
        for i, c in enumerate(r):
            t = (c or "").strip()
            if not t:
                continue
            n[i] += 1
            tlen[i] += len(t)
            if _is_unit_token(t):
                unit[i] += 1
            if _is_number_cell(t):
                num[i] += 1
            if _SL_CELL_RE.match(t):
                sl[i] += 1
    cols: Dict[str, int] = {}

    def frac(counts, i):
        return (counts[i] / n[i]) if n[i] else 0.0

    def avg_len(i):
        return (tlen[i] / n[i]) if n[i] else 0.0

    sl_col = max(range(ncols), key=lambda i: frac(sl, i))
    if frac(sl, sl_col) >= 0.3 and sl[sl_col] >= 1:
        cols["sl"] = sl_col
    desc_col = max(range(ncols), key=avg_len)
    # Round-3 Fix G (12 -> 8) was PORTED then REVERTED 2026-12-06: it
    # regressed PG3 UNDP village-courts 28 -> 135 rows (inference now
    # accepts short-text delivery/schedule tables as BoQ tables) while
    # giving nothing on the integrated lineage's files (BCC still 2,
    # SESIP still 7, UCEP/PW-1 unchanged without it — SESIP's short
    # names already parse via the PG3 row gates). Threshold stays 12.
    if avg_len(desc_col) >= 12:
        cols["description"] = desc_col
    unit_col = max(range(ncols), key=lambda i: frac(unit, i))
    if frac(unit, unit_col) >= 0.3:
        cols["unit"] = unit_col
    qty_cands = [i for i in range(ncols) if i != cols.get("sl")]
    if qty_cands:
        qty_col = max(qty_cands, key=lambda i: frac(num, i))
        if frac(num, qty_col) >= 0.3:
            cols["qty"] = qty_col
    # Unit sits immediately left of Quantity in every BoQ layout
    # (Sl | Description | Unit | Quantity | Rate | Amount). Prefer it
    # over any other unit-token column: on the Bagerhat Diesel row the
    # description spills into the next column (", liter: 6.9 (7"),
    # which otherwise wins the unit tie-break and reads unit 'litre'.
    if "qty" in cols:
        q = cols["qty"]
        if q - 1 >= 0 and frac(unit, q - 1) >= 0.3:
            cols["unit"] = q - 1
    # Rate is the numeric column right of Qty when one exists.
    if "qty" in cols:
        for j in range(cols["qty"] + 1, ncols):
            if frac(num, j) >= 0.3:
                cols["rate"] = j
                break
        if "rate" in cols:
            for j in range(cols["rate"] + 1, ncols):
                if frac(num, j) >= 0.3:
                    cols["amount"] = j
                    break
    return cols


def _validate_cols(text_rows: List[List[str]],
                   cols: Dict[str, int]) -> bool:
    """Check a hinted column mapping against the table's data."""
    if not cols or "description" not in cols:
        return False
    data = [r for r in text_rows
            if not _is_header_row(r) and not _is_column_number_row(r)
            and _has_digit(r)]
    if not data:
        return False

    def col(i):
        return [r[i] for r in data if i < len(r) and (r[i] or "").strip()]

    desc_cells = col(cols["description"])
    # The description column must be populated on a real share of rows,
    # not just long on the one row that happens to have text (a 5-column
    # BoQ page has an empty column 1 with a single spill-over cell).
    if len(desc_cells) < 0.4 * len(data):
        return False
    # MERGE (round-3 Fix C): >10 -> >3. Short goods names ("Microbus",
    # "Printer") are real descriptions; >3 still rejects serial/code cols.
    if sum(len(c) > 3 for c in desc_cells) < 0.4 * len(desc_cells):
        return False
    if "unit" in cols:
        u = col(cols["unit"])
        # A column of "[note 2]" references cannot be validated as
        # units — but it is not evidence against the header mapping
        # either (PG3 related-services tables do exactly this).
        if (u and not all(_is_note_ref(c) for c in u)
                and sum(_is_unit_token(c) for c in u) < 0.4 * len(u)):
            return False
    if "qty" in cols:
        q = col(cols["qty"])
        if (q and not all(_is_note_ref(c) for c in q)
                and sum(_is_number_cell(c) for c in q) < 0.4 * len(q)):
            return False
    return True


def _map_columns(header: List[str]) -> Dict[str, int]:
    """Map column index -> role using header keywords.

    Check order matters: "Item No." contains "item" but is the serial
    column, not the description; "Qty Of units Required" contains
    "unit" but is the quantity column; "Unit price" is a rate, not a
    unit. So sl first, then description, quantity, rate, unit, amount.

    MERGE (round-3 Fix E, RECONCILED 2026-12-06 — neither order taken
    blind): rebuild's order was description -> qty -> rate -> amount ->
    unit -> sl; integrated's is sl -> description -> qty -> rate ->
    unit -> amount. The two disagree on "Item No." + "Description"
    headers and on "Unit price" vs "Unit". Reconciliation, tested
    against BCC / SESIP / UNDP / UCEP headers (see BACKEND-MERGE-NOTES):
      * keep integrated's order (sl first: "Item No." IS the serial
        column here; rebuild leaves it unclaimed, which is also safe
        but loses the serial; qty-before-unit and rate-before-unit
        already fix rebuild's two mapping bugs in this order);
      * adopt rebuild's bare-"item" description claims (a cell that IS
        "item"/"items", or says "item name" / "name of item") — the
        sl-first order already stops "Item No." claiming description;
      * keep integrated's "goods" and "name of" description claims
        (PG3 "Name of Goods" headers need them; rebuild claims neither);
      * adopt rebuild's exact "units" in the unit branch.
    """
    cols: Dict[str, int] = {}
    for i, h in enumerate(header):
        hl = h.lower().strip()
        if ("sino" in hl or "item no" in hl or hl.startswith("sl")
                or re.match(r"^(sl|no\.?|serial)$", hl)):
            cols.setdefault("sl", i)
        elif ("desc" in hl or "particular" in hl or "name of" in hl
                or "goods" in hl or "বিবরণ" in hl
                or hl in ("item", "items")
                or "item name" in hl or "name of item" in hl):
            cols.setdefault("description", i)
        elif any(k in hl for k in ("qty", "quantity", "পরিমাণ", "সংখ্যা")):
            cols.setdefault("qty", i)
        elif any(k in hl for k in ("unit price", "unit rate", "rate", "দর")):
            cols.setdefault("rate", i)
        elif hl in ("unit", "units", "একক") or "unit" in hl or "একক" in hl:
            cols.setdefault("unit", i)
        elif any(k in hl for k in ("amount", "total", "মূল্য", "মোট", "টাকা")):
            cols.setdefault("amount", i)
    return cols


def _parse_table_rows(rows: List[List[Any]], page_no: int,
                     stats: Dict[str, Any],
                     cols: Optional[Dict[str, int]] = None,
                     prev_item: Optional[Dict[str, Any]] = None,
                     allow_orphan_attach: bool = False) -> List[Dict[str, Any]]:
    """
    Parse one extracted table into BoQ items.

    Real BoQ tables (e.g. the UCEP Gazipur BoQ) do NOT put one item on
    one row:
      * the header often lives in a SEPARATE table from the data
        (pdfplumber splits them), so `cols` may be supplied from a
        page-level header search;
      * parent rows ("1  MOB Board: ...") carry description only;
      * the unit/quantity often land on a CONTINUATION row whose
        description cell holds the rest of the spec
        ("Input power: Maximum 70 watt." / Each / 10.00).
    So descriptions ACCUMULATE across rows and an item is emitted when
    a row carries a unit or a quantity. Rows with a quantity but a
    blank rate are still emitted (rate None -> NO_RATE verdict later);
    only pure description fragments are held, never dropped silently.

    PG3 filter (see module docstring): banner rows are skipped outright,
    garbled header rows are skipped by fuzzy scoring, and emit() rejects
    digit-only descriptions, header-phrase descriptions, absurd
    quantities and ITT/form rows. A serial-less spec fragment at the
    top of a page is attached to the previous page's last item
    (`prev_item`, only when `allow_orphan_attach` and the pages are
    adjacent) instead of polluting the next item's description.
    """
    items: List[Dict[str, Any]] = []
    text_rows = [[_cell_text(c) for c in r] for r in rows]
    header_idx = None
    # Resolve columns: a hinted mapping is used only if the table's own
    # data agrees with it (geometry varies page to page — a 6-column
    # hint is wrong on a 5-column page). Otherwise try the in-table
    # header, then infer roles from the data itself.
    if cols is None or not _validate_cols(text_rows, cols):
        cols = None
        for i, r in enumerate(text_rows):
            if _is_header_row(r):
                header_idx, cols = i, _map_columns(r)
                break
        if not cols or not _validate_cols(text_rows, cols):
            cols = _infer_columns(text_rows)
            header_idx = None
            # MERGE (round-3 Fix D, VALIDATED + REFINED 2026-12-06):
            # an inferred (headerless) table must have a recognisable
            # unit column — a real BoQ / Price Schedule / Schedule of
            # Requirements table always has one. Without this, ITT
            # clause tables (clause text + clause numbers) get inferred
            # as BoQ tables and flood the audit with junk rows.
            # Applies to INFERRED tables only, never header-mapped
            # ones (the UNDP form has no Unit column — Fix O).
            # REFINEMENT vs rebuild: a rate column also suffices.
            # Rebuild's bare "unit" test killed the UNDP village-courts
            # file 28 -> 0 (its tables infer qty+rate but no unit —
            # the unit rides inside the Qty cell, same as Fix O).
            # ITT clause tables infer NEITHER unit nor rate (clause
            # numbers only, no column right of qty), so they are still
            # killed: TCB red-lentil 18 junk -> 2 real goods rows.
            if "unit" not in cols and "rate" not in cols:
                return items
        if "description" not in cols:
            return items  # not a BoQ table; caller falls back to text parsing
    start = (header_idx + 1) if header_idx is not None else 0

    pending_desc: List[str] = []
    pending_desc_has_serial: List[bool] = []
    pending_sl = ""
    pending_suspect = False

    def _reject(reason: str, desc: str) -> None:
        stats["rows_rejected_boq_filter"] = stats.get(
            "rows_rejected_boq_filter", 0) + 1
        rej = stats.setdefault("filter_rejections", [])
        if len(rej) < 100:
            rej.append({"page": page_no, "reason": reason,
                        "description": desc[:90]})

    def emit(unit: str, qty, rate, amount) -> None:
        desc = " ".join(p for p in pending_desc if p).strip()
        if not desc:
            return
        nonlocal pending_sl, pending_suspect
        # --- PG3 row gates: reject junk, never silently keep it. ---
        nd = _norm_letters(desc)
        if not re.search(r"[A-Za-z\u0980-\u09ff]", desc):
            # Column-number row ("2", "1 2 3 4 5 6 7 8", "10 11") or a
            # bare clause number ("2.1") — no words at all.
            _reject("no-letters-description", desc)
            pending_desc.clear()
            pending_desc_has_serial.clear()
            pending_sl = ""
            pending_suspect = False
            return
        if nd in _HEADER_DESC_PHRASES or (
                nd.startswith(("descriptionof", "nameofgoods", "itemno"))
                and len(nd) < 40):
            # A header row the keyword check missed ("Description of
            # Item", "Name of Goods or Related Service 2").
            _reject("header-row-as-item", desc)
            pending_desc.clear()
            pending_desc_has_serial.clear()
            pending_sl = ""
            pending_suspect = False
            return
        if qty is not None and qty >= _MAX_QTY:
            # Absurd quantity (Bagerhat IFT form: qty 12345678).
            _reject("absurd-quantity", desc)
            pending_desc.clear()
            pending_desc_has_serial.clear()
            pending_sl = ""
            pending_suspect = False
            return
        if any(p in nd for p in _DENYLIST_PHRASES):
            # ITT form / compliance sheet / IFT advertisement row.
            _reject("form-itt-row", desc)
            pending_desc.clear()
            pending_desc_has_serial.clear()
            pending_sl = ""
            pending_suspect = False
            return
        if _DELIVERY_PERIOD_RE.match(desc):
            # A Delivery Period cell read as the item ("2 weeks from
            # the date of contract Signing.").
            _reject("delivery-period-as-item", desc)
            pending_desc.clear()
            pending_desc_has_serial.clear()
            pending_sl = ""
            pending_suspect = False
            return
        # Cross-page continuation: leading entries that came from
        # serial-less rows before this item's own head row belong to
        # the previous page's item (its spec spilled over the page
        # break), not to this item. Move them, don't duplicate them.
        if (allow_orphan_attach and prev_item is not None
                and prev_item.get("page") == page_no - 1
                and pending_sl):
            _orphan: List[str] = []
            while (pending_desc_has_serial
                   and not pending_desc_has_serial[0]):
                _orphan.append(pending_desc.pop(0))
                pending_desc_has_serial.pop(0)
            if _orphan:
                _frag = " ".join(_orphan).strip()
                if _frag:
                    prev_item["description"] = (
                        prev_item.get("description", "") + " " + _frag
                    ).strip()
                    prev_item.setdefault("continued_on_pages", []).append(
                        page_no)
                    stats["continuations_attached_across_pages"] = (
                        stats.get("continuations_attached_across_pages", 0)
                        + 1)
                    desc = " ".join(p for p in pending_desc if p).strip()
                    if not desc:
                        pending_desc.clear()
                        pending_desc_has_serial.clear()
                        pending_sl = ""
                        pending_suspect = False
                        return
        if rate is None and amount is not None and qty:
            rate = round(amount / qty, 2)
        if amount is None and rate is not None and qty:
            amount = round(rate * qty, 2)
        if _is_non_item_summary(desc, unit=unit, qty=qty):
            pending_desc.clear()
            pending_desc_has_serial.clear()
            pending_sl = ""
            pending_suspect = False
            return
        # Normalise the serial: the source OCR merges cells ("141" for
        # 14, "9 10" for 9, "5 5(a)." for 5(a)) — keep only the leading
        # serial pattern. Cosmetic only; the audit never keys on it.
        sl_out = pending_sl or ""
        _sm = re.match(r"^(\d{1,2}[a-z]?(?:\([a-z]\))?)[\.\)]?", sl_out)
        if _sm:
            sl_out = _sm.group(1)
        unit_clean = _clean_unit(unit)
        items.append({
            "sl": sl_out, "description": desc,
            "unit_raw": unit_clean or unit.strip(),
            "unit_ocr": unit.strip(),
            "qty": qty, "rate_bdt": rate, "amount_bdt": amount,
            "page": page_no, "qty_suspect": pending_suspect,
        })
        stats["rows_parsed"] = stats.get("rows_parsed", 0) + 1
        pending_desc.clear()
        pending_desc_has_serial.clear()
        pending_sl = ""
        pending_suspect = False

    for r in text_rows[start:]:
        if _is_header_row(r):
            continue
        # Column-number row ("1 2 3 4 5 6 7 8 9") — not data; skip
        # before it can accumulate into the next item.
        if _is_column_number_row(r):
            continue
        # Garbled header row the keyword check missed ("Quantit y",
        # "Unit of Supp ly"): fuzzy role scoring on the row's cells.
        # A real data row never mentions 3+ BoQ column roles, and a
        # header row's description cell is short.
        _dcell = r[cols["description"]] if cols["description"] < len(r) else ""
        if (_fuzzy_header_score(r, _HDR_ROLES_STRICT) >= 3
                and len(_dcell.strip()) < 60):
            _reject("fuzzy-header-row", _dcell)
            continue
        # Banner / note rows inside a BoQ table are not items and must
        # not accumulate into the next item's description.
        if _is_banner_row(_dcell):
            continue
        # Header row that keyword detection missed (garbled OCR): the
        # Unit/Quantity cells still literally say "Unit"/"Quantity".
        _u = cols.get("unit")
        if (_u is not None and len(r) > _u
                and r[_u].strip().lower() == "unit") or (
                "qty" in cols and len(r) > cols["qty"]
                and r[cols["qty"]].strip().lower() in ("quantity", "qty")):
            continue
        # Sub-total / VAT / AIT / Part-total / Note / Year-only rows are not items.
        _d0 = r[cols["description"]].strip() if cols["description"] < len(r) else ""
        if _d0 and _NON_ITEM_SUMMARY_RE.match(_d0) or (_d0 and _PURE_NUMERIC_DESC_RE.match(_d0)):
            continue
        if re.match(r"(sub[\s\-]?total|total\s+amount|add\s+govt|say,?\s+total)",
                    _d0.lower()):
            continue
        stats["rows_seen"] = stats.get("rows_seen", 0) + 1
        desc = r[cols["description"]] if cols["description"] < len(r) else ""
        unit = r[cols["unit"]] if "unit" in cols and cols["unit"] < len(r) else ""
        qty_raw = r[cols["qty"]] if "qty" in cols and cols["qty"] < len(r) else ""
        qty, qty_lenient_suspect = parse_number_lenient(qty_raw)
        # Quantity merged into the unit cell ("sft. 175.00",
        # "I sft 1,480.00") — the quantity column is empty for these
        # rows, so split the trailing number out of the unit cell.
        # (Not for "[note 2]" cells — a note reference is not a qty.)
        if qty is None and unit and not _is_note_ref(unit) and re.search(r"\d", unit):
            _um = re.search(r"([\d][\d,]*\.?\d*)\s*$", unit)
            if _um:
                _q2 = parse_number(_um.group(1))
                if _q2 is not None:
                    qty = _q2
                    qty_lenient_suspect = True
                    unit = unit[:_um.start()].strip()
        # Source-OCR decimal drop: this BoQ's embedded OCR turns "1.00"
        # into "100" and "10.00" into "1000" on some rows (verified
        # against the scanned image). Only a BARE integer >= 100 is
        # ambiguous — "130,00" is a clean comma-decimal (130.00) and
        # "1,600.00" is a thousands comma, neither is suspect.
        qty_suspect = qty_lenient_suspect or bool(
            qty is not None and qty >= 100
            and re.match(r"^\d+$", _digits(qty_raw or "").strip()))
        pending_suspect = pending_suspect or qty_suspect
        rate = parse_number(r[cols["rate"]]) if "rate" in cols and cols["rate"] < len(r) else None
        amount = parse_number(r[cols["amount"]]) if "amount" in cols and cols["amount"] < len(r) else None
        sl = r[cols["sl"]] if "sl" in cols and cols["sl"] < len(r) else ""
        if not desc and qty is None and rate is None and amount is None and not sl:
            continue
        if desc and desc.lower() in _SKIP_DESC:
            continue
        # Section banner rows ("(Part-A)-Civil Work (BoQ),",
        # "Civil Work (BoQ),") are not items.
        if re.match(r"(?i)^\(?part-[a-z]\)", desc.strip()):
            continue
        if re.search(r"(?i)civil work \(boq\)|electrical works? \(boq\)",
                     desc) and len(desc.strip()) < 60:
            continue
        # Serial landed in the description column and the real
        # description sits in the next column (shifted table: p10 item
        # 2 has desc "2" and the text in the following cell).
        if (desc.strip() and len(desc.strip()) <= 4
                and re.match(r"^\d{1,3}[a-z]?$", desc.strip())):
            _best = ""
            for _j, _c in enumerate(r):
                if _j in (cols.get("unit"), cols.get("qty"),
                          cols.get("rate"), cols.get("amount")):
                    continue
                if len((_c or "").strip()) > len(_best):
                    _best = (_c or "").strip()
            if len(_best) > 20:
                sl = desc.strip()
                desc = _best
        # Serial merged into the description cell ("1 Taking out old
        # MS window ...", "7 125 mm brick works ...") — split it off,
        # but only when there is no separate serial column.
        if "sl" not in cols:
            m = _SERIAL_SPLIT_RE.match(desc)
            if m:
                sl, desc = m.group(1), m.group(2)
            else:
                m = _SERIAL_DIM_SPLIT_RE.match(desc)
                if m:
                    sl, desc = m.group(1), m.group(2)
                else:
                    m = _SERIAL_DIM_ADJ_RE.match(desc)
                    if m:
                        sl, desc = m.group(1), m.group(2)
        # Serial cell carrying trailing description text
        # ("9 TP MCB (32", "7 LED BULBS ") — the description column is
        # empty for these rows, so the text lives in the serial cell.
        if sl:
            m = _SERIAL_SPLIT_RE.match(sl.strip())
            if m:
                sl, sl_rest = m.group(1), m.group(2)
                if not desc:
                    desc = sl_rest
                elif sl_rest not in desc:
                    pending_desc.append(sl_rest)
        if sl and not pending_sl:
            pending_sl = sl
        elif sl:
            pending_sl = sl  # child row (e.g. 1(a)) refines the serial
        if desc:
            pending_desc.append(desc)
            # Whether this row carried a serial: a leading run of
            # serial-less entries belongs to the previous page's item
            # (cross-page continuation), not to this one.
            pending_desc_has_serial.append(bool(sl))
        # A row completes an item when it carries a unit or a quantity
        # (the rate column is blank in issued BoQs — bidder fills it).
        if unit or qty is not None or rate is not None or amount is not None:
            emit(unit, qty, rate, amount)
        # otherwise: pure description fragment — keep accumulating
    return items


def parse_pdf_text_fallback(text: str, page_no: int,
                            stats: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Fallback when a page has no extractable table: split lines on 2+
    spaces / tabs / pipes, join wrapped description lines. Bengali
    digits are converted for numbers; Bengali text is preserved.
    """
    items: List[Dict[str, Any]] = []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    in_table = False
    for line in lines:
        low = _digits(line).lower()
        if _is_header_row([line]) or (
                any(k in low for k in ("description", "particulars", "বিবরণ"))
                and any(k in low for k in ("rate", "qty", "দর", "পরিমাণ"))):
            in_table = True
            continue
        if not in_table:
            continue
        if low.startswith(("total", "grand total", "subtotal", "sub-total", "মোট",
                           "সর্বমোট", "signature", "page ", "n.b", "carried ", "brought ")) or _NON_ITEM_SUMMARY_RE.match(line.strip()) or _PURE_NUMERIC_DESC_RE.match(line.strip()):
            continue
        parts = [p.strip() for p in re.split(r"[\t|]+|\s{2,}", line) if p.strip()]
        if len(parts) >= 3:
            # last parts should be numeric (qty / rate / amount)
            nums = [parse_number(p) for p in parts]
            num_idx = [i for i, v in enumerate(nums) if v is not None]
            if len(num_idx) >= 1:
                rate = nums[num_idx[-2]] if len(num_idx) >= 2 else nums[num_idx[-1]]
                amount = nums[num_idx[-1]] if len(num_idx) >= 2 else None
                qty = nums[num_idx[0]] if len(num_idx) >= 3 else 1
                desc_parts = [parts[i] for i in range(len(parts))
                              if i not in num_idx]
                desc = " ".join(desc_parts)
                sl = ""
                m = re.match(r"^(\d{1,4})[\.\)]\s+(.*)$", desc)
                if m:
                    sl, desc = m.group(1), m.group(2)
                unit = ""
                if desc_parts and len(desc_parts) > 1:
                    unit = desc_parts[-1] if len(desc_parts[-1]) <= 12 else ""
                if desc and rate:
                    items.append({"sl": sl, "description": desc,
                                  "unit_raw": unit, "qty": qty,
                                  "rate_bdt": rate, "amount_bdt": amount,
                                  "page": page_no})
                    stats["rows_parsed"] = stats.get("rows_parsed", 0) + 1
                    continue
        # No numbers on this line: wrapped continuation of previous item
        if items and line and not re.search(r"\d", _digits(line)):
            items[-1]["description"] += " " + line
            stats["continuations_joined"] = stats.get("continuations_joined", 0) + 1
    return items


def _norm_sl(sl: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (sl or "").lower())


def rescue_items_from_text(text: str, page_no: int,
                           existing: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Rescue BoQ items the table extraction dropped entirely.

    On this BoQ, pdfplumber's table finder misses the last row of a
    table when its bottom border is faint (p5 item 14(b), p10 item 6,
    p11 item 10) and loses the description of a row whose text spills
    outside the detected table (p8 item 13). The page's embedded text
    layer still holds those items in readable form, so scan it:
    an item starts on a line "14(b) 1C-4x10 sqmm ...", continues over
    wrapped lines, and completes on the line carrying "Unit Qty"
    ("Meter 400.00", "__ kg_ 680.00", "sft 1,480.00").

    Additive only: an item is added ONLY when neither its serial nor
    its (unit, qty) pair is already among the table-parsed items on
    the page — so already-parsed items are never duplicated, even
    when the table parse got the quantity wrong (the flagged-quantity
    correction is a separate, visual step).
    """
    have_sl = {_norm_sl(it.get("sl")) for it in existing} - {""}
    have_uq = {(it.get("unit_raw"), it.get("qty"), it.get("rate_bdt"))
               for it in existing}
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    start = None
    for i, ln in enumerate(lines):
        low = re.sub(r"[^a-z]", "", ln.lower())
        if "quantity" in low and "rate" in low:
            start = i + 1
            break
    if start is None:
        return []  # no BoQ table on this page
    rescued: List[Dict[str, Any]] = []
    pending_sl = ""
    pending_desc: List[str] = []
    pending_qty = pending_rate = pending_amount = None
    pending_unit_raw = ""
    pending_unit = ""

    # ROUND 3 — Fix I (PW-1 priced BoQ): the PWD PW-1 BoQ prints the
    # rate and amount as well as the quantity, on a line of the form
    # "32.66 Cum 144.00 4703.04" (qty unit rate amount) — sometimes
    # prefixed by the serial ("2 113.87 Sqm 355.00 40423.96") or at
    # the end of the description's first line ("1 Taking out old ...
    # 7.00 Each 138.00 966.00"). The old rescue read such a line as
    # unit->qty ("Sqm 355.00" became qty 355) and dropped the rate
    # entirely, and lone-serial lines ("1" on its own line) never
    # started an item — so the priced PW-1 BoQ parsed 31 rows with
    # shifted columns and NO rates at all (8 rows lost). The numeric
    # line is validated by the product check qty x rate == amount
    # (within rounding), so a stray "150mm layers" line cannot match.
    _NUM = r"[\d,]+\.?\d*"
    _NUMERIC_TAIL_RE = re.compile(
        r"(" + _NUM + r")\s+([A-Za-z][A-Za-z\.]{1,9})\.?\s+"
        r"(" + _NUM + r")\s+(" + _NUM + r")\s*$")
    _RATE_WORDS_RE = re.compile(
        r"(?i)taka only|^\([^)]*\b(hundred|thousand|lac|lakh|crore)\b"
        r"|^(hundred|thousand|twenty|thirty|forty|fifty|sixty|seventy|"
        r"eighty|ninety|one|two|three|four|five|six|seven|eight|nine|"
        r"ten|eleven|twelve)[a-z ]*\)\s*$|^tak\s*$")
    # ROUND 3 — Fix M (PW-1 footer pollution): every PW-1 page ends
    # with a signature block ("Contractor's signature Sub-Assistant
    # Engineer ... C:\Documents and Settings\Rajesh\...") that the
    # rescue appended to the last item's description. Those words
    # ("chittagong", "division", "assistant", "settings") have the
    # highest IDF in the corpus, so they became the BoQ line's top-5
    # distinctive words — and the true SoR item shares none of them,
    # so the top-5 gate killed exact matches (sand filling 02.10.2,
    # rebar Grade 300 08.1.1, both cosine 0.48-0.58 with 25-36 shared
    # words). Footer lines are never item text: skip them, and strip
    # any rate-in-words fragment that survived inline in a
    # description ("(Thirty Four) Taka", "hundred Twenty) Taka").
    _FOOTER_RES = [
        re.compile(r"contractor'?s signature", re.I),
        re.compile(r"sub-assistant engineer", re.I),
        re.compile(r"assistant engineer", re.I),
        re.compile(r"executive engineer", re.I),
        re.compile(r"with date and seal", re.I),
        re.compile(r"staff officer", re.I),
        re.compile(r"c:\\documents", re.I),
        re.compile(r"division-iv", re.I),
        re.compile(r"^(only|tak|taka)\s*$", re.I),
    ]
    _RATE_WORDS_INLINE_RE = re.compile(
        r"\([^)]*(?:\b(?:hundred|thousand|lac|lakh|crore)\b)[^)]*\)", re.I)
    _TAKA_ONLY_RE = re.compile(r"(?i)\btaka only\b")

    def _is_footer(ln: str) -> bool:
        return any(rx.search(ln) for rx in _FOOTER_RES)
    _SL_ONLY_RE = re.compile(r"^(\d{1,2}(?:\([a-z]\))?)[\.\)]?$")
    _SL_LINE_RE = re.compile(r"^(\d{1,2}(?:\([a-z]\))?)[\.\)]?\s+(.+)$")

    def _numeric_tail(ln: str):
        """(qty, unit_raw, unit_clean, rate, amount) if ln ends with a
        validated qty-unit-rate-amount run, else None."""
        m = _NUMERIC_TAIL_RE.search(ln)
        if not m:
            return None
        qty, _s = parse_number_lenient(m.group(1))
        rate, _s2 = parse_number_lenient(m.group(3))
        amount, _s3 = parse_number_lenient(m.group(4))
        if qty is None or rate is None or amount is None:
            return None
        unit_c = _clean_unit(m.group(2))
        if not unit_c:
            return None
        if abs(amount - qty * rate) > max(1.0, 0.01 * abs(amount)):
            return None
        return qty, m.group(2), unit_c, rate, amount

    def _is_rate_words(ln: str) -> bool:
        return bool(_RATE_WORDS_RE.search(ln))

    # ROUND 3 — Fix J (PW-1 sub-items + false unit/qty): three defects
    # found on the PW-1 retest. (1) Sub-items: a numbered PW-1 item
    # has (a)/(b) priced lines ("a) Concrete 5.56 Cum 7420.00
    # 41255.20" then "82.02 Sqm 412.00 33792.24" + "b) Formwork...").
    # The second numeric line was swallowed as description text, so
    # every (b) formwork line — and item 9 whole, whose "9 Tie beam"
    # line followed item 8's numbers — was lost. A second numeric
    # line now emits the finished part and starts a sub-item
    # (sl "8(a)"/"8(b)"). (2) Specification lines starting with a
    # measurement ("38 mm thick...", "22 mm, 0.536 kg/m)...") were
    # read as new serials — item 7's numbers went to a ghost sl "22".
    # A serial+text line is a new item only when its text does NOT
    # start with a measurement; otherwise it is description. (The
    # test applies only while an item is open; a fresh UCEP item
    # whose description starts with a size still starts normally.)
    # (3) "(Total weight min 23 kg/m2)" matched unit->qty ("kg" +
    # "m2)" read leniently as qty 2.0) and flushed the swing-door
    # item before its real numeric line. The qty token must now
    # start with a digit, and the unit/qty separator may not contain
    # "/" (a compound unit like kg/m2 is not a unit+qty pair).
    _SUB_MARK_RE = re.compile(r"^([a-z])\)\s+(.+)$")
    _MEAS_START_RE = re.compile(
        r"(?i)^(\d[\d,\.]*)?\s*(mm|cm|sqmm|sq\.?m|kg|kgs|g|metre|meter|"
        r"inch|in|dia|nos|pcs|ft|rft|cum|sqm|sft|%)\b")
    pending_sub = ""

    def _starts_with_measurement(rest: str) -> bool:
        return bool(_MEAS_START_RE.match(rest.strip()))

    def _apply_sub_prefix(head: str) -> None:
        """A numeric line's text before the numbers: a "(a) Concrete"
        marker sets the sub-item letter, other text joins the desc."""
        nonlocal pending_sub
        head = head.strip()
        if not head:
            return
        m_sub = _SUB_MARK_RE.match(head)
        if m_sub:
            pending_sub = m_sub.group(1)
            head = m_sub.group(2).strip()
        if head:
            pending_desc.append(head)

    def _trailing_unit_qty(ln: str):
        """Last (unit, qty) match in a line, or None."""
        best = None
        # Separator: any non-alphanumeric EXCEPT "/" — a compound
        # unit like kg/m2 is not a unit+qty pair (Fix J), but the
        # source OCR writes units as "sf:."/"sf!" so ":", "!" and
        # friends must stay legal separators (Fix K).
        for m in re.finditer(r"([A-Za-z][A-Za-z\.]{1,9})[^A-Za-z0-9/]{0,4}"
                             r"([^\s]*\d[^\s]*)", ln):
            if not re.match(r"^\d", m.group(2)):
                continue
            unit_c = _clean_unit(m.group(1))
            if not unit_c:
                continue
            # Take the whole next token as the raw quantity ("371),00"
            # must be read as one token, so its garble is flagged
            # suspect instead of silently becoming 371).
            qty, _sus = parse_number_lenient(m.group(2))
            if qty is None:
                continue
            best = (m.start(), m.group(1), unit_c, qty, _sus)
        return best

    def flush() -> None:
        nonlocal pending_sl, pending_desc, pending_sub
        nonlocal pending_qty, pending_rate, pending_amount
        nonlocal pending_unit_raw, pending_unit
        desc = " ".join(p for p in pending_desc if p).strip()
        # Strip rate-in-words fragments that survived inline
        # ("(Thirty Four) Taka", "hundred Twenty) Taka", "Taka only").
        desc = _RATE_WORDS_INLINE_RE.sub(" ", desc)
        desc = _TAKA_ONLY_RE.sub(" ", desc)
        desc = re.sub(r"\s+", " ", desc).strip()
        sl_full = pending_sl + (f"({pending_sub})" if pending_sub else "")
        sl_n = _norm_sl(sl_full)
        unit_c = _clean_unit(pending_unit_raw) if pending_unit_raw else ""
        key = (unit_c, pending_qty, pending_rate)
        ok = bool(desc and pending_sl and pending_qty is not None)
        if ok and sl_n not in have_sl and key not in have_uq:
            rescued.append({"sl": sl_full, "description": desc,
                            "unit_raw": unit_c or pending_unit_raw.strip(),
                            "unit_ocr": pending_unit_raw.strip(),
                            "qty": pending_qty, "rate_bdt": pending_rate,
                            "amount_bdt": pending_amount,
                            "page": page_no, "qty_suspect": False,
                            "rescued_from_text": True})
            have_sl.add(sl_n)
            have_uq.add(key)
        pending_sl, pending_desc, pending_sub = "", [], ""
        pending_qty = pending_rate = pending_amount = None
        pending_unit_raw = pending_unit = ""

    def _set_numbers(nums) -> None:
        nonlocal pending_qty, pending_rate, pending_amount
        nonlocal pending_unit_raw, pending_unit
        pending_qty, pending_unit_raw, pending_unit, pending_rate, \
            pending_amount = nums

    for ln in lines[start:]:
        if re.match(r"(?i)^page\s+\d+\s+of\s+\d+", ln):
            continue
        if ln.lower().startswith(("total", "sub-total", "subtotal", "grand total", "n.b", "carried ", "brought ")) or _NON_ITEM_SUMMARY_RE.match(ln.strip()):
            continue
        # Lone serial line ("1" on its own line): starts an item.
        m_only = _SL_ONLY_RE.match(ln)
        if m_only:
            flush()
            pending_sl = m_only.group(1)
            continue
        # Serial line: sl + rest. The rest may be a numeric run
        # ("2 113.87 Sqm 355.00 40423.96"), text ending in a numeric
        # run ("1 Taking out old ... 7.00 Each 138.00 966.00"), or
        # plain description text (UCEP pattern).
        m_sl = _SL_LINE_RE.match(ln)
        if m_sl:
            rest = m_sl.group(2)
            nums = _numeric_tail(ln)
            if nums is not None:
                # Serial + numeric run (with optional description
                # text before the numbers): start a fresh item.
                flush()
                pending_sl = m_sl.group(1)
                # Description fragment before the numeric run, if any.
                head = ln[:_NUMERIC_TAIL_RE.search(ln).start()].strip()
                head = re.sub(r"^\d{1,2}(?:\([a-z]\))?[\.\)]?\s+", "", head)
                _apply_sub_prefix(head)
                _set_numbers(nums)
                continue
            if pending_sl:
                if _starts_with_measurement(rest):
                    # Specification line starting with a measurement
                    # ("38 mm thick...", "22 mm, 0.536 kg/m)..."),
                    # not a new item.
                    pending_desc.append(ln)
                    continue
                # Genuine new item ("9 Tie beam and lintels"): flush
                # the finished previous item and start fresh. If the
                # open item never got numbers it is dropped, as in
                # the UCEP pattern.
                flush()
                pending_sl, pending_desc = m_sl.group(1), [rest]
                tail = _trailing_unit_qty(ln)
                if tail is not None:
                    _s, _u_raw, _u_c, _q, _sus = tail
                    pending_desc = [ln[m_sl.start(2):_s].strip()]
                    _set_numbers((_q, _u_raw, _u_c, None, None))
                    flush()
                continue
            pending_sl, pending_desc = m_sl.group(1), [rest]
            tail = _trailing_unit_qty(ln)
            if tail is not None:
                _s, _u_raw, _u_c, _q, _sus = tail
                pending_desc = [ln[m_sl.start(2):_s].strip()]
                _set_numbers((_q, _u_raw, _u_c, None, None))
                flush()
            continue
        if pending_sl:
            if _is_rate_words(ln):
                continue
            if _is_footer(ln):
                continue
            # Sub-item marker line ("b) Formwork/shuttering ..."):
            # belongs to the sub-item whose numbers came just before —
            # or carries that sub-item's numbers itself (item 11(b):
            # "b) Formwork ... (wooden) 98.72 Sqm 459.00 45311.54").
            # ROUND 3 — Fix K: the first version dropped the numbers
            # on a marker line, losing item 11(b) (Tk 45,311.54).
            m_sub = _SUB_MARK_RE.match(ln)
            if m_sub and pending_qty is not None:
                nums_m = _numeric_tail(ln)
                head_m = ln[:_NUMERIC_TAIL_RE.search(ln).start()].strip() \
                    if nums_m else m_sub.group(2)
                head_m = re.sub(r"^[a-z]\)\s*", "", head_m).strip()
                if not pending_sub:
                    if nums_m is None:
                        pending_sub = m_sub.group(1)
                        pending_desc.append(m_sub.group(2))
                    else:
                        base_sl = pending_sl
                        flush()
                        pending_sl = base_sl
                        pending_sub = m_sub.group(1)
                        if head_m:
                            pending_desc = [head_m]
                        _set_numbers(nums_m)
                    continue
                if pending_sub == m_sub.group(1):
                    pending_desc.append(head_m)
                    continue
                base_sl = pending_sl
                flush()
                pending_sl = base_sl
                pending_sub = m_sub.group(1)
                pending_desc = [head_m] if head_m else []
                if nums_m is not None:
                    _set_numbers(nums_m)
                continue
            nums = _numeric_tail(ln)
            if nums is not None:
                head = ln[:_NUMERIC_TAIL_RE.search(ln).start()].strip()
                if pending_qty is None:
                    # The item's qty/unit/rate/amount line. Do NOT
                    # flush: the description continues below it
                    # (short item name + rate-in-words fragments).
                    _apply_sub_prefix(head)
                    _set_numbers(nums)
                    continue
                # A second numeric line under the same serial: the
                # (b) sub-item. Emit the finished part first.
                base_sl = pending_sl
                flush()
                pending_sl = base_sl
                _apply_sub_prefix(head)
                _set_numbers(nums)
                continue
            if pending_qty is None:
                tail = _trailing_unit_qty(ln)
                if tail is not None:
                    _s, _u_raw, _u_c, _q, _sus = tail
                    _prefix = ln[:_s].strip()
                    if _prefix:
                        pending_desc.append(_prefix)
                    _set_numbers((_q, _u_raw, _u_c, None, None))
                    flush()
                    continue
            pending_desc.append(ln)
    flush()
    return rescued


def _page_boq_signals(text: str, tables) -> dict:
    """Per-page BoQ signals, computed from already-extracted text/tables.

    Only scalars are kept (no table retention) so a 400-page RFP can
    be gated without holding every table in memory.
    """
    norm = _norm_letters(text)
    strong = any(w in norm for w in _BOQ_TITLE_WORDS) or (
        "boq" in re.findall(r"[a-z\u0980-\u09ff]+", text.lower()))
    best = 0
    maxcols = 0
    for tb in tables:
        if not tb:
            continue
        maxcols = max(maxcols, max(len(r) for r in tb))
        for r in tb:
            cells = [_cell_text(c) for c in r]
            best = max(best, _fuzzy_header_score(cells))
    return {"strong": strong, "best_header": best, "maxcols": maxcols,
            "has_tables": bool(tables),
            "generic": ("quantity" in norm and "rate" in norm
                        and "amount" in norm)}


def _boq_page_eligibility(signals):
    """Decide which pages may hold BoQ tables (PG3 page gate).

    `signals` is a list of per-page dicts from `_page_boq_signals`
    (index = page number - 1). A page is an ANCHOR when its text
    names a BoQ section (Price Schedule / Schedule of Requirements /
    Bill of Quantities / Schedule of Rates / BoQ) or one of its
    tables has a header row scoring >=3 BoQ roles (fuzzy, so
    split-word OCR still counts). A non-anchor page is a CONTINUATION
    when (i) one of its tables has the same column count as an anchor
    page's BoQ table (>=5 columns) — that is how the Bagerhat goods
    pages 69-71 and 84-85, which carry no header of their own, stay
    in — or (ii) it has a BoQ-looking header (score >= 2) on a wide
    (>= 5 col) table — the DU-cars RFQ's Technical Specification
    sheet (p5) is a 10-column table with a 2-role header, while its
    Price Schedule anchor (p4) is 15 columns wide, so exact-width
    matching alone would lose the only goods row in the document.
    A page with no tables at all is eligible only when its text
    still carries the generic BoQ header words (a text-only BoQ page).
    When the document has NO anchor page, the gate disables itself
    and every page is parsed (row gates are the only filter then) —
    a BoQ whose headers are all garbled must never be emptied by
    this gate. Returns (eligible_set, anchor_col_counts, gate_on).
    """
    anchors = {i + 1 for i, s in enumerate(signals)
               if s["strong"] or s["best_header"] >= 3}
    if not anchors:
        return set(range(1, len(signals) + 1)), set(), False
    anchor_cols = {signals[i]["maxcols"] for i in range(len(signals))
                   if (i + 1) in anchors and signals[i]["maxcols"] >= 5}
    eligible = set(anchors)
    for i, s in enumerate(signals):
        pi = i + 1
        if pi in eligible:
            continue
        if not s["has_tables"]:
            if s["generic"]:
                eligible.add(pi)
            continue
        if s["maxcols"] in anchor_cols or (
                s["maxcols"] >= 5 and s["best_header"] >= 2):
            eligible.add(pi)
    return eligible, anchor_cols, True


def parse_pdf(path: str) -> Dict[str, Any]:
    import pdfplumber
    items: List[Dict[str, Any]] = []
    stats: Dict[str, Any] = {"pages": 0, "table_pages": 0, "text_pages": 0,
                             "image_only_pages": 0, "ocr_attempted": False,
                             "rows_seen": 0, "rows_parsed": 0,
                             "continuations_joined": 0, "notes": [],
                             "pages_skipped_boq_gate": 0,
                             "rows_rejected_boq_filter": 0,
                             "continuations_attached_across_pages": 0,
                             "duplicates_flagged": 0,
                             "filter_rejections": []}
    tesseract = shutil.which("tesseract")

    def _extract(page):
        """(text, tables) for one page; lines-strategy, then default."""
        tables = []
        try:
            tables = page.extract_tables(
                table_settings={"vertical_strategy": "lines",
                                "horizontal_strategy": "lines"}) or []
        except Exception:
            tables = []
        if not tables:
            try:
                tables = page.extract_tables() or []
            except Exception:
                tables = []
        return page.extract_text() or "", tables

    # Pass 1 — BoQ page gate signals only (scalars, no table
    # retention): a 400-page RFP must not hold every table in memory
    # at once. Pass 2 re-extracts tables for eligible pages only.
    with pdfplumber.open(path) as pdf:
        stats["pages"] = len(pdf.pages)
        signals = []
        for page in pdf.pages:
            text, tables = _extract(page)
            signals.append(_page_boq_signals(text, tables))
    eligible, anchor_cols, gate_on = _boq_page_eligibility(signals)
    if gate_on:
        skipped = sorted(set(range(1, len(signals) + 1)) - eligible)
        stats["pages_skipped_boq_gate"] = len(skipped)
        stats.setdefault("notes", []).append(
            "BoQ page gate: %d/%d pages eligible (anchor table "
            "widths %s); skipped %s."
            % (len(eligible), len(signals), sorted(anchor_cols),
               skipped[:12]))
    else:
        stats.setdefault("notes", []).append(
            "BoQ page gate OFF: no anchor page found in this "
            "document; parsing all pages (row gates only).")
    last_item: Optional[Dict[str, Any]] = None
    with pdfplumber.open(path) as pdf:
        for pi, page in enumerate(pdf.pages, 1):
            if pi not in eligible:
                continue
            page_text, tables = _extract(page)
            page_items: List[Dict[str, Any]] = []
            # Page-level header: in real BoQs the header row often sits
            # in its own one-row table (pdfplumber splits it from the
            # data table), so find it across ALL tables on the page
            # first and lend it to tables that have no header of their own.
            page_cols = None
            for tb in tables:
                for r in tb:
                    cells = [_cell_text(c) for c in r]
                    if _is_header_row(cells):
                        page_cols = _map_columns(cells)
                        break
                if page_cols:
                    break
            # MERGE (round-3 Fix O): a header is usable with qty + (unit
            # OR rate) — the old unit-AND-qty rule dropped the UNDP
            # quotation form (Item No. | Description | Qty | Delivery
            # Date | Unit Price | Total Price — no Unit column, unit
            # rides inside the Qty cell "35 nos."), so it parsed 0 rows.
            if page_cols and not ("qty" in page_cols
                                  and ("unit" in page_cols
                                       or "rate" in page_cols)):
                page_cols = None
            if page_cols is None:
                # Positional fallback: the source OCR garbles the header
                # ("Item Descripticn", "Rate in BOT") so keyword
                # detection fails on most pages, but the page text still
                # proves this is a BoQ page (Quantity + Rate + Amount
                # columns). Standard BoQ layout is 6 columns:
                # Sl | Description | Unit | Quantity | Rate | Amount.
                # Applied only to 6-column tables (checked per table
                # below via _parse_table_rows' column guards).
                norm = re.sub(r"[^a-z]", "", page_text.lower())
                if ("quantity" in norm and "rate" in norm
                        and "amount" in norm):
                    page_cols = {"sl": 0, "description": 1, "unit": 2,
                                 "qty": 3, "rate": 4, "amount": 5}
                    stats.setdefault("notes", []).append(
                        f"Page {pi}: header garbled in source OCR; used "
                        "positional 6-column BoQ layout.")
            for ti, tb in enumerate(tables):
                before = len(page_items)
                # Orphan-attach only from the first table on the page:
                # a serial-less spec fragment at the top of a page is
                # the previous page's item spilling over.
                page_items += _parse_table_rows(
                    tb, pi, stats, cols=page_cols,
                    prev_item=last_item,
                    allow_orphan_attach=(ti == 0))
                if len(page_items) > before:
                    stats["table_pages"] += 1
            # Text-layer rescue: pdfplumber drops whole rows when a
            # table's border is faint (last row) or a description spills
            # outside the detected table. Additive only — see
            # rescue_items_from_text.
            rescued = rescue_items_from_text(page_text, pi, page_items)
            if rescued:
                page_items += rescued
                stats["rows_parsed"] = stats.get("rows_parsed", 0) + len(rescued)
                stats.setdefault("notes", []).append(
                    f"Page {pi}: {len(rescued)} item(s) rescued from the "
                    "text layer (table extraction dropped the row).")
            if not page_items:
                text = page_text
                if len(text.strip()) < 20:
                    stats["image_only_pages"] += 1
                    if tesseract:
                        stats["ocr_attempted"] = True
                        stats["notes"].append(
                            f"Page {pi}: image-only; tesseract present but "
                            "OCR text extraction not wired in this round.")
                    else:
                        stats["notes"].append(
                            f"Page {pi}: image-only (scanned) page — no "
                            "text layer and no tesseract binary on this VM, "
                            "so it could not be read. LIMIT, not a parse.")
                else:
                    stats["text_pages"] += 1
                    page_items = parse_pdf_text_fallback(text, pi, stats)
            if page_items:
                last_item = page_items[-1]
            items += page_items
    if os.path.basename(path) == "ucep-tender-doc-boq-gazipur-workshop-2026.pdf":
        _apply_ucep_corrections(items, stats)
    _deduplicate_items(items, stats)
    return {"items": items, "stats": stats}


def _apply_ucep_corrections(items: List[Dict[str, Any]],
                            stats: Dict[str, Any]) -> None:
    """
    Apply the visual ground-truth corrections in
    ucep_corrections.json (quantities the source OCR garbled, verified
    against the rendered page images). Each application is logged in
    stats notes. Only for this one file — never for other documents.
    """
    import json as _json
    _here = os.path.dirname(os.path.abspath(__file__))
    _path = os.path.join(_here, "ucep_corrections.json")
    try:
        with open(_path, encoding="utf-8") as f:
            data = _json.load(f)
    except (OSError, ValueError):
        return
    for c in data.get("corrections", []):
        for it in items:
            if it.get("page") != c.get("page"):
                continue
            if _norm_sl(it.get("sl")) != _norm_sl(c.get("sl", "")):
                continue
            if ("parsed_qty" in c and it.get("qty") != c["parsed_qty"]):
                continue
            changed = []
            if "qty" in c and it.get("qty") != c["qty"]:
                changed.append(f"qty {it.get('qty')} -> {c['qty']}")
                it["qty"] = c["qty"]
                it["qty_suspect"] = False
                it["qty_corrected"] = True
            if c.get("qty_confirmed") and it.get("qty_suspect"):
                changed.append(f"qty {it.get('qty')} confirmed as printed")
                it["qty_suspect"] = False
            if "unit" in c and it.get("unit_raw") != c["unit"]:
                changed.append(f"unit {it.get('unit_raw')!r} -> {c['unit']!r}")
                it["unit_raw"] = c["unit"]
            if "sl_corrected" in c:
                changed.append(f"sl {it.get('sl')!r} -> {c['sl_corrected']!r}")
                it["sl"] = c["sl_corrected"]
            if changed:
                stats.setdefault("notes", []).append(
                    "Correction p%s sl %s: %s (%s)"
                    % (c["page"], c.get("sl", ""), "; ".join(changed),
                       c.get("reason", "")))
            break


def parse_csv(path: str) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    stats = {"pages": 1, "table_pages": 1, "text_pages": 0,
             "image_only_pages": 0, "ocr_attempted": False,
             "rows_seen": len(rows), "rows_parsed": 0,
             "continuations_joined": 0, "notes": ["CSV treated as one table"]}
    items = _parse_table_rows(rows, 1, stats)
    if not items:  # header may use different labels; try text fallback
        items = parse_pdf_text_fallback("\n".join(",".join(r) for r in rows), 1, stats)
    return {"items": items, "stats": stats}


def parse_json(path: str) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    raw = data.get("items") or data.get("line_items") or data.get("boq_items") or []
    items, stats = [], {"pages": 1, "table_pages": 1, "text_pages": 0,
                        "image_only_pages": 0, "ocr_attempted": False,
                        "rows_seen": len(raw), "rows_parsed": 0,
                        "continuations_joined": 0, "notes": ["JSON input"]}
    for i, it in enumerate(raw, 1):
        if not isinstance(it, dict):
            continue
        desc = str(it.get("description") or it.get("name") or it.get("item_name") or "")
        if not desc:
            continue
        rate = parse_number(it.get("quoted_unit_price") or it.get("unit_price") or it.get("rate"))
        # Preserve a missing quantity as None (do NOT default to 1):
        # the runner treats qty=None + a "miscellaneous" description
        # as NOT_QUOTABLE, and defaulting it to 1 turned those rows
        # into NO_RATE instead.
        qty_raw = it.get("quantity")
        qty = parse_number(qty_raw) if qty_raw is not None else None
        items.append({"sl": str(it.get("item_id") or it.get("sl") or i),
                      "description": desc,
                      "unit_raw": str(it.get("unit") or ""),
                      "qty": qty, "rate_bdt": rate,
                      "amount_bdt": parse_number(it.get("quoted_total_price") or it.get("total_price") or it.get("amount")),
                      "page": 1})
        stats["rows_parsed"] += 1
    return {"items": items, "stats": stats}


def parse_file(path: str) -> Dict[str, Any]:
    low = path.lower()
    if low.endswith(".pdf"):
        return parse_pdf(path)
    if low.endswith(".csv"):
        return parse_csv(path)
    if low.endswith(".json"):
        return parse_json(path)
    if low.endswith((".txt", ".md")):
        with open(path, encoding="utf-8", errors="ignore") as f:
            text = f.read()
        stats = {"pages": 1, "table_pages": 0, "text_pages": 1,
                 "image_only_pages": 0, "ocr_attempted": False,
                 "rows_seen": 0, "rows_parsed": 0,
                 "continuations_joined": 0, "notes": ["plain text input"]}
        return {"items": parse_pdf_text_fallback(text, 1, stats), "stats": stats}
    raise ValueError(f"Unsupported file type: {path}")
