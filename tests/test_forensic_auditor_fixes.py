import re
from unittest.mock import patch

from core.agents.consensus_council import MultiAgentPriceCouncil
from core.models import AuditDossier, MarketBenchmark, ProcurementLineItem
from core.tools.anomaly_engine import AnomalyEngineTool
from core.tools.domain_skills import normalize_unit
from core.tools.dossier_generator import DossierGeneratorTool
from core.tools.market_verifier import MarketVerifierTool
from core.tools.procurement_parser import ProcurementParserTool
from core.tools.type_utils import safe_float, safe_int


def test_safe_int_zero_and_safe_float_currency_and_lakh():
    assert safe_int(0, default=0, min_val=0) == 0
    assert AuditDossier(tender_id="T0", title="Zero", procuring_entity="E", submission_date="2026-12-23", risk_score=0).risk_score == 0
    assert safe_int("") == 1  # preserves legacy default=1, min_val=1

    assert safe_float("Model X500 - $120") == 120.0
    assert safe_float("1.5 lakh") == 150000.0
    assert safe_float("2 crore") == 20000000.0
    assert safe_float("৳১,৫০,০০০.৫০") == 150000.5


def test_detect_currency_prefers_explicit_usd_over_bd_place_names():
    wb_usd = "World Bank Bangladesh ICT Upgrade - Dhaka e-GP Tender\nLaptop | $1,000\nMonitor | $250\n"
    assert ProcurementParserTool.detect_currency(wb_usd) == "USD"


def test_line_total_padding_detected_and_risk_score_balanced():
    it_pad = ProcurementLineItem(
        item_id="P1", name="Optical Mouse", quantity=10,
        quoted_unit_price=100.0, quoted_total_price=9000.0, unit="pcs", currency="USD",
    )
    bm_pad = MarketBenchmark(item_name="Optical Mouse", fair_market_unit_price=100.0, price_source="Fresh Google Serper")
    f_pad = AnomalyEngineTool.evaluate_item(it_pad, bm_pad, consensus_price=100.0)
    assert f_pad.risk_level == "CRITICAL_RED_FLAG"
    assert f_pad.variance_total == 8000.0

    # Risk score: 1 huge $40M theft must outrank 3 tiny $5 cables on a $50M tender
    f_mri = AnomalyEngineTool.evaluate_item(
        ProcurementLineItem(item_id="M1", name="MRI", quantity=1, quoted_unit_price=50_000_000, quoted_total_price=50_000_000),
        MarketBenchmark(item_name="MRI", fair_market_unit_price=10_000_000, price_source="Serper"),
        consensus_price=10_000_000,
    )
    tiny_cables = [
        AnomalyEngineTool.evaluate_item(
            ProcurementLineItem(item_id=f"S{i}", name="Cable", quantity=1, quoted_unit_price=10, quoted_total_price=10),
            MarketBenchmark(item_name="Cable", fair_market_unit_price=5, price_source="Serper"),
            consensus_price=5,
        )
        for i in range(3)
    ] + [
        AnomalyEngineTool.evaluate_item(
            ProcurementLineItem(item_id="BIG", name="Server", quantity=1, quoted_unit_price=50_000_000, quoted_total_price=50_000_000),
            MarketBenchmark(item_name="Server", fair_market_unit_price=50_000_000, price_source="Serper"),
            consensus_price=50_000_000,
        )
    ]
    assert AnomalyEngineTool.calculate_overall_risk_score([f_mri]) >= 70
    assert AnomalyEngineTool.calculate_overall_risk_score(tiny_cables) < 40


def test_unified_verdicts_and_batch_duplicate_item_ids():
    # +20% over consensus -> COMPLIANT / NORMAL; +60% -> ELEVATED ANOMALY / SUSPICIOUS_WARNING
    for q, exp_risk, exp_verdict in [(146.4, "NORMAL", "COMPLIANT"), (195.2, "SUSPICIOUS_WARNING", "ELEVATED ANOMALY")]:
        it = ProcurementLineItem(item_id="C1", name="Chair", quantity=2, quoted_unit_price=q, quoted_total_price=q * 2, unit="pcs")
        bm = MarketBenchmark(item_name="Chair", fair_market_unit_price=100.0, price_source="Serper")
        cons, tr, _ = MultiAgentPriceCouncil.deliberate_deterministic(it, bm)
        f = AnomalyEngineTool.evaluate_item(it, bm, consensus_price=cons, debate_transcript=tr)
        assert f.risk_level == exp_risk
        assert exp_verdict in tr[2].argument

    b_items = [
        (ProcurementLineItem(item_id="1", name="Part-A", quantity=1, quoted_unit_price=100, quoted_total_price=100, unit="pcs"),
         MarketBenchmark(item_name="Part-A", fair_market_unit_price=100, price_source="Serper")),
        (ProcurementLineItem(item_id="1", name="Part-B", quantity=1, quoted_unit_price=500, quoted_total_price=500, unit="pcs"),
         MarketBenchmark(item_name="Part-B", fair_market_unit_price=500, price_source="Serper")),
    ]
    mock_out = (
        '[{"item_id":"1","consensus_price":120,"scout_argument":"Part-A","advocate_argument":"A","auditor_ruling":"A","verdict":"APPROVED"},'
        '{"item_id":"1","consensus_price":600,"scout_argument":"Part-B","advocate_argument":"B","auditor_ruling":"B","verdict":"APPROVED"}]'
    )
    with patch("core.llm_client.LLMClient.is_available", return_value=True), \
         patch("core.llm_client.LLMClient.complete", return_value=mock_out):
        bres = MultiAgentPriceCouncil.deliberate_batch(b_items)
    assert bres[0][0] == 120.0 and "Part-A" in bres[0][1][0].argument
    assert bres[1][0] == 600.0 and "Part-B" in bres[1][1][0].argument


