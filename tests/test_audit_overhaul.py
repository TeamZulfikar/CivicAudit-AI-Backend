import pytest
from core.models import ProcurementLineItem, MarketBenchmark
from core.tools.procurement_parser import ProcurementParserTool
from core.tools.market_verifier import MarketVerifierTool
from core.agents.consensus_council import MultiAgentPriceCouncil

def test_unit_price_auto_reconciliation_when_total_in_unit_column():
    """
    Real-world Issue 1:
    Quantity = 30, Total = $23,400.00, but CSV/BOQ placed $23,400.00 in the Unit Rate column.
    The parser MUST detect that unit_price >= total_price with qty > 1 and recalculate unit_price = $780.00.
    """
    csv_content = (
        "Item Name,Quantity,Unit Rate,Total Amount\n"
        "Commercial Desktop PC Core i5 13th Gen,30,$23,400.00,$23,400.00\n"
        "Executive Laptop Core i7,10,$11,500.00,$11,500.00\n"
    )
    items = ProcurementParserTool.parse_from_csv(csv_content)
    assert len(items) == 2

    # Desktop PC: 23,400 / 30 = 780.00
    assert items[0].quantity == 30
    assert items[0].quoted_unit_price == 780.00
    assert items[0].quoted_total_price == 23400.00

    # Laptop: 11,500 / 10 = 1,150.00
    assert items[1].quantity == 10
    assert items[1].quoted_unit_price == 1150.00
    assert items[1].quoted_total_price == 11500.00

def test_multi_pack_price_normalization_in_scraper():
    """
    Real-world Issue 2:
    Cat6 2m Patch Cord quoted at $45.00 matched a Box of 25 cables ($50.99).
    The price extractor MUST divide $50.99 by 25 to get $2.04/cable, catching the overcharge.
    """
    snippet_box_25 = "Cat6 UTP Patch Cord 2 Meter Factory Molded, Box of 25 cables - $50.99 free shipping"
    extracted = MarketVerifierTool._extract_candidate_prices(snippet_box_25)
    assert len(extracted) == 1
    # 50.99 / 25 = 2.04
    assert extracted[0] == 2.04

    snippet_10_pack = "Molded RJ45 Gigabit Ethernet Patch Cable 10-pack - $29.90"
    extracted_10 = MarketVerifierTool._extract_candidate_prices(snippet_10_pack)
    assert len(extracted_10) == 1
    # 29.90 / 10 = 2.99
    assert extracted_10[0] == 2.99

def test_search_query_normalizer_strips_parens_and_marketing_filler():
    """
    Real-world Issue 3:
    Parenthetical specs and marketing buzzwords choke commercial search engines.
    _build_search_query must clean:
    'Commercial Desktop PC Core i5 13th Gen (8GB RAM, 512GB SSD, 21.5-inch Monitor)'
    -> 'Desktop PC Core i5 13th Gen'
    """
    raw_desktop = "Commercial Desktop PC Core i5 13th Gen (8GB RAM, 512GB SSD, 21.5-inch Monitor)"
    cleaned = MarketVerifierTool._build_search_query(raw_desktop)
    assert "Commercial" not in cleaned
    assert "8GB RAM" not in cleaned
    assert "21.5-inch" not in cleaned
    assert "Desktop PC Core i5 13th Gen" in cleaned

    raw_patch = "Cat6 UTP Patch Cord 2 Meter Factory Molded"
    cleaned_patch = MarketVerifierTool._build_search_query(raw_patch)
    assert "Factory Molded" not in cleaned_patch
    assert "Cat6 UTP Patch Cord 2 Meter" in cleaned_patch

    raw_copier = "Heavy Duty A3 Monochrome Laser Multifunction Photocopier (35 ppm)"
    cleaned_copier = MarketVerifierTool._build_search_query(raw_copier)
    assert "Heavy Duty" not in cleaned_copier
    assert "35 ppm" not in cleaned_copier
    assert "A3 Monochrome Laser Multifunction Photocopier" in cleaned_copier

def test_quoted_price_bias_removed_from_aggregator():
    """
    Real-world Issue 4:
    If vendor quotes $23,400.00 for a desktop, the aggregator must NOT discard genuine
    $750 market prices just because $750 < $4,680.
    """
    candidate_prices = [680.0, 720.0, 750.0, 810.0, 24999.0]
    fair_price = MarketVerifierTool._filter_and_aggregate_prices(
        candidate_prices,
        query="Desktop PC Core i5",
        quoted_price=23400.0
    )
    # The aggregator must match category anchor (base $750), filter out the $24,999 extreme,
    # and return the true market median (~$735), NOT $24,999!
    assert fair_price is not None
    assert 650.0 <= fair_price <= 850.0
    assert fair_price != 24999.0

def test_json_metadata_not_parsed_as_items():
    """
    Real-world Issue 5:
    Document headers like 'tender_id', 'title', 'organization' in messy text or JSON
    must NEVER be extracted as line items.
    """
    messy_text = (
        '{\n'
        '  "tender_id": "TND-2025-089",\n'
        '  "title": "Municipal IT Infrastructure Tender",\n'
        '  "items": [\n'
        '    {\n'
        '      "name": "Standard Wired Optical USB Mouse (1000 DPI)",\n'
        '      "quantity": 100,\n'
        '      "quoted_unit_price": 55.0\n'
        '    }\n'
        '  ]\n'
        '}'
    )
    items = ProcurementParserTool.parse_from_text(messy_text)
    assert len(items) == 1
    assert "tender_id" not in items[0].name.lower()
    assert items[0].name == "Standard Wired Optical USB Mouse (1000 DPI)"
    assert items[0].quantity == 100
    assert items[0].quoted_unit_price == 55.0

