import json
from types import SimpleNamespace

from core.llm_client import LLMClient
from core.tools.domain_skills import (
    DOMAIN_CIVIL,
    DOMAIN_FURNITURE_OFFICE,
    DOMAIN_GENERAL,
    DOMAIN_HVAC_ELECTRICAL,
    DOMAIN_IT,
    DOMAIN_MEDICAL,
    classify_domain,
    get_domain_skill_brief,
)
from core.tools.market_verifier import MarketVerifierTool


def test_six_domain_skill_routing_and_briefs():
    assert classify_domain("HD Bullet IP Security Camera (4MP)", unit="Each") == DOMAIN_IT
    assert classify_domain("HDMI 2.1 Ultra High-Speed Cable (3 Meter)", unit="Each") == DOMAIN_IT
    assert classify_domain("Desktop Workstation PC: Intel Core i7 (14th Gen)", unit="Each") == DOMAIN_IT
    assert classify_domain("Inverter Split Air Conditioner (2.0 Ton)", unit="Each") == DOMAIN_HVAC_ELECTRICAL
    assert classify_domain("Online Double-Conversion UPS (2 kVA)", unit="Each") == DOMAIN_HVAC_ELECTRICAL
    assert classify_domain("Ergonomic Mesh Executive Chair", unit="Each") == DOMAIN_FURNITURE_OFFICE
    assert classify_domain("A4 Photocopy Paper 80 GSM (500 sheets)", unit="Ream") == DOMAIN_FURNITURE_OFFICE
    assert classify_domain("20-Ton Hydraulic Crawler Excavator", unit="Each") == DOMAIN_MEDICAL
    assert classify_domain("Brick flat soling in foundation", unit="Sqm") == DOMAIN_CIVIL
    assert classify_domain("Custom commemorative brass plaque", unit="Each") == DOMAIN_GENERAL

    hvac_brief = get_domain_skill_brief(DOMAIN_HVAC_ELECTRICAL, unit="Each", currency="BDT")
    assert "2.0 Ton" in hvac_brief and "Online Double-Conversion" in hvac_brief and "PPA 2006" in hvac_brief
    furn_brief = get_domain_skill_brief(DOMAIN_FURNITURE_OFFICE, unit="Each", currency="BDT")
    assert "BRAND-NEW" in furn_brief and "ergonomic" in furn_brief.lower()


def test_optimized_queries_preserve_critical_specs(monkeypatch):
    monkeypatch.setattr(LLMClient, "is_available", classmethod(lambda cls: False))
    q_ups = MarketVerifierTool.get_optimized_queries(
        "Online Double-Conversion UPS (2 kVA): Pure Sine Wave 2000VA / 1800W",
        unit="Each",
    )[0]
    assert "2 kva" in q_ups.lower()

    q_ac = MarketVerifierTool.get_optimized_queries(
        "Inverter Split Air Conditioner (2.0 Ton): 24,000 BTU Eco-Inverter",
        unit="Each",
    )[0]
    assert "2.0 ton" in q_ac.lower()

    q_cam = MarketVerifierTool.get_optimized_queries(
        "HD Bullet IP Security Camera (4MP): Outdoor PoE IR Camera",
        unit="Each",
    )[0]
    assert "4mp" in q_cam.lower()

    q_cat6 = MarketVerifierTool.get_optimized_queries(
        "Cat6 UTP Network Cable (305m Box): Solid Bare Copper",
        unit="Box",
    )[0]
    assert "305m box" in q_cat6.lower()

    q_lap = MarketVerifierTool.get_optimized_queries(
        "Business Laptop Computer: Intel Core i7 (13th Gen), 16GB RAM",
        unit="Each",
    )[0]
    assert "13th gen" in q_lap.lower()


