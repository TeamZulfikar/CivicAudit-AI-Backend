import os
import re
import zlib
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Dict, Any, Optional
import io
import logging

logger = logging.getLogger("CivicAudit.FileExtractor")

class FileExtractor:
    """
    Universal Zero-Dependency Procurement Document Extractor.
    Extracts text and tabular content from:
    - PDF (.pdf)
    - Excel (.xlsx, .xls)
    - CSV (.csv)
    - Text / JSON (.txt, .json)
    """

    SCANNED_PDF_SENTINEL = "__SCANNED_PDF_REQUIRES_OCR__"

    @classmethod
    def is_scanned_pdf_marker(cls, text: str) -> bool:
        return bool(text) and text.strip() == cls.SCANNED_PDF_SENTINEL

    @classmethod
    def extract_text_from_pdf(cls, file_bytes: bytes) -> str:
        """
        Extracts text from PDF bytes.
        Tries pypdf, then pdfplumber, then native stream decompression.
        Returns SCANNED_PDF_SENTINEL for image-only scanned PDFs with no text layer.
        """
        # 1. Try pypdf if available
        try:
            import pypdf
            reader = pypdf.PdfReader(io.BytesIO(file_bytes))
            text_pages = [page.extract_text() or "" for page in reader.pages]
            full_text = "\n".join(text_pages).strip()
            if len(full_text) > 30:
                return full_text
        except Exception:
            pass

        # 2. Try pdfplumber if available (already bundled in requirements.txt)
        try:
            import pdfplumber
            with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
                text_pages = [(page.extract_text() or "") for page in pdf.pages]
            full_text = "\n".join(text_pages).strip()
            if len(full_text) > 30:
                return full_text
        except Exception:
            pass

        # 3. Native Zero-Dependency Stream Decompression
        extracted_text = []
        try:
            stream_regex = re.compile(b"stream[\r\n]+(.*?)[\r\n]+endstream", re.DOTALL)
            for match in stream_regex.finditer(file_bytes):
                stream_data = match.group(1)
                decompressed = None
                
                # Try zlib inflate
                try:
                    decompressed = zlib.decompress(stream_data)
                except Exception:
                    # Raw or uncompressed stream
                    decompressed = stream_data

                if decompressed:
                    # Look for Tj text operators: (Sample Text) Tj
                    tj_matches = re.findall(rb"\((.*?)\)\s*Tj", decompressed)
                    for t in tj_matches:
                        try:
                            decoded = t.decode("latin1", errors="ignore").strip()
                            if len(decoded) > 1 and not decoded.startswith("/"):
                                extracted_text.append(decoded)
                        except Exception:
                            pass
                    
                    # Look for TJ array operators: [(Sample) -10 (Text)] TJ
                    array_matches = re.findall(rb"\[(.*?)\]\s*TJ", decompressed)
                    for arr in array_matches:
                        sub_t = re.findall(rb"\((.*?)\)", arr)
                        line_parts = [s.decode("latin1", errors="ignore").strip() for s in sub_t if s.strip()]
                        if line_parts:
                            extracted_text.append(" ".join(line_parts))
        except Exception as e:
            logger.warning(f"Native stream parsing: {e}")

        result = "\n".join(extracted_text).strip()

        # 4. Detect scanned / image-only PDFs cleanly instead of leaking raw PDF syntax
        if len(result) < 40:
            looks_like_scanned = bool(
                re.search(rb"/Subtype\s*/Image\b|/XObject\b|/Im\d+\s+Do\b", file_bytes)
                or (file_bytes.lstrip().startswith(b"%PDF-") and b"BT" not in file_bytes)
            )
            if looks_like_scanned:
                logger.info("Detected scanned/image-only PDF with no embedded text layer.")
                return cls.SCANNED_PDF_SENTINEL

            raw_latin = file_bytes.decode("latin1", errors="ignore")
            clean_strings = re.findall(r'[A-Za-z0-9\$\€\৳\,\.\-\/\:\s]{4,}', raw_latin)
            pdf_syntax_noise = re.compile(
                r'^(?:PDF-\d|%\s*EOF|\d+\s+\d+\s+(?:obj|R)|endobj|stream|endstream|xref|trailer|startxref|q\s+\d+)',
                re.IGNORECASE,
            )
            meaningful = [
                s.strip()
                for s in clean_strings
                if len(s.strip()) > 3
                and not s.strip().startswith("/")
                and not pdf_syntax_noise.match(s.strip())
            ]
            if meaningful:
                result = "\n".join(meaningful[:250])

        return result

    @classmethod
    def extract_from_excel(cls, file_bytes: bytes) -> str:
        """
        Extracts rows and text from all worksheets of an Excel .xlsx workbook.
        Preserves column positions, inline strings, rich shared strings, and CSV quoting.
        """
        import csv
        import re

        # Try pandas with openpyxl first if installed (read all sheets)
        try:
            import pandas as pd
            sheets_dict = pd.read_excel(io.BytesIO(file_bytes), sheet_name=None)
            parts = []
            for _sheet_name, df in sheets_dict.items():
                if df is not None and not df.empty:
                    csv_str = df.to_csv(index=False).strip()
                    if len(csv_str) > 10:
                        parts.append(csv_str)
            combined = "\n".join(parts)
            if len(combined) > 20:
                return combined
        except Exception:
            pass

        def _col_ref_to_idx(ref: str) -> int:
            m = re.match(r'^([A-Za-z]+)', ref or "")
            if not m:
                return -1
            idx = 0
            for ch in m.group(1).upper():
                idx = idx * 26 + (ord(ch) - ord('A') + 1)
            return idx - 1

        # Native zipfile + XML extraction for .xlsx
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as z:
                # Read shared strings (one entry per <si>, concatenating rich-text runs)
                shared_strings = []
                if "xl/sharedStrings.xml" in z.namelist():
                    tree = ET.fromstring(z.read("xl/sharedStrings.xml"))
                    has_si = False
                    for elem in tree.iter():
                        if elem.tag.endswith('}si') or elem.tag == 'si':
                            has_si = True
                            text_parts = [
                                t.text or ""
                                for t in elem.iter()
                                if t.tag.endswith('}t') or t.tag == 't'
                            ]
                            shared_strings.append("".join(text_parts))
                    if not has_si:
                        for elem in tree.iter():
                            if elem.tag.endswith('}t') or elem.tag == 't':
                                shared_strings.append(elem.text or "")

                # Sort worksheet XML paths naturally (sheet1.xml, sheet2.xml, ..., sheet10.xml)
                def _sheet_sort_key(path: str):
                    m = re.search(r'sheet(\d+)\.xml$', path)
                    return (0, int(m.group(1)), path) if m else (1, 0, path)

                sheet_names = sorted(
                    [s for s in z.namelist() if "worksheets/sheet" in s and s.endswith(".xml")],
                    key=_sheet_sort_key,
                )

                buf = io.StringIO()
                writer = csv.writer(buf, lineterminator="\n")

                for sheet_path in sheet_names:
                    sheet_xml = z.read(sheet_path)
                    tree = ET.fromstring(sheet_xml)

                    for row in tree.iter():
                        if not (row.tag.endswith('}row') or row.tag == 'row'):
                            continue
                        row_cells_map = {}
                        fallback_col = 0
                        max_col = -1

                        for c in row:
                            if not (c.tag.endswith('}c') or c.tag == 'c'):
                                continue
                            col_idx = _col_ref_to_idx(c.get("r", ""))
                            if col_idx < 0:
                                col_idx = fallback_col
                            fallback_col = col_idx + 1

                            cell_type = c.get("t")
                            val = ""
                            if cell_type == "inlineStr":
                                val = "".join(
                                    t.text or ""
                                    for t in c.iter()
                                    if t.tag.endswith('}t') or t.tag == 't'
                                )
                            else:
                                for child in c:
                                    if child.tag.endswith('}v') or child.tag == 'v':
                                        val = child.text or ""
                                        break
                                if cell_type == "s" and val.isdigit():
                                    idx = int(val)
                                    if idx < len(shared_strings):
                                        val = shared_strings[idx]

                            cleaned = str(val).strip() if val is not None else ""
                            if cleaned:
                                row_cells_map[col_idx] = cleaned
                                if col_idx > max_col:
                                    max_col = col_idx

                        if len(row_cells_map) >= 2 and max_col >= 0:
                            dense_row = [row_cells_map.get(i, "") for i in range(max_col + 1)]
                            writer.writerow(dense_row)

                return buf.getvalue().strip()
        except Exception as e:
            logger.warning(f"Native XLSX extraction error: {e}")
            return ""

    @classmethod
    def process_uploaded_file(cls, filename: str, file_bytes: bytes) -> str:
        """
        Auto-detects file type and extracts normalized text suitable for the ProcurementParserTool.
        """
        ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
        
        if ext == "pdf":
            return cls.extract_text_from_pdf(file_bytes)
        elif ext in ["xlsx", "xls"]:
            return cls.extract_from_excel(file_bytes)
        elif ext == "csv":
            for enc in ["utf-8", "latin1", "cp1252"]:
                try:
                    return file_bytes.decode(enc)
                except UnicodeDecodeError:
                    continue
            return file_bytes.decode("utf-8", errors="ignore")
        elif ext in ["txt", "json"]:
            return file_bytes.decode("utf-8", errors="ignore")
        else:
            return file_bytes.decode("utf-8", errors="ignore")
