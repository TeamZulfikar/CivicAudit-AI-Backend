import math
import re
from typing import Any, Optional

def safe_float(val: Any, default: float = 0.0) -> float:
    """
    Bulletproof float converter that NEVER raises ValueError or TypeError.
    Handles:
    - None, empty string '', whitespace
    - Currency symbols: $, €, £, ৳, ₹, ¥, BDT, USD, etc.
    - Formatted numbers: 1,250.50, 12,000,000.00, ৳১,৫০,০০০.৫০
    - South-Asian multipliers: lakh/lac (x100,000), crore (x10,000,000)
    - Mixed strings: 'Model X500 - $120' prefers the currency-tagged value (120.0)
    - NaN and Inf
    """
    if val is None:
        return default
        
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return default
        return float(val)
        
    s = str(val).strip()
    if not s or s.lower() in ["", "none", "nan", "null", "n/a", "na", "-", "--", "nil", "undefined"]:
        return default

    # Handle explicit South-Asian magnitude words before stripping text
    mag_match = re.search(r'([-+]?\d[\d,]*(?:\.\d+)?)\s*(lakh|lac|crore)s?\b', s, re.IGNORECASE)
    if mag_match:
        base_num = float(mag_match.group(1).replace(',', ''))
        mult = 100_000.0 if mag_match.group(2).lower().startswith("la") else 10_000_000.0
        res = base_num * mult
        return default if (math.isnan(res) or math.isinf(res)) else res

    # Prefer explicit currency-tagged amount so 'Model X500 - $120' extracts 120.0 instead of 500.0
    cur_match = re.search(
        r'(?:US?\$|[\$\€\£\৳\₹\¥]|(?:USD|BDT|EUR|GBP|INR|Tk\.?|Taka))\s*([-+]?\d[\d,]*(?:\.\d+)?)',
        s,
        re.IGNORECASE,
    )
    if cur_match:
        try:
            res = float(cur_match.group(1).replace(',', ''))
            if not (math.isnan(res) or math.isinf(res)):
                return res
        except (ValueError, TypeError):
            pass

    # Remove currency words
    cleaned = re.sub(r'(?i)\b(usd|bdt|eur|gbp|inr|tk|taka|per unit|each|\/unit)\b', '', s)
    # Remove currency symbols: $, €, £, ৳, ₹, ¥
    cleaned = re.sub(r'[\$\€\£\৳\₹\¥]', '', cleaned)
    # Remove commas
    cleaned = cleaned.replace(',', '').strip()

    # Search for standard float / int
    match = re.search(r'[-+]?\d+(?:\.\d+)?', cleaned)
    if match:
        try:
            res = float(match.group(0))
            if math.isnan(res) or math.isinf(res):
                return default
            return res
        except (ValueError, TypeError):
            pass
            
    return default


def safe_int(val: Any, default: int = 1, min_val: int = 1) -> int:
    """
    Bulletproof integer converter that NEVER raises ValueError or TypeError.
    Handles:
    - Floats/decimals: '10.0' -> 10, 15.8 -> 16
    - Strings with units: '25 units', '5 pcs'
    - None, empty strings -> default
    - Optional min_val (defaults to 1 for quantities; pass 0 for scores/counts)
    """
    if val is None:
        return default
        
    if isinstance(val, int):
        return max(min_val, val)
        
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return default
        return max(min_val, int(round(val)))
        
    s = str(val).strip()
    if not s or s.lower() in ["", "none", "nan", "null", "n/a", "na", "-", "--", "nil"]:
        return default
        
    # First parse as safe float to cleanly handle '10.0'
    f_val = safe_float(s, default=-1.0)
    if f_val >= 0:
        return max(min_val, int(round(f_val)))
        
    # Regex fallback
    match = re.search(r'\d+', s)
    if match:
        try:
            return max(min_val, int(match.group(0)))
        except (ValueError, TypeError):
            pass
            
    return default