def test_universal_sanity_guard_all_tiers():
    # Rejects unrealistically low scrap/used/accessory prices in $400-$1,999 tier
    assert MarketVerifierTool._is_price_sane(148.28, "Business Laptop Computer Core i7 13th Gen", 1058.0) is False
    assert MarketVerifierTool._is_price_sane(276.55, "Online Double-Conversion UPS (2 kVA)", 1082.0) is False
    assert MarketVerifierTool._is_price_sane(100.0, "Inverter Split Air Conditioner (2.0 Ton)", 978.0) is False

    # Accepts valid commercial prices including realistic regional BD & budget-tier hardware rates
    assert MarketVerifierTool._is_price_sane(850.0, "Business Laptop Computer Core i7 13th Gen", 1058.0) is True
    assert MarketVerifierTool._is_price_sane(96.19, "24-Port Gigabit Switch", 120.24) is True
    assert MarketVerifierTool._is_price_sane(584.0, "Inverter Split Air Conditioner (2.0 Ton)", 978.0) is True
    assert MarketVerifierTool._is_price_sane(29.22, "HD Bullet IP Security Camera (4MP)", 388.0) is True
    assert MarketVerifierTool._is_price_sane(132.0, "Cat6 UTP Network Cable (305m Box)", 176.0) is True
    assert MarketVerifierTool._is_price_sane(188.0, "Ergonomic Mesh Executive Chair", 497.0) is True

    # Rejects camera mounting bracket & extreme chair/laptop bloat
    assert MarketVerifierTool._is_price_sane(4.0, "HD Bullet IP Security Camera (4MP)", 388.0) is False
    assert MarketVerifierTool._is_price_sane(12000.0, "Ergonomic Mesh Executive Chair", 497.0) is False
    assert MarketVerifierTool._is_price_sane(9500.0, "Business Laptop Computer Core i7", 1058.0) is False

    # Tight spec-aware caps for standard 24" office monitors & single-function monochrome laser printers
    assert MarketVerifierTool._is_price_sane(335.88, "24-Inch IPS Office Monitor 100Hz FHD", 156.0) is False
    assert MarketVerifierTool._is_price_sane(135.0, "24-Inch IPS Office Monitor 100Hz FHD", 156.0) is True
    assert MarketVerifierTool._is_price_sane(340.0, "Dell UltraSharp 24-Inch USB-C Monitor", 380.0) is True
    assert MarketVerifierTool._is_price_sane(400.0, "27-Inch 4K OLED Gaming Monitor", 550.0) is True

    assert MarketVerifierTool._is_price_sane(753.50, "Enterprise Laser Printer Monochrome 40 ppm Auto Duplex", 320.0) is False
    assert MarketVerifierTool._is_price_sane(360.0, "Enterprise Laser Printer Monochrome 40 ppm Auto Duplex", 320.0) is True
    assert MarketVerifierTool._is_price_sane(850.0, "Color Multifunction Laser Printer MFP", 920.0) is True


def test_junk_filter_drops_pro_monitors_and_mfp_printers():
    mon_snips = [
        {"title": "Dell UltraSharp U2424H 24-Inch Monitor", "body": "৳41,900", "url": "https://a.test"},
        {"title": "Dual Monitor 2-Pack 24 Inch IPS", "body": "৳38,000", "url": "https://b.test"},
        {"title": "ASUS VA24EHF 24 Inch 100Hz IPS Monitor", "body": "৳16,500", "url": "https://c.test"},
    ]
    kept_mon = MarketVerifierTool._filter_junk_snippets(mon_snips, '24-Inch IPS Office Monitor 100Hz FHD')
    assert len(kept_mon) == 1 and "ASUS VA24EHF" in kept_mon[0]["title"]
    # Allowed when tender explicitly asks for UltraSharp
    assert any("UltraSharp" in s["title"] for s in MarketVerifierTool._filter_junk_snippets(mon_snips, "Dell UltraSharp 24-Inch Monitor"))

    pr_snips = [
        {"title": "HP Color LaserJet Pro MFP M479fdw", "body": "৳94,000", "url": "https://p1.test"},
        {"title": "Canon All-in-One Copier Scanner Laser", "body": "৳88,000", "url": "https://p2.test"},
        {"title": "HP LaserJet Pro 4003dw 40ppm Duplex Printer", "body": "৳43,500", "url": "https://p3.test"},
    ]
    kept_pr = MarketVerifierTool._filter_junk_snippets(pr_snips, "Enterprise Laser Printer Monochrome 40 ppm Auto Duplex")
    assert len(kept_pr) == 1 and "4003dw" in kept_pr[0]["title"]
    # Allowed when tender explicitly asks for MFP
    assert any("MFP" in s["title"] for s in MarketVerifierTool._filter_junk_snippets(pr_snips, "Color Multifunction Laser Printer MFP"))


