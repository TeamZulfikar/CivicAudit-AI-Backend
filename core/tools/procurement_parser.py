import io
import json
import re
import csv
from pathlib import Path
from typing import List, Dict, Any, Union, Optional
try:
    import pandas as pd
except Exception:
    pd = None
from core.models import ProcurementLineItem
from core.llm_client import LLMClient
from core.tools.type_utils import safe_float, safe_int

def _notna(val: Any) -> bool:
    if val is None:
        return False
    if pd is not None:
        try:
            return bool(pd.notna(val))
        except Exception:
            pass
    s = str(val).strip().lower()
    return s not in ["", "nan", "none", "null", "n/a", "undefined"]

def _is_summary_or_footer_row(
    desc: str,
    unit: str = "",
    qty: Optional[float] = None,
    rate: Optional[float] = None,
) -> bool:
    """Rejects headers, part-totals, subtotals, N.B. footnotes, and bare numeric/year lines."""
    s = (desc or "").strip()
    if not s:
        return True
    if re.match(r'^[\d\s,\.\-/\(\)]+$', s):
        return True
    low = s.lower()
    if re.match(
        r'^(?:\(?part[\s\-]*[a-z]\)?(?:\s*total|\s*[-:]\s*total|\s*$)|'
        r'(?:grand\s+|sub[\s\-]?)?total(?:\s|$|\s*[:\-(])|'
        r'total\s+(?:of|for|tk\.?|bdt|usd|amount|price|cost|carried|brought|page)\b|'
        r'carried\s+(?:over|forward)|brought\s+(?:forward|over)|'
        r'n\.?b\.?\s*[:\-]|notes?\s*[:\-]|vat\b|ait\b|tax\b|signature|authorized\s+signature|page\s+\d+|'
        r'মোট|সর্বমোট|উপ[\s\-]?মোট)',
        low,
    ):
        return True
    if not (unit or "").strip() and qty is None and rate is None and ("total" in low or low.startswith("part-")):
        return True
    return False


_UNIT_TOKEN_RE = re.compile(
    r'\b(cum|cft|sqm|sqft|sft|rm|rft|ltr|litres?|kg|kgs|ton|mt|bag|bags|drum|drums|box|boxes|roll|rolls|spool|spools|pack|bundle|each|nos|pcs|pieces|set|sets|lot|pair|pairs|units?|meters?|m)\b',
    re.IGNORECASE,
)


def _extract_unit_token(text: str) -> str:
    m = _UNIT_TOKEN_RE.search(text or "")
    return m.group(1) if m else ""


