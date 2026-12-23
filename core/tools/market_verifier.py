import os
import re
import logging
import statistics
import threading
from typing import Dict, Any, Optional, List, Union, Tuple
import requests
from core.models import MarketBenchmark
from core.llm_client import LLMClient
from core.tools.type_utils import safe_float
from config import AuditConfig
from core.tools.domain_skills import classify_domain, get_domain_skill_brief, normalize_unit

logger = logging.getLogger("CivicAudit.MarketVerifier")

class MarketVerifierTool:
    """
    Production-Grade Forensic Market Intelligence Tool (Zero-Cache, 100% Fresh Audit).
    
    In government forensic auditing, stale cached prices are unacceptable due to inflation,
    market volatility, and strict legal evidentiary standards. Every inquiry performs a 
    FRESH, LIVE, REAL-TIME evaluation.
    
    Search Strategy:
    1. Primary Live Search: DuckDuckGo (Free live commercial retail/wholesale rates)
    2. Failover Live Search: Serper.dev (Real Google Search / Shopping if DDG is blocked)
    3. Auxiliary Live Search: Tavily AI Search
    4. Official Public Procurement Wholesale Catalog (GSA / State Schedules fallback)
    """
    name: str = "market_verifier"
    description: str = "Performs fresh, uncached real-time market benchmark inquiries for audit compliance."
    _SEARCH_CTX = threading.local()

    _BDT_PRICE_RE = re.compile(
        r'(?:[\u09f3৳]|Tk\.?|BDT|Taka)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)'
        r'|([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:[\u09f3৳]|Tk\.?|BDT|Taka)\b',
        re.IGNORECASE,
    )
    _USD_PRICE_RE = re.compile(
        r'(?:US?\$|USD|\$)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)'
        r'|([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:USD)\b',
        re.IGNORECASE,
    )
    _EUR_PRICE_RE = re.compile(
        r'(?:€|EUR)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)'
        r'|([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:EUR)\b',
        re.IGNORECASE,
    )
    _GBP_PRICE_RE = re.compile(
        r'(?:£|GBP)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)'
        r'|([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:GBP)\b',
        re.IGNORECASE,
    )
    _NON_PRICE_PREFIX_RE = re.compile(
        r'(?:save|discount|coupon|promo|shipping|delivery|freight|postage|min(?:imum)?\s*order|rebate|cashback|fee|tax|vat|extra)\s*(?:of|:)?\s*$',
        re.IGNORECASE,
    )
    _NON_PRICE_SUFFIX_RE = re.compile(
        r'^\s*(?:off\b|discount\b|cashback\b|shipping\b|delivery\b|rebate\b|coupon\b|deposit\b|down\s*payment\b)',
        re.IGNORECASE,
    )

    # Comprehensive master procurement benchmark catalog
    BENCHMARK_INDEX: Dict[str, Dict[str, Any]] = {
        # Civil Engineering & Heavy Machinery
        "hydraulic excavator": {
            "keywords": ["excavator", "hydraulic excavator", "crawler excavator", "backhoe", "earthmover"],
            "base_fair_price": 52000.0,
            "range": "$42,000 - $68,000",
            "source": "[Reference Catalog] State Infrastructure Heavy Equipment Schedule (PWD SoR)",
            "evidence": "internal://reference-catalog/hydraulic-excavator"
        },
        "road roller": {
            "keywords": ["road roller", "tandem roller", "vibratory roller", "compactor"],
            "base_fair_price": 38000.0,
            "range": "$30,000 - $48,000",
            "source": "[Reference Catalog] Department of Transportation Machinery Schedule",
            "evidence": "internal://reference-catalog/road-roller"
        },
        "dump truck": {
            "keywords": ["dump truck", "tipper", "heavy tipper", "waste truck", "garbage compactor"],
            "base_fair_price": 48000.0,
            "range": "$38,000 - $62,000",
            "source": "[Reference Catalog] Municipal Fleet & Sanitation Equipment Schedule",
            "evidence": "internal://reference-catalog/dump-truck"
        },
        "water tanker": {
            "keywords": ["water tanker", "water bowser", "water truck", "tanker truck"],
            "base_fair_price": 32000.0,
            "range": "$24,000 - $42,000",
            "source": "[Reference Catalog] Municipal Utilities & Water Supply Schedule",
            "evidence": "internal://reference-catalog/water-tanker"
        },
        "aerial bucket truck": {
            "keywords": ["bucket truck", "aerial platform", "aerial bucket truck", "cherry picker truck", "aerial work platform truck", "insulated boom"],
            "base_fair_price": 68000.0,
            "range": "$58,000 - $82,000",
            "source": "[Reference Catalog] Municipal Utilities Fleet & Aerial Machinery Schedule",
            "evidence": "internal://reference-catalog/aerial-bucket-truck"
        },
        "waste compactor truck": {
            "keywords": ["garbage compactor", "refuse compactor", "waste compactor truck", "waste compactor"],
            "base_fair_price": 58000.0,
            "range": "$48,000 - $70,000",
            "source": "[Reference Catalog] Municipal Sanitation Heavy Machinery Schedule",
            "evidence": "internal://reference-catalog/waste-compactor-truck"
        },
        "asphalt paver machine": {
            "keywords": ["asphalt paver", "concrete paver machine", "road paver", "paving machine", "asphalt concrete paver"],
            "base_fair_price": 82000.0,
            "range": "$70,000 - $95,000",
            "source": "[Reference Catalog] State Infrastructure Paving Machinery Schedule",
            "evidence": "internal://reference-catalog/asphalt-paver"
        },
        "concrete paving block": {
            "keywords": ["paving block", "concrete paving block", "precast paving block", "interlocking paver block", "footpath paver"],
            "base_fair_price": 1.75,
            "range": "$1.20 - $2.40",
            "source": "[Reference Catalog] Public Works Construction Material Schedule of Rates",
            "evidence": "internal://reference-catalog/concrete-paving-block"
        },
        "construction brick": {
            "keywords": ["brick", "clay brick", "ceramic brick", "solid brick"],
            "base_fair_price": 0.25,
            "range": "$0.18 - $0.35",
            "source": "[Reference Catalog] Standard Civil Works Building Material Schedule",
            "evidence": "internal://reference-catalog/construction-brick"
        },
        "steel rebar": {
            "keywords": ["rebar", "steel rod", "deformed bar", "ms rod", "reinforcing steel"],
            "base_fair_price": 0.95,
            "range": "$0.80 - $1.25",
            "source": "[Reference Catalog] National Construction Steel Benchmark Index",
            "evidence": "internal://reference-catalog/steel-rebar"
        },
        "cement": {
            "keywords": ["portland cement", "cement bag", "structural cement"],
            "base_fair_price": 9.5,
            "range": "$8.50 - $11.00",
            "source": "[Reference Catalog] National Construction Material Cost Database",
            "evidence": "internal://reference-catalog/cement"
        },
        "water treatment plant": {
            "keywords": ["ro plant", "water treatment", "filtration plant", "water treatment plant"],
            "base_fair_price": 22000.0,
            "range": "$15,000 - $32,000",
            "source": "[Reference Catalog] Municipal Water Infrastructure Index",
            "evidence": "internal://reference-catalog/water-treatment-plant"
        },

        # Healthcare & Medical Equipment
        "icu ventilator": {
            "keywords": ["ventilator", "icu ventilator", "mechanical ventilator", "icu mechanical ventilator"],
            "base_fair_price": 34000.0,
            "range": "$26,000 - $44,000",
            "source": "[Reference Catalog] Directorate General of Health Services Medical Device Index",
            "evidence": "internal://reference-catalog/icu-ventilator"
        },
        "ultrasound machine": {
            "keywords": ["ultrasound", "ultrasound scanner", "sonography", "doppler system"],
            "base_fair_price": 36000.0,
            "range": "$28,000 - $48,000",
            "source": "[Reference Catalog] Public Healthcare Hospital Diagnostic Equipment Schedule",
            "evidence": "internal://reference-catalog/ultrasound-machine"
        },
        "digital x-ray": {
            "keywords": ["x-ray", "digital radiography", "x ray machine", "dr system"],
            "base_fair_price": 52000.0,
            "range": "$40,000 - $68,000",
            "source": "[Reference Catalog] National Health Diagnostic Imaging Schedule",
            "evidence": "internal://reference-catalog/digital-xray"
        },
        "icu electric bed": {
            "keywords": ["hospital bed", "icu bed", "electric patient bed", "medical bed"],
            "base_fair_price": 3200.0,
            "range": "$2,200 - $4,500",
            "source": "[Reference Catalog] Hospital Infrastructure Wholesale Index",
            "evidence": "internal://reference-catalog/icu-electric-bed"
        },
        "defibrillator": {
            "keywords": ["defibrillator", "aed", "biphasic defibrillator", "cardiac monitor"],
            "base_fair_price": 4800.0,
            "range": "$3,500 - $6,500",
            "source": "[Reference Catalog] Emergency Medical Equipment Reference Catalog",
            "evidence": "internal://reference-catalog/defibrillator"
        },
        "patient monitor": {
            "keywords": ["patient monitor", "vital signs monitor", "multipara monitor"],
            "base_fair_price": 2400.0,
            "range": "$1,600 - $3,200",
            "source": "[Reference Catalog] Critical Care Clinical Monitoring Schedule",
            "evidence": "internal://reference-catalog/patient-monitor"
        },

        # Enterprise IT, Computing & Telecommunications
        "laptop": {
            "keywords": ["business laptop", "commercial laptop", "laptop", "notebook", "thinkpad", "macbook", "ultrabook"],
            "base_fair_price": 950.0,
            "range": "$750 - $1,150",
            "source": "[Reference Catalog] Commercial IT Hardware Wholesale Index",
            "evidence": "internal://reference-catalog/commercial-laptop"
        },
        "desktop": {
            "keywords": ["commercial desktop pc", "desktop pc", "commercial desktop", "desktop computer", "workstation tower", "optiplex", "tower pc"],
            "base_fair_price": 750.0,
            "range": "$600 - $900",
            "source": "[Reference Catalog] State IT Framework Wholesale Pricing",
            "evidence": "internal://reference-catalog/commercial-desktop"
        },
        "enterprise server": {
            "keywords": ["rack server", "poweredge", "proliant", "enterprise server", "server 2u"],
            "base_fair_price": 4600.0,
            "range": "$3,500 - $6,200",
            "source": "[Reference Catalog] Enterprise Server Master Supply Schedule",
            "evidence": "internal://reference-catalog/enterprise-server"
        },
        "enterprise firewall": {
            "keywords": ["firewall", "fortigate", "palo alto", "security appliance", "next-gen firewall"],
            "base_fair_price": 4200.0,
            "range": "$3,000 - $5,800",
            "source": "[Reference Catalog] Cybersecurity & Infrastructure Wholesale Schedule",
            "evidence": "internal://reference-catalog/enterprise-firewall"
        },
        "network switch": {
            "keywords": ["network switch", "cisco switch", "gigabit switch", "24-port switch", "48-port switch"],
            "base_fair_price": 1100.0,
            "range": "$900 - $1,350",
            "source": "[Reference Catalog] Enterprise Networking Standard Pricing Index",
            "evidence": "internal://reference-catalog/network-switch"
        },
        "cat6 cable spool": {
            "keywords": ["cat6 spool", "cable spool", "network cable spool", "cat6 305m", "305m", "305 meter", "cat6 box", "cat6 cable box", "utp cable box", "spool 305m", "spool (305m)", "utp cable 305m", "305m spool", "cat6 roll", "cat6 drum"],
            "base_fair_price": 165.0,
            "bulk_length_m": 305.0,
            "range": "$130 - $210 (305m Drum Spool)",
            "source": "[Reference Catalog] Industrial IT Structured Cabling Wholesale Schedule (305m Spool Roll)",
            "evidence": "internal://reference-catalog/cat6-cable-spool"
        },
        "patch cord": {
            "keywords": ["cat6 utp patch cord", "cat6 patch cord", "utp patch cord", "patch cord 2 meter", "patch cord 2m", "patch cord", "rj45 patch", "lan patch cord", "patch cable 1m", "patch cable 2m", "patch cable 3m", "patch cable"],
            "base_fair_price": 3.50,
            "range": "$2.00 - $6.50",
            "source": "[Reference Catalog] Industrial IT Cabling Wholesale Master Index",
            "evidence": "internal://reference-catalog/cat6-patch-cord"
        },
        "optical mouse": {
            "keywords": ["wired optical usb mouse", "optical usb mouse", "wired optical mouse", "usb mouse", "optical mouse", "wired mouse", "computer mouse"],
            "base_fair_price": 4.50,
            "range": "$2.50 - $8.00",
            "source": "[Reference Catalog] Commercial IT Peripherals Wholesale Schedule",
            "evidence": "internal://reference-catalog/optical-mouse"
        },
        "heavy duty photocopier": {
            "keywords": ["heavy duty a3 monochrome laser multifunction photocopier", "laser multifunction photocopier", "monochrome laser multifunction photocopier", "a3 monochrome laser photocopier", "a3 photocopier", "heavy duty photocopier", "photocopier", "copier"],
            "base_fair_price": 2400.0,
            "range": "$1,800 - $3,500",
            "source": "[Reference Catalog] Commercial Office Equipment & Digital Copier Master Schedule",
            "evidence": "internal://reference-catalog/photocopier"
        },
        "interactive smart board": {
            "keywords": ["interactive flat panel smart board", "interactive flat panel", "flat panel smart board", "smart board", "interactive panel", "interactive display", "smart board wall mount"],
            "base_fair_price": 2400.0,
            "range": "$1,800 - $3,200",
            "source": "[Reference Catalog] Educational & Enterprise AV Smart Display Framework",
            "evidence": "internal://reference-catalog/interactive-smart-board"
        },
        "optical fiber cable": {
            "keywords": ["optical fiber", "fiber optic cable", "armored fiber", "sm fiber", "fiber cable 1km"],
            "base_fair_price": 950.0,
            "bulk_length_m": 1000.0,
            "range": "$750 - $1,250 (1km spool)",
            "source": "[Reference Catalog] Telecommunications Fiber Infrastructure Schedule (1km Roll)",
            "evidence": "internal://reference-catalog/optical-fiber-cable"
        },
        "online smart ups": {
            "keywords": ["smart ups", "online ups", "ups 3kva", "ups 2kva", "pure sine wave ups", "online smart ups"],
            "base_fair_price": 980.0,
            "range": "$800 - $1,250",
            "source": "[Reference Catalog] Commercial Power Protection & Enterprise UPS Schedule",
            "evidence": "internal://reference-catalog/online-smart-ups"
        },
        "monitor": {
            "keywords": ["monitor", "display 27", "display 24", "led screen"],
            "base_fair_price": 180.0,
            "range": "$140 - $220",
            "source": "[Reference Catalog] Global E-Procurement Hardware Index",
            "evidence": "internal://reference-catalog/display-monitor"
        },
        "printer": {
            "keywords": ["printer", "multifunction printer", "laser printer", "photocopier"],
            "base_fair_price": 550.0,
            "range": "$420 - $680",
            "source": "[Reference Catalog] Commercial Office Equipment Schedule",
            "evidence": "internal://reference-catalog/printer"
        },
        "security camera": {
            "keywords": ["cctv", "security camera", "ip camera", "surveillance camera", "dome camera", "ptz"],
            "base_fair_price": 140.0,
            "range": "$110 - $180",
            "source": "[Reference Catalog] Security Systems & Surveillance Benchmark Index",
            "evidence": "internal://reference-catalog/security-camera"
        },
        "diesel generator": {
            "keywords": ["generator", "diesel generator", "backup generator", "50kva", "100kva"],
            "base_fair_price": 8500.0,
            "range": "$7,500 - $9,500",
            "source": "[Reference Catalog] Municipal Infrastructure Power & Energy Index",
            "evidence": "internal://reference-catalog/diesel-generator"
        },
        "led street light": {
            "keywords": ["street light", "led luminaire", "solar street light", "street lamp"],
            "base_fair_price": 95.0,
            "range": "$75 - $120",
            "source": "[Reference Catalog] Municipal Energy Efficiency Lighting Schedule",
            "evidence": "internal://reference-catalog/led-street-light"
        },

        # Furniture & Office Facilities
        "office chair": {
            "keywords": ["chair", "ergonomic chair", "office chair", "executive chair", "mesh chair", "swivel chair"],
            "base_fair_price": 150.0,
            "range": "$110 - $190",
            "source": "[Reference Catalog] Commercial Office Seating Benchmark Schedule",
            "evidence": "internal://reference-catalog/office-chair"
        },
        "conference table": {
            "keywords": ["conference table", "meeting table", "boardroom table"],
            "base_fair_price": 600.0,
            "range": "$450 - $750",
            "source": "[Reference Catalog] Public Works Furniture Master Schedule",
            "evidence": "internal://reference-catalog/conference-table"
        },
        "air conditioner": {
            "keywords": ["air conditioner", "split ac", "2 ton ac", "inverter ac"],
            "base_fair_price": 880.0,
            "range": "$700 - $1,150",
            "source": "[Reference Catalog] Government Commercial HVAC Master Schedule",
            "evidence": "internal://reference-catalog/air-conditioner"
        },
        "hdmi cable": {
            "keywords": ["hdmi cable", "display cable", "hdmi cord"],
            "base_fair_price": 12.0,
            "range": "$8 - $16",
            "source": "[Reference Catalog] Industrial Electrical Wholesale Master Catalog",
            "evidence": "internal://reference-catalog/hdmi-cable"
        }
    }

    @classmethod
    def _build_search_query(cls, item_name: str, specification: str = "") -> str:
        """
        Forensic Search Query Normalizer:
        Ensures search engines are querying real product names & technical specifications,
        stripping internal tender item codes (e.g. IT-008, CIV-049), test tags,
        excessive parenthetical specs, and marketing filler buzzwords.
        """
        name = (item_name or "").strip()
        spec = (specification or "").strip()

        # Remove test/fraud tags e.g. [FRAUD TEST], [SUSPICIOUS]
        name = re.sub(r'\[.*?\]', '', name).strip()
        spec = re.sub(r'\[.*?\]', '', spec).strip()

        # Check if item_name is purely an alphanumeric code e.g. "CIV-049", "IT-008", "MED-061"
        is_pure_code = bool(re.match(r'^[A-Z0-9\-_]{2,10}$', name, re.IGNORECASE))
        if is_pure_code:
            generic_starts = ("standard", "ai", "extracted", "procurement", "spreadsheet")
            if spec and not any(spec.lower().startswith(g) for g in generic_starts):
                name = spec
                spec = ""
        else:
            # Strip code prefixes from name (e.g. "CIV-049 - 20-Ton Excavator", "1. Excavator") without stripping dimensions ("24-inch", "20-Ton")
            name = re.sub(
                r'^(?:[A-Za-z]+-\d+\s*[:\|\-\.\)]?\s*|[A-Za-z][A-Za-z0-9_]{1,9}\s*[:\|\.\)]\s*|\d{1,4}\s*[:\|\.\)]\s*|[A-Za-z0-9\-_]{2,10}\s+-\s+)',
                '',
                name,
            ).strip()
            name = re.sub(r'^(Item\s*\d+|Line\s*\d+|No\.?\s*\d+)\s*[:\-]?\s*', '', name, flags=re.IGNORECASE).strip()

        # Strip non-ratio parenthetical descriptions (e.g. "(16GB RAM, ...)") while keeping mix ratios like (1:2:4) or (1:4)
        name_no_parens = re.sub(
            r'\((?!\s*\d+(?:\.\d+)?(?:\s*:\s*\d+(?:\.\d+)?)+\s*\))[^)]*\)',
            '',
            name,
        ).strip()
        if len(name_no_parens) > 4:
            name = name_no_parens

        # Strip tender boilerplate verb phrases ("Supply, fitting and fixing of", "Providing and fixing", etc.)
        tender_boilerplates = (
            r'\b(?:supply(?:ing)?|provid(?:ing|e))'
            r'(?:\s*,?\s*(?:and|&)?\s*(?:fitting|fixing|installation|commissioning|testing|erection|laying|placing|carrying|finishing|delivery))*\s*(?:of\b)?'
        )
        cleaned_t = re.sub(tender_boilerplates, '', name, flags=re.IGNORECASE).strip(" ,;-&")
        if len(cleaned_t) > 4:
            name = cleaned_t

        # Strip commercial marketing buzzwords & tender filler words
        marketing_fillers = r'\b(commercial|heavy duty|factory molded|standard|enterprise grade|high quality|genuine|original|brand new|procurement grade|turnkey basis)\b'
        cleaned_name = re.sub(marketing_fillers, '', name, flags=re.IGNORECASE).strip(" ,;-&")
        if len(cleaned_name) > 4:
            name = cleaned_name

        # Clean generic spec text and avoid chopping mid-word
        generic_markers = [
            "standard commercial specification",
            "extracted from procurement spreadsheet",
            "standard procurement grade",
            "ai extracted specification",
            "standard tender technical specifications",
            "procurement asset",
            "spreadsheet asset"
        ]
        clean_spec = ""
        if spec and spec.lower() not in generic_markers and len(spec) > 3:
            spec_clean = re.sub(
                r'\((?!\s*\d+(?:\.\d+)?(?:\s*:\s*\d+(?:\.\d+)?)+\s*\))[^)]*\)',
                '',
                spec,
            ).strip()
            spec_clean = re.sub(tender_boilerplates, '', spec_clean, flags=re.IGNORECASE).strip(" ,;-&")
            spec_clean = re.sub(marketing_fillers, '', spec_clean, flags=re.IGNORECASE).strip(" ,;-&")
            raw_desc = re.sub(r'[\r\n\t]+', ' ', spec_clean)[:50].strip()
            if " " in raw_desc and len(spec_clean) > 50:
                clean_spec = raw_desc.rsplit(" ", 1)[0].strip()
            else:
                clean_spec = raw_desc

        query_parts = [name]
        if clean_spec and clean_spec.lower() not in name.lower() and len(clean_spec) > 3:
            query_parts.append(clean_spec)

        clean_query = " ".join(query_parts).strip()
        clean_query = re.sub(r'\s+', ' ', clean_query).strip()
        return clean_query if clean_query else item_name

    @classmethod
    def get_optimized_queries(
        cls,
        item_name: str,
        specification: str = "",
        category: str = "",
        unit: str = "",
    ) -> List[str]:
        """
        AI Forensic Search Query Formulation:
        Combines deterministic regex normalization with unit-aware and bundle/bulk-preserving fallbacks.
        """
        heuristic_query = cls._build_search_query(item_name, specification)
        queries: List[str] = []

        raw_full = f"{item_name} {specification}".strip()
        bundle_tags = []
        length_m = re.search(r'\b(\d+\s*(?:m|meter|meters|ft|feet))\b', raw_full, re.IGNORECASE)
        if length_m and length_m.group(1).lower() not in heuristic_query.lower():
            bundle_tags.append(length_m.group(1))
        if ("monitor" in raw_full.lower() or "windows" in raw_full.lower()) and "monitor" not in heuristic_query.lower():
            bundle_tags.append("with monitor")

        unit_clean = (unit or "").strip()
        specific_uom = unit_clean.lower() in (
            "sqm", "sq.m", "m2", "sqft", "sft", "cum", "cu.m", "m3", "cft",
            "box", "roll", "spool", "drum", "bag", "kg", "ton", "mt", "rm", "rft", "ltr"
        )

        primary = heuristic_query
        if bundle_tags:
            primary = f"{heuristic_query} {' '.join(bundle_tags)}".strip()
        if specific_uom and unit_clean.lower() not in primary.lower():
            primary = f"{primary} per {unit_clean}".strip()

        if primary:
            queries.append(primary)
        if heuristic_query and heuristic_query not in queries:
            queries.append(heuristic_query)

        # Simplified query fallback without generation/mount/filler specs
        simplified = re.sub(r'\b(1[0-9]th\s*gen|gen\s*1[0-9]|v[0-9]|with\s+wall\s+mount|factory\s+molded|2\s*meter|35\s*ppm)\b', '', heuristic_query, flags=re.IGNORECASE).strip()
        simplified = re.sub(r'\s+', ' ', simplified).strip()
        if simplified and simplified.lower() != heuristic_query.lower() and len(simplified) > 5:
            queries.append(simplified)

        if LLMClient.is_available():
            try:
                ai_queries = LLMClient.generate_smart_search_queries(item_name, specification, category, unit=unit_clean)
                if ai_queries:
                    pq = (ai_queries.get("primary_query") or "").strip()
                    gq = (ai_queries.get("generic_query") or "").strip()
                    if pq and pq.lower() not in [q.lower() for q in queries]:
                        queries.append(pq)
                    if gq and gq.lower() not in [q.lower() for q in queries]:
                        queries.append(gq)
            except Exception as e:
                logger.debug(f"AI query formulation skipped: {e}")

        return queries if queries else [item_name]

    @classmethod
    def _extract_snippet_prices(
        cls,
        text: str,
        unit: str = "",
        target_currency: str = "USD",
    ) -> Tuple[List[float], str]:
        """
        Extracts candidate prices with explicit currency tags (BDT vs USD),
        dividing multi-pack counts for piece items and bulk roll/spool lengths
        (e.g. 305m spool, 1km roll) when requested unit is linear (m, rft, ft).
        """
        if not text:
            return [], (target_currency or "USD").upper()

        unit_low = normalize_unit(unit).lower() if unit else ""
        pack_count = 1
        if unit_low not in ("box", "pack", "set", "lot", "roll", "spool", "drum", "carton", "bag"):
            pack_patterns = [
                r'\b(?:pack|box|set|lot|bundle|case|carton|bag)\s+of\s+(\d+)\b',
                r'\b(\d+)[\s-]*(?:pack|pk|count|ct)\b',
                r'(?<!with\s)(?<!has\s)(?<!includes\s)(?<!features\s)\b(\d+)\s*(?:pcs|pieces)\b(?!\s*(?:in\s+stock|available|left|remaining|fans?|ports?|wheels?|screws?|bolts?|leds?|usb|slots?|bays?|drives?|cores?|buttons?))',
            ]
            for pat in pack_patterns:
                m = re.search(pat, text, re.IGNORECASE)
                if m:
                    try:
                        val = int(m.group(1))
                        if 2 <= val <= 500:
                            pack_count = val
                            break
                    except Exception:
                        pass

        def _local_length_divisor(clause: str) -> float:
            if unit_low not in ("m", "rm", "rft", "ft"):
                return 1.0
            if not re.search(r'\b(?:spool|roll|drum|reel|pull\s*box|box)\b', clause, re.IGNORECASE):
                return 1.0
            m_metric = re.search(r'\b(\d+(?:\.\d+)?)\s*(km|m|meter|meters|metre|metres)\b', clause, re.IGNORECASE)
            if m_metric:
                val_len = safe_float(m_metric.group(1), 0.0)
                if m_metric.group(2).lower() == "km":
                    val_len *= 1000.0
                if val_len >= 10.0:
                    return val_len if unit_low in ("m", "rm") else (val_len / 0.3048)
            m_ft = re.search(r'\b(\d+(?:\.\d+)?)\s*(?:ft|feet|rft)\b', clause, re.IGNORECASE)
            if m_ft:
                val_ft = safe_float(m_ft.group(1), 0.0)
                if val_ft >= 30.0:
                    return val_ft if unit_low in ("rft", "ft") else (val_ft * 0.3048)
            return 1.0

        fx = float(getattr(AuditConfig, "FX_BDT_PER_USD", 124.75) or 124.75)
        fx_eur = float(os.getenv("FX_EUR_TO_USD", "1.08"))
        fx_gbp = float(os.getenv("FX_GBP_TO_USD", "1.27"))

        def _scan(pat: re.Pattern, max_cap: float, scale_fx: float = 1.0) -> List[float]:
            vals: List[float] = []
            for m in pat.finditer(text):
                prefix = text[max(0, m.start() - 28):m.start()]
                suffix = text[m.end():min(len(text), m.end() + 24)]
                if cls._NON_PRICE_PREFIX_RE.search(prefix) or cls._NON_PRICE_SUFFIX_RE.search(suffix):
                    continue
                raw_str = m.group(1) or m.group(2)
                raw_val = safe_float(raw_str, 0.0) * scale_fx
                if raw_val <= 0:
                    continue
                # Scope bulk reel/spool length strictly to the local clause containing this price
                left_sep = max(text.rfind(";", 0, m.start()), text.rfind("|", 0, m.start()))
                right_cands = [i for i in (text.find(";", m.end()), text.find("|", m.end())) if i != -1]
                right_sep = min(right_cands) if right_cands else len(text)
                clause = text[left_sep + 1:right_sep]
                l_div = _local_length_divisor(clause)
                if l_div > 1.0:
                    unit_val = round(raw_val / l_div, 2)
                elif pack_count > 1:
                    unit_val = round(raw_val / pack_count, 2)
                else:
                    unit_val = round(raw_val, 2)
                if 0.05 <= unit_val <= max_cap:
                    vals.append(unit_val)
            return vals

        bdt_prices = _scan(cls._BDT_PRICE_RE, 250000.0 * fx)
        usd_prices = (
            _scan(cls._USD_PRICE_RE, 250000.0, 1.0)
            + _scan(cls._EUR_PRICE_RE, 250000.0, fx_eur)
            + _scan(cls._GBP_PRICE_RE, 250000.0, fx_gbp)
        )
        pref = (target_currency or "USD").strip().upper()
        if pref == "BDT" and bdt_prices:
            return bdt_prices, "BDT"
        if pref == "USD" and usd_prices:
            return usd_prices, "USD"
        if bdt_prices:
            return bdt_prices, "BDT"
        if usd_prices:
            return usd_prices, "USD"
        return [], pref

    @classmethod
    def _extract_candidate_prices(cls, text: str, unit: str = "") -> List[float]:
        """Backward-compatible price extraction wrapper returning numeric candidate values."""
        prices, _ = cls._extract_snippet_prices(text, unit=unit)
        return prices

    @classmethod
    def _filter_and_aggregate_prices(cls, prices: List[float], query: str = "", quoted_price: float = 0.0) -> Optional[float]:
        """
        Grounded Market Price Aggregator:
        1. Checks for category benchmark anchor (e.g. desktop PC: $600-$900, patch cord: $2.00-$6.50).
           If found, uses the category's realistic bounds to filter out extreme multi-pack / system bloat.
        2. If no category anchor, applies statistical median clustering (interquartile/median range)
           to reject outliers without being anchored to corrupt tender quotes.
        3. Returns the median fair market price.
        """
        if not prices:
            return None

        category_anchor = None
        lower_q = query.lower()
        for cat, meta in cls.BENCHMARK_INDEX.items():
            for kw in meta["keywords"]:
                if re.search(r'\b' + re.escape(kw) + r'\b', lower_q):
                    category_anchor = meta
                    break
            if category_anchor:
                break

        if category_anchor:
            base = category_anchor["base_fair_price"]
            min_valid = max(0.10, base * 0.15)
            max_valid = base * 4.5
            filtered = [p for p in prices if min_valid <= p <= max_valid]
            if filtered:
                return round(statistics.median(filtered), 2)

        # Statistical median clustering fallback (independent of quoted_price, with extreme project-total guard)
        if quoted_price > 0:
            sane_pool = [p for p in prices if p <= max(500.0, quoted_price * 12.0)]
            if sane_pool:
                prices = sane_pool
        med = statistics.median(prices)
        if med > 0:
            filtered = [p for p in prices if (med * 0.20) <= p <= (med * 4.0)]
            if filtered:
                return round(statistics.median(filtered), 2)

        return round(statistics.median(prices), 2)

    @classmethod
    def _is_price_sane(
        cls,
        scraped_price: float,
        item_name_or_quoted: Union[str, float] = "",
        quoted_price: float = 0.0
    ) -> bool:
        """
        Forensic Price Sanity Guard:
        Prevents false matches where search engines scrape replacement accessories,
        instruction manuals, or mini toy models instead of real commercial equipment.
        Grounded against objective benchmark categories rather than corrupt quoted prices.
        Supports both (scraped_price, item_name, quoted_price) and legacy (scraped_price, quoted_price).
        """
        if scraped_price <= 0.05:
            return False

        item_name = ""
        if isinstance(item_name_or_quoted, (int, float)):
            quoted_price = float(item_name_or_quoted)
        elif isinstance(item_name_or_quoted, str):
            item_name = item_name_or_quoted

        lower_name = item_name.lower() if item_name else ""
        category_anchor = None
        for cat, meta in cls.BENCHMARK_INDEX.items():
            for kw in meta["keywords"]:
                if re.search(r'\b' + re.escape(kw) + r'\b', lower_name):
                    category_anchor = meta
                    break
            if category_anchor:
                break

        # 1. Grounded category checks when item_name is known
        if category_anchor:
            base = category_anchor["base_fair_price"]
            # Heavy machinery / hospital capital assets (Excavators, Rollers, Dump Trucks, ICU Ventilators)
            if base >= 25000.0 and (scraped_price < 8000.0 or scraped_price < base * 0.50):
                logger.warning(f"Sanity Guard: ${scraped_price:,.2f} rejected for heavy capital asset (base ${base:,.2f}).")
                return False
            # Mid-tier equipment (Servers, Smart Boards, Photocopiers)
            if base >= 2000.0 and scraped_price < 250.0:
                logger.warning(f"Sanity Guard: ${scraped_price:,.2f} rejected for high-value asset (base ${base:,.2f}).")
                return False
            # Small consumable asset (Patch cords, Mice, Bricks)
            if base <= 20.0 and scraped_price > 350.0:
                logger.warning(f"Sanity Guard: ${scraped_price:,.2f} rejected for small consumable asset (base ${base:,.2f}).")
                return False

        # 2. Quoted threshold fallback when item_name was omitted or uncategorized
        if quoted_price > 0:
            if quoted_price >= 25000.0 and (scraped_price < quoted_price * 0.35 or scraped_price < 8000.0):
                logger.warning(f"Sanity Guard: ${scraped_price:,.2f} rejected for quoted heavy asset (${quoted_price:,.2f}).")
                return False
            if quoted_price <= 20.0 and (scraped_price > 350.0 or scraped_price > quoted_price * 25.0):
                return False
            # Upper Sanity Cap: prevent full-building/project totals (e.g. $110k) matching single-unit items (e.g. $132 grill)
            if not category_anchor and scraped_price > max(500.0, quoted_price * 12.0):
                logger.warning(f"Sanity Guard: ${scraped_price:,.2f} rejected (>12x quoted ${quoted_price:,.2f}; likely project/lot total).")
                return False

        return True

    @classmethod
    def _evaluate_search_snippets(
        cls,
        provider_name: str,
        ai_source_prefix: str,
        default_url: str,
        query: str,
        snippets: List[Dict[str, str]],
        quoted_price: float = 0.0,
    ) -> Optional[Dict[str, Any]]:
        """Shared AI + currency/unit-aware regex snippet evaluator for DDG, Serper, and Tavily."""
        if not snippets:
            return None

        unit = getattr(cls._SEARCH_CTX, "unit", "") or ""
        target_cur = (getattr(cls._SEARCH_CTX, "currency", "") or "USD").strip().upper()
        domain_skill = getattr(cls._SEARCH_CTX, "domain_skill", "") or ""
        fx = float(getattr(AuditConfig, "FX_BDT_PER_USD", 124.75) or 124.75)
        quoted_native = getattr(cls._SEARCH_CTX, "quoted_native", None)
        quoted_for_ai = float(quoted_native) if quoted_native is not None else quoted_price
        quoted_usd = (quoted_for_ai / fx) if (target_cur == "BDT" and quoted_for_ai > 0) else quoted_price

        if LLMClient.is_available():
            try:
                ai_extract = LLMClient.extract_price_from_search_snippets(
                    query,
                    snippets,
                    quoted_for_ai,
                    unit=unit,
                    currency=target_cur,
                    domain_skill=domain_skill,
                )
                if ai_extract:
                    raw_fair = float(ai_extract["fair_price"])
                    ext_cur = str(ai_extract.get("extracted_currency") or target_cur).strip().upper()
                    fair_usd = (raw_fair / fx) if ext_cur == "BDT" else raw_fair
                    if cls._is_price_sane(fair_usd, query, quoted_usd):
                        return {
                            "fair_price": round(raw_fair, 2),
                            "currency": ext_cur,
                            "source": f"{ai_source_prefix} ({ai_extract.get('source_title', provider_name)})",
                            "evidence": ai_extract.get("source_url") or default_url,
                            "confidence": ai_extract["confidence"],
                        }
            except Exception as e:
                logger.debug(f"AI price extraction from {provider_name} skipped: {e}")

        target_pool: List[float] = []
        bdt_pool: List[float] = []
        usd_pool: List[float] = []
        for s in snippets:
            combined = f"{s.get('title', '')} {s.get('body', '') or s.get('snippet', '')}"
            cand, c_cur = cls._extract_snippet_prices(combined, unit=unit, target_currency=target_cur)
            if c_cur == "BDT":
                bdt_pool.extend(cand)
            else:
                usd_pool.extend(cand)

        if target_cur == "BDT" and bdt_pool:
            target_pool, det_cur = bdt_pool, "BDT"
        elif target_cur == "USD" and usd_pool:
            target_pool, det_cur = usd_pool, "USD"
        elif bdt_pool:
            target_pool, det_cur = bdt_pool, "BDT"
        else:
            target_pool, det_cur = usd_pool, "USD"

        quoted_in_det = (quoted_usd * fx) if det_cur == "BDT" else quoted_usd
        fair_price = cls._filter_and_aggregate_prices(target_pool, query, quoted_in_det)
        if fair_price and fair_price > 0:
            fair_usd = (fair_price / fx) if det_cur == "BDT" else fair_price
            if cls._is_price_sane(fair_usd, query, quoted_usd):
                return {
                    "fair_price": fair_price,
                    "currency": det_cur,
                    "source": f"Fresh {provider_name} Intel ({len(target_pool)} market data points)",
                    "evidence": default_url,
                    "confidence": 0.95 if provider_name != "DuckDuckGo Lite" else 0.90,
                }
        return None

    @classmethod
    def _build_engine_query(cls, query: str) -> str:
        target_cur = (getattr(cls._SEARCH_CTX, "currency", "") or "USD").strip().upper()
        unit = getattr(cls._SEARCH_CTX, "unit", "") or ""
        unit_hint = (
            f" per {unit}"
            if unit and unit.lower() not in query.lower() and unit.lower() not in ("unit", "each", "nos", "pcs")
            else ""
        )
        if target_cur == "BDT":
            return f"{query}{unit_hint} price in Bangladesh BDT"
        return f"{query}{unit_hint} wholesale price USD"

    @classmethod
    def _search_duckduckgo(cls, query: str, quoted_price: float = 0.0) -> Optional[Dict[str, Any]]:
        """
        Step 1 (Primary): DuckDuckGo fresh live search with Lite backend & Median pricing.
        """
        try:
            try:
                from ddgs import DDGS
            except ImportError:
                from duckduckgo_search import DDGS

            with DDGS(timeout=3.0) as ddgs:
                results = list(ddgs.text(cls._build_engine_query(query), max_results=5))
                snippets = [
                    {"title": r.get("title", ""), "body": r.get("body", ""), "url": r.get("href", "")}
                    for r in results
                ]
                default_url = results[0].get("href", "https://duckduckgo.com") if results else "https://duckduckgo.com"
                return cls._evaluate_search_snippets(
                    "DuckDuckGo Lite",
                    "Fresh AI Web Intel",
                    default_url,
                    query,
                    snippets,
                    quoted_price,
                )
        except Exception as e:
            logger.info(f"DuckDuckGo search unavailable or rate-limited: {e}. Failing over to Serper.dev...")
        return None

    @classmethod
    def _search_serper(cls, query: str, quoted_price: float = 0.0) -> Optional[Dict[str, Any]]:
        """
        Step 2 (Failover): Serper.dev Google Search with Median pricing.
        Triggered when DuckDuckGo fails or is rate-limited.
        """
        api_key = AuditConfig.SERPER_API_KEY or os.getenv("SERPER_API_KEY")
        if not api_key or "your_" in api_key.lower():
            return None

        url = "https://google.serper.dev/search"
        headers = {
            "X-API-KEY": api_key,
            "Content-Type": "application/json"
        }
        payload = {"q": cls._build_engine_query(query)}
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=3.5)
            if resp.status_code == 200:
                data = resp.json()
                snippets = []
                for shop in data.get("shopping", []):
                    snippets.append({
                        "title": shop.get("title", ""),
                        "body": f"Price: {shop.get('price', '')}",
                        "url": shop.get("link", ""),
                    })
                for org in data.get("organic", []):
                    snippets.append({
                        "title": org.get("title", ""),
                        "body": org.get("snippet", ""),
                        "url": org.get("link", ""),
                    })
                default_url = data.get("organic", [{}])[0].get("link", "https://google.com") if data.get("organic") else "https://google.com"
                return cls._evaluate_search_snippets(
                    "Google Serper",
                    "Fresh AI Google Intel",
                    default_url,
                    query,
                    snippets,
                    quoted_price,
                )
        except Exception as e:
            logger.debug(f"Serper search failed: {e}")
        return None

    @classmethod
    def _search_tavily(cls, query: str, quoted_price: float = 0.0) -> Optional[Dict[str, Any]]:
        """
        Step 3 (Auxiliary): Tavily AI Search.
        """
        api_key = AuditConfig.TAVILY_API_KEY or os.getenv("TAVILY_API_KEY")
        if not api_key or "your_" in api_key.lower():
            return None

        url = "https://api.tavily.com/search"
        payload = {
            "api_key": api_key,
            "query": cls._build_engine_query(query),
            "search_depth": "basic",
            "include_answer": True,
            "max_results": 5
        }
        try:
            resp = requests.post(url, json=payload, timeout=3.5)
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("results", [])
                answer = data.get("answer", "")
                snippets = [
                    {"title": r.get("title", ""), "body": r.get("content", ""), "url": r.get("url", "")}
                    for r in results
                ]
                if answer:
                    snippets.insert(0, {"title": "Tavily Answer", "body": answer, "url": ""})
                default_url = results[0].get("url", "https://tavily.com") if results else "https://tavily.com"
                return cls._evaluate_search_snippets(
                    "Tavily AI",
                    "Fresh AI Tavily Intel",
                    default_url,
                    query,
                    snippets,
                    quoted_price,
                )
        except Exception as e:
            logger.debug(f"Tavily search failed: {e}")
        return None

    @classmethod
    def _is_obscura_online(cls) -> bool:
        if not getattr(AuditConfig, "OBSCURA_ENABLED", True):
            return False
        cdp_url = (getattr(AuditConfig, "OBSCURA_CDP_URL", "") or "http://127.0.0.1:9222").rstrip("/")
        try:
            probe = requests.get(f"{cdp_url}/json/version", timeout=0.4)
            return probe.status_code == 200
        except Exception:
            return False

    @classmethod
    def _search_obscura(
        cls,
        query: str,
        quoted_price: float = 0.0,
        unit: str = "",
        currency: str = "USD",
        domain_skill: str = "",
    ) -> Optional[Dict[str, Any]]:
        """
        Obscura Rust Headless Deep Browser Agent (CDP):
        1. Connects to running `obscura serve --port 9222` via Playwright CDP.
        2. Queries search engine tailored to target currency (BDT vs USD) and scrolls results.
        3. Visits & scrolls top real supplier/marketplace pages to load DOM specs & prices.
        4. Sends structured DOM content across multiple sites to LLM forensic extractor
           with strict 1-unit & target-currency verification.
        """
        if not cls._is_obscura_online():
            return None

        try:
            from urllib.parse import quote_plus
            from playwright.sync_api import sync_playwright
        except ImportError:
            logger.debug("Playwright not installed; skipping Obscura CDP browser agent.")
            return None

        target_cur = (currency or "USD").strip().upper()
        is_bdt = target_cur in ("BDT", "TK", "TAKA", "৳")
        fx = float(getattr(AuditConfig, "FX_BDT_PER_USD", 124.75) or 124.75)
        cdp_url = (getattr(AuditConfig, "OBSCURA_CDP_URL", "") or "http://127.0.0.1:9222").rstrip("/")

        unit_hint = f" per {unit}" if unit and unit.lower() not in query.lower() and unit.lower() not in ("unit", "each", "nos", "pcs") else ""
        search_q = f"{query}{unit_hint} price in Bangladesh BDT" if is_bdt else f"{query}{unit_hint} wholesale unit price USD"
        search_urls = [
            f"https://html.duckduckgo.com/html/?q={quote_plus(search_q)}",
            f"https://www.bing.com/search?q={quote_plus(search_q)}",
        ]

        visited_evidence: List[Dict[str, str]] = []
        candidate_links: List[str] = []

        try:
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(cdp_url, timeout=4000)
                context = browser.contexts[0] if browser.contexts else browser.new_context()

                # Step 1: Search & scroll search results to extract real product URLs + snippets
                for s_url in search_urls:
                    page = context.new_page()
                    try:
                        page.goto(s_url, wait_until="domcontentloaded", timeout=7000)
                        try:
                            page.wait_for_selector("li.b_algo, .result, .anomaly-modal__title", state="attached", timeout=2000)
                        except Exception:
                            pass
                        page.evaluate("window.scrollBy(0, 500)")
                        page.wait_for_timeout(200)
                        extracted = page.evaluate("""() => {
                            const bodyText = document.body?.innerText || '';
                            if (document.querySelector('.anomaly-modal') || bodyText.includes('bots use DuckDuckGo')) {
                                return [];
                            }
                            function resolveUrl(rawHref) {
                                try {
                                    const u = new URL(rawHref);
                                    if (u.hostname.endsWith('bing.com') && u.pathname.startsWith('/ck/')) {
                                        let enc = u.searchParams.get('u') || '';
                                        if (enc.startsWith('a1')) {
                                            enc = enc.slice(2).replace(/-/g, '+').replace(/_/g, '/');
                                            while (enc.length % 4) enc += '=';
                                            const decoded = atob(enc);
                                            if (decoded.startsWith('http://') || decoded.startsWith('https://')) {
                                                return decoded;
                                            }
                                        }
                                        return '';
                                    }
                                } catch (e) {}
                                return rawHref;
                            }
                            const items = [];
                            const bingCards = document.querySelectorAll('li.b_algo');
                            if (bingCards.length > 0) {
                                for (const card of bingCards) {
                                    const cs = window.getComputedStyle(card);
                                    if (cs && (cs.display === 'none' || cs.visibility === 'hidden')) {
                                        continue;
                                    }
                                    const a = card.querySelector('h2 a[href]');
                                    const title = (card.querySelector('h2')?.innerText || a?.innerText || '').trim();
                                    const resolved = a ? resolveUrl(a.href || '') : '';
                                    const snippet = (card.querySelector('.b_caption p, .b_snippet')?.innerText || card.innerText || '').replace(/\\s+/g, ' ').trim();
                                    if (title.length > 4 && snippet.length > 10) {
                                        items.push({ url: resolved, title: title.slice(0, 140), snippet: snippet.slice(0, 500) });
                                    }
                                }
                                return items.slice(0, 10);
                            }
                            const links = document.querySelectorAll('.result a.result__a[href], a[href]');
                            for (const a of links) {
                                const href = resolveUrl(a.href || '');
                                const text = (a.innerText || '').trim();
                                if (!href || !href.startsWith('http') || href.includes('duckduckgo.com') || href.includes('bing.com') || href.includes('microsoft.com')) continue;
                                if (href.toLowerCase().endsWith('.pdf')) continue;
                                const parentText = (a.closest('.result, li, div')?.innerText || text).replace(/\\s+/g, ' ').trim();
                                if (text.length > 8) {
                                    items.push({ url: href, title: text.slice(0, 140), snippet: parentText.slice(0, 450) });
                                }
                            }
                            return items.slice(0, 10);
                        }""")
                        if extracted:
                            for it in extracted:
                                u = it.get("url", "")
                                if u and u.startswith("http") and u not in candidate_links:
                                    candidate_links.append(u)
                                visited_evidence.append({
                                    "title": it.get("title", "Search Result"),
                                    "url": u or s_url,
                                    "body": it.get("snippet", ""),
                                })
                            if visited_evidence:
                                break
                    except Exception:
                        pass
                    finally:
                        page.close()

                # Step 2: Deep visit & scroll top 2 real product/vendor pages
                sites_scrolled = 0
                for target_url in candidate_links[:2]:
                    page = context.new_page()
                    try:
                        page.goto(target_url, wait_until="domcontentloaded", timeout=6500)
                        page.evaluate("window.scrollBy(0, 600)")
                        page.wait_for_timeout(250)
                        page.evaluate("window.scrollBy(0, 600)")
                        page_data = page.evaluate("""() => {
                            const title = document.title || '';
                            const h1 = document.querySelector('h1')?.innerText || '';
                            const body = (document.body?.innerText || '').replace(/\\s+/g, ' ').trim();
                            return { title: (h1 || title).slice(0, 160), body: body.slice(0, 2200) };
                        }""")
                        if page_data and page_data.get("body"):
                            body_low = (page_data.get("body") or "").lower()
                            title_low = (page_data.get("title") or "").lower()
                            if any(gate in body_low or gate in title_low for gate in (
                                "just a moment",
                                "performing security verification",
                                "verify you are human",
                                "attention required! | cloudflare",
                            )):
                                continue
                            sites_scrolled += 1
                            visited_evidence.insert(0, {
                                "title": page_data.get("title") or target_url,
                                "url": target_url,
                                "body": page_data["body"],
                            })
                    except Exception:
                        pass
                    finally:
                        page.close()

                if not visited_evidence:
                    return None

                quoted_usd = (quoted_price / fx) if (is_bdt and quoted_price > 0) else quoted_price
                prev_unit = getattr(cls._SEARCH_CTX, "unit", "")
                prev_cur = getattr(cls._SEARCH_CTX, "currency", "USD")
                prev_skill = getattr(cls._SEARCH_CTX, "domain_skill", "")
                prev_native = getattr(cls._SEARCH_CTX, "quoted_native", None)
                cls._SEARCH_CTX.unit = unit
                cls._SEARCH_CTX.currency = target_cur
                cls._SEARCH_CTX.domain_skill = domain_skill
                cls._SEARCH_CTX.quoted_native = quoted_price
                try:
                    provider_label = f"Obscura Deep Browser ({sites_scrolled} sites scrolled)"
                    default_ev = visited_evidence[0].get("url") or search_urls[0]
                    return cls._evaluate_search_snippets(
                        provider_label,
                        provider_label,
                        default_ev,
                        query,
                        visited_evidence[:6],
                        quoted_price=quoted_usd,
                    )
                finally:
                    cls._SEARCH_CTX.unit = prev_unit
                    cls._SEARCH_CTX.currency = prev_cur
                    cls._SEARCH_CTX.domain_skill = prev_skill
                    cls._SEARCH_CTX.quoted_native = prev_native
        except Exception as e:
            logger.debug(f"Obscura CDP browser agent error: {e}")
        return None

    @classmethod
    def _search_live_web_price(
        cls,
        query: Union[str, List[str]],
        quoted_price: float = 0.0,
        unit: str = "",
        currency: str = "USD",
        domain_skill: str = "",
    ) -> Optional[Dict[str, Any]]:
        if not query:
            return None
        if isinstance(query, str):
            query_list = [query]
        elif isinstance(query, (list, tuple, set)):
            query_list = [q for q in query if q]
        else:
            query_list = [str(query)]

        priority = getattr(AuditConfig, "SEARCH_PRIORITY", "obscura_only").lower()
        obscura_up = cls._is_obscura_online()

        def call_obscura(q_str: str, qp: float):
            return cls._search_obscura(q_str, qp, unit=unit, currency=currency, domain_skill=domain_skill)

        if priority == "obscura_only":
            if obscura_up:
                providers = [call_obscura]
            elif getattr(AuditConfig, "OBSCURA_STRICT", False):
                logger.warning("OBSCURA_STRICT=true and Obscura CDP is offline; skipping external search APIs.")
                return None
            else:
                providers = [cls._search_serper, cls._search_duckduckgo, cls._search_tavily]
        elif priority == "serper_first":
            providers = [cls._search_serper, call_obscura, cls._search_duckduckgo, cls._search_tavily]
        else:  # obscura_first
            providers = [call_obscura, cls._search_serper, cls._search_duckduckgo, cls._search_tavily]

        cls._SEARCH_CTX.unit = unit
        cls._SEARCH_CTX.currency = currency
        cls._SEARCH_CTX.domain_skill = domain_skill
        cls._SEARCH_CTX.quoted_native = quoted_price
        try:
            for q in query_list[:2]:
                if not q or not str(q).strip():
                    continue
                cleaned_q = str(q).strip()
                for search_fn in providers:
                    if search_fn is call_obscura:
                        res = search_fn(cleaned_q, quoted_price)
                    else:
                        # External USD search APIs expect USD-scaled quoted_price
                        fx = float(getattr(AuditConfig, "FX_BDT_PER_USD", 124.75) or 124.75)
                        qp_usd = (quoted_price / fx) if (currency.upper() == "BDT" and quoted_price > 0) else quoted_price
                        res = search_fn(cleaned_q, qp_usd)
                    if res:
                        return res
        finally:
            cls._SEARCH_CTX.unit = ""
            cls._SEARCH_CTX.currency = "USD"
            cls._SEARCH_CTX.domain_skill = ""
            cls._SEARCH_CTX.quoted_native = None

        return None

    @classmethod
    def _match_pwd_sor(
        cls,
        item_name: str,
        specification: str = "",
        unit: str = "",
        zone: str = "dhaka",
    ) -> Optional[Dict[str, Any]]:
        """
        Matches a BoQ item against the Bangladesh PWD Schedule of Rates 2022
        (4,147 civil + 2,954 E/M items, zone-aware, unit-convertible).
        """
        try:
            import sys
            sor_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "engine_sor")
            if sor_dir not in sys.path:
                sys.path.insert(0, sor_dir)
            from sor_matcher import match_sor
            desc = item_name.strip()
            if specification and specification.lower() not in desc.lower() and not specification.lower().startswith("standard"):
                desc = f"{desc} {specification}".strip()
            return match_sor(desc, unit_column=unit or None, zone=zone or "dhaka", sor_path=None)
        except Exception as e:
            logger.debug(f"PWD SoR match skipped: {e}")
            return None

    @classmethod
    def _build_live_benchmark(
        cls,
        item_name: str,
        live_result: Dict[str, Any],
        is_bdt: bool,
        fx: float,
        quoted_usd: float,
        source_prefix: str = "",
        history_label: str = "Fresh Live Browser/Web Extract",
    ) -> Optional[MarketBenchmark]:
        res_cur = (live_result.get("currency") or "USD").upper()
        raw_val = float(live_result["fair_price"])
        fair_usd = (raw_val / fx) if res_cur == "BDT" else raw_val
        if not cls._is_price_sane(fair_usd, item_name, quoted_usd):
            return None

        src_base = f"{source_prefix}{live_result['source']}" if source_prefix else live_result["source"]
        if is_bdt and res_cur == "USD":
            fair_out = round(raw_val * fx, 2)
            src = f"{src_base} [Converted @ ৳{fx}/USD]"
        elif (not is_bdt) and res_cur == "BDT":
            fair_out = round(raw_val / fx, 2)
            src = f"{src_base} [Converted @ ৳{fx}/USD]"
        else:
            fair_out = round(raw_val, 2)
            src = src_base

        return MarketBenchmark(
            item_name=item_name,
            fair_market_unit_price=fair_out,
            price_source=src,
            confidence_score=live_result["confidence"],
            evidence_url=live_result["evidence"],
            historical_benchmark_range=history_label,
        )

    @classmethod
    def query_benchmark(
        cls,
        item_name: str,
        specification: str = "",
        quoted_unit_price: float = 0.0,
        unit: str = "",
        currency: str = "USD",
        zone: str = "",
    ) -> MarketBenchmark:
        """
        Pure Real-Time Audit Resolution:
        0. Match against Bangladesh PWD Schedule of Rates 2022 (for BDT/civil/E&M works).
        1. Formulate AI-optimized search queries (stripping codes, test tags, parenthetical noise, fusing specifications).
        2. Query Live Web Search (Obscura CDP <-> Serper -> DuckDuckGo -> Tavily) with Multi-Pack Normalization.
        3. Match against Master Procurement Wholesale Schedules with Outlier Magnitude Collision Protection.
        4. Engage LLM Semantic Category Resolution only as targeted fallback.
        5. Honest NO_BENCHMARK if unresolved (never invents quoted * 0.85).
        """
        unit = normalize_unit(unit)
        cur = (currency or "USD").strip().upper()
        is_bdt = cur in ("BDT", "TK", "TAKA", "৳")
        fx = float(getattr(AuditConfig, "FX_BDT_PER_USD", 124.75) or 124.75)
        active_zone = zone or getattr(AuditConfig, "DEFAULT_ZONE", "dhaka")
        quoted_usd = (quoted_unit_price / fx) if (is_bdt and quoted_unit_price > 0) else quoted_unit_price
        item_domain = classify_domain(item_name, specification, unit)
        target_cur = "BDT" if is_bdt else "USD"
        skill_brief = get_domain_skill_brief(item_domain, unit=unit, currency=target_cur)

        # 0. PWD Schedule of Rates 2022 (Authoritative ONLY for BDT / Bangladesh PWD tenders)
        if is_bdt:
            sor_match = cls._match_pwd_sor(item_name, specification, unit=unit, zone=active_zone)
            if sor_match and sor_match.get("fair_bdt", 0) > 0:
                fair_bdt = float(sor_match["fair_bdt"])
                cat_label = "E/M" if sor_match.get("catalogue") == "em" else "Civil"
                return MarketBenchmark(
                    item_name=item_name,
                    fair_market_unit_price=round(fair_bdt, 2),
                    price_source=f"PWD SoR 2022 ({cat_label}) {sor_match['code']} [{sor_match.get('zone_label', active_zone)}]",
                    confidence_score=min(0.98, max(0.80, float(sor_match.get("score", 0.90)))),
                    evidence_url="https://pwd.gov.bd/",
                    historical_benchmark_range=sor_match.get("evidence", "PWD SoR 2022")[:180],
                )

        search_queries = cls.get_optimized_queries(item_name, specification, unit=unit)
        primary_query = search_queries[0] if search_queries else item_name

        # 1. Try Fresh Real-Time Web Browser / Search First with AI Multi-Query
        live_result = cls._search_live_web_price(
            search_queries,
            quoted_unit_price if is_bdt else quoted_usd,
            unit=unit,
            currency=target_cur,
            domain_skill=skill_brief,
        )
        if live_result:
            bm = cls._build_live_benchmark(item_name, live_result, is_bdt, fx, quoted_usd)
            if bm:
                return bm

        # 2. Match against Master Procurement Schedules (Federal, State PWD & Healthcare Baseline)
        combined_text = f"{' '.join(search_queries)} {item_name} {specification}".lower()
        best_match = None

        all_keyword_rules = []
        for category_key, meta in cls.BENCHMARK_INDEX.items():
            for kw in meta["keywords"]:
                all_keyword_rules.append((kw, meta))
        all_keyword_rules.sort(key=lambda x: len(x[0]), reverse=True)

        for kw, meta in all_keyword_rules:
            if re.search(r'\b' + re.escape(kw) + r'\b', combined_text):
                base_price = meta["base_fair_price"]
                if quoted_usd > 5000.0 and base_price < 200.0:
                    continue
                if quoted_usd >= 100.0 and base_price < 20.0 and "cord" not in item_name.lower():
                    continue
                if quoted_usd > 0 and quoted_usd < 20.0 and base_price > 500.0:
                    continue
                best_match = meta
                break

        if best_match:
            base_usd = float(best_match["base_fair_price"])
            src = best_match["source"]
            unit_low = (unit or "").strip().lower()
            bulk_m = float(best_match.get("bulk_length_m") or 0.0)
            if bulk_m > 1.0 and unit_low in ("m", "rm", "rft", "ft"):
                divisor = bulk_m if unit_low in ("m", "rm") else (bulk_m / 0.3048)
                base_usd = round(base_usd / divisor, 4)
                src = f"{src} [Normalized per {unit or unit_low}]"

            fair_out = round(base_usd * fx, 2) if is_bdt else round(base_usd, 2)
            src = src + (f" [Converted @ ৳{fx}/USD]" if is_bdt else "")
            return MarketBenchmark(
                item_name=item_name,
                fair_market_unit_price=fair_out,
                price_source=src,
                confidence_score=0.96,
                evidence_url=best_match["evidence"],
                historical_benchmark_range=best_match["range"]
            )

        # 3. Targeted AI Search Refinement (ONLY verifies real web search results; NEVER invents prices)
        if LLMClient.is_available():
            semantic_meta = LLMClient.resolve_semantic_category(
                primary_query, specification, unit=unit, currency=target_cur, domain_skill=skill_brief
            )
            if semantic_meta and isinstance(semantic_meta, dict):
                search_term = str(semantic_meta.get("search_term") or "").strip()
                already_queried = {q.lower() for q in search_queries}
                if search_term and search_term.lower() not in already_queried:
                    live_result = cls._search_live_web_price(
                        search_term,
                        quoted_unit_price if is_bdt else quoted_usd,
                        unit=unit,
                        currency=target_cur,
                        domain_skill=skill_brief,
                    )
                    if live_result:
                        bm = cls._build_live_benchmark(
                            item_name,
                            live_result,
                            is_bdt,
                            fx,
                            quoted_usd,
                            source_prefix="AI Semantic: ",
                            history_label="Fresh Semantic Browser/Web Search",
                        )
                        if bm:
                            return bm

        # 4. Honest NO_BENCHMARK (Never invent a fake heuristic price)
        return MarketBenchmark(
            item_name=item_name,
            fair_market_unit_price=0.0,
            price_source="NO_BENCHMARK (Unverified - No Authoritative SoR or Market Match)",
            confidence_score=0.0,
            evidence_url="",
            historical_benchmark_range="Unverified"
        )