def test_junk_listing_filter_respects_tender_intent():
    snippets = [
        {"title": "Used Core i7 13th Gen Laptop - Great Condition", "body": "৳18,500", "url": "https://a.test"},
        {"title": "Refurbished Business Laptop i7", "body": "৳22,000", "url": "https://b.test"},
        {"title": "Laptop Bag for 15.6 inch", "body": "৳1,200", "url": "https://c.test"},
        {"title": "Brand New HP ProBook Core i7 13th Gen", "body": "৳128,000", "url": "https://d.test"},
    ]
    cleaned = MarketVerifierTool._filter_junk_snippets(snippets, "Business Laptop Computer Core i7")
    assert len(cleaned) == 1
    assert "Brand New HP ProBook" in cleaned[0]["title"]

    # Never drops all snippets when every result happens to trigger the filter
    only_used = [{"title": "Used Office Chair", "body": "৳5,000", "url": "https://u.test"}]
    assert MarketVerifierTool._filter_junk_snippets(only_used, "Office Chair") == only_used

    # Allows accessory/used terms when the tender itself asks for them
    acc_kept = MarketVerifierTool._filter_junk_snippets(snippets, "Laptop Bag 15.6 inch")
    assert any("Laptop Bag" in s["title"] for s in acc_kept)


def test_llm_extractor_deterministic_trimmed_median(monkeypatch):
    monkeypatch.setattr(LLMClient, "is_available", classmethod(lambda cls: True))
    monkeypatch.setattr(
        LLMClient,
        "complete",
        classmethod(
            lambda cls, prompt, system_instruction="", **kw: json.dumps({
                "extracted_price": 99999.0,  # deliberately wrong LLM math; Python median must win
                "matched_prices": [18000, 125000, 128000, 132000],  # 18000 outlier trimmed
                "extracted_currency": "BDT",
                "confidence": 0.90,
                "source_title": "StarTech / Ryans BD",
                "source_url": "https://startech.com.bd/example",
            })
        ),
    )
    res = LLMClient.extract_price_from_search_snippets(
        "Business Laptop Core i7 13th Gen",
        [{"title": "HP ProBook", "body": "৳128,000", "url": "https://startech.com.bd/example"}],
        quoted_unit_price=132000.0,
        unit="Each",
        currency="BDT",
    )
    assert res is not None
    assert res["fair_price"] == 128000.0
    assert res["matched_count"] == 3
    assert res["confidence"] >= 0.93


def test_serper_uses_gl_bd_and_num_8_for_bdt(monkeypatch):
    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["json"] = json
        captured["timeout"] = timeout
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "organic": [
                    {"title": "Dahua 4MP Bullet IP Camera", "snippet": "Price ৳4,200 in Bangladesh", "link": "https://ryans.com/cam"},
                ]
            },
            text="",
        )

    monkeypatch.setattr("core.tools.market_verifier.requests.post", fake_post)
    monkeypatch.setattr("core.tools.market_verifier.AuditConfig.SERPER_API_KEY", "test-serper-key-12345")
    monkeypatch.setattr(LLMClient, "is_available", classmethod(lambda cls: False))

    MarketVerifierTool._SEARCH_CTX.currency = "BDT"
    MarketVerifierTool._SEARCH_CTX.unit = "Each"
    MarketVerifierTool._SEARCH_CTX.item_name = "HD Bullet IP Security Camera (4MP)"
    MarketVerifierTool._SEARCH_CTX.quoted_native = 48500.0
    try:
        res = MarketVerifierTool._search_serper("HD Bullet IP Security Camera 4MP", quoted_price=388.0)
    finally:
        MarketVerifierTool._SEARCH_CTX.currency = "USD"
        MarketVerifierTool._SEARCH_CTX.unit = ""
        MarketVerifierTool._SEARCH_CTX.item_name = ""
        MarketVerifierTool._SEARCH_CTX.quoted_native = None

    assert captured["json"]["gl"] == "bd"
    assert captured["json"]["hl"] == "en"
    assert captured["json"]["num"] == 8
    assert captured["timeout"] >= 5.0
    assert res is not None and res["fair_price"] == 4200.0