def test_boq_rows_ingestion_preserves_float_qty_and_skips_duplicates():
    """
    Table-aware BoQ row ingestion must preserve fractional quantities (e.g. 17.54 cum),
    skip duplicate schedule entries, and disambiguate repeated serial numbers.
    """
    boq_rows = [
        {"sl": "16", "description": "RCC Slab Concrete (M25)", "unit_raw": "cum", "qty": 17.54, "rate_bdt": 10500.0, "amount_bdt": 184170.0},
        {"sl": "16", "description": "Brickwork 1st Class", "unit_raw": "sqm", "qty": 81.92, "rate_bdt": 1200.0, "amount_bdt": 98304.0},
        {"sl": "17", "description": "Duplicate Schedule Row", "unit_raw": "nos", "qty": 5.0, "rate_bdt": 500.0, "amount_bdt": 2500.0, "duplicate_of": "16"},
    ]
    items = ProcurementParserTool.parse_from_boq_rows(boq_rows, currency="BDT")
    assert len(items) == 2
    assert items[0].item_id == "16"
    assert items[0].quantity == 17.54
    assert items[0].unit == "cum"
    assert items[0].quoted_total_price == 184170.0
    assert items[1].item_id == "16#2"
    assert items[1].quantity == 81.92

def test_boq_parser_bengali_digits_and_module_import():
    from core.tools.boq_parser import _BN_DIGITS
    converted = "১৭.৫৪".translate(_BN_DIGITS)
    assert converted == "17.54"

def test_search_priority_obscura_first_and_serper_fallback(monkeypatch):
    from config import AuditConfig
    call_order = []

    def fake_obscura(q, quoted=0.0, **kwargs):
        call_order.append("obscura")
        return None

    def fake_serper(q, quoted=0.0):
        call_order.append("serper")
        return {"fair_price": 750.0, "source": "Serper Mock", "evidence": "https://google.com", "confidence": 0.95}

    monkeypatch.setattr(AuditConfig, "SEARCH_PRIORITY", "obscura_first")
    monkeypatch.setattr(MarketVerifierTool, "_search_obscura", staticmethod(fake_obscura))
    monkeypatch.setattr(MarketVerifierTool, "_search_serper", staticmethod(fake_serper))

    res = MarketVerifierTool._search_live_web_price("Desktop PC Core i5", 1000.0)
    assert res is not None
    assert res["fair_price"] == 750.0
    assert call_order == ["obscura", "serper"]

def test_search_priority_serper_first(monkeypatch):
    from config import AuditConfig
    call_order = []

    def fake_obscura(q, quoted=0.0, **kwargs):
        call_order.append("obscura")
        return {"fair_price": 740.0, "source": "Obscura Mock", "evidence": "https://example.com", "confidence": 0.92}

    def fake_serper(q, quoted=0.0):
        call_order.append("serper")
        return {"fair_price": 750.0, "source": "Serper Mock", "evidence": "https://google.com", "confidence": 0.95}

    monkeypatch.setattr(AuditConfig, "SEARCH_PRIORITY", "serper_first")
    monkeypatch.setattr(MarketVerifierTool, "_search_obscura", staticmethod(fake_obscura))
    monkeypatch.setattr(MarketVerifierTool, "_search_serper", staticmethod(fake_serper))

    res = MarketVerifierTool._search_live_web_price("Desktop PC Core i5", 1000.0)
    assert res is not None
    assert res["fair_price"] == 750.0
    assert call_order == ["serper"]

def test_obscura_fails_fast_when_cdp_offline(monkeypatch):
    from config import AuditConfig
    monkeypatch.setattr(AuditConfig, "OBSCURA_ENABLED", True)
    monkeypatch.setattr(AuditConfig, "OBSCURA_CDP_URL", "http://127.0.0.1:59999")
    assert MarketVerifierTool._search_obscura("Desktop PC", 800.0) is None

def test_pwd_sor_bdt_concrete_and_consistency():
    """
    Solves Problems 1 & 3:
    Bangladesh PWD concrete items in BDT must match PWD SoR 2022 in BDT (~৳7,000-৳12,000/cum),
    consistently across similar items, without USD conversion errors or wild web outliers.
    """
    bm1 = MarketVerifierTool.query_benchmark(
        item_name="Mass concrete (1:2:4) in foundation with brick chips and sand F.M. 1.2",
        quoted_unit_price=7319.0,
        unit="cum",
        currency="BDT",
    )
    bm2 = MarketVerifierTool.query_benchmark(
        item_name="Mass concrete (1:2:4) in floor with brick chips and sand F.M. 1.2",
        quoted_unit_price=7722.0,
        unit="cum",
        currency="BDT",
    )
    assert "PWD SoR 2022" in bm1.price_source
    assert "PWD SoR 2022" in bm2.price_source
    assert 5000.0 <= bm1.fair_market_unit_price <= 15000.0
    assert 5000.0 <= bm2.fair_market_unit_price <= 15000.0

def test_boq_rows_strips_rate_in_words_column_bleed_but_keeps_specs():
    """
    Solves Problem 2:
    Strips leaked Rate-in-Words fragments like '(Three hundred Fifty...' and '(Six Thousand Three'
    while preserving real specs like '(wooden)' and '(F.M. 1.2)'.
    """
    boq_rows = [
        {
            "sl": "2",
            "description": "Earth filling (Three hundred Fifty by the Engineer.",
            "unit_raw": "cum",
            "qty": 10.0,
            "rate_bdt": 350.0,
            "amount_bdt": 3500.0,
        },
        {
            "sl": "3",
            "description": "Sand filling with sand of F.M. 1.2 (Six Thousand Three",
            "unit_raw": "cum",
            "qty": 5.0,
            "rate_bdt": 6300.0,
            "amount_bdt": 31500.0,
        },
        {
            "sl": "9",
            "description": "Centering and shuttering (wooden) for RCC beam",
            "unit_raw": "sqm",
            "qty": 20.0,
            "rate_bdt": 412.0,
            "amount_bdt": 8240.0,
        },
    ]
    items = ProcurementParserTool.parse_from_boq_rows(boq_rows, currency="BDT")
    assert len(items) == 3
    assert items[0].name == "Earth filling"
    assert items[1].name == "Sand filling with sand of F.M. 1.2"
    assert "(wooden)" in items[2].name
    assert items[0].currency == "BDT"