def test_dossier_tamper_evident_hash_and_calibrated_legal_actions():
    dos_clean = DossierGeneratorTool.compile_dossier(
        "OK-1", "Clean Tender", "Ministry",
        [AnomalyEngineTool.evaluate_item(
            ProcurementLineItem(item_id="1", name="Laptop", quantity=1, quoted_unit_price=800, quoted_total_price=800),
            MarketBenchmark(item_name="Laptop", fair_market_unit_price=800, price_source="Serper"),
            800,
        )],
        currency="USD",
    )
    assert dos_clean.risk_score == 0
    assert not any("Halt contract" in a for a in dos_clean.immediate_actions_recommended)

    dos_stapler = DossierGeneratorTool.compile_dossier(
        "ST-1", "Stapler", "Office",
        [AnomalyEngineTool.evaluate_item(
            ProcurementLineItem(item_id="1", name="Stapler", quantity=1, quoted_unit_price=20, quoted_total_price=20),
            MarketBenchmark(item_name="Stapler", fair_market_unit_price=8, price_source="[Reference Catalog] General"),
            8,
        )],
        currency="USD",
    )
    assert not any("409/420" in v for v in dos_stapler.legal_statutory_violations)

    dos_a = DossierGeneratorTool.compile_dossier("H1", "Hash", "Min", [
        AnomalyEngineTool.evaluate_item(ProcurementLineItem(item_id="1", name="Item A", quantity=1, quoted_unit_price=100, quoted_total_price=100), MarketBenchmark(item_name="A", fair_market_unit_price=100, price_source="Serper"), 100),
        AnomalyEngineTool.evaluate_item(ProcurementLineItem(item_id="2", name="Item B", quantity=1, quoted_unit_price=200, quoted_total_price=200), MarketBenchmark(item_name="B", fair_market_unit_price=200, price_source="Serper"), 200),
    ])
    dos_b = DossierGeneratorTool.compile_dossier("H1", "Hash", "Min", [
        AnomalyEngineTool.evaluate_item(ProcurementLineItem(item_id="1", name="TAMPERED FRAUD ITEM", quantity=1, quoted_unit_price=250, quoted_total_price=250), MarketBenchmark(item_name="A", fair_market_unit_price=50, price_source="FAKE"), 50),
        AnomalyEngineTool.evaluate_item(ProcurementLineItem(item_id="2", name="Item B", quantity=1, quoted_unit_price=50, quoted_total_price=50), MarketBenchmark(item_name="B", fair_market_unit_price=250, price_source="Serper"), 250),
    ])
    dos_b.submission_date = dos_a.submission_date
    pat = r"SHA-256 Audit Verification Hash: `([0-9a-f]{64})`"
    ha = re.search(pat, DossierGeneratorTool.render_markdown(dos_a)).group(1)
    hb = re.search(pat, DossierGeneratorTool.render_markdown(dos_b)).group(1)
    assert ha != hb


def test_snippet_regex_csv_typo_units_and_sor_rebar_and_zone():
    # Snippet traps
    assert MarketVerifierTool._extract_snippet_prices("48-Port Switch, 100 pcs in stock - $1,250.00", unit="pcs")[0] == [1250.0]
    assert MarketVerifierTool._extract_snippet_prices("Server Rack with 12 pcs cooling fans - $1,200.00", unit="each")[0] == [1200.0]
    assert MarketVerifierTool._extract_snippet_prices("Cat6 305m reel also available; 2m patch cable $5.00", unit="m")[0] == [5.0]
    assert MarketVerifierTool._extract_snippet_prices("Laptop price €1,000 wholesale", unit="pcs", target_currency="USD")[0] == [1080.0]
    assert MarketVerifierTool._extract_snippet_prices("Switch price £1,000 wholesale", unit="pcs", target_currency="USD")[0] == [1270.0]
    assert MarketVerifierTool._extract_snippet_prices("Desktop PC $5 off today, shipping $25, price $650", unit="pcs", target_currency="USD")[0] == [650.0]

    # CSV typo low total preserves unit_price = 1500
    csv_typo = "Item Description,Unit,Quantity,Unit Rate,Total Amount\nLaptop,pcs,10,1500,1000\n"
    items = ProcurementParserTool.parse_from_csv(csv_typo)
    assert items[0].quoted_unit_price == 1500.0

    # Units
    assert normalize_unit("liter") == "Ltr"
    assert normalize_unit("ream") == "Ream"
    assert normalize_unit("1000 nos") == "1000 Nos"
    assert normalize_unit("ls") == "LS"

    # PWD SoR zone alias & rebar fastener exclusion
    syl = MarketVerifierTool._match_pwd_sor("Mass concrete 1:2:4 in foundation", unit="cum", zone="sylhet")
    assert syl is not None and syl["zone"] == "chattogram"
    rod = MarketVerifierTool._match_pwd_sor("Supplying and placing 12 mm deformed bar MS rod", unit="kg", zone="dhaka")
    if rod is not None:
        desc_low = rod.get("sor_description", "").lower()
        assert "nut" not in desc_low and "washer" not in desc_low and "sag rod" not in desc_low