def test_query_benchmark_rejects_low_confidence_cross_system_pwd_sor(monkeypatch):
    # Simulates SL 2 Desktop Workstation accidentally hitting PWD SoR Car Parking Server PC (score=0.327)
    monkeypatch.setattr(
        MarketVerifierTool,
        "_match_pwd_sor",
        classmethod(lambda cls, *a, **kw: {
            "code": "20.2.2.8",
            "catalogue": "em",
            "chapter_name": "Car Parking Management System",
            "sor_description": "SERVER PC Supply and installation of server pc",
            "fair_bdt": 126110.0,
            "zone_label": "Dhaka",
            "score": 0.327,
            "evidence": "SoR 20.2.2.8 (Car Parking Management System) — SERVER PC",
        }),
    )
    monkeypatch.setattr(MarketVerifierTool, "_search_live_web_price", classmethod(lambda cls, *a, **kw: None))
    monkeypatch.setattr(LLMClient, "is_available", classmethod(lambda cls: False))

    bm = MarketVerifierTool.query_benchmark(
        "Desktop Workstation PC: Intel Core i7 (14th Gen), 24\" IPS Monitor",
        quoted_unit_price=138000.0,
        unit="Each",
        currency="BDT",
    )
    assert "PWD SoR 2022" not in bm.price_source
    assert "Reference Catalog" in bm.price_source


def test_query_benchmark_accepts_legit_civil_pwd_sor_with_honest_confidence(monkeypatch):
    monkeypatch.setattr(
        MarketVerifierTool,
        "_match_pwd_sor",
        classmethod(lambda cls, *a, **kw: {
            "code": "04.1.1",
            "catalogue": "civil",
            "chapter_name": "Brick Works",
            "sor_description": "Single layer brick flat soling",
            "fair_bdt": 740.0,
            "zone_label": "Dhaka",
            "score": 0.61,
            "evidence": "SoR 04.1.1 (Brick Works)",
        }),
    )
    bm = MarketVerifierTool.query_benchmark(
        "Brick flat soling",
        quoted_unit_price=780.0,
        unit="Sqm",
        currency="BDT",
    )
    assert "PWD SoR 2022 (Civil) 04.1.1" in bm.price_source
    assert bm.confidence_score == 0.61


def test_spread_guard_and_verified_url_filtering(monkeypatch):
    monkeypatch.setattr(LLMClient, "is_available", classmethod(lambda cls: True))
    monkeypatch.setattr(
        LLMClient,
        "complete",
        classmethod(
            lambda cls, prompt, system_instruction="", **kw: json.dumps({
                "extracted_price": 125000.0,
                "matched_prices": [70000, 180000],  # 2.57x spread (> 2.2)
                "extracted_currency": "BDT",
                "confidence": 0.94,
                "source_title": "Mixed AC Listings",
                "source_url": "https://fake-hallucinated.example/item",
                "source_urls": [
                    "https://real-shop-a.example/ac",
                    "https://fake-hallucinated.example/item",
                    "https://real-shop-b.example/ac",
                ],
            })
        ),
    )
    res = LLMClient.extract_price_from_search_snippets(
        "Inverter Split Air Conditioner (2.0 Ton)",
        [
            {"title": "AC A", "body": "৳70,000", "url": "https://real-shop-a.example/ac"},
            {"title": "AC B", "body": "৳180,000", "url": "https://real-shop-b.example/ac"},
        ],
        quoted_unit_price=122000.0,
        unit="Each",
        currency="BDT",
    )
    assert res is not None
    assert res["high_spread"] is True
    assert res["spread_ratio"] == 2.57
    assert res["confidence"] <= 0.78
    assert res["source_urls"] == [
        "https://real-shop-a.example/ac",
        "https://real-shop-b.example/ac",
    ]
    assert "fake-hallucinated" not in res["source_url"]