def test_no_benchmark_honest_unverified_instead_of_fake_85_percent(monkeypatch):
    """
    Solves Problem 3:
    When neither SoR, live web search, nor catalog matches, never invent quoted * 0.85.
    Return NO_BENCHMARK and classify as UNVERIFIED with 0 false variance.
    """
    from core.tools.anomaly_engine import AnomalyEngineTool
    from core.llm_client import LLMClient
    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: False))
    monkeypatch.setattr(MarketVerifierTool, "get_optimized_queries", staticmethod(lambda *a, **kw: ["Xyzzy Custom Nonexistent Widget 9999"]))
    monkeypatch.setattr(MarketVerifierTool, "_match_pwd_sor", staticmethod(lambda *a, **kw: None))
    monkeypatch.setattr(MarketVerifierTool, "_search_live_web_price", staticmethod(lambda *a, **kw: None))

    bm = MarketVerifierTool.query_benchmark(
        item_name="Xyzzy Custom Nonexistent Widget 9999",
        quoted_unit_price=5000.0,
        currency="BDT",
    )
    assert bm.fair_market_unit_price == 0.0
    assert bm.price_source.startswith("NO_BENCHMARK")

    item = ProcurementLineItem(
        item_id="UNK-1",
        name="Xyzzy Custom Nonexistent Widget 9999",
        quantity=2,
        quoted_unit_price=5000.0,
        quoted_total_price=10000.0,
        currency="BDT",
    )
    finding = AnomalyEngineTool.evaluate_item(item, bm, consensus_price=4250.0)
    assert finding.risk_level == "UNVERIFIED"
    assert finding.variance_total == 0.0
    assert finding.gouging_percentage == 0.0

def test_upper_sanity_cap_blocks_project_total_hallucination():
    """
    Bug 1 fix:
    MS Grill quoted at ৳16,500 (~$132 USD) must reject a $110,000 full-building price,
    and Chief Auditor parser must clamp hallucinated consensus prices to [0.9*floor, 1.5*floor].
    """
    assert MarketVerifierTool._is_price_sane(110000.0, "Window MS Grill", 132.0) is False
    assert MarketVerifierTool._is_price_sane(140.0, "Window MS Grill", 132.0) is True

    c_price, _, _ = MultiAgentPriceCouncil._parse_auditor_decision(
        '{"consensus_price": 17153125.0, "verdict": "APPROVED", "ruling_text": "bad"}',
        floor_price=16000.0,
        quoted_price=16500.0,
    )
    assert 14400.0 <= c_price <= 24000.0

def test_dossier_bdt_currency_and_unverified_exclusion():
    """
    Bug 3 fix:
    BDT findings must produce currency='BDT' and '৳' in Dossier summary and Markdown.
    """
    from core.tools.anomaly_engine import AnomalyEngineTool
    from core.tools.dossier_generator import DossierGeneratorTool

    item1 = ProcurementLineItem(
        item_id="SL-3",
        name="Sand filling",
        quantity=10.0,
        quoted_unit_price=4850.0,
        quoted_total_price=48500.0,
        unit="cum",
        currency="BDT",
    )
    bm1 = MarketBenchmark(item_name="Sand filling", fair_market_unit_price=1200.0, price_source="PWD SoR 2022")
    f1 = AnomalyEngineTool.evaluate_item(item1, bm1, consensus_price=1500.0)

    dossier = DossierGeneratorTool.compile_dossier(
        tender_id="TND-PW1",
        title="PW-1 Tender",
        procuring_entity="PWD",
        findings=[f1],
    )
    assert dossier.currency == "BDT"
    assert "৳" in dossier.executive_summary
    md = DossierGeneratorTool.render_markdown(dossier)
    assert "৳" in md

def test_usd_tender_auto_detection_skips_pwd_sor(monkeypatch):
    """
    USD tender PDFs ($4.80 rebar, $115 concrete) must be detected as USD,
    MUST NOT be labeled BDT, and MUST NOT match Bangladesh PWD SoR ৳148.
    """
    monkeypatch.setattr(MarketVerifierTool, "get_optimized_queries", staticmethod(lambda name, *a, **kw: [name]))
    monkeypatch.setattr(MarketVerifierTool, "_search_live_web_price", staticmethod(lambda *a, **kw: None))

    usd_text = (
        "Municipal Infrastructure Bid Schedule\n"
        "Item 1: Deformed Steel Rebar Grade 60 - Qty: 1000 kg - Unit Rate: $4.80\n"
        "Item 2: Ready Mix Concrete 3000 PSI - Qty: 50 cum - Unit Rate: $115.00\n"
    )
    assert ProcurementParserTool.detect_currency(usd_text) == "USD"

    bdt_text = (
        "Public Works Department (PWD) Schedule of Rates\n"
        "1. Mass concrete (1:2:4) - Rate: ৳7,420.00 BDT\n"
    )
    assert ProcurementParserTool.detect_currency(bdt_text) == "BDT"

    # USD rebar ($4.80/kg) should match USD steel rebar benchmark (~$0.95/kg), NOT PWD ৳148!
    bm_usd = MarketVerifierTool.query_benchmark(
        item_name="Deformed Steel Rebar Grade 60",
        quoted_unit_price=4.80,
        unit="kg",
        currency="USD",
    )
    assert "PWD SoR 2022" not in bm_usd.price_source
    assert bm_usd.fair_market_unit_price < 4.80

def test_bdt_detection_handles_taka_symbol_and_stripped_glyphs():
    """
    Ensures BDT is detected from ৳ (\\u09f3), Tk740, metadata filename/title,
    or civil BoQ rate scale when pypdf strips the ৳ glyph.
    """
    assert ProcurementParserTool.detect_currency("Rate: \u09f3740.00") == "BDT"
    assert ProcurementParserTool.detect_currency("Unit Rate: Tk740") == "BDT"
    assert ProcurementParserTool.detect_currency(
        "Item 2: Brick soling - Rate 740",
        boq_rows=[{"description": "Brick soling", "unit_raw": "sqm", "rate_bdt": 740.0}],
        metadata_text="PWD Tender BOQ Test Document 2026.pdf",
    ) == "BDT"
    # Even with zero symbols and generic metadata, civil works at BDT scale (>=250) with 0 USD markers -> BDT
    assert ProcurementParserTool.detect_currency(
        "Item 6: RCC concrete 12650",
        boq_rows=[
            {"description": "Brick soling", "unit_raw": "sqm", "rate_bdt": 740.0},
            {"description": "RCC concrete", "unit_raw": "cum", "rate_bdt": 12650.0},
        ],
    ) == "BDT"

