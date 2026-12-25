import os
import re
import json
import html as html_lib
import logging
import statistics
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, Optional, List, Union, Tuple
from urllib.parse import urlparse
import requests
from core.models import MarketBenchmark
from core.llm_client import LLMClient
from core.tools.type_utils import safe_float
from config import AuditConfig
from core.tools.domain_skills import (
    DOMAIN_CIVIL,
    classify_domain,
    get_domain_skill_brief,
    normalize_unit,
)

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
        r'^\s*(?:off\b|discount\b|cashback\b|shipping\b|delivery\b|rebate\b|coupon\b|deposit\b|down\s*payment\b|/mo(?:nth)?\b|per\s+month\b|emi\b)',
        re.IGNORECASE,
    )
    _JUNK_LISTING_RE = re.compile(
        r'\b(?:used|refurbished|reconditioned|pre[\s-]owned|second[\s-]hand|open[\s-]box|'
        r'for\s+rent|rental|lease|repair\s+service|service\s+center|wanted|buyback|'
        r'monthly\s+emi|installment|user\s+manual|service\s+manual|spare\s+parts?|'
        r'laptop\s+bag|laptop\s+sleeve|carrying\s+case|cooling\s+pad|replacement\s+battery|'
        r'battery\s+for|charger\s+for|adapter\s+for|remote\s+for|bracket\s+for|cover\s+for|mount\s+for|'
        r'\d+\s*(?:ch|channel|pack|pcs|cameras?|units?|sets?)\s*(?:kit|combo|package|bundle|system)|'
        r'4[\s-]?ch\b|8[\s-]?ch\b|16[\s-]?ch\b|with\s+(?:nvr|dvr)|'
        r'starting\s+(?:from|at)|offline\s+ups|line[\s-]interactive\s+ups|celeron|pentium)\b',
        re.IGNORECASE,
    )
    _QUERY_ALLOW_USED_RE = re.compile(r'\b(?:used|refurbished|reconditioned|second[\s-]hand|rental|rent|lease|repair)\b', re.IGNORECASE)
    _QUERY_ALLOW_ACC_RE = re.compile(r'\b(?:bag|sleeve|case|cover|bracket|mount|stand|spare|battery|charger|adapter|remote|manual|cooling\s+pad)\b', re.IGNORECASE)
    _QUERY_ALLOW_KIT_RE = re.compile(r'\b(?:kit|combo|package|channel|nvr|dvr|4[\s-]?ch|8[\s-]?ch|16[\s-]?ch)\b', re.IGNORECASE)
    _CRITICAL_SPEC_RE = re.compile(
        r'\b(?:'
        r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:kVA|VA|kW|MW|W|Ton|Tons|BTU|HP|MP|Hz|kHz|MHz|GHz|Ltr|Liter|Litre|ml|kg|MT|mm|cm|m|meter|meters|metre|ft|feet|inch|V|Amp|ppm|AWG)(?:\s*(?:Box|Roll|Spool|Drum|Bag|Pack|Set|Ream))?'
        r'|\d+(?:st|nd|rd|th)\s+gen'
        r'|core\s*i[3579]|ryzen\s*[3579]'
        r'|online\s+double[\s-]conversion'
        r'|double[\s-]conversion'
        r'|cat\s*6a?|cat\s*5e'
        r'|FHD|QHD|UHD|1080p|[48]K'
        r'|auto\s+duplex|duplex|ecotank|ink\s+tank'
        r'|poe'
        r'|inverter'
        r')\b',
        re.IGNORECASE,
    )
    _SORTED_KEYWORD_RULES: Optional[List[Tuple[str, Dict[str, Any]]]] = None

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
            "keywords": [
                "desktop workstation pc",
                "desktop workstation",
                "workstation pc",
                "tower workstation",
                "commercial desktop pc",
                "desktop pc",
                "commercial desktop",
                "desktop computer",
                "workstation tower",
                "optiplex",
                "tower pc",
            ],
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
            "keywords": [
                "online double-conversion ups",
                "double-conversion ups",
                "online smart ups",
                "pure sine wave ups",
                "smart ups",
                "online ups",
                "ups 3kva",
                "ups 2kva",
                "2 kva ups",
                "2kva ups",
                "1kva online ups",
            ],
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
        "ink tank printer": {
            "keywords": ["ink tank printer", "ecotank", "ink tank", "inkjet printer", "tank printer"],
            "base_fair_price": 230.0,
            "range": "$170 - $320",
            "source": "[Reference Catalog] Commercial Office Ink-Tank Printer Schedule",
            "evidence": "internal://reference-catalog/ink-tank-printer"
        },
        "printer": {
            "keywords": ["printer", "multifunction printer", "laser printer", "network laser printer"],
            "base_fair_price": 520.0,
            "range": "$380 - $680",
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
    def _get_sorted_keyword_rules(cls) -> List[Tuple[str, Dict[str, Any]]]:
        if cls._SORTED_KEYWORD_RULES is None:
            rules: List[Tuple[str, Dict[str, Any]]] = []
            for _cat, meta in cls.BENCHMARK_INDEX.items():
                for kw in meta["keywords"]:
                    rules.append((kw, meta))
            rules.sort(key=lambda x: len(x[0]), reverse=True)
            cls._SORTED_KEYWORD_RULES = rules
        return cls._SORTED_KEYWORD_RULES

    @classmethod
    def _find_category_anchor(cls, text: str) -> Optional[Dict[str, Any]]:
        """
        Matches the PRIMARY asset category in BENCHMARK_INDEX.
        Checks the title head (before ':', '+', ',', ' with ', or '(') FIRST so bundled
        accessories (e.g. 'Desktop Workstation PC: ... Optical Mouse') never hijack the anchor.
        """
        if not text:
            return None
        rules = cls._get_sorted_keyword_rules()
        head = re.split(r'[:+,(\n]|\bwith\b', text, maxsplit=1, flags=re.IGNORECASE)[0].strip().lower()
        if len(head) >= 4:
            for kw, meta in rules:
                if re.search(r'\b' + re.escape(kw) + r'\b', head):
                    return meta
        lower_t = text.lower()
        for kw, meta in rules:
            if re.search(r'\b' + re.escape(kw) + r'\b', lower_t):
                return meta
        return None

    @classmethod
    def _filter_junk_snippets(cls, snippets: List[Dict[str, str]], query: str = "") -> List[Dict[str, str]]:
        """Removes used/refurbished/EMI/accessory/wrong-tier kit listings unless requested by the tender."""
        if not snippets:
            return []
        q_low = (query or "").lower()
        q_allow_used = bool(cls._QUERY_ALLOW_USED_RE.search(q_low))
        q_allow_acc = bool(cls._QUERY_ALLOW_ACC_RE.search(q_low))
        q_allow_kit = bool(cls._QUERY_ALLOW_KIT_RE.search(q_low))
        q_wants_online_ups = ("online" in q_low and "ups" in q_low) or ("double-conversion" in q_low) or ("double conversion" in q_low)
        q_wants_mid_cpu = bool(re.search(r'\b(?:core\s*i[579]|xeon|ryzen\s*[579])\b', q_low))
        q_is_std_monitor = (
            "monitor" in q_low
            and not any(k in q_low for k in (
                "patient", "cardiac", "vital", "4k", "uhd", "2k", "qhd", "oled",
                "ultrawide", "gaming", "ultrasharp", "proart", "coloredge",
                "touch", "portable", "dual", "curved", "27", "32", "34",
                "type-c", "usb-c", "thunderbolt",
            ))
        )
        q_is_mono_laser = (
            "laser" in q_low and "printer" in q_low
            and not any(k in q_low for k in (
                "color", "colour", "mfp", "multifunction", "multi-function",
                "all-in-one", "all in one", "scanner", "copier", "a3",
                "plotter", "photocopier",
            ))
        )

        clean: List[Dict[str, str]] = []
        for s in snippets:
            title = str(s.get("title") or "")
            body = str(s.get("body") or s.get("snippet") or "")
            t_low = title.lower()
            if cls._JUNK_LISTING_RE.search(title):
                is_used_hit = bool(cls._QUERY_ALLOW_USED_RE.search(t_low)) or any(
                    k in t_low for k in ("pre-owned", "pre owned", "open box", "open-box", "monthly emi", "installment", "buyback", "wanted")
                )
                is_acc_hit = bool(cls._QUERY_ALLOW_ACC_RE.search(t_low)) or "spare part" in t_low
                is_kit_hit = bool(re.search(r'\b(?:\d+\s*(?:ch|channel|pack|pcs|cameras?|units?|sets?)\s*(?:kit|combo|package|bundle|system)|4[\s-]?ch|8[\s-]?ch|16[\s-]?ch|with\s+(?:nvr|dvr))\b', t_low))
                is_teaser_hit = bool(re.search(r'\bstarting\s+(?:from|at)\b', t_low))
                is_ups_mismatch = q_wants_online_ups and bool(re.search(r'\b(?:offline\s+ups|line[\s-]interactive\s+ups)\b', t_low))
                is_cpu_mismatch = q_wants_mid_cpu and bool(re.search(r'\b(?:celeron|pentium)\b', t_low))
                if (
                    (is_used_hit and not q_allow_used)
                    or (is_acc_hit and not q_allow_acc)
                    or (is_kit_hit and not q_allow_kit)
                    or is_teaser_hit
                    or is_ups_mismatch
                    or is_cpu_mismatch
                ):
                    continue
            # Also drop obvious generic price-range category landing snippets (e.g. "starting from ৳40,000")
            if re.search(r'\b(?:starting\s+(?:from|at)|price\s+starts\s+(?:from|at))\b', f"{t_low} {body.lower()}") and q_wants_mid_cpu:
                continue
            # Drop pro/multi-pack monitor listings when tender specifies a standard 24" FHD office monitor
            if q_is_std_monitor and re.search(
                r'\b(?:ultrasharp|proart|coloredge|oled|4k|uhd|ultrawide|dual[\s-]monitor|2[\s-]pack|portable\s+monitor|touchscreen|touch\s+screen|gaming\s+monitor|curved|studio\s+display)\b',
                t_low,
            ):
                continue
            # Drop MFP/color/copier/A3 listings when tender specifies a single-function monochrome laser printer
            if q_is_mono_laser and re.search(
                r'\b(?:mfp|multifunction|multi[\s-]function|all[\s-]in[\s-]one|color\s+laser|colour\s+laser|photocopier|copier|scanner|a3\s+laser|plotter)\b',
                t_low,
            ):
                continue
            clean.append(s)
        return clean if clean else snippets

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
        Combines deterministic regex normalization with unit-aware, critical-spec
        (e.g. 2 kVA, 2.0 Ton, 4MP, 305m Box, 13th Gen, 50kg) and bundle-preserving fallbacks.
        """
        heuristic_query = cls._build_search_query(item_name, specification)
        queries: List[str] = []

        raw_full = f"{item_name} {specification}".strip()
        raw_low = raw_full.lower()
        spec_tags: List[str] = []
        seen_tags = set()
        h_low = heuristic_query.lower()

        # When a verbose tender description uses "Title: long comma-separated spec list...",
        # compact the primary search query to crisp Google-friendly tokens (~8-12 words).
        base_query = heuristic_query
        extra_spec_mode = False
        if ":" in heuristic_query:
            head_part = heuristic_query.split(":", 1)[0].strip(" ,;-.")
            # Clean redundant noun noise (e.g. "Laptop Computer" -> "Laptop") for cleaner retail search matches
            head_clean = re.sub(r'\bLaptop\s+Computer\b', 'Laptop', head_part, flags=re.IGNORECASE).strip()
            if len(heuristic_query.split()) > 10 and len(head_clean) >= 4:
                base_query = head_clean
                h_low = base_query.lower()
                extra_spec_mode = True
            else:
                base_query = re.sub(r'\s*[:;]\s*', ' ', heuristic_query).strip(" ,;-.")
                base_query = re.sub(r'\s+[\.,;:]+', '', base_query).strip()
                h_low = base_query.lower()
        else:
            base_query = re.sub(r'\s+[\.,;:]+', '', heuristic_query).strip(" ,;-.")
            h_low = base_query.lower()

        # 1. Extract primary numeric/capacity/CPU critical specs FIRST so spec_tags[0] is always the strongest anchor
        for m in cls._CRITICAL_SPEC_RE.finditer(raw_full):
            tok = re.sub(r'\s+', ' ', m.group(0)).strip()
            tok_norm = tok.lower()
            if tok_norm in seen_tags or tok_norm in h_low:
                continue
            # Do not attach optical night-vision range (e.g. '30m Night Vision') as cable length on cameras
            after_slice = raw_full[m.end():m.end() + 20].lower()
            if re.match(r'\d+\s*m\b', tok_norm) and any(w in after_slice for w in ("night vision", "ir distance", "ir range", "range")):
                continue
            # Avoid redundant single-letter/noisy dimension fragments when base word is already present
            if re.fullmatch(r'\d+(?:\.\d+)?\s*(?:v|amp|w|mm)', tok_norm) and len(spec_tags) >= 3:
                continue
            seen_tags.add(tok_norm)
            spec_tags.append(tok)
            if len(spec_tags) >= 5:
                break

        # 2. For compacted multi-clause titles, also preserve key RAM/SSD/panel/feature tokens
        if extra_spec_mode and len(spec_tags) < 6:
            for m in re.finditer(
                r'\b(?:\d+\s*(?:gb|tb)|ips|led|monochrome|wireless|ecotank|ink\s+tank)\b',
                raw_full,
                re.IGNORECASE,
            ):
                tok = re.sub(r'\s+', ' ', m.group(0)).strip()
                tn = tok.lower()
                if tn not in seen_tags and tn not in h_low:
                    seen_tags.add(tn)
                    spec_tags.append(tok)
                if len(spec_tags) >= 6:
                    break

        # Append "with monitor" ONLY for desktop/workstation bundles that actually include a monitor — NEVER laptops!
        is_laptop = any(k in raw_low for k in ("laptop", "notebook", "ultrabook", "macbook", "thinkpad"))
        is_desktop = any(k in raw_low for k in ("desktop", "workstation"))
        if is_desktop and not is_laptop and "monitor" in raw_low and "monitor" not in h_low and "with monitor" not in seen_tags:
            spec_tags.append("with monitor")

        unit_clean = (unit or "").strip()
        specific_uom = unit_clean.lower() in (
            "sqm", "sq.m", "m2", "sqft", "sft", "cum", "cu.m", "m3", "cft",
            "box", "roll", "spool", "drum", "bag", "kg", "ton", "mt", "rm", "rft", "ltr", "ream"
        )

        primary = base_query
        if spec_tags:
            primary = f"{base_query} {' '.join(spec_tags)}".strip()
        if specific_uom and unit_clean.lower() not in primary.lower():
            primary = f"{primary} per {unit_clean}".strip()

        if primary:
            queries.append(primary)

        # Spec-preserving fallback Q1: step down gracefully from all specs -> top 1-2 anchor specs (never dropping 4MP / 305m Box / 2 kVA!)
        for k_count in (2, 1):
            anchor_specs = [t for t in spec_tags if t.lower() != "with monitor"][:k_count]
            if is_desktop and not is_laptop and "monitor" in raw_low and "monitor" not in h_low:
                anchor_specs.append("with monitor")
            if not anchor_specs:
                continue
            q1_cand = f"{base_query} {' '.join(anchor_specs)}".strip()
            if specific_uom and unit_clean.lower() not in q1_cand.lower():
                q1_cand = f"{q1_cand} per {unit_clean}".strip()
            if q1_cand not in queries:
                queries.append(q1_cand)
                break
        if len(queries) < 2 and base_query and base_query not in queries:
            queries.append(base_query)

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

        category_anchor = cls._find_category_anchor(query)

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

        category_anchor = cls._find_category_anchor(item_name)

        # 1. Grounded category checks when item_name is known (covers ALL price tiers, lower + upper bounds)
        if category_anchor:
            base = category_anchor["base_fair_price"]
            # Heavy machinery / hospital capital assets (Excavators, Rollers, Dump Trucks, ICU Ventilators)
            if base >= 25000.0 and (scraped_price < 8000.0 or scraped_price < base * 0.50 or scraped_price > base * 4.5):
                logger.warning(f"Sanity Guard: ${scraped_price:,.2f} rejected for heavy capital asset (base ${base:,.2f}).")
                return False
            # Mid-high equipment (Servers, Smart Boards, Photocopiers, Firewalls, Patient Monitors)
            if 2000.0 <= base < 25000.0 and (scraped_price < max(250.0, base * 0.30) or scraped_price > base * 4.5):
                logger.warning(f"Sanity Guard: ${scraped_price:,.2f} rejected for high-value asset (base ${base:,.2f}).")
                return False
            # Standard equipment (Laptops $950, Desktops $750, Online UPS $980, ACs $880, Printers $520, Switches $1100)
            # Allows genuine budget-tier hardware ONLY when quoted price is itself budget-tier (< 0.42x catalog base,
            # e.g. $96 unmanaged 24-port switch quoted at $120) — never weakening floors on normal-priced laptops/UPS.
            if 400.0 <= base < 2000.0:
                name_low = (item_name or "").lower()
                is_high_spec = any(k in name_low for k in ("xeon", "threadripper", "quadro", "rtx", "macbook pro", "a3", "10kva", "5kva", "vrf"))
                is_mono_laser = (
                    "laser" in name_low and "printer" in name_low
                    and not any(k in name_low for k in (
                        "color", "colour", "mfp", "multifunction", "multi-function",
                        "all-in-one", "all in one", "scanner", "copier", "a3",
                        "plotter", "photocopier",
                    ))
                )
                max_mult = 4.0 if is_high_spec else (1.25 if is_mono_laser else 2.5)
                below_floor = scraped_price < base * 0.42
                matches_budget_tier = (
                    0 < quoted_price < base * 0.42
                    and scraped_price >= quoted_price * 0.35
                    and scraped_price >= max(25.0, base * 0.05)
                )
                if (below_floor and not matches_budget_tier) or scraped_price > base * max_mult:
                    logger.warning(f"Sanity Guard: ${scraped_price:,.2f} rejected for equipment asset (base ${base:,.2f}).")
                    return False
            # Lower-mid equipment (IP Cameras $140, Chairs $150, Cat6 305m Box $165, Monitors $180, Ink Tank $230)
            # Uses 0.14x floor to keep genuine regional emerging-market hardware (e.g. BD 4MP Dahua ~$29) while blocking brackets/parts,
            # tightens standard office monitors to 1.5x ($270 floor) so pro/dual displays don't sneak in,
            # and tightens general upper cap to 2.5x (4.5x for explicit 4K/OLED/ultrawide/NVR kit specs).
            if 20.0 < base < 400.0:
                name_low = (item_name or "").lower()
                is_pro_spec = any(k in name_low for k in ("4k", "oled", "ultrawide", "gaming", "ptz", "thermal", "kit", "combo", "channel", "nvr", "dvr"))
                is_std_monitor = (
                    "monitor" in name_low
                    and not is_pro_spec
                    and not any(k in name_low for k in (
                        "patient", "cardiac", "vital", "uhd", "2k", "qhd", "ultrasharp",
                        "proart", "coloredge", "touch", "portable", "dual", "curved",
                        "27", "32", "34", "type-c", "usb-c", "thunderbolt",
                    ))
                )
                upper_mult = 4.5 if is_pro_spec else (1.5 if is_std_monitor else 2.5)
                if scraped_price < base * 0.14 or scraped_price > base * upper_mult:
                    logger.warning(f"Sanity Guard: ${scraped_price:,.2f} rejected for mid-tier item (base ${base:,.2f}).")
                    return False
            # Small consumable asset (Patch cords, Mice, HDMI cables)
            if base <= 20.0 and (scraped_price > 350.0 or scraped_price < max(0.10, base * 0.15)):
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
        anchor_name = (getattr(cls._SEARCH_CTX, "item_name", "") or "").strip() or query
        fx = float(getattr(AuditConfig, "FX_BDT_PER_USD", 124.75) or 124.75)
        quoted_native = getattr(cls._SEARCH_CTX, "quoted_native", None)
        quoted_for_ai = float(quoted_native) if quoted_native is not None else quoted_price
        quoted_usd = (quoted_for_ai / fx) if (target_cur == "BDT" and quoted_for_ai > 0) else quoted_price

        # Pre-filter obvious used/refurbished/EMI/rental/accessory listings unless tender asks for them
        snippets = cls._filter_junk_snippets(snippets, anchor_name)

        if LLMClient.is_available():
            try:
                ai_extract = LLMClient.extract_price_from_search_snippets(
                    anchor_name,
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
                    if cls._is_price_sane(fair_usd, anchor_name, quoted_usd):
                        m_cnt = int(ai_extract.get("matched_count") or 1)
                        spread_ratio = float(ai_extract.get("spread_ratio") or 1.0)
                        high_spread = bool(ai_extract.get("high_spread", False))
                        src_title = ai_extract.get("source_title", provider_name)
                        cnt_tag = f"{m_cnt} sources; " if m_cnt > 1 else ""
                        spread_tag = f" [High Spread {spread_ratio:.1f}x]" if high_spread else ""
                        ev_url = ai_extract.get("source_url") or default_url
                        ev_urls = [u for u in (ai_extract.get("source_urls") or []) if u]
                        if ev_url and ev_url.startswith(("http://", "https://")) and ev_url not in ev_urls:
                            ev_urls.insert(0, ev_url)
                        return {
                            "fair_price": round(raw_fair, 2),
                            "currency": ext_cur,
                            "source": f"{ai_source_prefix} ({cnt_tag}{src_title}){spread_tag}",
                            "evidence": ev_url,
                            "evidence_urls": ev_urls[:4],
                            "matched_count": m_cnt,
                            "spread_ratio": spread_ratio,
                            "high_spread": high_spread,
                            "confidence": ai_extract["confidence"],
                        }
            except Exception as e:
                logger.debug(f"AI price extraction from {provider_name} skipped: {e}")

        target_pool: List[float] = []
        bdt_pool: List[float] = []
        usd_pool: List[float] = []
        bdt_urls: List[str] = []
        usd_urls: List[str] = []
        for s in snippets:
            combined = f"{s.get('title', '')} {s.get('body', '') or s.get('snippet', '')}"
            s_url = str(s.get("url") or "").strip()
            cand, c_cur = cls._extract_snippet_prices(combined, unit=unit, target_currency=target_cur)
            if cand:
                if c_cur == "BDT":
                    bdt_pool.extend(cand)
                    if s_url.startswith(("http://", "https://")) and s_url not in bdt_urls:
                        bdt_urls.append(s_url)
                else:
                    usd_pool.extend(cand)
                    if s_url.startswith(("http://", "https://")) and s_url not in usd_urls:
                        usd_urls.append(s_url)

        if target_cur == "BDT" and bdt_pool:
            target_pool, det_cur, pool_urls = bdt_pool, "BDT", bdt_urls
        elif target_cur == "USD" and usd_pool:
            target_pool, det_cur, pool_urls = usd_pool, "USD", usd_urls
        elif bdt_pool:
            target_pool, det_cur, pool_urls = bdt_pool, "BDT", bdt_urls
        else:
            target_pool, det_cur, pool_urls = usd_pool, "USD", usd_urls

        quoted_in_det = (quoted_usd * fx) if det_cur == "BDT" else quoted_usd
        fair_price = cls._filter_and_aggregate_prices(target_pool, anchor_name, quoted_in_det)
        if fair_price and fair_price > 0:
            fair_usd = (fair_price / fx) if det_cur == "BDT" else fair_price
            if cls._is_price_sane(fair_usd, anchor_name, quoted_usd):
                src_cnt = max(1, len(pool_urls) if pool_urls else len(target_pool))
                spread_ratio = 1.0
                high_spread = False
                if len(target_pool) >= 2 and min(target_pool) > 0:
                    spread_ratio = round(max(target_pool) / min(target_pool), 2)
                    high_spread = spread_ratio > 2.2
                base_conf = 0.95 if provider_name != "DuckDuckGo Lite" else 0.90
                if src_cnt == 1:
                    base_conf = min(base_conf, 0.85)
                if high_spread:
                    base_conf = min(base_conf, 0.76)
                spread_tag = f" [High Spread {spread_ratio:.1f}x]" if high_spread else ""
                ev_url = pool_urls[0] if pool_urls else default_url
                return {
                    "fair_price": fair_price,
                    "currency": det_cur,
                    "source": f"Fresh {provider_name} Intel ({src_cnt} sources, {len(target_pool)} data points){spread_tag}",
                    "evidence": ev_url,
                    "evidence_urls": pool_urls[:4] if pool_urls else ([ev_url] if ev_url.startswith(("http://", "https://")) else []),
                    "matched_count": src_cnt,
                    "spread_ratio": spread_ratio,
                    "high_spread": high_spread,
                    "confidence": round(base_conf, 2),
                }
        return None

    @classmethod
    def _build_engine_query(
        cls,
        query: str,
        target_cur: Optional[str] = None,
        unit: Optional[str] = None,
    ) -> str:
        cur = (target_cur or getattr(cls._SEARCH_CTX, "currency", "") or "USD").strip().upper()
        u = unit if unit is not None else (getattr(cls._SEARCH_CTX, "unit", "") or "")
        unit_hint = (
            f" per {u}"
            if u and u.lower() not in query.lower() and u.lower() not in ("unit", "each", "nos", "pcs")
            else ""
        )
        if cur == "BDT":
            return f"{query}{unit_hint} price in Bangladesh BDT"
        return f"{query}{unit_hint} wholesale price USD"

    _BD_PREFERRED_DOMAINS = (
        "startech.com.bd", "ryans.com", "ryanscomputers.com", "techlandbd.com",
        "ultratech.com.bd", "skyland.com.bd", "pickaboo.com", "hatil.com",
        "otobi.com", "waltonbd.com", "singerbd.com", "transcomdigital.com",
        "bestelectronics.com.bd", "chaldal.com", "othoba.com", "daraz.com.bd",
        "bdstall.com", "globalbrand.com.bd", "binarylogic.com.bd",
    )
    _SKIP_PAGE_DOMAINS = (
        "facebook.com", "youtube.com", "youtu.be", "instagram.com", "twitter.com",
        "x.com", "linkedin.com", "reddit.com", "quora.com", "pinterest.",
        "wikipedia.org", "duckduckgo.com", "bing.com", "google.com", "microsoft.com",
        "tiktok.com", "scribd.com",
    )

    @classmethod
    def _prioritize_product_urls(cls, urls: List[str], is_bdt: bool = False) -> List[str]:
        """Filters social/forum/PDF links and orders verified in-country retail product URLs first."""
        scored: List[Tuple[int, int, str]] = []
        seen = set()
        for idx, raw_u in enumerate(urls or []):
            u = str(raw_u or "").strip()
            if not u.startswith(("http://", "https://")) or u in seen:
                continue
            seen.add(u)
            low_u = u.lower()
            if any(low_u.split("?", 1)[0].endswith(ext) for ext in (".pdf", ".xlsx", ".xls", ".docx", ".doc", ".zip")):
                continue
            host = (urlparse(u).hostname or "").lower()
            if not host or any(skip in host for skip in cls._SKIP_PAGE_DOMAINS):
                continue
            score = 0
            if is_bdt:
                if any(bd_dom in host for bd_dom in cls._BD_PREFERRED_DOMAINS):
                    score = 3
                elif host.endswith(".com.bd") or host.endswith(".bd"):
                    score = 2
                elif "bikroy.com" in host:
                    score = -1
            scored.append((-score, idx, u))
        scored.sort()
        return [u for _, _, u in scored]

    @classmethod
    def _extract_structured_from_html(cls, raw_html: str) -> Tuple[str, str]:
        """Extracts JSON-LD Product schema, OpenGraph price tags, and clean text from raw HTML (zero extra deps)."""
        if not raw_html:
            return "", ""

        title_m = re.search(r'<title[^>]*>(.*?)</title>', raw_html, re.IGNORECASE | re.DOTALL)
        h1_m = re.search(r'<h1[^>]*>(.*?)</h1>', raw_html, re.IGNORECASE | re.DOTALL)
        clean_title = html_lib.unescape(re.sub(r'<[^>]+>', ' ', (h1_m.group(1) if h1_m else (title_m.group(1) if title_m else ""))))
        clean_title = re.sub(r'\s+', ' ', clean_title).strip()[:160]

        structured: List[str] = []

        def _collect_nodes(node: Any) -> None:
            if isinstance(node, list):
                for el in node:
                    _collect_nodes(el)
                return
            if not isinstance(node, dict):
                return
            if "@graph" in node:
                _collect_nodes(node["@graph"])
            t = node.get("@type")
            is_prod = (t == "Product") or (isinstance(t, list) and "Product" in t)
            if is_prod and node.get("offers"):
                offers = node["offers"] if isinstance(node["offers"], list) else [node["offers"]]
                for off in offers:
                    if not isinstance(off, dict):
                        continue
                    cond = str(off.get("itemCondition") or "")
                    if re.search(r'UsedCondition|RefurbishedCondition|DamagedCondition', cond, re.IGNORECASE):
                        continue
                    p = off.get("price") if off.get("price") not in (None, "") else off.get("lowPrice", "")
                    cur = str(off.get("priceCurrency") or "")
                    avail = str(off.get("availability") or "").split("/")[-1]
                    if p not in (None, ""):
                        prod_name = str(node.get("name") or clean_title)[:120]
                        entry = f"Name={prod_name} | Price={cur} {p}".strip()
                        if cond:
                            entry += f" | Condition={cond.split('/')[-1]}"
                        if avail:
                            entry += f" | Stock={avail}"
                        structured.append(entry)

        for jm in re.finditer(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', raw_html, re.IGNORECASE | re.DOTALL):
            try:
                _collect_nodes(json.loads(jm.group(1).strip()))
            except Exception:
                continue

        if not structured:
            p_m = re.search(r'<meta[^>]+(?:property|name)=["\'](?:product:price:amount|twitter:data1)["\'][^>]+content=["\']([^"\']+)["\']', raw_html, re.IGNORECASE)
            if not p_m:
                p_m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:product:price:amount|twitter:data1)["\']', raw_html, re.IGNORECASE)
            c_m = re.search(r'<meta[^>]+property=["\']product:price:currency["\'][^>]+content=["\']([^"\']+)["\']', raw_html, re.IGNORECASE)
            if p_m and re.search(r'\d', p_m.group(1)):
                og_cur = c_m.group(1).strip() if c_m else ""
                structured.append(f"Name={clean_title[:120]} | Price={og_cur} {p_m.group(1).strip()}".strip())

        body_stripped = re.sub(r'<(?:script|style|noscript|svg)[^>]*>.*?</(?:script|style|noscript|svg)>', ' ', raw_html, flags=re.IGNORECASE | re.DOTALL)
        body_text = html_lib.unescape(re.sub(r'<[^>]+>', ' ', body_stripped))
        body_text = re.sub(r'\s+', ' ', body_text).strip()

        low_check = f"{clean_title.lower()} {body_text[:400].lower()}"
        if any(gate in low_check for gate in ("just a moment", "performing security verification", "verify you are human", "attention required! | cloudflare")):
            return "", ""

        prefix = f"[STRUCTURED PRODUCT DATA: {' ;; '.join(structured[:3])}] " if structured else ""
        return clean_title, (prefix + body_text)[:2200]

    @classmethod
    def _fetch_page_structured_http(cls, target_url: str, timeout: float = 2.0) -> Optional[Dict[str, str]]:
        """Fast lightweight HTTP fallback to extract JSON-LD and product specs from a real vendor page."""
        try:
            host = (urlparse(target_url).hostname or "").lower()
            if not host or host == "localhost" or host.endswith((".example", ".test", ".invalid", ".local")):
                return None
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
            resp = requests.get(target_url, headers=headers, timeout=timeout, allow_redirects=True)
            if resp.status_code != 200 or not resp.text:
                return None
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if ctype and "html" not in ctype and "text" not in ctype:
                return None
            title, body = cls._extract_structured_from_html(resp.text[:250000])
            if not body or len(body) < 40:
                return None
            return {"title": title or target_url, "url": target_url, "body": body}
        except Exception:
            return None

    @classmethod
    def _enrich_snippets_http(
        cls,
        snippets: List[Dict[str, str]],
        is_bdt: bool = False,
        max_pages: int = 2,
    ) -> Tuple[List[Dict[str, str]], int]:
        """Concurrently reads top vendor URLs via HTTP JSON-LD extraction and prepends clean full-page context."""
        if not snippets:
            return snippets, 0
        raw_urls = [str(s.get("url") or "").strip() for s in snippets if s.get("url")]
        candidate_urls = cls._prioritize_product_urls(raw_urls, is_bdt=is_bdt)[:max_pages]
        if not candidate_urls:
            return snippets, 0
        # Skip network fetch completely if every URL is a synthetic test host
        real_urls = [
            u for u in candidate_urls
            if not ((urlparse(u).hostname or "").lower() in ("localhost",) or (urlparse(u).hostname or "").lower().endswith((".example", ".test", ".invalid", ".local")))
        ]
        if not real_urls:
            return snippets, 0

        enriched: List[Dict[str, str]] = []
        pages_read = 0
        with ThreadPoolExecutor(max_workers=len(real_urls)) as pool:
            futs = [pool.submit(cls._fetch_page_structured_http, u, 2.0) for u in real_urls]
            for fut in futs:
                try:
                    page_rec = fut.result(timeout=2.5)
                    if page_rec:
                        enriched.append(page_rec)
                        pages_read += 1
                except Exception:
                    pass

        merged: List[Dict[str, str]] = list(enriched)
        seen_urls = {p["url"] for p in enriched}
        for s in snippets:
            u = str(s.get("url") or "").strip()
            if u in seen_urls:
                # Keep original snippet too ONLY if enriched lacked body; otherwise prepend enriched version
                continue
            merged.append(s)
        return merged[:10], pages_read

    @classmethod
    def _fetch_serper_raw_snippets(
        cls,
        query: str,
        target_cur: str = "USD",
        unit: str = "",
    ) -> Tuple[List[Dict[str, str]], str]:
        """Queries Google Serper API once and returns organic-prioritized snippets + default URL."""
        api_key = AuditConfig.SERPER_API_KEY or os.getenv("SERPER_API_KEY")
        if not api_key or "your_" in api_key.lower():
            return [], "https://google.com"

        cur = (target_cur or "USD").strip().upper()
        url = "https://google.serper.dev/search"
        headers = {"X-API-KEY": api_key, "Content-Type": "application/json"}
        payload: Dict[str, Any] = {"q": cls._build_engine_query(query, target_cur=cur, unit=unit), "num": 8}
        if cur in ("BDT", "TK", "TAKA", "৳"):
            payload["gl"] = "bd"
            payload["hl"] = "en"
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=5.5)
            if resp.status_code == 200:
                data = resp.json()
                snippets: List[Dict[str, str]] = []
                for org in data.get("organic", []):
                    snippets.append({
                        "title": org.get("title", ""),
                        "body": org.get("snippet", ""),
                        "url": org.get("link", ""),
                    })
                for shop in data.get("shopping", [])[:4]:
                    snippets.append({
                        "title": shop.get("title", ""),
                        "body": f"Price: {shop.get('price', '')}",
                        "url": shop.get("link", ""),
                    })
                default_url = data.get("organic", [{}])[0].get("link", "https://google.com") if data.get("organic") else "https://google.com"
                return snippets, default_url
            logger.warning(f"Serper API returned HTTP {resp.status_code}: {resp.text[:160]}")
        except Exception as e:
            logger.warning(f"Serper search failed: {e}")
        return [], "https://google.com"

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
        Step 2 (Failover / Fast Hybrid Search):
        Queries Serper.dev Google Search, concurrently extracts JSON-LD & full specs
        from top clean vendor URLs via HTTP, and evaluates across all sources.
        """
        target_cur = (getattr(cls._SEARCH_CTX, "currency", "") or "USD").strip().upper()
        unit = getattr(cls._SEARCH_CTX, "unit", "") or ""
        is_bdt = target_cur in ("BDT", "TK", "TAKA", "৳")
        snippets, default_url = cls._fetch_serper_raw_snippets(query, target_cur=target_cur, unit=unit)
        if not snippets:
            return None

        # Pre-filter junk snippets BEFORE opening candidate URLs so HTTP reads clean product pages
        clean_for_urls = cls._filter_junk_snippets(snippets, getattr(cls._SEARCH_CTX, "item_name", "") or query)
        merged_snippets, pages_read = cls._enrich_snippets_http(clean_for_urls, is_bdt=is_bdt, max_pages=2)
        prov_name = f"Google Serper ({pages_read} pages read)" if pages_read > 0 else "Google Serper"
        src_prefix = f"Fresh AI Google Intel ({pages_read} pages read)" if pages_read > 0 else "Fresh AI Google Intel"
        return cls._evaluate_search_snippets(
            prov_name,
            src_prefix,
            default_url,
            query,
            merged_snippets,
            quoted_price,
        )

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
        serper_used_for_discovery = False

        # Modern Agentic Browser Step 1: Discover clean zero-CAPTCHA vendor URLs via Serper when allowed
        priority = getattr(AuditConfig, "SEARCH_PRIORITY", "obscura_first").lower()
        if priority != "obscura_only":
            anchor_q = getattr(cls._SEARCH_CTX, "item_name", "") or query
            serper_snips, _def_url = cls._fetch_serper_raw_snippets(query, target_cur=target_cur, unit=unit)
            if serper_snips:
                serper_used_for_discovery = True
                clean_snips = cls._filter_junk_snippets(serper_snips, anchor_q)
                visited_evidence.extend(clean_snips)
                raw_urls = [str(s.get("url") or "").strip() for s in clean_snips if s.get("url")]
                candidate_links = cls._prioritize_product_urls(raw_urls, is_bdt=is_bdt)

        try:
            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(cdp_url, timeout=3500)
                context = browser.contexts[0] if browser.contexts else browser.new_context()

                # Fallback Step 1 (when obscura_only or Serper unavailable): Search via DDG/Bing inside Obscura
                if not visited_evidence:
                    for s_url in search_urls:
                        page = context.new_page()
                        try:
                            page.goto(s_url, wait_until="domcontentloaded", timeout=6500)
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
                                raw_found_urls: List[str] = []
                                for it in extracted:
                                    u = it.get("url", "")
                                    if u and u.startswith("http"):
                                        raw_found_urls.append(u)
                                    visited_evidence.append({
                                        "title": it.get("title", "Search Result"),
                                        "url": u or s_url,
                                        "body": it.get("snippet", ""),
                                    })
                                candidate_links = cls._prioritize_product_urls(raw_found_urls, is_bdt=is_bdt)
                                if visited_evidence:
                                    break
                        except Exception:
                            pass
                        finally:
                            page.close()

                # Step 2: Deep visit & scroll top 2 real product/vendor pages (with HTTP JSON-LD fallback if Cloudflare hits)
                sites_scrolled = 0
                for target_url in candidate_links[:2]:
                    host = (urlparse(target_url).hostname or "").lower()
                    if not host or host == "localhost" or host.endswith((".example", ".test", ".invalid", ".local")):
                        continue
                    page = context.new_page()
                    visited_ok = False
                    try:
                        page.goto(target_url, wait_until="domcontentloaded", timeout=4500)
                        page.evaluate("window.scrollBy(0, 600)")
                        page.wait_for_timeout(200)
                        page.evaluate("window.scrollBy(0, 600)")
                        page_data = page.evaluate("""() => {
                            const title = document.title || '';
                            const h1 = document.querySelector('h1')?.innerText || '';
                            const structured = [];
                            function collectProductNodes(node) {
                                if (!node || typeof node !== 'object') return;
                                if (Array.isArray(node)) {
                                    for (const el of node) collectProductNodes(el);
                                    return;
                                }
                                if (node['@graph']) collectProductNodes(node['@graph']);
                                const t = node['@type'];
                                const isProd = t === 'Product' || (Array.isArray(t) && t.includes('Product'));
                                if (isProd && node.offers) {
                                    const offers = Array.isArray(node.offers) ? node.offers : [node.offers];
                                    for (const off of offers) {
                                        if (!off || typeof off !== 'object') continue;
                                        const cond = String(off.itemCondition || '');
                                        if (/UsedCondition|RefurbishedCondition|DamagedCondition/i.test(cond)) continue;
                                        const p = off.price ?? off.lowPrice ?? '';
                                        const cur = String(off.priceCurrency || '');
                                        const avail = String(off.availability || '').split('/').pop() || '';
                                        if (p !== '' && p !== null) {
                                            structured.push(
                                                `Name=${String(node.name || h1 || title).slice(0, 120)} | Price=${cur} ${p}`.trim()
                                                + (cond ? ` | Condition=${cond.split('/').pop()}` : '')
                                                + (avail ? ` | Stock=${avail}` : '')
                                            );
                                        }
                                    }
                                }
                            }
                            for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
                                try {
                                    const parsed = JSON.parse(script.textContent || '{}');
                                    collectProductNodes(parsed);
                                } catch (e) {}
                            }
                            if (structured.length === 0) {
                                const ogPrice = document.querySelector('meta[property="product:price:amount"], meta[name="twitter:data1"]')?.getAttribute('content') || '';
                                const ogCur = document.querySelector('meta[property="product:price:currency"]')?.getAttribute('content') || '';
                                if (ogPrice && /\\d/.test(ogPrice)) {
                                    structured.push(`Name=${(h1 || title).slice(0, 120)} | Price=${ogCur} ${ogPrice}`.trim());
                                }
                            }
                            const bodyRaw = (document.body?.innerText || '').replace(/\\s+/g, ' ').trim();
                            const prefix = structured.length > 0
                                ? `[STRUCTURED PRODUCT DATA: ${structured.slice(0, 3).join(' ;; ')}] `
                                : '';
                            return {
                                title: (h1 || title).slice(0, 160),
                                body: (prefix + bodyRaw).slice(0, 2400),
                            };
                        }""")
                        if page_data and page_data.get("body"):
                            body_low = (page_data.get("body") or "").lower()
                            title_low = (page_data.get("title") or "").lower()
                            if not any(gate in body_low or gate in title_low for gate in (
                                "just a moment",
                                "performing security verification",
                                "verify you are human",
                                "attention required! | cloudflare",
                            )):
                                sites_scrolled += 1
                                visited_ok = True
                                visited_evidence.insert(0, {
                                    "title": page_data.get("title") or target_url,
                                    "url": target_url,
                                    "body": page_data["body"],
                                })
                    except Exception:
                        pass
                    finally:
                        page.close()

                    if not visited_ok:
                        http_rec = cls._fetch_page_structured_http(target_url, timeout=1.8)
                        if http_rec:
                            sites_scrolled += 1
                            visited_evidence.insert(0, http_rec)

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
                    src_mode = "Google URLs + " if serper_used_for_discovery else ""
                    if sites_scrolled > 0:
                        provider_label = f"Obscura Deep Browser ({src_mode}{sites_scrolled} sites visited)"
                    elif serper_used_for_discovery:
                        provider_label = "Google Serper Intel (Obscura fallback)"
                    else:
                        provider_label = "Obscura Deep Browser (search fallback)"
                    default_ev = visited_evidence[0].get("url") or search_urls[0]
                    return cls._evaluate_search_snippets(
                        provider_label,
                        provider_label,
                        default_ev,
                        query,
                        visited_evidence[:10],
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
        item_name: str = "",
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
        cls._SEARCH_CTX.item_name = item_name or (query_list[0] if query_list else "")
        fx = float(getattr(AuditConfig, "FX_BDT_PER_USD", 124.75) or 124.75)
        warn_pct = float(getattr(AuditConfig, "WARNING_THRESHOLD_PERCENT", 30.0) or 30.0)
        quoted_usd = (quoted_price / fx) if (currency.upper() == "BDT" and quoted_price > 0) else quoted_price
        try:
            for q_idx, q in enumerate(query_list[:2]):
                if not q or not str(q).strip():
                    continue
                cleaned_q = str(q).strip()
                for p_idx, search_fn in enumerate(providers):
                    if search_fn is call_obscura:
                        res = search_fn(cleaned_q, quoted_price)
                    else:
                        # External USD search APIs expect USD-scaled quoted_price
                        qp_usd = (quoted_price / fx) if (currency.upper() == "BDT" and quoted_price > 0) else quoted_price
                        res = search_fn(cleaned_q, qp_usd)
                    if not res:
                        continue

                    # High-stakes anomaly double-check: if 1 single live source accuses vendor of >WARNING% overcharge,
                    # run at most ONE alternate provider probe before finalizing (zero extra calls on COMPLIANT/multi-source items).
                    res_cur = str(res.get("currency") or currency or "USD").upper()
                    res_val = float(res.get("fair_price") or 0.0)
                    res_usd = (res_val / fx) if res_cur == "BDT" else res_val
                    implies_flagged = (
                        quoted_usd > 0
                        and res_usd > 0
                        and ((quoted_usd - res_usd) / res_usd) * 100.0 > warn_pct
                    )
                    explicit_single_source = ("matched_count" in res and int(res.get("matched_count") or 0) == 1)
                    if implies_flagged and explicit_single_source and len(providers) > 1:
                        alt_res = None
                        verify_q = query_list[1].strip() if (q_idx == 0 and len(query_list) > 1 and query_list[1].strip()) else cleaned_q
                        for alt_idx, alt_fn in enumerate(providers):
                            if alt_idx == p_idx:
                                continue
                            # Do not re-hit an earlier provider that already failed on the exact same query
                            if verify_q == cleaned_q and alt_idx < p_idx:
                                continue
                            if alt_fn is call_obscura:
                                alt_res = alt_fn(verify_q, quoted_price)
                            else:
                                alt_res = alt_fn(verify_q, quoted_usd)
                            if alt_res:
                                break
                        if alt_res and float(alt_res.get("fair_price") or 0.0) > 0:
                            alt_cur = str(alt_res.get("currency") or currency or "USD").upper()
                            alt_val = float(alt_res["fair_price"])
                            alt_in_res_cur = alt_val
                            if alt_cur != res_cur:
                                alt_in_res_cur = (alt_val * fx) if (res_cur == "BDT" and alt_cur == "USD") else (alt_val / fx)
                            combined_vals = [res_val, alt_in_res_cur]
                            merged_price = round(statistics.median(combined_vals), 2)
                            spread_r = round(max(combined_vals) / min(combined_vals), 2) if min(combined_vals) > 0 else 1.0
                            is_high_spread = spread_r > 2.2
                            merged_urls: List[str] = []
                            for u in (res.get("evidence_urls") or [res.get("evidence", "")]) + (alt_res.get("evidence_urls") or [alt_res.get("evidence", "")]):
                                su = str(u or "").strip()
                                if su.startswith(("http://", "https://")) and su not in merged_urls:
                                    merged_urls.append(su)
                            merged_cnt = max(2, int(res.get("matched_count") or 1) + int(alt_res.get("matched_count") or 1))
                            tag = f" [High Spread {spread_r:.1f}x]" if is_high_spread else " [Cross-Verified]"
                            res = {
                                **res,
                                "fair_price": merged_price,
                                "source": f"{res['source']} + Alt Check ({merged_cnt} sources){tag}",
                                "evidence_urls": merged_urls[:4],
                                "evidence": res.get("evidence") or (merged_urls[0] if merged_urls else ""),
                                "matched_count": merged_cnt,
                                "spread_ratio": spread_r,
                                "high_spread": is_high_spread,
                                "confidence": round(min(float(res.get("confidence", 0.85)), 0.78) if is_high_spread else max(float(res.get("confidence", 0.85)), 0.92), 2),
                            }
                    return res
        finally:
            cls._SEARCH_CTX.unit = ""
            cls._SEARCH_CTX.currency = "USD"
            cls._SEARCH_CTX.domain_skill = ""
            cls._SEARCH_CTX.quoted_native = None
            cls._SEARCH_CTX.item_name = ""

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

        ev_urls = [str(u).strip() for u in (live_result.get("evidence_urls") or []) if str(u).strip()]
        primary_ev = str(live_result.get("evidence") or "").strip()
        if primary_ev.startswith(("http://", "https://")) and primary_ev not in ev_urls:
            ev_urls.insert(0, primary_ev)
        spread_r = float(live_result.get("spread_ratio") or 1.0)
        high_sp = bool(live_result.get("high_spread", False))
        src_cnt = max(1, int(live_result.get("matched_count") or len(ev_urls) or 1))
        h_label = f"{history_label} | High market spread ({spread_r:.1f}x)" if high_sp else history_label

        return MarketBenchmark(
            item_name=item_name,
            fair_market_unit_price=fair_out,
            price_source=src,
            confidence_score=live_result["confidence"],
            evidence_url=primary_ev,
            evidence_urls=ev_urls[:4],
            source_count=src_cnt,
            spread_ratio=spread_r,
            high_spread=high_sp,
            historical_benchmark_range=h_label,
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
                raw_score = float(sor_match.get("score", 0.0) or 0.0)
                min_sor_score = 0.30 if item_domain == DOMAIN_CIVIL else 0.52
                item_low = f"{item_name} {specification}".lower()
                sor_ctx_low = f"{sor_match.get('chapter_name', '')} {sor_match.get('sor_description', '')} {sor_match.get('evidence', '')}".lower()
                cross_system_mismatch = (
                    ("car parking" in sor_ctx_low and "parking" not in item_low)
                    or ("server pc" in sor_ctx_low and "server" not in item_low and ("desktop" in item_low or "workstation" in item_low))
                )
                if raw_score >= min_sor_score and not cross_system_mismatch:
                    fair_bdt = float(sor_match["fair_bdt"])
                    cat_label = "E/M" if sor_match.get("catalogue") == "em" else "Civil"
                    return MarketBenchmark(
                        item_name=item_name,
                        fair_market_unit_price=round(fair_bdt, 2),
                        price_source=f"PWD SoR 2022 ({cat_label}) {sor_match['code']} [{sor_match.get('zone_label', active_zone)}]",
                        confidence_score=round(min(0.98, max(0.55, raw_score)), 2),
                        evidence_url="https://pwd.gov.bd/",
                        historical_benchmark_range=sor_match.get("evidence", "PWD SoR 2022")[:180],
                    )
                else:
                    logger.info(
                        f"Skipping low-confidence/mismatched PWD SoR hit {sor_match.get('code')} "
                        f"(score={raw_score:.2f}, domain={item_domain}, mismatch={cross_system_mismatch}) for '{item_name[:60]}'"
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
            item_name=item_name,
        )
        if live_result:
            bm = cls._build_live_benchmark(item_name, live_result, is_bdt, fx, quoted_usd)
            if bm:
                return bm

        # 2. Match against Master Procurement Schedules (title head checked first to avoid accessory hijack)
        best_match = cls._find_category_anchor(item_name)
        if best_match:
            bp = best_match["base_fair_price"]
            if (quoted_usd > 5000.0 and bp < 200.0) or (quoted_usd >= 100.0 and bp < 20.0 and "cord" not in item_name.lower()) or (0 < quoted_usd < 20.0 and bp > 500.0):
                best_match = None

        if not best_match:
            combined_text = f"{' '.join(search_queries)} {item_name} {specification}".lower()
            for kw, meta in cls._get_sorted_keyword_rules():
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
                        item_name=item_name,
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