def test_high_stakes_anomaly_triggers_single_alt_verification(monkeypatch):
    from config import AuditConfig

    monkeypatch.setattr(AuditConfig, "SEARCH_PRIORITY", "serper_first")
    monkeypatch.setattr(MarketVerifierTool, "_is_obscura_online", classmethod(lambda cls: False))
    ddg_calls = []

    def fake_serper(q, qp=0.0):
        return {
            "fair_price": 20000.0,
            "currency": "BDT",
            "source": "Fresh AI Google Intel (Site A)",
            "evidence": "https://site-a.example/cam",
            "evidence_urls": ["https://site-a.example/cam"],
            "matched_count": 1,
            "confidence": 0.85,
        }

    def fake_ddg(q, qp=0.0):
        ddg_calls.append(q)
        return {
            "fair_price": 24000.0,
            "currency": "BDT",
            "source": "Fresh DuckDuckGo Lite Intel (Site B)",
            "evidence": "https://site-b.example/cam",
            "evidence_urls": ["https://site-b.example/cam"],
            "matched_count": 1,
            "confidence": 0.85,
        }

    monkeypatch.setattr(MarketVerifierTool, "_search_serper", classmethod(lambda cls, q, qp=0.0: fake_serper(q, qp)))
    monkeypatch.setattr(MarketVerifierTool, "_search_duckduckgo", classmethod(lambda cls, q, qp=0.0: fake_ddg(q, qp)))
    monkeypatch.setattr(MarketVerifierTool, "_search_tavily", classmethod(lambda cls, q, qp=0.0: None))

    # Flagged (>30% overcharge, single source) -> triggers 1 alt check & merges median
    flagged = MarketVerifierTool._search_live_web_price(
        ["Exec Chair", "Mesh Chair"],
        quoted_price=62000.0,
        unit="Each",
        currency="BDT",
        item_name="Ergonomic Mesh Executive Chair",
    )
    assert len(ddg_calls) == 1
    assert flagged is not None
    assert flagged["fair_price"] == 22000.0
    assert flagged["matched_count"] == 2
    assert "Cross-Verified" in flagged["source"]
    assert len(flagged["evidence_urls"]) == 2

    # Compliant single source -> zero extra calls
    ddg_calls.clear()
    compliant = MarketVerifierTool._search_live_web_price(
        ["Exec Chair"],
        quoted_price=21000.0,
        unit="Each",
        currency="BDT",
        item_name="Ergonomic Mesh Executive Chair",
    )
    assert len(ddg_calls) == 0
    assert compliant is not None and compliant["fair_price"] == 20000.0


def test_criminal_citation_gate_and_multisource_markdown_links():
    from core.models import MarketBenchmark, ProcurementLineItem
    from core.tools.anomaly_engine import AnomalyEngineTool
    from core.tools.dossier_generator import DossierGeneratorTool

    item = ProcurementLineItem(
        item_id="1",
        name="HD Bullet IP Security Camera (4MP)",
        quantity=10,
        quoted_unit_price=50000.0,
        quoted_total_price=500000.0,
        unit="Each",
        currency="BDT",
    )

    # 1. Single-source live web -> must NOT trigger Section 409/420
    bm_single = MarketBenchmark(
        item_name=item.name,
        fair_market_unit_price=5000.0,
        price_source="Fresh AI Google Intel (Site A)",
        evidence_url="https://site-a.example/cam",
        evidence_urls=["https://site-a.example/cam"],
        source_count=1,
    )
    f_single = AnomalyEngineTool.evaluate_item(item, bm_single, 5000.0)
    dos_single = DossierGeneratorTool.compile_dossier("T1", "Single", "Auth", [f_single], currency="BDT")
    assert not any("409/420" in v for v in dos_single.legal_statutory_violations)

    # 2. High-spread multi-source -> warning note, must NOT trigger Section 409/420
    bm_spread = MarketBenchmark(
        item_name=item.name,
        fair_market_unit_price=5000.0,
        price_source="Fresh AI Google Intel (2 sources)",
        evidence_url="https://site-a.example/cam",
        evidence_urls=["https://site-a.example/cam", "https://site-b.example/cam"],
        source_count=2,
        spread_ratio=2.8,
        high_spread=True,
    )
    f_spread = AnomalyEngineTool.evaluate_item(item, bm_spread, 5000.0)
    assert "Market Spread Warning" in f_spread.audit_notes
    dos_spread = DossierGeneratorTool.compile_dossier("T2", "Spread", "Auth", [f_spread], currency="BDT")
    assert not any("409/420" in v for v in dos_spread.legal_statutory_violations)

    # 3. Agreeing multi-source live web -> triggers Section 409/420 & renders clickable links
    bm_multi = MarketBenchmark(
        item_name=item.name,
        fair_market_unit_price=5000.0,
        price_source="Fresh AI Google Intel (3 sources; StarTech / Ryans)",
        evidence_url="https://site-a.example/cam",
        evidence_urls=["https://site-a.example/cam", "https://site-b.example/cam"],
        source_count=3,
        spread_ratio=1.2,
        high_spread=False,
    )
    f_multi = AnomalyEngineTool.evaluate_item(item, bm_multi, 5000.0)
    dos_multi = DossierGeneratorTool.compile_dossier("T3", "Multi", "Auth", [f_multi], currency="BDT")
    assert any("409/420" in v for v in dos_multi.legal_statutory_violations)
    md = DossierGeneratorTool.render_markdown(dos_multi)
    assert "[Source 1](https://site-a.example/cam)" in md
    assert "[Source 2](https://site-b.example/cam)" in md