def test_search_priority_obscura_only_skips_serper_when_online(monkeypatch):
    from config import AuditConfig
    call_order = []

    def fake_obscura(q, quoted=0.0, unit="", currency="USD", **kwargs):
        call_order.append(("obscura", unit, currency))
        return {
            "fair_price": 8500.0,
            "currency": currency,
            "source": "Obscura Deep Browser (startech.com.bd)",
            "evidence": "https://www.startech.com.bd/example",
            "confidence": 0.90,
        }

    def fake_serper(q, quoted=0.0):
        call_order.append(("serper", "", ""))
        return {"fair_price": 9000.0, "source": "Serper Mock", "evidence": "https://google.com", "confidence": 0.95}

    monkeypatch.setattr(AuditConfig, "SEARCH_PRIORITY", "obscura_only")
    monkeypatch.setattr(AuditConfig, "OBSCURA_ENABLED", True)
    monkeypatch.setattr(MarketVerifierTool, "_is_obscura_online", staticmethod(lambda: True))
    monkeypatch.setattr(MarketVerifierTool, "_search_obscura", staticmethod(fake_obscura))
    monkeypatch.setattr(MarketVerifierTool, "_search_serper", staticmethod(fake_serper))

    res = MarketVerifierTool._search_live_web_price("24-Port Switch", 12000.0, unit="Each", currency="BDT")
    assert res is not None
    assert res["fair_price"] == 8500.0
    assert res["currency"] == "BDT"
    assert call_order == [("obscura", "Each", "BDT")]

def test_obscura_strict_blocks_fallback_when_offline(monkeypatch):
    from config import AuditConfig
    call_order = []

    def fake_serper(q, quoted=0.0):
        call_order.append("serper")
        return {"fair_price": 750.0, "source": "Serper Mock", "evidence": "https://google.com", "confidence": 0.95}

    monkeypatch.setattr(AuditConfig, "SEARCH_PRIORITY", "obscura_only")
    monkeypatch.setattr(AuditConfig, "OBSCURA_ENABLED", True)
    monkeypatch.setattr(AuditConfig, "OBSCURA_STRICT", True)
    monkeypatch.setattr(MarketVerifierTool, "_is_obscura_online", staticmethod(lambda: False))
    monkeypatch.setattr(MarketVerifierTool, "_search_obscura", staticmethod(lambda *a, **kw: call_order.append("obscura") or None))
    monkeypatch.setattr(MarketVerifierTool, "_search_serper", staticmethod(fake_serper))

    res = MarketVerifierTool._search_live_web_price("Commercial Desktop PC", 1000.0, unit="No.", currency="USD")
    assert res is None
    assert call_order == []

def test_query_benchmark_preserves_native_bdt_without_double_fx(monkeypatch):
    monkeypatch.setattr(MarketVerifierTool, "get_optimized_queries", staticmethod(lambda name, *a, **kw: [name]))
    monkeypatch.setattr(MarketVerifierTool, "_match_pwd_sor", staticmethod(lambda *a, **kw: None))
    monkeypatch.setattr(
        MarketVerifierTool,
        "_search_live_web_price",
        staticmethod(lambda *a, **kw: {
            "fair_price": 12000.0,
            "currency": "BDT",
            "source": "Obscura Deep Browser (startech.com.bd)",
            "evidence": "https://www.startech.com.bd/item",
            "confidence": 0.92,
        }),
    )

    bm = MarketVerifierTool.query_benchmark(
        item_name="24-Port Gigabit Switch",
        quoted_unit_price=15000.0,
        unit="Each",
        currency="BDT",
    )
    assert bm.fair_market_unit_price == 12000.0
    assert "Obscura" in bm.price_source

def test_deterministic_council_and_orchestrator_respect_explicit_currency(monkeypatch):
    from core.agents.auditor_orchestrator import CivicAuditOrchestrator

    bdt_item = ProcurementLineItem(
        item_id="1",
        name="Office Laser Printer",
        quantity=2,
        quoted_unit_price=35000.0,
        quoted_total_price=70000.0,
        unit="Nos",
        currency="BDT",
    )
    bdt_bm = MarketBenchmark(
        item_name="Office Laser Printer",
        fair_market_unit_price=22000.0,
        price_source="Obscura Deep Browser",
    )
    consensus_price, turns, summary = MultiAgentPriceCouncil.deliberate_deterministic(bdt_item, bdt_bm)
    assert consensus_price > 0
    assert "৳" in summary
    assert any("৳" in t.argument for t in turns)

    # Explicit USD override on orchestrator forces USD even on generic BOQ rows
    monkeypatch.setattr(MarketVerifierTool, "get_optimized_queries", staticmethod(lambda name, *a, **kw: [name]))
    monkeypatch.setattr(MarketVerifierTool, "_search_live_web_price", staticmethod(lambda *a, **kw: None))
    monkeypatch.setattr(
        MultiAgentPriceCouncil,
        "deliberate",
        staticmethod(lambda it, bm: MultiAgentPriceCouncil.deliberate_deterministic(it, bm)),
    )
    monkeypatch.setattr(
        MultiAgentPriceCouncil,
        "deliberate_batch",
        staticmethod(lambda pairs: [MultiAgentPriceCouncil.deliberate_deterministic(it, bm) for it, bm in pairs]),
    )

    orchestrator = CivicAuditOrchestrator()
    dossier = orchestrator.audit_tender(
        tender_id="TND-MODE-USD",
        title="Explicit Currency Mode Test",
        procuring_entity="Test Entity",
        tender_source_data={
            "currency": "USD",
            "boq_rows": [
                {
                    "sl": "1",
                    "description": "Commercial Desktop PC Core i5 13th Gen",
                    "unit_raw": "Each",
                    "qty": 5.0,
                    "rate_bdt": 1800.0,
                    "amount_bdt": 9000.0,
                }
            ],
        },
    )
    assert dossier.currency == "USD"
    assert dossier.findings[0].currency == "USD"
    assert "$" in dossier.executive_summary

def test_csv_unit_column_detected_separately_from_quantity():
    csv_content = (
        "Item ID,Description,Unit,Qty,Unit Rate,Total Amount\n"
        "SL-9,CMU 150mm Masonry Wall,Sqm,50,$32.00,$1600.00\n"
        "SL-12,Aluminum Sliding Window,Sqm,24.5,$165.00,$4042.50\n"
    )
    items = ProcurementParserTool.parse_from_csv(csv_content)
    assert len(items) == 2
    assert items[0].unit == "Sqm"
    assert items[0].quantity == 50.0
    assert items[0].quoted_unit_price == 32.0
    assert items[1].unit == "Sqm"
    assert items[1].quantity == 24.5

