#!/usr/bin/env python3
"""
sor_matcher.py — match a BoQ line against the PWD Schedule of Rates.

Why this exists: civil WORKS rates (brickwork per sft, plaster per
sft, RCC per cum) must NOT be compared against MATERIAL benchmarks
(brick per nos, cement per bag, rebar per kg). A BoQ line for "125 mm
brick works" is a works item — its fair rate is the SoR rate for the
same work, in the same (or convertible) unit. A BoQ line for a bought
good (laptop, cable, UPS) has no SoR entry and goes to the market
benchmarks in benchmarks.json instead.

Matching is token-overlap on the description (+ the SoR parent's
context text), with numbers/dimensions weighted double — "125 mm",
"1:4", "12 mm", "500" are the tokens that distinguish one SoR item
from its neighbours. A candidate is only usable when its unit converts
to the BoQ unit (sqm<->sqft, cum<->cft, kg<->tonne, metre<->rft);
otherwise it is skipped, never force-compared.

Usage:
    from sor_matcher import match_sor, load_sor
    m = match_sor(description, unit_column="sft")
    # -> {"code": "04.3.1", "fair_bdt": 123.45, "unit": "sqft",
    #     "score": 9, "evidence": "...", "sor": {...}} or None
"""
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from benchmarks_bdt import convert_price  # noqa: E402
from spec_normalizer import detect_unit  # noqa: E402

_SOR = None
_SOR_PATH = None
_IDF = None
_DF = None
_DEL_INDEX = None
_SEG_VOCAB = None

# Words that carry no matching signal (SoR and BoQ boilerplate).
STOPWORDS = {
    "supplying", "fitting", "fixing", "providing", "supply", "fix",
    "installation", "installing", "including", "cost", "complete",
    "accepted", "engineer", "charge", "direction", "respect",
    "etc", "all", "work", "works", "item", "following", "required",
    "necessary", "approved", "best", "quality", "per", "with", "and",
    "the", "for", "from", "into", "over", "under", "floor",
    "ground", "floors", "etc", "made", "size", "type", "standard",
    "shall", "will", "any", "other", "etc.",
    # Function words — without these, parent specs share "at/be/in/
    # on/to" with almost any BoQ line and pass the gate on stopwords.
    # NOT "down" or "out": "low-down" and "taking out" are real
    # discriminators.
    "at", "be", "in", "no", "on", "there", "to", "as", "by", "of",
    "or", "is", "are", "it", "an", "a", "this", "that", "these",
    "those", "has", "have", "had", "was", "were", "been", "being",
    "not", "but", "if", "then", "than", "so", "up", "do", "does",
}

# Units that mean "one piece" — interchangeable for comparison.
_PIECE_UNITS = {"nos", "each"}