def test_bundle_anchor_head_priority_and_clean_queries(monkeypatch):
    monkeypatch.setattr(LLMClient, "is_available", classmethod(lambda cls: False))

    desktop_desc = (
        'Desktop Workstation PC: Intel Core i7 (14th Gen, 20-Core), 16GB DDR5 RAM, '
        '1TB NVMe M.2 SSD, 24" IPS FHD Monitor, USB Keyboard & Optical Mouse, Licensed Windows 11 Pro.'
    )
    laptop_desc = (
        'Business Laptop Computer: Intel Core i7 (13th Gen), 16GB DDR4 RAM, '
        '512GB NVMe SSD, 15.6" FHD Display, Licensed Windows 11 Pro.'
    )
    printer_desc = (
        'Enterprise Laser Printer: Heavy-duty Monochrome Network Laser Printer '
        '(Print speed up to 40 ppm, Auto Duplex, Ethernet + Wi-Fi, 250-sheet tray).'
    )

    # Head-first anchor stops 'Optical Mouse' ($4.50) from hijacking 'Desktop Workstation PC' ($750)
    a_desk = MarketVerifierTool._find_category_anchor(desktop_desc)
    assert a_desk is not None and a_desk["evidence"] == "internal://reference-catalog/commercial-desktop"
    assert MarketVerifierTool._is_price_sane(231.66, desktop_desc, 1106.0) is False  # monitor-only price rejected!
    assert MarketVerifierTool._is_price_sane(950.0, desktop_desc, 1106.0) is True

    # Standalone optical mouse still matches optical-mouse ($4.50)
    a_mouse = MarketVerifierTool._find_category_anchor("Optical Mouse: Wired USB 1000 DPI")
    assert a_mouse is not None and a_mouse["evidence"] == "internal://reference-catalog/optical-mouse"

    # Laptop queries must NEVER include 'with monitor', and verbose titles compact cleanly
    q_lap = MarketVerifierTool.get_optimized_queries(laptop_desc, unit="Each")[0]
    assert "with monitor" not in q_lap.lower()
    assert "core i7" in q_lap.lower() and "13th gen" in q_lap.lower()
    assert len(q_lap.split()) <= 14

    q_desk = MarketVerifierTool.get_optimized_queries(desktop_desc, unit="Each")[0]
    assert "with monitor" in q_desk.lower()
    assert "core i7" in q_desk.lower() and "14th gen" in q_desk.lower()
    assert len(q_desk.split()) <= 14

    q_print = MarketVerifierTool.get_optimized_queries(printer_desc, unit="Each")[0]
    assert "40 ppm" in q_print.lower() and "duplex" in q_print.lower()