def test_subtotal_part_total_note_and_year_rows_filtered_out():
    boq_rows = [
        {"sl": "1", "description": "CMU Masonry Wall", "unit_raw": "Sqm", "qty": 10.0, "rate_bdt": 32.0, "amount_bdt": 320.0},
        {"sl": "", "description": "(Part-A) Total Tk. 320.00", "unit_raw": "", "qty": None, "rate_bdt": None, "amount_bdt": 320.0},
        {"sl": "", "description": "N.B: All rates inclusive of VAT and AIT", "unit_raw": "", "qty": None, "rate_bdt": None, "amount_bdt": 100.0},
        {"sl": "", "description": "2026", "unit_raw": "", "qty": None, "rate_bdt": None, "amount_bdt": 2026.0},
        {"sl": "", "description": "Sub-Total Carried Forward", "unit_raw": "", "qty": None, "rate_bdt": None, "amount_bdt": 5000.0},
    ]
    items = ProcurementParserTool.parse_from_boq_rows(boq_rows, currency="USD")
    assert len(items) == 1
    assert items[0].name == "CMU Masonry Wall"

def test_unit_and_bundle_queries_and_cat6_305m_box_benchmark(monkeypatch):
    from core.llm_client import LLMClient
    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: False))
    queries = MarketVerifierTool.get_optimized_queries(
        "CMU Masonry Block Wall 150mm",
        specification="Hollow concrete block wall",
        unit="Sqm",
    )
    assert any("per Sqm" in q for q in queries)

    bundle_queries = MarketVerifierTool.get_optimized_queries(
        "Desktop Workstation Bundle (Core i7 13th Gen, 16GB RAM, 24-inch Monitor, Windows 11 Pro)",
        unit="Each",
    )
    assert any("monitor" in q.lower() for q in bundle_queries)

    monkeypatch.setattr(MarketVerifierTool, "get_optimized_queries", staticmethod(lambda name, *a, **kw: [name]))
    monkeypatch.setattr(MarketVerifierTool, "_search_live_web_price", staticmethod(lambda *a, **kw: None))
    bm_box = MarketVerifierTool.query_benchmark(
        item_name="Cat6 UTP Cable Box (305m Roll)",
        quoted_unit_price=195.0,
        unit="Box",
        currency="USD",
    )
    assert bm_box.fair_market_unit_price >= 130.0
    assert "305m" in bm_box.price_source or "Cat6" in bm_box.price_source or "Cabling" in bm_box.price_source

def test_zero_token_domain_skills_routing_and_math_audit():
    from core.tools.domain_skills import (
        DOMAIN_CIVIL,
        DOMAIN_IT,
        DOMAIN_MEDICAL,
        classify_domain,
        normalize_unit,
        get_domain_skill_brief,
        check_boq_arithmetic,
    )
    from core.tools.anomaly_engine import AnomalyEngineTool

    assert normalize_unit("m2") == "Sqm"
    assert normalize_unit("sft") == "Sqft"
    assert normalize_unit("pcs") == "Each"

    assert classify_domain("CMU Block Wall 150mm", unit="sq.m") == DOMAIN_CIVIL
    assert classify_domain("Core i7 PC + 24-inch Monitor + Windows 11 Pro", unit="pcs") == DOMAIN_IT
    assert classify_domain("20-Ton Hydraulic Crawler Excavator", unit="Each") == DOMAIN_MEDICAL

    civil_brief = get_domain_skill_brief(DOMAIN_CIVIL, unit="Sqm", currency="BDT")
    assert "10.764" in civil_brief
    assert "PPA 2006" in civil_brief
    assert "305m Cat6" not in civil_brief

    it_brief = get_domain_skill_brief(DOMAIN_IT, unit="Box", currency="USD")
    assert "305m Cat6" in it_brief
    assert "10.764" not in it_brief

    ok, note = check_boq_arithmetic(500.0, 10.0, 8000.0)
    assert ok is False
    assert "BOQ Arithmetic Mismatch" in (note or "")

    bad_math_item = ProcurementLineItem(
        item_id="M-1",
        name="Commercial Desktop PC",
        quantity=10.0,
        quoted_unit_price=800.0,
        quoted_total_price=12000.0,
        unit="pcs",
        currency="USD",
    )
    bm = MarketBenchmark(item_name="Commercial Desktop PC", fair_market_unit_price=750.0, price_source="Catalog")
    finding = AnomalyEngineTool.evaluate_item(bad_math_item, bm, consensus_price=820.0)
    assert finding.unit == "Each"
    assert "BOQ Arithmetic Mismatch" in finding.audit_notes

def test_no_benchmark_skips_council_debate_and_formats_unverified_dossier(monkeypatch):
    from core.agents.auditor_orchestrator import CivicAuditOrchestrator
    from core.llm_client import LLMClient
    from core.tools.dossier_generator import DossierGeneratorTool

    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: False))
    monkeypatch.setattr(MarketVerifierTool, "get_optimized_queries", staticmethod(lambda n, *a, **kw: [n]))
    monkeypatch.setattr(MarketVerifierTool, "_search_live_web_price", staticmethod(lambda *a, **kw: None))

    council_calls = []
    monkeypatch.setattr(
        MultiAgentPriceCouncil,
        "deliberate",
        staticmethod(lambda it, bm: council_calls.append(it.name) or (1.0, [], "")),
    )

    orchestrator = CivicAuditOrchestrator()
    dossier = orchestrator.audit_tender(
        tender_id="TND-UNV-01",
        title="Unverified Item Isolation Test",
        procuring_entity="Test Entity",
        tender_source_data={
            "currency": "USD",
            "items": [
                {
                    "item_id": "U-1",
                    "name": "Xyzzy Nonexistent Custom Sensor 9999",
                    "quantity": 3,
                    "quoted_unit_price": 500.0,
                    "quoted_total_price": 1500.0,
                    "unit": "Each",
                }
            ],
        },
    )
    assert council_calls == []
    assert len(dossier.findings) == 1
    f = dossier.findings[0]
    assert f.risk_level == "UNVERIFIED"
    assert f.evidence_tier == "UNVERIFIED"
    assert f.evidence_url == ""

    md = DossierGeneratorTool.render_markdown(dossier)
    assert "⚪ UNVERIFIED" in md
    assert "N/A (No Benchmark)" in md