def _lev(a, b, limit=2):
    """Levenshtein distance with early exit above `limit`."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    if len(a) > len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        best = cur[0]
        for j, cb in enumerate(b, 1):
            v = min(prev[j] + 1, cur[j - 1] + 1,
                    prev[j - 1] + (ca != cb))
            cur.append(v)
            if v < best:
                best = v
        if best > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def _deletes(word, maxd=2):
    """All strings formed by deleting 1..maxd chars from `word`."""
    out = set()
    cur = {word}
    for _ in range(maxd):
        nxt = set()
        for w in cur:
            for i in range(len(w)):
                nxt.add(w[:i] + w[i + 1:])
        out |= nxt
        cur = nxt
    return out


def _correct(tok):
    """Spell-correct an out-of-vocabulary OCR token against the SoR
    vocabulary (SymSpell-style delete index, verified by true edit
    distance <= 2). Unambiguous only: a single candidate at the
    minimal distance, or the most frequent candidate is at least 3x
    as frequent as the runner-up — frequency is the prior for what
    an OCR error was meant to be, and the rarest candidate is
    usually a junk fragment ("dowr" -> "dow", "wate" -> "wave"),
    not the intended word ("down", "water"). An ambiguous token
    ("exting": existing/testing/setting/...) stays uncorrected
    rather than guessing a discriminating word. Returns the
    corrected word or None."""
    if _DEL_INDEX is None or len(tok) < 4:
        return None
    cands = {}
    for key in {tok} | _deletes(tok, 2):
        for w in _DEL_INDEX.get(key, ()):
            if abs(len(w) - len(tok)) > 2:
                continue
            d = _lev(tok, w)
            if d <= 2 and (w not in cands or d < cands[w]):
                cands[w] = d
    if not cands:
        return None
    dmin = min(cands.values())
    best = [w for w, d in cands.items() if d == dmin]
    if len(best) == 1:
        return best[0]
    best.sort(key=lambda w: -_DF.get(w, 0))
    if _DF.get(best[0], 0) >= 3 * max(_DF.get(best[1], 0), 1):
        return best[0]
    return None


def _segment_token(tok, vocab):
    """Split a run-together OCR token into vocabulary words. RapidOCR
    merges adjacent words when the gap is small
    ("TakingoutoldMSwindowshutter"), so one token carries six words
    and matches nothing. Dynamic programming finds the best covering:
    fewest pieces wins, ties broken by higher total word frequency
    (log df — a plain greedy longest-match fails here: "windows"
    eats the 's' and leaves "hutter" unmatched). Up to 10 pieces:
    the old 6-piece cap lost "premium" in
    "premiumsyntheticenamelpaintofapprovedbestquality" (8 pieces)
    and let enamel 16.3.1 beat 16.3.2. At most ONE piece may be a
    spell-corrected word (edit distance <= 2, unambiguous), at a
    cost of 3.5 pieces — so a fully exact cover always beats one
    leaning on a correction ("takingoutextingpan" ->
    taking+out+existing+pan), and a token with two misspelled pieces
    stays whole rather than fragmenting into guesses. As a last
    resort, ONE span of 2-8 letters may be skipped as junk (cost
    4.0, dropped from the output): a merged token whose middle word
    is too garbled to correct ("takingoutextingpan" — "exting" is
    12 ways ambiguous) still yields its good words taking+out+pan,
    while a token that is one misspelled word plus junk can never
    pass the >1-kept-pieces rule. Cost order is exact (1.0) <
    corrected (3.5) < junk (4.0) — junk costs more than the three
    exact words it might replace ("outoldms"), so a real cover
    always beats skipping — and ties are broken by fewer spans,
    then higher word frequency, so junk beats a three-fragment
    guess like "extra"+"gp"+"an" for the same span. Returns the
    pieces, or None when the token cannot be covered fully with
    words of length >= 2. Only pure-letter tokens of length >= 6
    are tried."""
    if len(tok) < 6 or tok in vocab:
        return None
    n = len(tok)
    # dp[i] = (cost, negfreq, pieces, ncorr, njunk) for tok[i:].
    dp = [None] * (n + 1)
    dp[n] = (0.0, 0.0, [], 0, 0)

    def _key(c):
        # Fewest spans first, then highest total word frequency.
        return (c[0], len(c[2]) + c[4], c[1])

    for i in range(n - 1, -1, -1):
        best = None
        for j in range(i + 2, min(n, i + 14) + 1):
            rest = dp[j]
            if rest is None or len(rest[2]) >= 10:
                continue
            sub = tok[i:j]
            if sub in vocab:
                cand = (rest[0] + 1.0,
                        rest[1] - math.log(_DF.get(sub, 1) + 1),
                        [sub] + rest[2], rest[3], rest[4])
                if best is None or _key(cand) < _key(best):
                    best = cand
            elif rest[3] == 0 and len(sub) >= 4:
                w = _correct(sub)
                if w is not None and w != sub:
                    cand = (rest[0] + 3.5,
                            rest[1] - math.log(_DF.get(w, 1) + 1),
                            [w] + rest[2], 1, rest[4])
                    if best is None or _key(cand) < _key(best):
                        best = cand
            # One junk span per token: too garbled to correct, drop it.
            if rest[4] == 0 and 2 <= j - i <= 8:
                cand = (rest[0] + 4.0, rest[1],
                        rest[2], rest[3], 1)
                if best is None or _key(cand) < _key(best):
                    best = cand
        dp[i] = best
    final = dp[0]
    if final is None or not (1 < len(final[2]) <= 10):
        return None
    return final[2]


def _add_word(out, tok):
    """Add one word token to the query set, with OCR de-merging and
    spell-correction. Embedded-layer text is already spaced, so its
    tokens are in the vocabulary and pass through whole, unaffected.
    A token that segments gets its pieces (stopwords filtered); a
    token that only corrects whole ("lowdowr" -> "lowdown") gets
    segmented again ("lowdown" -> low+down); anything else stays as
    one out-of-vocabulary token (weight 0.0) rather than guessing."""
    if _SEG_VOCAB is not None and re.fullmatch(r"[a-z]+", tok):
        if tok in _SEG_VOCAB:
            if tok not in STOPWORDS:
                out.add(tok)
            return
        if len(tok) >= 6:
            pieces = _segment_token(tok, _SEG_VOCAB)
            if pieces:
                for p in pieces:
                    if p not in STOPWORDS and len(p) >= 2:
                        out.add(p)
                return
        if len(tok) >= 4:
            w = _correct(tok)
            if w is not None:
                if w in _SEG_VOCAB:
                    if w not in STOPWORDS:
                        out.add(w)
                    return
                pieces = _segment_token(w, _SEG_VOCAB)
                if pieces:
                    for p in pieces:
                        if p not in STOPWORDS and len(p) >= 2:
                            out.add(p)
                    return
                out.add(w)
                return
    if tok not in STOPWORDS and len(tok) >= 2:
        out.add(tok)


def _process_part(out, tok):
    """Process one slash-free word token: split letter-flanked
    . / : separators, split digit-glued words, then add (with
    de-merging / spell-correction) via _add_word."""
    if not tok or tok in STOPWORDS:
        return
    # Words glued by . or : ("etc.Allcompleted", "Cement:CEM")
    # split at the separator when letters flank it; ratios
    # ("1:4") and decimals ("1.5") survive untouched (digits
    # flank them).
    for part in re.split(r"(?<=[a-z])[.:](?=[a-z])", tok):
        if not part or part in STOPWORDS:
            continue
        # A number glued to a word by OCR ("for7days",
        # "applying2coats", "0.457mm", "1nos"): keep the letter
        # bits, drop the digits. The digits are NOT recovered as
        # numbers: glued digits are boilerplate counts ("7 days",
        # "2 coats") shared across whole sibling families, and
        # at 2x weight they wash out the discriminating numbers
        # (mix ratios, grades) — recovering them flipped RCC
        # 07.1.3 to 07.1.4 and let a plaster item win the
        # patent-stone tail. Real dimensions ("0.457mm", "500")
        # are already found by _numbers on their own.
        if re.search(r"\d", part) and re.search(r"[a-z]", part):
            for bit in re.split(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])",
                                part):
                if bit and not bit[0].isdigit() \
                        and bit not in STOPWORDS and len(bit) >= 2:
                    _add_word(out, bit)
            continue
        if len(part) < 2:
            continue
        _add_word(out, part)


def _tokens(text: str):
    t = (text or "").lower()
    # Hyphens split words ("low-down" -> "low" "down") so a BoQ
    # "low-down" matches a SoR "low down". Colons survive (ratios
    # "1:2:4"), dots survive ("1.5", "sqm."), slashes survive: a
    # slash-joined phrase is kept whole AND split into its words.
    # The whole phrase is verbatim evidence — 16.8.1's
    # "surface/fair" and "brush/roller/spray" (no spaces) versus
    # 16.8.2's "surface/ fair" and "brush/ roller/ spray" is the
    # only thing telling the two water repellents apart once the
    # BoQ head says "Solvent" — while the parts are the matchable
    # words ("Pvc/Gypsum" -> "pvc" "gypsum").
    t = re.sub(r"[^\w:./]", " ", t)
    out = set()
    for tok in t.split():
        tok = tok.strip(".,;:()[]{}\"'")
        if not tok or tok in STOPWORDS:
            continue
        if "/" in tok:
            _add_word(out, tok)  # verbatim joined phrase
            for part in tok.split("/"):
                _process_part(out, part)
            continue
        _process_part(out, tok)
    return out


def _numbers(text: str):
    """Dimension/ratio tokens: 125, 12, 1:4, 1:2:4, 500, 0.457, 5mm."""
    t = (text or "").lower()
    # BoQ OCR writes ratios with a space after the colon ("1: 2:4",
    # "1 :4") — normalise before extracting, or the mix ratio never
    # matches the SoR's "1:2:4".
    t = re.sub(r"\s*:\s*", ":", t)
    # OCR splits the second number of a cable size ("4x1 0 sqmm"
    # for 4x10): rejoin it before extracting, as _cable_size does.
    t = re.sub(r"(x\d)\s+(\d)(?=\s*sq)", r"\1\2", t)
    nums = set(re.findall(r"\d+(?::\d+)+", t))  # ratios 1:4, 1:1.5:3
    nums |= set(re.findall(r"\d+(?:\.\d+)?\s*mm\b", t))
    nums |= set(re.findall(r"\b\d+(?:\.\d+)?\b", t))
    # NxM sizes ("4x10", "2x1.5", "1500x1400"): the parts are
    # numbers too. Without them a 4x10 line shares NO number with
    # its 4x10 SoR item (the "10" never appears standalone), and
    # the query's unmatched numbers (38 mm pipe dia vs the SoR's
    # 40 mm) drag the cosine below threshold — while a pipe item
    # sharing "1.9" wins (UCEP p5-14(b) matched PVC PIPE 1.25.4).
    for _a, _b in re.findall(r"(\d+)\s*x\s*(\d+(?:\.\d+)?)", t):
        nums.add(_a)
        nums.add(_b)
    return {re.sub(r"\s+", "", n) for n in nums}


def _units_compatible(boq_unit: str, sor_unit: str) -> bool:
    if not boq_unit or not sor_unit:
        return True  # unknown unit: let the score decide, never block
    if boq_unit == sor_unit:
        return True
    if {boq_unit, sor_unit} <= _PIECE_UNITS:
        return True
    return convert_price(1.0, sor_unit, boq_unit) is not None


# PWD SoR zone columns (sor_rates.json keys) and their display labels.
# Zone 1 Dhaka/Mymensingh, Zone 2 Chattogram/Sylhet,
# Zone 3 Khulna/Barisal/Gopalganj, Zone 4 Rajshahi/Rangpur.
ZONE_LABELS = {
    "dhaka": "Dhaka/Mymensingh",
    "chattogram": "Chattogram/Sylhet",
    "khulna_barisal": "Khulna/Barisal/Gopalganj",
    "rajshahi_rangpur": "Rajshahi/Rangpur",
}

ZONE_ALIASES = {
    "dhaka": "dhaka",
    "mymensingh": "dhaka",
    "zone1": "dhaka",
    "zone 1": "dhaka",
    "chattogram": "chattogram",
    "chittagong": "chattogram",
    "sylhet": "chattogram",
    "zone2": "chattogram",
    "zone 2": "chattogram",
    "khulna": "khulna_barisal",
    "barisal": "khulna_barisal",
    "barishal": "khulna_barisal",
    "gopalganj": "khulna_barisal",
    "khulna_barisal": "khulna_barisal",
    "zone3": "khulna_barisal",
    "zone 3": "khulna_barisal",
    "rajshahi": "rajshahi_rangpur",
    "rangpur": "rajshahi_rangpur",
    "rajshahi_rangpur": "rajshahi_rangpur",
    "zone4": "rajshahi_rangpur",
    "zone 4": "rajshahi_rangpur",
}

_REBAR_FASTENER_NOISE = ("nut", "washer", "bolt", "sag rod", "sleeve", "coupler", "hook", "clip")
_REBAR_QUERY_MARKERS = ("deformed bar", "ms rod", "m.s. rod", "reinforcement", "rebar", "500w", "400w", "grade 60", "ribbed bar")


_CAT_CACHE = {}


_CABLE_RE = re.compile(r"(\d+)\s*[x\u00d7]\s*(\d+(?:\.\d+)?)")
_CABLE_KW_RE = re.compile(r"\bcable\b|\bbya\b|\bnyy\b|\bwire\b|"
                          r"\bconductor\b", re.IGNORECASE)


_STD_SQMM = (1.0, 1.5, 2.5, 4.0, 6.0, 10.0, 16.0, 25.0, 35.0,
              50.0, 70.0, 95.0, 120.0, 150.0, 185.0, 240.0, 300.0,
              400.0, 500.0, 630.0)


def _cable_size(text: str):
    """(cores, sqmm) of the FIRST NxM cable size in the text, or None.

    BoQ/E-M notation is cores x sqmm ("1C-4x10 sqmm", "2x1.5 sqmm").
    OCR sometimes splits the second number ("4x1 0 sqmm" for 4x10):
    a lone digit after "xN" that is followed by "sqmm" is rejoined.
    Only the first size is used — a line's ECC wire ("4 sqmm") has
    no x and never counts as the main cable.
    """
    t = (text or "").lower()
    t = re.sub(r"(x\d)\s+(\d)(?=\s*sq)", r"\1\2", t)
    m = _CABLE_RE.search(t)
    if not m:
        return None
    try:
        cores = int(m.group(1))
        sqmm = float(m.group(2))
        # Cable cross-sections come in standard IEC sizes;
        # a non-standard value is OCR noise, not a real
        # size ("4x4.5" in UCEP p5-14(a), where the same
        # line also says "4x4.0" — the true size is 4).
        # Snap to the nearest standard size so the guard
        # compares real sizes, not OCR artefacts.
        sqmm = min(_STD_SQMM, key=lambda v: abs(v - sqmm))
        return (cores, sqmm)
    except ValueError:
        return None


def _breaker_type(text: str):
    """'mcb' or 'mccb' for a breaker line, or None.

    MCB (miniature circuit breaker) and MCCB (molded-case circuit
    breaker) are different items at ~2x different rates — but pass-2
    parent words let an MCCB's parent ("triple-pole molded case
    circuit breaker ... thermal over-current ... electromagnetic
    short circuit release") match an MCB line word-for-word, and the
    true MCB item's parent is just "TPMCBs accepted / approved".
    UCEP p4-9 (TP MCB, true 4.5.1.1 at 4,142) matched MCCB 4.6.1
    (7,673) before this guard. Signals: 'mccb'/'molded' -> mccb,
    'mcb'/'miniature' -> mcb ('mcb' is NOT a substring of 'mccb',
    so the two never collide; a text naming both is ambiguous and
    yields None — no guard — rather than a guess).
    """
    t = (text or "").lower()
    sigs = set()
    if "mccb" in t or "molded" in t:
        sigs.add("mccb")
    if "mcb" in t or "miniature" in t:
        sigs.add("mcb")
    if len(sigs) == 1:
        return sigs.pop()
    return None


_POLE_PHRASE = re.compile(
    r"\b(single|double|triple|four|quadruple)[ -]?pole\b")
_POLE_TOKEN = re.compile(r"^(sp|dp|tp|4p)(mcb|mccb)s?$")


def _pole_count(text: str):
    """'SP' / 'DP' / 'TP' / '4P' for a breaker/board line, or None.

    Pole count is a config like cable size: a DP MCB must never be
    priced as an SP MCB (UCEP p4-10 has NO DP rate anywhere — the
    nearest SP analogue 4.4.1.2 at 991 would read +21% REVIEW, but
    a true DP rate is higher than the SP analogue, so matching it
    would be a false verdict). Signals: 'single/double/triple/four
    pole' phrases, or SP/DP/TP/4P-prefixed breaker tokens ('spmcb',
    'dpmcb', 'tpmccb'). A text naming two counts (an SDB with a DP
    incomer and SP outgoing) is ambiguous and yields None.
    """
    t = (text or "").lower()
    sigs = set()
    for w in _POLE_PHRASE.findall(t):
        sigs.add({"single": "SP", "double": "DP", "triple": "TP",
                  "four": "4P", "quadruple": "4P"}[w])
    for tok in re.findall(r"[a-z0-9]+", t):
        m = _POLE_TOKEN.match(tok)
        if m:
            sigs.add(m.group(1).upper())
    if len(sigs) == 1:
        return sigs.pop()
    return None


# Paint/finish type, in the same priority order as the normalizer's
# _paint_attrs (emulsion, enamel, distemper, epoxy, weather-coat,
# plastic), then the other chapter-16 finishes. First hit wins, so a
# text naming two finishes takes the earlier one — deterministic, and
# consistent with the normalizer rather than a second opinion.
_PAINT_TYPE_PATTERNS = [
    ("emulsion", [r"\bemulsion\b"]),
    ("enamel", [r"\benamel\b"]),
    ("distemper", [r"\bdistemper\b"]),
    ("epoxy", [r"\bepoxy\b"]),
    ("weather-coat", [r"weather\s*coat"]),
    ("plastic", [r"plastic\s*(paint|finish)"]),
    ("lacquer", [r"\blacquer\b"]),
    ("french-polish", [r"french\s*polish"]),
    ("duco", [r"\bduco\b"]),
    ("varnish", [r"\bvarnish\w*\b"]),
    ("whitewash", [r"white\s*wash"]),
    ("colourwash", [r"colou?r\s*wash"]),
    ("textured", [r"\btextured\b"]),
    ("design", [r"\bdesign\s*paint\b"]),
    ("chlorinated-rubber", [r"chlorinated\s*rubber"]),
    ("water-repellent", [r"water\s*repellent"]),
]


def _paint_type(text: str):
    """Finish type of a paint line, or None.

    PW-1 sl 24 (OVERNIGHT-REPORT §5/§9): an enamel-painting line
    matched lacquer polish 16.16 (fair ৳2,203/sqm, FLAG_UNDER −91.7%,
    false — it polluted the PW-1 totals by −৳75,669) because 16.16's
    own description shares the line's tail phrase ("surface cleaning
    ... smoothening, finishing and polishing with sand paper") and
    out-scores the true enamel items 16.3.1/16.3.2 (0.47 vs 0.40)
    on cosine. The BoQ line names no paint type at all — its Part-A
    copy dropped "synthetic enamel paint" (the Part-B copy keeps it)
    — but it carries the enamel family's fingerprint phrase, "high
    water resistance, high bondibility, flexibility", which the SoR
    uses only for the enamel family (16.3.1/16.3.2, 16.15, 10.26)
    and the epoxy compound (16.14, which names "epoxy" and so takes
    the epoxy type above). So the fingerprint is a last-resort
    enamel signal, and only when a painting marker (paint/painting,
    thinner, coats) is also present — a waterproofing line can share
    the water-resistance words without being a paint line.
    """
    t = (text or "").lower()
    for typ, pats in _PAINT_TYPE_PATTERNS:
        for pat in pats:
            if re.search(pat, t):
                return typ
    if ("bondibil" in t and "water resist" in t
            and re.search(r"\bpaint(ing|ed)?\b|\bthinner\b|\bcoats?\b", t)):
        return "enamel"
    return None


_PAINT_JOB_NOUNS = (
    "door", "window", "grill", "supplying", "fitting", "fixing",
    "manufacturing", "dismantling", "taking", "removing", "aluminium",
    "aluminum", "steel", "concrete", "brick", "earth", "excavat",
    "pipe", "cable", "board", "fan", "switch", "tile", "floor",
)


def _is_paint_job(text: str) -> bool:
    """True only when painting IS the work, not a finishing mention.

    Paint is a finish on many non-paint items — "MS door ... including
    ... enamel painting as per requirements", "window grills ...
    and enamel paint" — and a paint-type guard on those lines would
    reject their true (door/grill) SoR items. So the guard fires only
    when the first paint signal (a type word, "paint"/"painting", or
    the enamel fingerprint) appears BEFORE any other work noun: the
    line starts with the painting job ("24 Painting to door and
    window frames...", "Premium synthetic enamel paint..."), not with
    the thing being painted. Guard-off is always the status quo, so
    an uncertain line simply keeps its old match.
    """
    t = (text or "").lower()
    sig_pos = None
    for _typ, pats in _PAINT_TYPE_PATTERNS:
        for pat in pats:
            m = re.search(pat, t)
            if m:
                sig_pos = m.start() if sig_pos is None else min(
                    sig_pos, m.start())
    for pat in (r"\bpaint(ing|ed)?\b", r"\bthinner\b", r"\bcoats?\b",
                r"bondibil"):
        m = re.search(pat, t)
        if m:
            sig_pos = m.start() if sig_pos is None else min(
                sig_pos, m.start())
    if sig_pos is None:
        return False
    prefix = t[:sig_pos]
    return not any(w in prefix for w in _PAINT_JOB_NOUNS)


def _build_catalogue(path: str, name: str) -> dict:
    """Build one catalogue (records + IDF + vocab) without touching
    the module globals except through _activate. Record tokenisation
    runs with a neutral (None) vocabulary — exactly as the original
    first load did — so record tokens are never segmented or
    spell-corrected against a stale catalogue's vocabulary.
    """
    global _SEG_VOCAB, _DEL_INDEX, _DF
    saved = (_SEG_VOCAB, _DEL_INDEX, _DF)
    try:
        _SEG_VOCAB = None
        _DEL_INDEX = None
        _DF = {}
        with open(path, encoding="utf-8") as f:
            records = json.load(f)
        for it in records:
            it["_toks"] = _tokens(it.get("description") or "")
            # CYCLE 4: the record carries the immediate parent as
            # `context` and the ancestors above it as `grandparent`
            # (E/M v3 extraction). Pass 2 scores BOTH (the spec of a
            # one-line stub often lives in the grandparent: 21.1
            # "Ceiling fan" for 21.1.1.2), but the DOCUMENT FREQUENCY
            # must not count grandparent boilerplate once per child:
            # v2 joined grandparent into `context` and the IDF of
            # cable words fell so far (pvc 2.58 -> 1.68) that p5-14(b)'s
            # rescue died at the max_idf >= 2.5 gate (2.75 -> 2.34).
            # So DF counts own + PARENT tokens per item (exactly as
            # before v2) and grandparent tokens ONCE per distinct
            # grandparent text (below). `full` keeps the grandparent
            # for the hard-config guards (breaker type, cable size).
            it["_parent_toks"] = _tokens(it.get("context") or "")
            it["_ctx_toks"] = _tokens(
                (it.get("context") or "") + " "
                + (it.get("grandparent") or ""))
            full = (it.get("grandparent") or "") + " " \
                + (it.get("context") or "") + " " \
                + (it.get("description") or "")
            it["_nums"] = _numbers(full)
            it["_demolish"] = _is_demolish(full)
            it["_grade"] = _grade(full)
            it["_ratios"] = _ratios(it["_nums"])
            # Cable size from the FULL text (parent + own): the
            # size of 1.18.2.12.1 (4x25 in kutcha ground) lives in
            # its parent, not in its own one-line description.
            it["_cable_size"] = _cable_size(full)
            it["_breaker_type"] = _breaker_type(full)
            it["_pole_count"] = _pole_count(full)
            # Paint type from the OWN description first: a chapter-16
            # item's context is often a different finish ("Wood
            # varnishing..." heads 16.11 distemper, 16.12 whitewash,
            # 16.14 epoxy, 16.15 duco and 16.16 lacquer alike), so the
            # full text would mis-type them all as varnish. Fall back
            # to the full text only for one-line stubs ("Yacht").
            it["_paint_type"] = (_paint_type(it.get("description") or "")
                                or _paint_type(full))
            it["_added_rate"] = bool(_ADDED_RATE_RE.search(
                it.get("description") or ""))
        n = max(len(records), 1)
        df = {}
        for it in records:
            for tok in it["_toks"] | it["_parent_toks"] | it["_nums"]:
                df[tok] = df.get(tok, 0) + 1
        # Grandparent words get a DF of (distinct grandparent texts
        # containing them): a word like 'ceiling' (grandparent 21.1
        # only) stays highly distinctive, while section boilerplate
        # shared by many grandparents stays common. Records without a
        # `grandparent` field (civil catalogue) contribute nothing here.
        _seen_gp = set()
        for it in records:
            gp = (it.get("grandparent") or "").strip()
            if not gp or gp in _seen_gp:
                continue
            _seen_gp.add(gp)
            for tok in _tokens(gp):
                df[tok] = df.get(tok, 0) + 1
        idf = {tok: math.log(n / max(c, 1)) for tok, c in df.items()}
        del_index = {}
        for w in idf:
            if len(w) > 16:
                continue
            for d in _deletes(w, 2):
                del_index.setdefault(d, []).append(w)
        return {"name": name, "path": path, "records": records,
                "idf": idf, "df": df, "del_index": del_index,
                "seg_vocab": set(idf) | STOPWORDS,
                "max_idf": math.log(n) + 1.0}
    finally:
        _SEG_VOCAB, _DEL_INDEX, _DF = saved


def _activate(cat: dict) -> None:
    """Make `cat` the current catalogue (module globals)."""
    global _SOR, _SOR_PATH, _IDF, _DF, _DEL_INDEX, _SEG_VOCAB, _MAX_IDF
    _SOR = cat["records"]
    _SOR_PATH = cat["path"]
    _IDF = cat["idf"]
    _DF = cat["df"]
    _DEL_INDEX = cat["del_index"]
    _SEG_VOCAB = cat["seg_vocab"]
    _MAX_IDF = cat["max_idf"]


def _catalogue_name(path: str) -> str:
    base = os.path.basename(path or "")
    if base == "sor_rates.json":
        return "civil"
    if base == "electrical_rates.json":
        return "em"
    return os.path.splitext(base)[0] or "sor"


def load_catalogues(paths) -> list:
    """Load each path once (cached) and return the catalogue dicts."""
    cats = []
    for path in paths:
        if path not in _CAT_CACHE:
            _CAT_CACHE[path] = _build_catalogue(
                path, _catalogue_name(path))
        cats.append(_CAT_CACHE[path])
    return cats


def _default_catalogue_paths(sor_path=None):
    """Default catalogue set: the civil SoR, plus the E/M SoR when
    its file sits next to this module. An explicit sor_path (str or
    list) overrides the default — a single explicit path means a
    single catalogue, as before."""
    here = os.path.dirname(os.path.abspath(__file__))
    if sor_path is None:
        paths = [os.path.join(here, "sor_rates.json")]
        em = os.path.join(here, "electrical_rates.json")
        if os.path.exists(em):
            paths.append(em)
        return paths
    if isinstance(sor_path, (list, tuple)):
        return list(sor_path)
    return [sor_path]


def load_sor(path: str = None):
    """Back-compat single-catalogue load: returns the records of the
    (first) catalogue, activating it as the current catalogue."""
    paths = _default_catalogue_paths(path)
    cats = load_catalogues(paths[:1])
    _activate(cats[0])
    return cats[0]["records"]


# Work-type guard: a taking-out / dismantling / removing line must
# only match a SoR item that is itself dismantling — never a
# supply-and-fix item (a "taking out old MS window" matched a
# "collapsible gate" before this guard existed).
_DEMOLISH_RE = re.compile(
    r"dismantl|taking out|take out|remov|demolish|picking[\s-]?up|"
    r"pulling down|breaking up", re.IGNORECASE)


# Added-rate guard (query-fix 2026-12-06): an SoR item whose OWN
# description is an "added rate" is a surcharge on top of a base
# rate — e.g. 08.2 M.S. fabrication ৳0.69/kg "Added rate ... in
# additional floor above ground floor". A plain supply line matched
# it on shared words alone (rebar "ribbed or deformed bar" +
# "BDS ISO 6935-2:2016"), while the true 08.1.3 (৳122/kg) lost.
# Flagged on the OWN description only: the parent `context` of a
# normal item often names an added-rate sibling (25.8 lawn grass
# sits under 25.7), and flagging on context would wrongly reject
# those. A flagged item may still match when the BoQ line itself
# states the same condition (additional floor / depth / lead ...).
_ADDED_RATE_RE = re.compile(
    r"added\s+rate|additional\s+rate|extra\s+(over|rate)|"
    r"\badd(?:ed)?\s+for\b", re.IGNORECASE)
_ADDED_RATE_CONDITION_RE = re.compile(
    r"additional\s+(?:\S+\s+){0,3}?(?:floor|depth|lead|height)|"
    r"above\s+(?:the\s+)?ground\s+floor|"
    r"extra\s+floor|addl\.?\s*floor", re.IGNORECASE)


def _mentions_added_rate_condition(text: str) -> bool:
    """True when the BoQ line itself states an added-rate condition
    (additional floor / depth / lead / height ...). The noun may sit
    up to 3 words after "additional" ("additional 0.5 meter depth").
    English only for now; Bengali condition words are a follow-up."""
    return bool(_ADDED_RATE_CONDITION_RE.search(text or ""))


def _is_demolish(text: str) -> bool:
    # Two independent signals, OR-ed. (1) Substring regex on the raw
    # text: robust to OCR misspellings ("removilg" still contains
    # "remov"; "1Taking out" still contains "taking out"). (2) Token
    # check: robust to OCR run-together words ("Takingoutold" has no
    # "taking out" substring, but its tokens include taking+out).
    # "Removing centering-shuttering / formwork" is formwork
    # stripping inside a supply-and-fix spec, NOT demolition — it is
    # excluded from both signals, or every RCC item looks like a
    # dismantling item and the work-type guard rejects its true SoR
    # match. ("Removing all chalked and scaled materials" is surface
    # preparation in a paint spec, not demolition either — but the
    # OCR text of the emulsion line drops that clause while the SoR
    # item keeps it, so the two sides disagreed and the guard
    # rejected the true 16.2.1 match. It is stripped the same way,
    # from BOTH sides, so the guard compares work type, not OCR
    # luck.) The patterns tolerate missing spaces (\s*), a
    # misspelled "removing" (remov\w*: "removilg" in the embedded
    # layer itself), and a truncated "materials"
    # (material\w*: OCR reads it as "materialallcomple"): a strip
    # that only matches clean SoR spelling strips one side and not
    # the other, and the guard then rejects the true match — which
    # is what killed enamel 10.26. The token check runs on the
    # STRIPPED text, or the "removing" token from the stripped
    # phrase still fires it.
    # "Breaking capacity" (6-KA / 10 KA) is a breaker SPEC, not
    # demolition, and "breaking (of) chips" is concrete-aggregate
    # preparation, not demolition (round 3 strips it too): every
    # MCB/MCCB/SDB line carries "minimum breaking
    # capacity", and the token signal "breaking" flagged all of
    # them demolish=True — so the work-type guard rejected their true
    # SoR matches (UCEP p4-11 TP MCCB, p2-3 SDB) while letting a
    # wrong one through (p2-3 matched 8-way SPDB 4.2.2, whose own
    # text happens to mention breaking capacity too). Stripped the
    # same way as formwork-stripping, from BOTH sides: "breaking
    # up" (real demolition) still fires the regex, and "breaking
    # down" still fires the token signal. Tolerates the OCR variant
    # "breaking:apacity" (colon for the dropped 'c').
    t = re.sub(
        r"remov\w*\s*centering[-\s]?shuttering|remov\w*\s*shuttering|"
        r"remov\w*\s*formwork|"
        r"remov\w*\s*all\s*chalked(?:\s*and\s*scaled)?\s*material\w*|"
        r"break\w*\s*[:\-]?\s*c?apacit\w*|"
        r"break\w*\s+(of\s+)?chips?",
        "", (text or "").lower())
    if _DEMOLISH_RE.search(t):
        return True
    toks = _tokens(t)
    signals = {"dismantling", "demolish", "picking", "pulling",
               "breaking", "removing"}
    if "taking" in toks and "out" in toks:
        signals.add("taking")
    found = signals & toks
    if not found:
        return False
    if found == {"removing"} and toks & {"shuttering", "formwork",
                                         "centering"}:
        return False
    return True


def _grade(text: str):
    """Config grade number: 'Grade 500', 'B500DWR' -> '500'."""
    m = re.search(r"grade\s*(\d+)", (text or "").lower())
    if m:
        return m.group(1)
    m = re.search(r"\bb(\d+)dwr\b", (text or "").lower())
    if m:
        return m.group(1)
    return None


def _ratios(nums):
    """Mix ratios only: small parts (1:2:4, 1:4, 1:1.5:3). A standard
    reference like BDS 1879:2014 is NOT a mix ratio and must never
    disqualify a candidate."""
    out = set()
    for n in nums:
        if not re.match(r"^\d+:\d+", n):
            continue
        parts = n.split(":")
        if len(parts) not in (2, 3):
            continue
        try:
            if all(float(p) <= 10 for p in parts):
                out.add(n)
        except ValueError:
            continue
    return out


def _vec(word_tokens, num_tokens):
    """IDF-weighted vector. Numbers count double — a mix ratio
    ("1:2:4"), a grade ("500") or a thickness ("125 mm") is the
    config that separates one SoR item from its neighbour. Parent
    (context) words are NOT in the vector: the parent text is chapter
    boilerplate that let a 125 mm wall brickwork match a 125 mm brick
    pavement. Context words are used only as a tie-breaker (sliding
    vs fixed window) and for the work-type gate."""
    v = {}
    for t in word_tokens:
        v[t] = _IDF.get(t, 0.0)
    for n in num_tokens:
        v[n] = 2.0 * _IDF.get(n, 0.0)
    return v


def _vec2(word_tokens, ctx_tokens, num_tokens):
    """Pass-2 candidate vector: own-description words at full IDF,
    PARENT (context) words at HALF IDF, numbers at double IDF (as in
    _vec). Parent words are the section spec — the SDB's own
    description is one line ("3-way") while its parent carries the
    whole "SUB DISTRIBUTION BOARD ... 250V ... bus-bar" spec — but
    they are boilerplate-adjacent (the cable-manufacturer certificate
    text is a parent too), so they score half. Used ONLY in pass 2,
    when pass 1 found nothing anywhere (see _candidates_for_catalogue)."""
    v = {}
    for t in word_tokens:
        v[t] = _IDF.get(t, 0.0)
    for t in ctx_tokens:
        if t not in v:
            v[t] = 0.5 * _IDF.get(t, 0.0)
    for n in num_tokens:
        v[n] = 2.0 * _IDF.get(n, 0.0)
    return v


def _cosine(a, b):
    keys = a.keys() & b.keys()
    dot = sum(a[k] * b[k] for k in keys)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _candidates_for_catalogue(cat, description, unit_column, zone,
                              min_cosine):
    """Candidates from ONE catalogue. Activates the catalogue (its own
    IDF/vocabulary), then runs the standard scoring loop — the same
    gates as the single-catalogue matcher, so a civil line scores
    exactly as it did before the E/M catalogue existed."""
    _activate(cat)
    boq_unit = detect_unit(description, unit_column)
    q_toks = _tokens(description)
    q_nums = _numbers(description)
    q_vec = _vec(q_toks, q_nums)
    q_demolish = _is_demolish(description)
    q_ratios = _ratios(q_nums)
    q_grade = _grade(description)
    # Cable size is a hard config like grade/ratio — but only
    # for cable-like queries (see the guard in the loop).
    q_cable = (_cable_size(description)
               if _CABLE_KW_RE.search(description or "") else None)
    q_breaker = _breaker_type(description)
    q_pole = _pole_count(description)
    # Paint-type guard, only when painting is the work itself
    # (see _is_paint_job): a finishing mention of enamel paint on a
    # door/grill line must not reject the door/grill item.
    q_paint = (_paint_type(description)
               if _is_paint_job(description) else None)
    q_added_ok = _mentions_added_rate_condition(description)
    # The BoQ line's five most distinctive (highest-IDF) words.
    # A candidate that shares none of them is matching on generic
    # spec words or dimensions, not on what the item is. Words absent
    # from the SoR corpus rank 0.0 here: the embedded OCR layer is so
    # noisy that OOV tokens are mostly garbage ("mirrimum", "cha",
    # "i:1cluding"), and ranking them top would crowd every real
    # word out of the top five.
    # CYCLE 4 (determinism fix): the sort key MUST break IDF ties
    # alphabetically. `q_toks` is a set, so ties used to keep set
    # iteration order — which is hash-randomised per process — and a
    # marginal line (PW-1 sl 16 painting, 16.3.2, score 0.314) matched
    # in 2 of 6 identical runs and missed in 4, purely on which tied
    # words made the top-5 cut. Same fix on the two shared-words
    # sorts below (evidence only, but the same flakiness).
    q_top_words = {t for t, _ in sorted(
        ((t, _IDF.get(t, 0.0)) for t in q_toks
         if not re.fullmatch(r"\d+(?:\.\d+)?", t)),
        key=lambda p: (-p[1], p[0]))[:5]}
    cands = []
    rescue = []
    pass2_cands = []
    # Pass 1 scores the candidate on its OWN description words only
    # (round 1 deliberately excluded parent words from cosine: the
    # parent text is chapter boilerplate that let emulsion paint
    # match wood varnishing). Pass 2 — run ONLY when pass 1 found
    # nothing — scores own + parent words (parent at half weight):
    # some SoR items are one-line stubs ("3-way", '16"') whose whole
    # spec lives in the parent. Pass 2 rescues UCEP p2-3 (SDB,
    # parent IS the spec, cosine 0.13 -> 0.35), p4-8(a) (exhaust fan
    # 16", 0.21 -> 0.76) and p4-11 (TP MCCB, 0.27 -> 0.62). It cannot
    # rescue lines whose spec is in a GRANDPARENT or section header
    # the extractor never recorded (p3-4(a), p4-9, p5-13(a)) — those
    # need the extractor's two-level context, not a matcher change.
    for _pass2 in (False, True):
        if cands:
            break
        for it in cat["records"]:
            if not _units_compatible(boq_unit, it.get("unit")):
                continue
            it_text = (it.get("context") or "") + " " \
                + (it.get("description") or "")
            if q_demolish != it.get("_demolish", _is_demolish(it_text)):
                continue
            # Hard config rules: a different mix ratio or a different
            # grade is a different item, not a near miss.
            if q_ratios:
                it_ratios = it.get("_ratios", _ratios(it["_nums"]))
                if it_ratios and not (q_ratios & it_ratios):
                    continue
            if q_grade:
                it_grade = it.get("_grade", _grade(it_text))
                if it_grade and it_grade != q_grade:
                    continue
            # Cable-size rule: cores x sqmm is the config of a cable.
            # A 4x4 NYY must never stand in for a 4x10 BYA (UCEP
            # p5-14(b) matched 1.17.1.2 4x4 for a 4x10 line). Only
            # applies when the query is cable-like, so door/window
            # dimensions ("1500x1400") never trigger it.
            # A cable line's fair rate must come from a cable item:
            # without the presence requirement, p5-14(b) (1C-4x10 BYA
            # cable through a PVC pipe) matched PVC PIPE item 1.25.4
            # (95/metre) on the pipe spec in its tail and flipped the
            # verdict to FLAG_OVERPRICED. The pipe is the conduit, not
            # the item.
            if q_cable:
                it_cable = it.get("_cable_size")
                if it_cable is None or it_cable != q_cable:
                    continue
            # Breaker-type rule: an MCB line's fair rate must come
            # from an MCB item, an MCCB line's from an MCCB item.
            # Same shape as the cable rule (presence + equality).
            if q_breaker:
                it_breaker = it.get("_breaker_type")
                if it_breaker is None or it_breaker != q_breaker:
                    continue
            # Pole-count rule: a DP breaker must never be priced
            # as an SP breaker (UCEP p4-10). Equality only when
            # both sides state a count — a cable or board item
            # with no pole count is never rejected by this guard.
            if q_pole:
                it_pole = it.get("_pole_count")
                if it_pole is not None and it_pole != q_pole:
                    continue
            # Paint-type rule: an enamel-painting line's fair rate
            # must come from an enamel item, never from lacquer
            # polish (PW-1 sl 24: 16.16 at ৳2,203 out-scored the
            # true 16.3.2 at ৳245 on a shared tail phrase). Same
            # shape as the breaker rule (presence + equality): a
            # candidate whose finish type is unknown is rejected
            # too, so a varnish/polish stub cannot stand in for a
            # named paint. Only fires for paint jobs (_is_paint_job).
            if q_paint:
                it_paint = it.get("_paint_type")
                if it_paint is None:
                    it_paint = _paint_type(
                        (it.get("description") or "")
                        or ((it.get("context") or "") + " "
                            + (it.get("description") or "")))
                if it_paint is None or it_paint != q_paint:
                    continue
            # Added-rate guard: a flagged SoR item is a surcharge,
            # not a base rate — reject it unless the BoQ line states
            # the same condition (see _mentions_added_rate_condition).
            if it.get("_added_rate") and not q_added_ok:
                continue
            own_shared = q_toks & it["_toks"]
            ctx_shared = q_toks & it["_ctx_toks"]
            num_shared = q_nums & it["_nums"]
            # Gate on words the item itself OR its parent carries (a
            # commode set's "low-down" lives in the parent 26.08 text),
            # AND at least one of them must be distinctive (IDF >= 2.5):
            # a match on "thick" alone (IDF 1.56) is how a board partition
            # matched a marble stone. The one-word path needs a VERY
            # distinctive word (IDF >= 4.5) plus a shared number: one
            # ordinary word ("board", IDF 3.49) plus a stray dimension is
            # how a piano switch board matched a gypsum board.
            shared_words = own_shared | ctx_shared
            # A bare number must never count as a "distinctive word":
            # ".70 mm sheet" (0.70 mm) shares the number token "70" with
            # a 70 mm block, and IDF("70") is 4.27 — so a bare number
            # passed the distinctiveness test and matched an MS door to
            # a concrete block. Numbers are scored separately (x2 in the
            # vector); the gate's distinctiveness test uses words only.
            word_shared = [t for t in shared_words
                           if not re.fullmatch(r"\d+(?:\.\d+)?", t)]
            max_idf = max((_IDF.get(t, 0.0) for t in word_shared),
                          default=0.0)
            # The candidate must share at least one of the BoQ line's
            # five most distinctive words.
            if not (set(word_shared) & q_top_words):
                continue
            # Coverage: the candidate must share at least a quarter of
            # the BoQ line's words. A PVC door frame shares
            # "pvc/thickness/mm" with a 25 sqmm NYY cable line (the pipe
            # the cable runs through) — 3 of 20 words — yet scores
            # cosine 0.61 because its own vector is tiny. Real matches
            # share 30-100% of the line's words; the weakest genuine
            # match here (double-bubble insulation) shares 30%.
            if len(word_shared) / max(len(q_toks), 1) < 0.25:
                continue
            if len(shared_words) >= 2:
                if max_idf < 2.5:
                    continue
            elif len(shared_words) >= 1 and len(num_shared) >= 1:
                if max_idf < 4.5:
                    continue
            else:
                continue
            # Guard against structural rebar/MS-rod matching small fasteners (e.g. "Nut with washer for 12 mm dia sag rod")
            q_low = (description or "").lower()
            if any(rk in q_low for rk in _REBAR_QUERY_MARKERS):
                it_desc_low = ((it.get("description") or "") + " " + (it.get("context") or "")).lower()
                if any(fn in it_desc_low and fn not in q_low for fn in _REBAR_FASTENER_NOISE):
                    continue
            rate = it.get(zone)
            if rate is None:
                continue
            fair = rate
            # "nos" and "each" are the same per-piece unit — no
            # conversion; convert_price() has no factor for them and
            # would wrongly return None.
            if boq_unit and it.get("unit") and boq_unit != it.get("unit") \
                    and not {boq_unit, it["unit"]} <= _PIECE_UNITS:
                fair = convert_price(rate, it["unit"], boq_unit)
                if fair is None:
                    continue
            c_vec = (_vec2(it["_toks"], it["_ctx_toks"], it["_nums"])
                     if _pass2 else _vec(it["_toks"], it["_nums"]))
            score = _cosine(q_vec, c_vec)
            if score < min_cosine:
                # Config-anchored rescue: a candidate that passed every
                # gate (work type, grade/ratio/cable-size config, top
                # words, coverage) but scores below min_cosine because
                # unmatched dimension numbers dominate the cosine — the
                # BoQ's pipe dia/wall (38 mm / 1.9 mm) vs the SoR 4x10
                # item's (40 mm / 2.2 mm) drags p5-14(b)'s true match to
                # 0.21 while a pipe item sharing "1.9" scores 0.43.
                # Kept only as a fallback (used when NO candidate passes
                # in any catalogue) and only with high word coverage,
                # so it can never displace a good match or invent one
                # from a thin overlap.
                if (not _pass2 and score >= 0.15
                        and (q_cable or q_grade or q_ratios)
                        and len(word_shared) / max(len(q_toks), 1) >= 0.5):
                    rescue.append((score, it, fair, sorted(
                        shared_words | num_shared,
                        key=lambda t: (-_IDF.get(t, 0.0), t))[:6],
                        len(own_shared), cat,
                        len(word_shared) / max(len(q_toks), 1)))
                continue
            _cand = (score, it, fair,
                       sorted(shared_words | num_shared,
                              key=lambda t: (-_IDF.get(t, 0.0), t))[:6],
                       len(own_shared), cat)
            if _pass2:
                pass2_cands.append(_cand)
            else:
                cands.append(_cand)
    return cands, rescue, pass2_cands


def match_sor(description: str, unit_column: str = None,
              zone: str = "dhaka", sor_path: str = None,
              min_cosine: float = 0.30):
    """
    Best SoR match for a BoQ line, or None.

    Multi-catalogue: by default the civil SoR and (when its file sits
    next to this module) the E/M SoR are BOTH searched, each with its
    OWN IDF/vocabulary. Per-source IDF is deliberate: concatenating
    the catalogues re-weights IDF and flipped a civil line in
    testing (p7-1 taking-out MS window shutter: OK -> REVIEW, civil
    32.111 -> 32.118). With per-source IDF a civil line scores
    exactly as it did with the civil catalogue alone; an E/M item
    wins only by out-scoring it. An explicit sor_path (str or list)
    overrides the default set; a single explicit path means a single
    catalogue, as before.

    Scoring is IDF-weighted COSINE similarity between the BoQ line
    and the SoR item. The candidate vector is its OWN description
    words + its OWN and PARENT numbers (mix ratios and dimensions
    live in the parent — e.g. "1:2:4" for RCC group 07.2 — but
    parent WORDS are excluded: the parent text is chapter boilerplate
    that let emulsion paint match wood varnishing, and let a 125 mm
    wall brickwork match a 125 mm brick pavement). The query vector
    is the BoQ description's words + numbers. A match needs
    min_cosine AND at least two shared words with the item or its
    parent (or one shared word plus a shared number), AND the work
    type must agree (a dismantling line never matches a
    supply-and-fix item). Four hard config rules: a mix-ratio
    mismatch (1:2:4 vs 1:1.25:2.5), a grade mismatch (500 vs 300),
    a cable-size mismatch (4x4 vs 4x10), or a paint-type mismatch
    (an enamel-painting line never takes a lacquer-polish rate —
    PW-1 sl 24) disqualifies a candidate outright — the config is
    the identity of the item. The paint rule fires only when
    painting is the line's own work, not a finishing mention on a
    door/grill line. The candidate
    must also share at least one of the BoQ line's five most
    distinctive words: without that, a cable line matches a PVC door
    frame on "pvc/thickness/2.5mm" (the pipe the cable runs through)
    instead of on the cable itself. The fair rate is the SoR zone
    rate converted to the BoQ unit.
    """
    zone = ZONE_ALIASES.get((zone or "dhaka").strip().lower(), (zone or "dhaka").strip().lower())
    paths = _default_catalogue_paths(sor_path)
    cats = load_catalogues(paths)
    cands = []
    rescue = []
    pass2 = []
    for cat in cats:
        c, r, p2 = _candidates_for_catalogue(
            cat, description, unit_column, zone, min_cosine)
        cands.extend(c)
        rescue.extend(r)
        pass2.extend(p2)
    rescued = False
    match_kind = "pass1"
    if not cands:
        if rescue:
            # Config-anchored rescue: best by word coverage, then
            # score.
            rescue.sort(key=lambda c: (c[6], c[0]), reverse=True)
            cands = [r[:6] for r in rescue[:1]]
            rescued = True
            match_kind = "rescue"
        elif pass2:
            cands = pass2
            match_kind = "pass2"
        else:
            return None
    # (near-tie selection below runs on `cands` either way)
    cands.sort(key=lambda c: c[0], reverse=True)
    # Near-tie? Prefer the candidate that shares the most words with
    # the item's OWN description. A 125 mm wall brickwork and a 125 mm
    # brick pavement score within 0.01 of each other on cosine (they
    # share the same spec words), but the wall item's own description
    # is the BoQ text verbatim — its own-word overlap is far larger.
    # (The same tie-break keeps a sliding window from losing to a
    # fixed window when their own descriptions are identical: equal
    # own overlap falls through to the higher cosine.)
    best_score = cands[0][0]
    best = cands[0]
    for other in cands[1:]:
        if best_score - other[0] > 0.05:
            break
        if other[4] > best[4]:
            best = other
    _score, best, best_fair, best_shared, _own, best_cat = best
    best_score = _score
    boq_unit = detect_unit(description, unit_column)
    return {
        "code": best["code"],
        "catalogue": best_cat["name"],
        "source": best.get("source"),
        "rescue": rescued,
        "match_kind": match_kind,
        "chapter": best.get("chapter"),
        "chapter_name": best.get("chapter_name"),
        "sor_description": (best.get("context") or "") + " "
                           + (best.get("description") or ""),
        "sor_unit": best.get("unit"),
        "boq_unit": boq_unit,
        "fair_bdt": round(best_fair, 2),
        "fair_bdt_sor_unit": best.get(zone),
        "zone": zone,
        "zone_label": ZONE_LABELS.get(zone, zone),
        "score": best_score,
        "evidence": (
            f"SoR {best['code']} ({best.get('chapter_name', '')}) "
            f"— {best.get('description', '')[:110]} — "
            f"{ZONE_LABELS.get(zone, zone)} rate "
            f"৳{best.get(zone):,.2f} per {best.get('unit')} "
            + (f"→ ৳{best_fair:,.2f} per {boq_unit} "
               f"(unit-converted)" if boq_unit and boq_unit != best.get("unit")
               else f"(same unit {boq_unit})")
            + f"; cosine {best_score:.2f} on shared terms "
            f"{', '.join(best_shared)}."
            + (" Config-anchored rescue match: cosine below the "
               "0.30 threshold, accepted on matching config "
               "(grade/ratio/cable size) and high word coverage."
               if rescued else "")
            + (" Parent-word match: the SoR item's own description "
               "is a one-line stub and its spec lives in the parent "
               "(scored at half weight)."
               if match_kind == "pass2" else "")
        ),
    }