def test_real_price_tier_precision_and_fallback_queries(monkeypatch):
    monkeypatch.setattr(LLMClient, "is_available", classmethod(lambda cls: False))

    # 1. Fixed budget_tier guard: rejects $324 Celeron laptop on $770 quote & $277 1kVA UPS on $737 quote
    i5_laptop = 'Business Laptop Computer: Intel Core i5 (13th Gen), 16GB DDR4 RAM, 512GB NVMe SSD, 14" FHD IPS Display, Licensed Windows 11 Pro.'
    ups_2kva = 'Online Double-Conversion UPS (2 kVA): Pure Sine Wave 2000VA / 1800W Online UPS'
    assert MarketVerifierTool._is_price_sane(324.24, i5_laptop, 769.54) is False
    assert MarketVerifierTool._is_price_sane(720.0, i5_laptop, 769.54) is True
    assert MarketVerifierTool._is_price_sane(276.55, ups_2kva, 737.47) is False
    assert MarketVerifierTool._is_price_sane(690.0, ups_2kva, 737.47) is True
    # Still permits true budget switch ($96 vs $120 quote against $1,100 Cisco catalog)
    assert MarketVerifierTool._is_price_sane(96.19, "24-Port Gigabit Switch", 120.24) is True

    # 2. Tighter upper cap rejects $2,835 dual-Xeon workstation on normal Core i7 desktop, allows when Xeon specified
    desk_i7 = 'Desktop Workstation PC: Intel Core i7 (14th Gen, 20-Core), 16GB DDR5 RAM, 1TB NVMe M.2 SSD, 24" IPS FHD Monitor'
    assert MarketVerifierTool._is_price_sane(2835.0, desk_i7, 1090.0) is False
    assert MarketVerifierTool._is_price_sane(2835.0, "Dual Xeon RTX CAD Workstation Tower", 3200.0) is True

    # 3. EcoTank ink printer routes cleanly to ink-tank-printer ($230) instead of laser printer ($520)
    ecotank = 'Color All-in-One Ink Tank Printer: Wireless EcoTank Color Printer'
    assert MarketVerifierTool._find_category_anchor(ecotank)["evidence"] == "internal://reference-catalog/ink-tank-printer"

    # 4. Q1 fallback keeps core specs (2 kVA, Core i5, 4MP) and never adds 30m night-vision as camera length
    qs_ups = MarketVerifierTool.get_optimized_queries(ups_2kva, unit="Each")
    assert len(qs_ups) >= 2 and "2 kva" in qs_ups[1].lower()

    qs_cam = MarketVerifierTool.get_optimized_queries(
        'HD Bullet IP Security Camera (4MP): 4MP Outdoor PoE IR Bullet Camera, IP67 Weatherproof, H.265+ Compression, 30m Night Vision, Built-in Mic.',
        unit="Each",
    )
    assert "30m" not in qs_cam[0].lower()
    assert "4mp" in qs_cam[0].lower() and (len(qs_cam) < 2 or "4mp" in qs_cam[1].lower())

    qs_mon = MarketVerifierTool.get_optimized_queries(
        '24-Inch IPS Office Monitor: 24" Full HD (1920x1080) IPS LED Monitor, 100Hz Refresh Rate, HDMI & VGA Ports, Tilt Adjustable Stand.',
        unit="Each",
    )
    assert "100hz" in qs_mon[0].lower()

    # 5. Snippet filter blocks 4CH camera kit, offline UPS, Celeron base, and 'starting from' teasers
    cam_snippets = [
        {"title": "Hikvision 4CH 4MP Bullet IP Camera Kit with NVR Package", "body": "৳25,100", "url": "https://a.test"},
        {"title": "Dahua 4MP Outdoor PoE Bullet IP Camera", "body": "৳5,200", "url": "https://b.test"},
    ]
    cam_clean = MarketVerifierTool._filter_junk_snippets(cam_snippets, "HD Bullet IP Security Camera (4MP)")
    assert len(cam_clean) == 1 and "Dahua 4MP Outdoor" in cam_clean[0]["title"]

    ups_snippets = [
        {"title": "Apollo 2kVA Offline UPS", "body": "৳14,000", "url": "https://a.test"},
        {"title": "Vertiv Liebert 2 kVA Online Double Conversion UPS", "body": "৳88,000", "url": "https://b.test"},
    ]
    ups_clean = MarketVerifierTool._filter_junk_snippets(ups_snippets, ups_2kva)
    assert len(ups_clean) == 1 and "Vertiv Liebert" in ups_clean[0]["title"]

    lap_snippets = [
        {"title": "ASUS Celeron N4020 Laptop Price in Bangladesh", "body": "৳38,000", "url": "https://a.test"},
        {"title": "HP Laptop Price in Bangladesh Starting From ৳40,000", "body": "Starting from ৳40,000", "url": "https://b.test"},
        {"title": "HP ProBook 440 G10 Core i5 13th Gen 16GB Laptop", "body": "৳94,500", "url": "https://c.test"},
    ]
    lap_clean = MarketVerifierTool._filter_junk_snippets(lap_snippets, i5_laptop)
    assert len(lap_clean) == 1 and "ProBook 440 G10" in lap_clean[0]["title"]