def test_evidence_tiers_and_no_synthetic_gov_urls(monkeypatch):
    from core.llm_client import LLMClient
    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: False))
    monkeypatch.setattr(MarketVerifierTool, "get_optimized_queries", staticmethod(lambda n, *a, **kw: [n]))
    monkeypatch.setattr(MarketVerifierTool, "_search_live_web_price", staticmethod(lambda *a, **kw: None))

    bm_ref = MarketVerifierTool.query_benchmark("Commercial Desktop PC Core i5", quoted_unit_price=800.0, unit="Each", currency="USD")
    assert bm_ref.evidence_url.startswith("internal://reference-catalog/")
    assert "gsa.gov" not in bm_ref.evidence_url
    assert "procurement.gov" not in bm_ref.evidence_url

    from core.tools.anomaly_engine import AnomalyEngineTool
    finding = AnomalyEngineTool.evaluate_item(
        ProcurementLineItem(item_id="1", name="Commercial Desktop PC", quantity=1, quoted_unit_price=800.0, quoted_total_price=800.0, unit="Each"),
        bm_ref,
        consensus_price=900.0,
    )
    assert finding.evidence_tier == "INTERNAL_REFERENCE_CATALOG"

def test_web_server_security_guards_and_docs_live(monkeypatch):
    from fastapi.testclient import TestClient
    import web_server

    client = TestClient(web_server.app)

    # /docs, /openapi.json, and /api/health must be reachable
    assert client.get("/api/health").status_code == 200
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200

    # Admin secret guard + CRLF / invalid provider rejection on /api/save_settings
    monkeypatch.setenv("ADMIN_API_SECRET", "super-secret-token")
    res_unauth = client.post("/api/save_settings", json={"council_mode": "hybrid"})
    assert res_unauth.status_code == 403

    res_bad_prov = client.post(
        "/api/save_settings",
        headers={"X-Admin-Secret": "super-secret-token"},
        json={"llm_provider": "invalid_provider\nINJECT=1"},
    )
    assert res_bad_prov.status_code == 400

    res_bad_mode = client.post(
        "/api/save_settings",
        headers={"X-Admin-Secret": "super-secret-token"},
        json={"council_mode": "evil_mode"},
    )
    assert res_bad_mode.status_code == 400


def test_eval_surfaced_no_heuristic_estimate_keeps_unknown_unverified(monkeypatch):
    """Verifies resolve_semantic_category never invents 'LLM Heuristic Estimate' -> unknown stays NO_BENCHMARK."""
    from core.llm_client import LLMClient
    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: True))
    monkeypatch.setattr(LLMClient, "generate_smart_search_queries", staticmethod(lambda *a, **kw: None))
    monkeypatch.setattr(LLMClient, "resolve_semantic_category", staticmethod(lambda *a, **kw: {"normalized_category": "Scientific", "search_term": "Cryogenic Muon Chamber", "estimated_fair_price_usd": 350000.0}))
    monkeypatch.setattr(MarketVerifierTool, "_search_live_web_price", staticmethod(lambda *a, **kw: None))

    bm_unknown = MarketVerifierTool.query_benchmark(
        "Xyzzy Proprietary Cryogenic Muon Calibration Chamber Model Q9",
        "Custom laboratory chamber",
        14500.0,
        unit="each",
        currency="USD",
    )
    assert bm_unknown.fair_market_unit_price == 0.0
    assert bm_unknown.price_source.startswith("NO_BENCHMARK")


def test_eval_surfaced_fx_bdt_to_usd_and_305m_spool_and_hdmi_guard(monkeypatch):
    """
    Verifies fixes for FX bidirectional conversion, 305m spool division, HDMI guard, and _build_search_query dimensions:
    1. '24-inch IPS FHD LED Monitor' preserves '24-inch' in search query.
    2. BDT snippet in USD tender converts BDT -> USD symmetrically (19,500 BDT -> $156.31 USD).
    3. Cat6 305m spool priced in USD converts cleanly to per-metre ($0.54/m) when unit='m'.
    4. Cat6 never collides with $12 HDMI cable in BENCHMARK_INDEX.
    """
    from core.llm_client import LLMClient
    from config import AuditConfig
    from unittest.mock import MagicMock, patch

    assert "24-inch" in MarketVerifierTool._build_search_query("24-inch IPS FHD LED Monitor", "Display")
    assert "20-Ton" in MarketVerifierTool._build_search_query("CIV-049 - 20-Ton Hydraulic Excavator")

    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: False))
    monkeypatch.setattr(AuditConfig, "SEARCH_PRIORITY", "obscura_first")
    monkeypatch.setattr(MarketVerifierTool, "_is_obscura_online", staticmethod(lambda: False))
    monkeypatch.setattr(MarketVerifierTool, "_search_obscura", staticmethod(lambda *a, **kw: None))
    monkeypatch.setattr(MarketVerifierTool, "_search_duckduckgo", staticmethod(lambda *a, **kw: None))
    monkeypatch.setattr(MarketVerifierTool, "_search_tavily", staticmethod(lambda *a, **kw: None))
    monkeypatch.setattr(AuditConfig, "SERPER_API_KEY", "test-serper")

    def fake_serper_post(url, headers=None, json=None, timeout=None, **kw):
        q = ((json or {}).get("q") or "").lower()
        resp = MagicMock()
        resp.status_code = 200
        if "monitor" in q:
            resp.json.return_value = {"organic": [{"title": "24-inch Monitor BD", "snippet": "24-inch IPS FHD Monitor Dhaka distributor rate ৳19,500 BDT Tk", "link": "https://ex.com/mon"}]}
        elif "cat6" in q:
            resp.json.return_value = {"organic": [{"title": "Cat6 305m Spool", "snippet": "Cat6 23AWG Solid Copper Bulk Cable, 305m (1000ft) Spool Box - $165.00 wholesale", "link": "https://ex.com/cat6"}]}
        else:
            resp.json.return_value = {"organic": []}
        return resp

    with patch("requests.post", side_effect=fake_serper_post):
        bm_mon = MarketVerifierTool.query_benchmark("24-inch IPS FHD LED Monitor", "Display", 850.0, unit="each", currency="USD")
        assert 140.0 <= bm_mon.fair_market_unit_price <= 170.0
        assert "Converted" in bm_mon.price_source

        bm_cable = MarketVerifierTool.query_benchmark("Cat6 UTP Solid Copper Network Cable 23AWG", "per metre", 165.0, unit="m", currency="USD")
        assert 0.45 <= bm_cable.fair_market_unit_price <= 0.65

        # Cat6 spool with empty organic search falls back cleanly to catalog without hitting HDMI $12
        bm_cat6_idx = MarketVerifierTool.query_benchmark("Cat6 Cable Spool", "Bulk cabling", 165.0, unit="m", currency="USD")
        assert "hdmi" not in bm_cat6_idx.price_source.lower()
        assert 0.45 <= bm_cat6_idx.fair_market_unit_price <= 0.65