class ProcurementParserTool:
    """
    Production-Grade Ingestion Tool for Real-World Procurement Documents.
    Zero-Crash Architecture: All conversions are completely shielded against empty strings,
    currency markers, malformed tables, and incomplete data.
    
    Supports:
    1. Structured JSON dockets
    2. Excel & CSV Bill of Quantities (BOQ) spreadsheets
    3. AI LLM Semantic Extraction (for messy PDFs, scanned layouts, OCR text)
    4. Heuristic tabular and regex parsing fallback
    """
    name: str = "procurement_parser"
    description: str = "Extracts procurement line items from JSON, CSV, Excel, and raw PDF text/tables."

    @staticmethod
    def parse_from_json(json_data: Dict[str, Any]) -> List[ProcurementLineItem]:
        items: List[ProcurementLineItem] = []
        raw_items = json_data.get("items") or json_data.get("line_items") or json_data.get("boq_items") or []
        
        for idx, it in enumerate(raw_items, 1):
            if not isinstance(it, dict):
                continue
            name = str(it.get("name") or it.get("item_name") or it.get("description") or f"Procurement Item {idx}").strip()
            # Clean enclosing quotes, braces, colons from name
            name = re.sub(r'^["\'\{\}\:\,\s]+|["\'\{\}\:\,\s]+$', '', name).strip()
            
            # Skip metadata keys or summary headers
            if not name or any(name.lower().startswith(bad) for bad in [
                "tender_id", '"tender_id"', "title", '"title"', "procuring_entity",
                "items", "line_items", "total", "grand total", "subtotal", "sub-total", "vat", "tax", "{", "}"
            ]):
                continue
                
            spec = str(it.get("specification") or it.get("specs") or "Standard commercial specification").strip()
            spec = re.sub(r'^["\'\{\}\:\,\s]+|["\'\{\}\:\,\s]+$', '', spec).strip()
            category = str(it.get("category") or "General Goods").strip()
            quantity = safe_float(it.get("quantity", 1), default=1.0)
            if quantity <= 0:
                quantity = 1.0
            
            unit_price = safe_float(it.get("quoted_unit_price") or it.get("unit_price") or it.get("rate") or 0.0)
            total_price = safe_float(it.get("quoted_total_price") or it.get("total_price") or it.get("amount") or 0.0)
            
            # Cross-calculate and auto-correct unit vs total price
            if quantity > 1 and total_price > 0:
                # If unit price was accidentally set to total price or is 0
                if abs(unit_price - total_price) < 0.01 or unit_price > total_price or unit_price <= 0:
                    unit_price = round(total_price / quantity, 2)
                elif abs(unit_price * quantity - total_price) > (total_price * 0.4) and unit_price > (total_price / quantity * 2.5):
                    unit_price = round(total_price / quantity, 2)
            elif unit_price <= 0 and total_price > 0:
                unit_price = round(total_price / max(1, quantity), 2)
            elif total_price <= 0 and unit_price > 0:
                total_price = round(unit_price * max(1, quantity), 2)
                
            cur_val = str(it.get("currency") or "USD").strip().upper()
            if cur_val not in ("BDT", "USD"):
                cur_val = "USD"
            items.append(ProcurementLineItem(
                item_id=str(it.get("item_id") or f"BOQ-{idx:03d}"),
                name=name,
                specification=spec,
                category=category,
                quantity=quantity,
                quoted_unit_price=unit_price,
                quoted_total_price=total_price,
                unit=str(it.get("unit") or it.get("unit_raw") or "").strip(),
                currency=cur_val,
            ))
        return items

    @staticmethod
    def detect_currency(
        text: str,
        boq_rows: Optional[List[Dict[str, Any]]] = None,
        metadata_text: str = "",
    ) -> str:
        """
        Detects whether a tender document is priced in BDT (৳) or USD ($).
        Checks raw text, metadata (filename/title), BoQ row descriptions,
        and price-scale signals when no explicit USD markers exist.
        """
        combined_parts = [text or "", metadata_text or ""]
        if boq_rows:
            for r in boq_rows[:30]:
                if isinstance(r, dict):
                    combined_parts.append(str(r.get("description") or ""))
                    combined_parts.append(str(r.get("unit_raw") or ""))
        combined = "\n".join(combined_parts)
        if not combined.strip():
            return "USD"

        explicit_bdt = len(re.findall(
            r'[\u09f3৳]|(?:^|[^a-zA-Z])(?:BDT|Taka|Tk\.?)(?=[^a-zA-Z]|$|\d)|টাকা',
            combined,
            re.IGNORECASE,
        ))
        geo_bdt = len(re.findall(
            r'\bPWD\b|\be-GP\b|\bCPTU\b|\bBangladesh\b|\bDhaka\b|\bChattogram\b|গণপূর্ত',
            combined,
            re.IGNORECASE,
        ))
        usd_hits = len(re.findall(r'\$\s*\d|\bUSD\b|\bUS\$|\(\$\)', combined, re.IGNORECASE))

        # Explicit currency tokens always outweigh geographic/agency keywords (e.g. World Bank Dhaka USD tenders)
        if explicit_bdt > usd_hits:
            return "BDT"
        if usd_hits > explicit_bdt:
            return "USD"
        if geo_bdt > 0 and usd_hits == 0:
            return "BDT"

        # If neither explicit currency symbol was extracted (e.g. pypdf stripped ৳ glyph),
        # check BoQ row rates for unmistakable BDT civil/construction scale.
        if usd_hits == 0 and boq_rows:
            rates = [safe_float(r.get("rate_bdt"), 0.0) for r in boq_rows if isinstance(r, dict) and safe_float(r.get("rate_bdt"), 0.0) > 0]
            if rates:
                lower_comb = combined.lower()
                has_bd_civil = any(k in lower_comb for k in ["soling", "jhama", "f.m.", "rcc", "rebar", "shuttering", "brick", "plaster", "cum", "sqm", "cft", "sft"])
                if has_bd_civil and max(rates) >= 250.0:
                    return "BDT"

        return "USD"

    @staticmethod
    def parse_from_boq_rows(rows: List[Dict[str, Any]], currency: str = "USD") -> List[ProcurementLineItem]:
        """
        Build ProcurementLineItem objects from table-aware boq_parser.parse_file() rows:
        {sl, description, unit_raw, qty, rate_bdt, amount_bdt, page, duplicate_of?}.
        Skips duplicate schedule copies and preserves float quantities.
        """
        items: List[ProcurementLineItem] = []
        seen_ids: Dict[str, int] = {}
        for idx, r in enumerate(rows, 1):
            if not isinstance(r, dict):
                continue
            if r.get("duplicate_of"):
                continue
            desc = str(r.get("description") or "").strip()
            if not desc:
                continue
            # Strip leaked "Rate in words" fragments from adjacent PDF column (e.g. "(Three hundred Fifty...")
            desc = re.sub(
                r'\(\s*(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|'
                r'thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|'
                r'thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|lac|lakh|crore)\b[^)]*$',
                '',
                desc,
                flags=re.IGNORECASE,
            ).strip()
            raw_unit = str(r.get("unit_raw") or r.get("unit") or "").strip()
            raw_qty = safe_float(r.get("qty"), default=0.0) if r.get("qty") is not None else None
            raw_rate = safe_float(r.get("rate_bdt"), default=0.0) if r.get("rate_bdt") is not None else None
            if _is_summary_or_footer_row(desc, unit=raw_unit, qty=raw_qty, rate=raw_rate):
                continue
            sl = str(r.get("sl") or "").strip()
            item_id = sl or f"BOQ-{idx:03d}"
            if item_id in seen_ids:
                seen_ids[item_id] += 1
                item_id = f"{item_id}#{seen_ids[item_id]}"
            else:
                seen_ids[item_id] = 1

            qty = safe_float(r.get("qty"), default=1.0)
            if qty <= 0:
                qty = 1.0
            unit_price = safe_float(r.get("rate_bdt"), default=0.0)
            total_price = safe_float(r.get("amount_bdt"), default=0.0)
            if unit_price <= 0 and total_price > 0:
                unit_price = round(total_price / qty, 2)
            elif total_price <= 0 and unit_price > 0:
                total_price = round(unit_price * qty, 2)

            if unit_price > 0 or total_price > 0:
                items.append(ProcurementLineItem(
                    item_id=item_id,
                    name=desc,
                    specification=desc,
                    category="General Goods",
                    quantity=qty,
                    quoted_unit_price=unit_price,
                    quoted_total_price=total_price,
                    unit=raw_unit or _extract_unit_token(desc),
                    currency=currency or "USD",
                ))
        return items

    @staticmethod
    def parse_pdf_bytes(file_bytes: bytes) -> List[Dict[str, Any]]:
        """
        Extract structured BoQ rows from PDF bytes using table-aware boq_parser.
        Returns raw row dicts (or [] if parsing fails or yields no rows).
        """
        import os
        import tempfile
        from core.tools.boq_parser import parse_file as boq_parse_file

        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                tf.write(file_bytes)
                tmp_path = tf.name
            parsed = boq_parse_file(tmp_path)
            return list(parsed.get("items") or [])
        except Exception:
            return []
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    @staticmethod
    def parse_from_csv(csv_path_or_buffer: Union[str, Path, io.StringIO, Any]) -> List[ProcurementLineItem]:
        columns: List[str] = []
        rows: List[Dict[str, Any]] = []
        try:
            raw_text = ""
            if isinstance(csv_path_or_buffer, str):
                if "\n" in csv_path_or_buffer or "\r" in csv_path_or_buffer:
                    raw_text = csv_path_or_buffer
                else:
                    with open(csv_path_or_buffer, 'r', encoding='utf-8', errors='ignore') as f:
                        raw_text = f.read()
            elif isinstance(csv_path_or_buffer, Path):
                with open(csv_path_or_buffer, 'r', encoding='utf-8', errors='ignore') as f:
                    raw_text = f.read()
            elif hasattr(csv_path_or_buffer, "read"):
                raw_c = csv_path_or_buffer.read()
                raw_text = raw_c.decode('utf-8', errors='ignore') if isinstance(raw_c, bytes) else str(raw_c)

            # Strip thousands commas inside double-quoted CSV fields first (supports 1,250.00 & 1,50,000.00).
            # Never blindly strip unquoted commas before checking column count against the header!
            cleaned_csv = re.sub(
                r'"(?:[^"]|"")*"',
                lambda m: re.sub(r'(?<=\d),(?=\d{2,3}\b)', '', m.group(0)),
                raw_text,
            )

            # Smart Header Row Auto-Detection:
            # Handles real-world tenders and multi-sheet Excel exports with cover rows before the BoQ table
            lines = [line for line in cleaned_csv.splitlines() if line.strip()]
            header_row_idx = 0
            header_keywords = [
                "item", "description", "particular", "qty", "quantity", "rate",
                "price", "amount", "unit", "spec", "code",
                "ক্রমিক", "বিবরণ", "পরিমাণ", "একক", "দর", "মূল্য", "মোট",
            ]
            for idx, line in enumerate(lines[:50]):
                lower_line = line.lower()
                matches = sum(1 for kw in header_keywords if kw in lower_line)
                if matches >= 2:
                    header_row_idx = idx
                    break

            if lines and header_row_idx < len(lines):
                try:
                    expected_cols = len(next(csv.reader([lines[header_row_idx]])))
                except Exception:
                    expected_cols = 0
                if expected_cols >= 2:
                    repaired_lines = [lines[header_row_idx]]
                    for dl in lines[header_row_idx + 1:]:
                        try:
                            row_len = len(next(csv.reader([dl])))
                        except Exception:
                            row_len = expected_cols
                        if row_len > expected_cols:
                            dl_fixed = re.sub(r'(?<=\d),(?=\d{3}\b)', '', dl)
                            try:
                                if len(next(csv.reader([dl_fixed]))) > expected_cols:
                                    dl_fixed = re.sub(r'(?<=\d),(?=\d{2},\d{3}\b)', '', dl_fixed)
                            except Exception:
                                pass
                            repaired_lines.append(dl_fixed)
                        else:
                            repaired_lines.append(dl)
                    csv_slice = "\n".join(repaired_lines)
                else:
                    csv_slice = "\n".join(lines[header_row_idx:])
            else:
                csv_slice = cleaned_csv
            if pd is not None:
                try:
                    df = pd.read_csv(io.StringIO(csv_slice), index_col=False)
                    columns = list(df.columns)
                    rows = [row.to_dict() for _, row in df.iterrows()]
                except Exception:
                    rows = []

            if not rows and csv_slice:
                reader = csv.DictReader(io.StringIO(csv_slice))
                if reader.fieldnames:
                    columns = [str(f) for f in reader.fieldnames]
                    rows = list(reader)
        except Exception:
            return []

        id_col = None
        name_col = None
        spec_col = None
        category_col = None
        unit_col = None
        qty_col = None
        price_col = None
        total_col = None

        # Two-pass column detection: Pass 1 identifies specific columns, Pass 2 matches remaining
        for col in columns:
            c_str = str(col).lower().strip()
            c_clean = re.sub(r'[\(\)\[\]\$\€\৳\£\/_\-]', ' ', c_str).strip()
            tokens = c_clean.split()
            
            # 1. Price column detection (Must NOT be total)
            if any(k in c_clean for k in ["unit rate", "unit price", "unit cost", "rate unit", "price unit", "ইউনিট দর", "একক মূল্য", "একক দর"]) or (
                any(k in tokens for k in ["rate", "price", "cost", "দর", "মূল্য", "হার"]) and not any(t in tokens for t in ["total", "sum", "subtotal", "amount", "মোট", "সর্বমোট"])
            ):
                if not price_col:
                    price_col = col
            # 2. Total column detection
            elif any(k in c_clean for k in ["total price", "total amount", "quoted total", "line total", "subtotal", "sub total", "মোট মূল্য", "মোট টাকা", "সর্বমোট"]) or any(t in tokens for t in ["total", "amount", "মোট"]):
                if not total_col:
                    total_col = col
            # 3. Unit of Measure (UoM) column detection (BEFORE qty_col so 'Unit' is never treated as Quantity!)
            elif any(k in c_clean for k in ["unit of measure", "unit raw", "unit_raw", "measure", "পরিমাপের একক"]) or (
                any(t in tokens for t in ["unit", "uom", "একক"]) and not any(t in tokens for t in ["qty", "quantity", "rate", "price", "amount", "পরিমাণ", "দর", "মূল্য"])
            ):
                if not unit_col:
                    unit_col = col
            # 4. Quantity column detection
            elif any(k in c_clean for k in ["no of units", "number of units"]) or any(k in tokens for k in ["qty", "quantity", "qnty", "count", "units", "nos", "number", "volume", "পরিমাণ", "সংখ্যা"]):
                if not qty_col:
                    qty_col = col
            # 5. Item ID / Code column detection (Strict: must have id, code, or sl)
            elif any(k in c_clean for k in ["item id", "item code", "item_id", "item_code", "product code", "sl no", "sl.", "serial no", "ক্রমিক নং"]) or (
                any(t in tokens for t in ["id", "code", "sl", "ক্রমিক", "নং"]) and not any(t in tokens for t in ["description", "particulars", "name", "বিবরণ", "বিস্তারিত"])
            ):
                if not id_col:
                    id_col = col
            # 6. Specification column detection
            elif any(k in c_clean for k in ["specification", "specifications", "technical specs", "technical specification", "specs", "brand", "model"]):
                if not spec_col:
                    spec_col = col
            # 7. Category column detection
            elif any(k in c_clean for k in ["category", "categories", "department", "sector", "class"]):
                if not category_col:
                    category_col = col
            # 8. Item Name / Description column detection (Explicitly avoid pure ID/Code columns)
            elif any(k in c_clean for k in [
                "item description", "particulars", "description", "goods", "equipment",
                "asset", "material", "product name", "item name", "name of item",
                "মালামালের বিবরণ", "কাজের বিবরণ", "পণ্যের নাম", "বিস্তারিত বিবরণ",
            ]) or (
                any(t in tokens for t in ["name", "item", "title", "বিবরণ", "বিস্তারিত"]) and not any(t in tokens for t in ["id", "code", "sl", "no", "নং"])
            ):
                if not name_col:
                    name_col = col

        # Fallback if name_col was not detected: pick first column that is not price/total/qty/unit/id
        if not name_col:
            for col in columns:
                if col not in [price_col, total_col, qty_col, unit_col, id_col]:
                    name_col = col
                    break

        detected_currency = ProcurementParserTool.detect_currency(raw_text)
        items: List[ProcurementLineItem] = []
        if name_col and (price_col or total_col):
            for idx, row in enumerate(rows):
                try:
                    raw_name = str(row.get(name_col) or "").strip()
                    if not raw_name or raw_name.lower() in [
                        "nan", "none", "null", "total", "grand total", "subtotal", "sub-total",
                        "vat", "tax", "signature", "authorized signature", "date",
                        "tender_id", "boq_id", "tender no", "status", "organization"
                    ] or any(raw_name.lower().startswith(m) for m in ['"tender_id"', "tender_id:", "tender_id"]):
                        continue

                    # Extract ID and clean product name
                    raw_id = str(row.get(id_col) or "").strip() if id_col and _notna(row.get(id_col)) else ""
                    if not raw_id or raw_id.lower() in ["nan", "none"]:
                        raw_id = f"CSV-{idx+1:03d}"

                    clean_name = raw_name
                    # Only search for prefix code if ID was not already provided by an ID column
                    if raw_id.startswith("CSV-") or not raw_id:
                        code_match = re.match(r'^([A-Z0-9\-_]{2,10})\s*[:\|\.]\s*(.+)$|^([A-Z0-9\-_]{2,10})\s+-\s+(.+)$', raw_name)
                        if code_match:
                            extracted_code = (code_match.group(1) or code_match.group(3)).strip()
                            clean_name = (code_match.group(2) or code_match.group(4)).strip()
                            raw_id = extracted_code

                    # If clean_name is purely a short code (e.g. "CIV-049") and spec_col has real text
                    if re.match(r'^[A-Z0-9\-_]{2,10}$', clean_name) and spec_col and _notna(row.get(spec_col)):
                        spec_text = str(row.get(spec_col) or "").strip()
                        if spec_text and len(spec_text) > 3:
                            if raw_id.startswith("CSV-") or not raw_id:
                                raw_id = clean_name
                            clean_name = spec_text

                    # Extract Specification, Category, and Unit
                    spec = str(row.get(spec_col) or "").strip() if spec_col and _notna(row.get(spec_col)) else "Standard commercial specification"
                    category = str(row.get(category_col) or "").strip() if category_col and _notna(row.get(category_col)) else "Procurement Asset"
                    unit_val = str(row.get(unit_col) or "").strip() if unit_col and _notna(row.get(unit_col)) else ""
                        
                    raw_qty = safe_float(row.get(qty_col), default=0.0) if qty_col and _notna(row.get(qty_col)) else None
                    unit_price = safe_float(row.get(price_col), default=0.0) if price_col and _notna(row.get(price_col)) else 0.0
                    total_price = safe_float(row.get(total_col), default=0.0) if total_col and _notna(row.get(total_col)) else 0.0
                    if _is_summary_or_footer_row(clean_name, unit=unit_val, qty=raw_qty, rate=unit_price if unit_price > 0 else None):
                        continue
                    qty = raw_qty if (raw_qty is not None and raw_qty > 0) else 1.0
                    
                    # Unit vs Total Price Reconciliation:
                    # Only backfill unit_price when unit_price is missing OR equals total_price verbatim
                    # (classic "total pasted into unit rate column"). Never shrink a valid unit_price
                    # solely because a typo/tampered line total is smaller — let check_boq_arithmetic flag it.
                    if qty > 1 and total_price > 0:
                        if abs(unit_price - total_price) < 0.01 or unit_price <= 0:
                            unit_price = round(total_price / qty, 2)
                    elif qty > 1 and unit_price > 0 and total_price <= 0:
                        total_price = round(unit_price * qty, 2)
                    elif unit_price <= 0 and total_price > 0:
                        unit_price = round(total_price / max(1, qty), 2)
                    elif total_price <= 0 and unit_price > 0:
                        total_price = round(unit_price * max(1, qty), 2)
                        
                    if unit_price > 0 or total_price > 0:
                        items.append(ProcurementLineItem(
                            item_id=raw_id,
                            name=clean_name,
                            specification=spec,
                            category=category,
                            quantity=qty,
                            quoted_unit_price=unit_price,
                            quoted_total_price=total_price,
                            unit=unit_val or _extract_unit_token(f"{clean_name} {spec}"),
                            currency=detected_currency,
                        ))
                except Exception:
                    continue
        return items

    @staticmethod
    def parse_from_text(raw_text: str) -> List[ProcurementLineItem]:
        """
        Multi-Stage Ingestion Pipeline:
        0. Direct JSON parsing if raw text is valid JSON (zero-token instant parse)
        1. AI LLM Extraction (high-accuracy semantic parsing for messy PDF / OCR text)
        2. Direct CSV / Tabular parsing if data resembles structured rows
        3. Heuristic regex and delimiter parsing fallback (zero-dependency)
        """
        if not raw_text or not raw_text.strip():
            return []
        if raw_text.strip() == "__SCANNED_PDF_REQUIRES_OCR__":
            return []

        # Stage 0: Direct JSON parsing check (handles raw JSON, markdown-wrapped JSON, and repaired JSON)
        clean_text = raw_text.strip()
        clean_json_text = re.sub(r'^```(?:json)?\s*', '', clean_text, flags=re.MULTILINE)
        clean_json_text = re.sub(r'```\s*$', '', clean_json_text, flags=re.MULTILINE).strip()

        if clean_json_text.startswith("{") or clean_json_text.startswith("["):
            try:
                parsed_json = json.loads(clean_json_text)
                if isinstance(parsed_json, dict):
                    if any(k in parsed_json for k in ["items", "line_items", "boq_items"]):
                        return ProcurementParserTool.parse_from_json(parsed_json)
                elif isinstance(parsed_json, list):
                    return ProcurementParserTool.parse_from_json({"items": parsed_json})
            except Exception:
                # Truncated or malformed JSON repair
                try:
                    obj_matches = re.findall(r'\{[^{}]*\}', clean_json_text)
                    recovered_items = []
                    for om in obj_matches:
                        try:
                            item_obj = json.loads(om)
                            if isinstance(item_obj, dict) and any(k in item_obj for k in ["name", "item_name", "description"]):
                                recovered_items.append(item_obj)
                        except Exception:
                            continue
                    if recovered_items:
                        return ProcurementParserTool.parse_from_json({"items": recovered_items})
                except Exception:
                    pass

        # Stage 1: Fast Structured CSV / Tabular Parsing via Pandas (Instant, Zero LLM Tokens)
        # If the input text is a valid CSV (commas with rows), parse directly with Pandas first.
        if "," in raw_text and ("\n" in raw_text or "\r" in raw_text) and "|" not in raw_text:
            try:
                csv_items = ProcurementParserTool.parse_from_csv(raw_text)
                if csv_items and len(csv_items) >= 1:
                    return csv_items
            except Exception:
                pass

        # Stage 1b: Fast Structured Pipe/Tab Table Parsing (Instant, Zero LLM Tokens)
        non_empty_lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
        if non_empty_lines and all(len(re.split(r'\s*\|\s*|\t+', ln)) >= 3 for ln in non_empty_lines):
            pipe_items: List[ProcurementLineItem] = []
            for p_idx, ln in enumerate(non_empty_lines, 1):
                if _is_summary_or_footer_row(ln):
                    continue
                parts = [p.strip() for p in re.split(r'\s*\|\s*|\t+', ln) if p.strip()]
                if len(parts) >= 3:
                    first_part = parts[0]
                    is_id = bool(re.match(r'^(?:[A-Za-z][A-Za-z0-9\-_]{1,9}|\d{1,4}[\.\)]?)$', first_part))
                    if is_id:
                        p_id = first_part.rstrip('.)')
                        p_name = parts[1]
                        rem = parts[2:]
                    else:
                        p_id = f"BOQ-{p_idx:03d}"
                        p_name = first_part
                        rem = parts[1:]
                    nums = []
                    u_tok = ""
                    spec_pts = []
                    for tok in rem:
                        v = safe_float(tok, default=-1.0)
                        if v >= 0 and re.search(r'\d', tok) and not _UNIT_TOKEN_RE.fullmatch(tok.strip()):
                            nums.append(v)
                        elif not u_tok and _extract_unit_token(tok) and len(tok.strip()) <= 16:
                            u_tok = _extract_unit_token(tok)
                        else:
                            spec_pts.append(tok)
                    if nums and len(p_name) > 1 and not _is_summary_or_footer_row(p_name):
                        p_qty = nums[0] if len(nums) >= 2 and nums[0] > 0 else 1.0
                        p_rate = nums[1] if len(nums) >= 2 else nums[0]
                        if p_rate > 0:
                            p_spec = " ".join(spec_pts) if spec_pts else "Standard tender technical specifications"
                            pipe_items.append(ProcurementLineItem(
                                item_id=p_id,
                                name=p_name,
                                specification=p_spec,
                                category="Procurement Asset",
                                quantity=p_qty,
                                quoted_unit_price=p_rate,
                                quoted_total_price=round(p_rate * p_qty, 2),
                                unit=u_tok or _extract_unit_token(f"{p_name} {p_spec}"),
                            ))
            if len(pipe_items) == len(non_empty_lines):
                return pipe_items

        # Stage 2: AI LLM Extraction (High-accuracy semantic parsing for messy PDF / OCR / unstructured text)
        if LLMClient.is_available():
            try:
                llm_items = LLMClient.parse_messy_tender_text(raw_text)
                if llm_items and isinstance(llm_items, list):
                    extracted = []
                    for idx, it in enumerate(llm_items, 1):
                        if not isinstance(it, dict):
                            continue
                        raw_name = str(it.get("name") or it.get("item_name") or f"Procurement Item {idx}").strip()
                        unit_val = str(it.get("unit") or it.get("uom") or it.get("unit_raw") or "").strip()
                        raw_qty = safe_float(it.get("quantity"), default=0.0) if it.get("quantity") is not None else None
                        raw_unit_p = safe_float(it.get("quoted_unit_price"), default=0.0)
                        if _is_summary_or_footer_row(raw_name, unit=unit_val, qty=raw_qty, rate=raw_unit_p if raw_unit_p > 0 else None):
                            continue
                        explicit_item_id = str(it.get("item_id") or it.get("code") or "").strip()
                        raw_id = explicit_item_id or f"AI-{idx:03d}"

                        # Separate prefix code only when item_id was not explicitly extracted and avoid splitting measurements like "20-Ton"
                        if not explicit_item_id or raw_id.startswith(("AI-", "BOQ-")):
                            code_m = re.match(
                                r'^([A-Za-z][A-Za-z0-9\-_]{1,9})\s*[:\|\.]\s*(.+)$|^([A-Za-z]+-\d+)\s+-\s+(.+)$',
                                raw_name,
                            )
                            if code_m:
                                raw_id = (code_m.group(1) or code_m.group(3)).strip()
                                raw_name = (code_m.group(2) or code_m.group(4)).strip()
                            
                        qty = raw_qty if (raw_qty is not None and raw_qty > 0) else 1.0
                        unit_price = raw_unit_p
                        total_price = safe_float(it.get("quoted_total_price", 0.0), default=0.0)

                        if qty > 1 and total_price > 0:
                            if abs(unit_price - total_price) < 0.01 or unit_price >= total_price or unit_price <= 0:
                                unit_price = round(total_price / qty, 2)
                            elif abs(unit_price * qty - total_price) > (total_price * 0.4) and unit_price > (total_price / qty * 2.5):
                                unit_price = round(total_price / qty, 2)
                        elif qty > 1 and unit_price > 0 and total_price <= 0:
                            total_price = round(unit_price * qty, 2)
                        elif unit_price <= 0 and total_price > 0:
                            unit_price = round(total_price / max(1, qty), 2)
                        elif total_price <= 0 and unit_price > 0:
                            total_price = round(unit_price * max(1, qty), 2)
                        
                        if unit_price > 0:
                            spec_str = str(it.get("specification") or "AI Extracted Specification")
                            extracted.append(ProcurementLineItem(
                                item_id=raw_id,
                                name=raw_name,
                                specification=spec_str,
                                category=str(it.get("category") or "AI Ingested"),
                                quantity=qty,
                                quoted_unit_price=unit_price,
                                quoted_total_price=total_price if total_price > 0 else round(unit_price * qty, 2),
                                unit=unit_val or _extract_unit_token(f"{raw_name} {spec_str}"),
                            ))
                    if extracted:
                        return extracted
            except Exception:
                pass

        # Stage 3: Deterministic Heuristic Line Parsing
        items: List[ProcurementLineItem] = []
        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        item_counter = 1

        for line in lines:
            # Skip obvious header/footer/subtotal/part/note/year-only rows
            if _is_summary_or_footer_row(line):
                continue

            # Skip JSON structure rows and JSON metadata key-value pairs
            if re.match(r'^\s*["\']?[a-zA-Z0-9_\-]+["\']?\s*:\s*["\']?[^"\']+["\']?,?\s*$', line) or line in ["{", "}", "[", "]", "},", "],"]:
                continue
            if any(bad in line.lower() for bad in ['"tender_id"', '"title"', '"procuring_entity"', '"items"', '"line_items"', '"specification"']):
                continue

            # Case 1: Tabular split by tabs, pipes, or 2+ spaces
            parts = [p.strip() for p in re.split(r'[\t|]+|\s{2,}', line) if p.strip()]
            if len(parts) >= 3:
                # Detect if parts[0] is an ID/Code (e.g. "IT-008", "CIV-049", "1.")
                first_part = parts[0]
                is_id = bool(re.match(r'^[A-Z0-9\-_]{2,10}$', first_part) or re.match(r'^\d{1,4}[\.\)]?$', first_part))
                
                if is_id and len(parts) >= 3:
                    item_id = first_part.rstrip('.)')
                    cand_name = parts[1]
                    remaining = parts[2:]
                else:
                    item_id = f"BOQ-{item_counter:03d}"
                    cand_name = first_part
                    remaining = parts[1:]

                # Check if cand_name has a prefix code e.g. "CIV-049 - Excavator"
                if item_id.startswith("BOQ-") or not item_id:
                    code_m = re.match(r'^([A-Z0-9\-_]{2,10})\s*[:\|\.]\s*(.+)$|^([A-Z0-9\-_]{2,10})\s+-\s+(.+)$', cand_name)
                    if code_m:
                        extracted_code = (code_m.group(1) or code_m.group(3)).strip()
                        cand_name = (code_m.group(2) or code_m.group(4)).strip()
                        item_id = extracted_code

                # Separate numeric vs text/unit columns from remaining
                valid_nums = []
                spec_tokens = []
                unit_val = ""
                for p in remaining:
                    val = safe_float(p, default=-1.0)
                    if val >= 0 and re.search(r'\d', p) and not _UNIT_TOKEN_RE.fullmatch(p.strip()):
                        valid_nums.append(val)
                    else:
                        if not unit_val:
                            u_m = _extract_unit_token(p)
                            if u_m and len(p.strip()) <= 16:
                                unit_val = u_m
                                continue
                        spec_tokens.append(p)

                if len(valid_nums) >= 1:
                    if len(valid_nums) == 1:
                        if not unit_val and _is_summary_or_footer_row(cand_name, unit="", qty=None, rate=None):
                            continue
                        # Skip single-number lines with no unit when cand_name has summary/year signals
                        if not unit_val and ("total" in cand_name.lower() or "part-" in cand_name.lower()):
                            continue
                        qty = 1.0
                        unit_price = valid_nums[0]
                    else:
                        qty = valid_nums[0] if valid_nums[0] > 0 else 1.0
                        unit_price = valid_nums[1]

                    spec = " ".join(spec_tokens) if spec_tokens else "Standard tender technical specifications"

                    if unit_price > 0 and len(cand_name) > 1 and not _is_summary_or_footer_row(cand_name, unit=unit_val, qty=qty, rate=unit_price):
                        items.append(ProcurementLineItem(
                            item_id=item_id,
                            name=cand_name,
                            specification=spec,
                            category="Procurement Asset",
                            quantity=qty,
                            quoted_unit_price=unit_price,
                            quoted_total_price=round(unit_price * qty, 2),
                            unit=unit_val or _extract_unit_token(f"{cand_name} {spec}"),
                        ))
                        item_counter += 1
                        continue

            # Case 2: Comma or @ or colon separated pattern
            # Matches: "CIV-049: 20-Ton Hydraulic Excavator, 3 units @ $58,000" or "Executive Laptop, 10 units @ $2500"
            match = re.search(
                r"^(?:([A-Z0-9\-_]{2,10})\s*[:\|\-\.\)]\s*)?([^,@|]+?)(?:,\s*|\s*\|\s*|\s*:\s*|\s*-\s*)(\d+(?:\.\d+)?)\s*(units?|pcs|qty|nos|sqm|sqft|cum|cft|kg|box(?:es)?|rolls?|sets?|each|lots?)?\s*(?:@|at)?\s*[\$€৳£]?\s*([0-9,]+(?:\.[0-9]{2})?)",
                line,
                re.IGNORECASE
            )
            if match:
                extracted_id = match.group(1).strip() if match.group(1) else f"BOQ-{item_counter:03d}"
                name = match.group(2).strip()
                qty = safe_float(match.group(3), default=1.0)
                if qty <= 0:
                    qty = 1.0
                unit_val = (match.group(4) or "").strip() or _extract_unit_token(name)
                unit_price = safe_float(match.group(5), default=0.0)
                
                if unit_price > 0 and len(name) > 2 and not _is_summary_or_footer_row(name, unit=unit_val, qty=qty, rate=unit_price):
                    items.append(ProcurementLineItem(
                        item_id=extracted_id,
                        name=name,
                        specification="Standard procurement grade",
                        category="Municipal Asset",
                        quantity=qty,
                        quoted_unit_price=unit_price,
                        quoted_total_price=round(unit_price * qty, 2),
                        unit=unit_val,
                    ))
                    item_counter += 1
                    continue

        return items