def test_html_jsonld_extraction_prioritization_and_http_enrichment(monkeypatch):
    # 1. URL prioritization puts verified BD shops ahead of bikroy and drops social/PDF URLs
    urls = [
        "https://www.facebook.com/groups/laptops",
        "https://bikroy.com/en/ads/dhaka/laptops",
        "https://example.org/spec.pdf",
        "https://www.startech.com.bd/hp-probook-440-g10",
        "https://www.ryans.com/hp-probook-440-g10-core-i5",
    ]
    ranked = MarketVerifierTool._prioritize_product_urls(urls, is_bdt=True)
    assert ranked[0] == "https://www.startech.com.bd/hp-probook-440-g10"
    assert ranked[1] == "https://www.ryans.com/hp-probook-440-g10-core-i5"
    assert ranked[-1] == "https://bikroy.com/en/ads/dhaka/laptops"
    assert all("facebook.com" not in u and ".pdf" not in u for u in ranked)

    # 2. JSON-LD extraction ignores UsedCondition and extracts NewCondition @graph Product + OpenGraph fallback
    sample_html = """
    <html><head><title>HP ProBook 440 G10 Price in BD</title>
    <script type="application/ld+json">
    {"@graph": [
      {"@type": "Product", "name": "Used ProBook", "offers": {"price": "38000", "priceCurrency": "BDT", "itemCondition": "https://schema.org/UsedCondition"}},
      {"@type": "Product", "name": "HP ProBook 440 G10 Core i5 13th Gen", "offers": {"price": "94500", "priceCurrency": "BDT", "itemCondition": "https://schema.org/NewCondition", "availability": "https://schema.org/InStock"}}
    ]}
    </script></head><body><h1>HP ProBook 440 G10 Core i5 13th Gen</h1><p>16GB DDR4 512GB NVMe Windows 11 Pro</p></body></html>
    """
    title, body = MarketVerifierTool._extract_structured_from_html(sample_html)
    assert "HP ProBook 440 G10" in title
    assert "Price=BDT 94500" in body
    assert "38000" not in body  # UsedCondition excluded!

    # Cloudflare gate HTML rejected cleanly
    cf_title, cf_body = MarketVerifierTool._extract_structured_from_html("<html><title>Just a moment...</title><body>Checking your browser before accessing...</body></html>")
    assert cf_title == "" and cf_body == ""

    # 3. End-to-end _search_serper enriches top organic URL via HTTP JSON-LD extraction
    def fake_post(url, headers=None, json=None, timeout=None):
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "organic": [
                    {"title": "HP ProBook 440 G10", "snippet": "Check website for details", "link": "https://www.startech.com.bd/hp-probook-440-g10"},
                ]
            },
            text="",
        )

    def fake_get(url, headers=None, timeout=None, allow_redirects=True):
        return SimpleNamespace(
            status_code=200,
            headers={"Content-Type": "text/html; charset=utf-8"},
            text=sample_html,
        )

    monkeypatch.setattr("core.tools.market_verifier.requests.post", fake_post)
    monkeypatch.setattr("core.tools.market_verifier.requests.get", fake_get)
    monkeypatch.setattr("core.tools.market_verifier.AuditConfig.SERPER_API_KEY", "test-serper-key-12345")
    monkeypatch.setattr(LLMClient, "is_available", classmethod(lambda cls: False))

    MarketVerifierTool._SEARCH_CTX.currency = "BDT"
    MarketVerifierTool._SEARCH_CTX.unit = "Each"
    MarketVerifierTool._SEARCH_CTX.item_name = "Business Laptop Core i5 13th Gen"
    MarketVerifierTool._SEARCH_CTX.quoted_native = 96000.0
    try:
        res = MarketVerifierTool._search_serper("Business Laptop Core i5 13th Gen", quoted_price=770.0)
    finally:
        MarketVerifierTool._SEARCH_CTX.currency = "USD"
        MarketVerifierTool._SEARCH_CTX.unit = ""
        MarketVerifierTool._SEARCH_CTX.item_name = ""
        MarketVerifierTool._SEARCH_CTX.quoted_native = None

    assert res is not None
    assert res["fair_price"] == 94500.0
    assert "1 pages read" in res["source"]