def test_parser_20_ton_and_orchestrator_json_and_upload_currency(monkeypatch):
    """
    Verifies fixes for:
    - '20-Ton Hydraulic Excavator' never corrupted to item_id='20' in Stage 2 LLM post-processing.
    - Orchestrator imports json cleanly when raw_text starts with JSON.
    - upload_and_audit preserves explicit currency override for .json uploads.
    """
    from core.llm_client import LLMClient
    from core.agents.auditor_orchestrator import CivicAuditOrchestrator
    import base64, json
    from web_server import upload_and_audit, FileUploadRequest

    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: True))
    monkeypatch.setattr(
        LLMClient,
        "parse_messy_tender_text",
        staticmethod(lambda *a: [
            {"item_id": "CIV-049", "name": "20-Ton Hydraulic Excavator", "quantity": 3, "quoted_unit_price": 58000.0},
            {"item_id": "MED-061", "name": "ICU Mechanical Ventilator", "quantity": 4, "quoted_unit_price": 41000.0},
        ]),
    )
    items = ProcurementParserTool.parse_from_text("Unstructured line with 20-Ton Hydraulic Excavator")
    assert len(items) == 2
    assert items[0].item_id == "CIV-049"
    assert items[0].name == "20-Ton Hydraulic Excavator"

    # Orchestrator JSON string raw_text works without NameError
    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: False))
    monkeypatch.setattr(MarketVerifierTool, "get_optimized_queries", staticmethod(lambda n, *a, **kw: [n]))
    monkeypatch.setattr(MarketVerifierTool, "_search_live_web_price", staticmethod(lambda *a, **kw: None))
    orch = CivicAuditOrchestrator()
    json_payload = {"items": [{"item_id": "D-1", "name": "Commercial Desktop PC Core i5", "quantity": 2, "quoted_unit_price": 780.0, "unit": "pcs"}]}
    dossier = orch.audit_tender("T-JSON", "Test JSON", "Entity", {"raw_text": json.dumps(json_payload), "currency": "USD"})
    assert len(dossier.findings) == 1

    # upload_and_audit preserves explicit currency on .json uploads
    b64 = base64.b64encode(json.dumps(json_payload).encode("utf-8")).decode("utf-8")
    req = FileUploadRequest(filename="tender.json", file_base64=b64, currency="BDT", tender_id="UP-BDT")
    resp = upload_and_audit(req)
    assert resp.status_code == 200
    body = json.loads(resp.body.decode("utf-8"))
    assert body["dossier"]["currency"] == "BDT"


def test_csv_unquoted_three_digit_lakh_and_bengali_headers():
    """
    Verifies CSV parsing preserves column-delimiting commas on unquoted 3-digit columns,
    handles quoted South-Asian lakh/crore numbers, and recognizes Bengali BoQ headers & digits.
    """
    csv_unquoted = (
        "Item Description,Quantity,Unit Rate,Total Amount\n"
        "Optical Mouse,10,500,5000\n"
        "Cat6 Cable,25,150,3750\n"
    )
    items_u = ProcurementParserTool.parse_from_csv(csv_unquoted)
    assert len(items_u) == 2
    assert items_u[0].quantity == 10.0 and items_u[0].quoted_unit_price == 500.0 and items_u[0].quoted_total_price == 5000.0
    assert items_u[1].quantity == 25.0 and items_u[1].quoted_unit_price == 150.0 and items_u[1].quoted_total_price == 3750.0

    csv_lakh = 'Item Description,Quantity,Unit Rate,Total Amount\n"Excavator","2","1,50,000.00","3,00,000.00"\n'
    items_l = ProcurementParserTool.parse_from_csv(csv_lakh)
    assert len(items_l) == 1
    assert items_l[0].quoted_unit_price == 150000.0 and items_l[0].quoted_total_price == 300000.0

    csv_bn = "ক্রমিক নং,মালামালের বিবরণ,একক,পরিমাণ,একক দর,মোট মূল্য\n১,১২ মিমি এমএস রড,কেজি,১০০,৯৫,৯৫০০\n"
    items_bn = ProcurementParserTool.parse_from_csv(csv_bn)
    assert len(items_bn) == 1
    assert items_bn[0].name == "১২ মিমি এমএস রড"
    assert items_bn[0].unit == "কেজি"
    assert items_bn[0].quantity == 100.0
    assert items_bn[0].quoted_unit_price == 95.0


