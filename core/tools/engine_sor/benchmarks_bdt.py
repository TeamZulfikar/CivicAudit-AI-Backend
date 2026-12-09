"""
benchmarks_bdt.py — fair-price benchmarks stored PER UNIT in BDT.

STANDALONE module (stdlib only). No imports from the original CivicAudit
repo. This replaces the original MarketVerifier's hardcoded USD table
(every laptop = $950, keyword-matched, config-blind).

Rules enforced here:
1. Every benchmark names its UNIT (nos / metre / 305m-drum / kg / ...).
   A benchmark is never compared against a quote in a different unit
   without an explicit conversion (see convert_price()).
2. Every benchmark names its SOURCE and the date it was checked.
3. USD-denominated sources are converted at ONE stated FX rate:
   FX_BDT_PER_USD = 124.75 (Bangladesh Bank official rate, 3 Dec 2026).
   The rate and date are recorded on every converted verdict.
4. Entries marked confidence "estimate" are placeholders to be replaced
   by PWD Schedule of Rates values or a dated local market check. They
   are NEVER presented as verified market data.

Benchmark entry shape:
    {
      "category": "laptop",
      "match": {"cpu_series": "i5", "ram_gb": 8, "ssd_gb": 512},
         # attributes that must ALL match (subset match allowed on the
         # remaining keys; see price_matcher scoring)
      "unit": "nos",
      "fair_bdt": 85000, "low_bdt": 78000, "high_bdt": 95000,
      "source": "PWD SoR 2024 / Ryans price list Dec 2026 / ...",
      "as_of": "2026-12-06",
      "confidence": "verified" | "market-check" | "estimate",
    }
"""

import json
import os
from typing import Dict, Any, List, Optional

# ---- Foreign exchange: ONE stated rate, used for every USD conversion ----
FX_BDT_PER_USD = 124.75
FX_DATE = "2026-12-03"
FX_SOURCE = "Bangladesh Bank official rate (via exchangerate.guru central-bank table, 3 Dec 2026)"

# ---- Unit conversion factors -------------------------------------------
# (from_unit, to_unit) -> multiplier, applied to the PRICE PER from_unit
# to get the price per to_unit. Some conversions need item attributes
# (e.g. metre <-> drum needs the drum length in metres).
_UNIT_FACTORS = {
    ("kg", "tonne"): 1000.0,
    ("tonne", "kg"): 0.001,
    ("metre", "rft"): 0.3048,     # price per metre -> price per running foot
    ("rft", "metre"): 3.28084,    # price per rft -> price per metre
    ("g", "kg"): 1000.0,
    ("kg", "g"): 0.001,
    # PRICE conversions (not area/volume conversions): the price of one
    # small unit is the price of one big unit times the small unit's
    # size in big units. 1 sqft = 0.092903 sqm, so price/sqft =
    # price/sqm x 0.092903. 1 cft = 0.0283168 cum. (PWD SoR quotes
    # plaster/paint per sqm and RCC per cum; BoQs quote per sft/cft.)
    ("sqm", "sqft"): 0.092903,
    ("sqft", "sqm"): 10.7639,
    ("cum", "cuft"): 0.0283168,
    ("cuft", "cum"): 35.3147,
}


def convert_price(value_bdt: float, from_unit: str, to_unit: str,
                  attrs: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """
    Convert a per-unit price from `from_unit` to `to_unit`.
    Returns None when the conversion is not defined — the caller must then
    report UNIT MISMATCH instead of inventing a comparison.
    """
    if from_unit == to_unit:
        return value_bdt
    key = (from_unit, to_unit)
    if key in _UNIT_FACTORS:
        return value_bdt * _UNIT_FACTORS[key]
    # drum <-> metre needs the drum length (usually 305 m for Cat6 spools)
    attrs = attrs or {}
    length_m = attrs.get("length_m")
    if from_unit == "metre" and to_unit == "drum" and length_m:
        return value_bdt * length_m
    if from_unit == "drum" and to_unit == "metre" and length_m:
        return value_bdt / length_m
    return None


def usd_to_bdt(usd: float) -> float:
    return round(usd * FX_BDT_PER_USD, 2)


# ---- Benchmark table ----------------------------------------------------
# Seeded in round 1 from (a) PWD Schedule of Rates files fetched from
# public govt sites and (b) dated local market checks. Entries below are
# intentionally EMPTY until verified values are loaded — a missing
# benchmark produces an honest "NO BENCHMARK" verdict, never a guess.
BENCHMARKS: List[Dict[str, Any]] = []


def load_benchmarks(path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Load benchmarks from a JSON file (list of entries, same shape)."""
    global BENCHMARKS
    path = path or os.path.join(os.path.dirname(__file__), "benchmarks.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            BENCHMARKS = json.load(f)
    return BENCHMARKS


def save_benchmarks(path: Optional[str] = None) -> None:
    path = path or os.path.join(os.path.dirname(__file__), "benchmarks.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(BENCHMARKS, f, ensure_ascii=False, indent=2)


def benchmarks_for(category: str) -> List[Dict[str, Any]]:
    return [b for b in BENCHMARKS if b.get("category") == category]