def test_excel_multisheet_inlinestr_rich_shared_and_sparse_columns():
    """
    Verifies FileExtractor.extract_from_excel extracts Sheet 2+ after cover sheets,
    reads inlineStr and rich shared strings (<si><r><t>), preserves column positions across empty cells,
    and quotes descriptions containing commas via csv.writer.
    """
    import io, zipfile
    from core.tools.file_extractor import FileExtractor

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "xl/sharedStrings.xml",
            '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<si><r><t>Mass concrete (1:2:4), </t></r><r><t>brick chips, sand F.M. 1.2</t></r></si>'
            "</sst>",
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row><c r="A1" t="inlineStr"><is><t>Cover Page</t></is></c><c r="B1" t="inlineStr"><is><t>Tender 2026</t></is></c></row>'
            "</sheetData></worksheet>",
        )
        z.writestr(
            "xl/worksheets/sheet2.xml",
            '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row><c r="A1" t="inlineStr"><is><t>SL</t></is></c><c r="B1" t="inlineStr"><is><t>Description</t></is></c>'
            '<c r="C1" t="inlineStr"><is><t>Unit</t></is></c><c r="D1" t="inlineStr"><is><t>Qty</t></is></c>'
            '<c r="E1" t="inlineStr"><is><t>Rate</t></is></c><c r="F1" t="inlineStr"><is><t>Total</t></is></c></row>'
            '<row><c r="A2" t="inlineStr"><is><t>1</t></is></c><c r="B2" t="s"><v>0</v></c>'
            '<c r="C2" t="inlineStr"><is><t>Cum</t></is></c><c r="D2"><v>15</v></c><c r="E2"><v>7420</v></c><c r="F2"><v>111300</v></c></row>'
            '<row><c r="A3" t="inlineStr"><is><t>2</t></is></c><c r="B3" t="inlineStr"><is><t>Cement bag</t></is></c>'
            '<c r="D3"><v>50</v></c><c r="E3"><v>540</v></c><c r="F3"><v>27000</v></c></row>'
            "</sheetData></worksheet>",
        )
    xlsx_text = FileExtractor.extract_from_excel(buf.getvalue())
    items = ProcurementParserTool.parse_from_csv(xlsx_text)
    assert len(items) == 2
    assert items[0].name == "Mass concrete (1:2:4), brick chips, sand F.M. 1.2"
    assert items[0].unit == "Cum"
    assert items[0].quantity == 15.0 and items[0].quoted_unit_price == 7420.0
    assert items[1].quantity == 50.0 and items[1].quoted_unit_price == 540.0


def test_query_builder_strips_supply_boilerplates_and_keeps_civil_ratios():
    """
    Verifies _build_search_query strips multi-word tender verb phrases ('Supply, fitting and fixing of')
    while preserving essential civil concrete/mortar mix ratios like (1:4) and (1:2:4).
    """
    q1 = MarketVerifierTool._build_search_query("Supply, fitting and fixing of 12 mm cement plaster (1:4) on brick wall")
    assert "supply" not in q1.lower() and "fitting" not in q1.lower()
    assert "(1:4)" in q1 and "cement plaster" in q1.lower()

    q2 = MarketVerifierTool._build_search_query("Providing and placing Mass concrete (1:2:4) in foundation")
    assert "providing" not in q2.lower()
    assert "(1:2:4)" in q2 and "Mass concrete" in q2


def test_obscura_fallback_fx_unit_and_auditor_dossier_warnings(monkeypatch):
    """
    Verifies Obscura non-LLM DOM extraction routes through unit/FX-aware _evaluate_search_snippets,
    AnomalyEngine notes abnormally low bids (<= -50%), and DossierGenerator flags math mismatches & mixed currencies.
    """
    from types import SimpleNamespace
    from core.llm_client import LLMClient
    from core.tools.anomaly_engine import AnomalyEngineTool
    from core.tools.dossier_generator import DossierGeneratorTool

    # 1. Mock Playwright sync_playwright for Obscura offline-LLM deterministic 305m Cat6 spool test
    class FakePage:
        def goto(self, url, **kw):
            self.url = url

        def wait_for_selector(self, *a, **kw):
            pass

        def wait_for_timeout(self, *a, **kw):
            pass

        def evaluate(self, js):
            if "resolveUrl" in js:
                return [{"url": "https://vendor.example/cat6", "title": "Cat6 305m Box", "snippet": "Cat6 UTP 305m spool box $165.00 wholesale"}]
            if "scrollBy" in js:
                return None
            return {"title": "Cat6 305m Box", "body": "Cat6 Solid Copper 305m (1000ft) Box - $165.00 unit wholesale"}

        def close(self):
            pass

    class FakeContext:
        def new_page(self):
            return FakePage()

    class FakeBrowser:
        contexts = [FakeContext()]

    class FakePlaywrightCM:
        def __enter__(self):
            return SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=lambda *a, **kw: FakeBrowser()))

        def __exit__(self, *a):
            pass

    monkeypatch.setattr(MarketVerifierTool, "_is_obscura_online", staticmethod(lambda: True))
    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: False))
    monkeypatch.setattr("playwright.sync_api.sync_playwright", lambda: FakePlaywrightCM())

    res = MarketVerifierTool._search_obscura("Cat6 Cable", 0.60, unit="m", currency="USD")
    assert res is not None
    assert 0.45 <= res["fair_price"] <= 0.65
    assert "Obscura Deep Browser" in res["source"]

    # 2. Auditor safeguards: abnormally low bid note + math mismatch + mixed currency warnings
    item_low = ProcurementLineItem(
        item_id="1", name="MS Rod", specification="Grade 500", category="Civil",
        quantity=10, quoted_unit_price=20.0, quoted_total_price=200.0, unit="kg", currency="BDT"
    )
    f_low = AnomalyEngineTool.evaluate_item(
        item_low, MarketBenchmark(item_name="MS Rod", fair_market_unit_price=100.0, currency="BDT", price_source="PWD SoR 2022"),
        consensus_price=100.0,
    )
    assert f_low.risk_level == "NORMAL"
    assert "Abnormally low bid" in f_low.audit_notes

    item_usd = ProcurementLineItem(
        item_id="2", name="Optical Mouse", specification="USB", category="IT",
        quantity=10, quoted_unit_price=50.0, quoted_total_price=999.0, unit="pcs", currency="USD"
    )
    f_usd = AnomalyEngineTool.evaluate_item(
        item_usd, MarketBenchmark(item_name="Optical Mouse", fair_market_unit_price=50.0, currency="USD", price_source="Obscura Deep Browser"),
        consensus_price=50.0,
    )
    dos = DossierGeneratorTool.compile_dossier("T-AUD", "Audit Warnings", "Entity", [f_low, f_usd], currency="BDT")
    assert any("BOQ Arithmetic Integrity Warning" in v for v in dos.legal_statutory_violations)
    assert any("Mixed-Currency Docket Warning" in v for v in dos.legal_statutory_violations)
    assert "arithmetic mismatches" in dos.executive_summary


