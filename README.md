# 🏛️ CivicAudit AI - Agentic (v4.0.0)
### *Autonomous Public Procurement Oversight & Real-Time LLM Multi-Agent Tribunal*

<p align="center">
  <a href="https://python.org"><img src="https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.11+"></a>
  <a href="https://fastapi.tiangolo.com"><img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI"></a>
  <a href="https://pydantic.dev"><img src="https://img.shields.io/badge/Pydantic-v2.0-E92063?style=for-the-badge&logo=pydantic&logoColor=white" alt="Pydantic v2"></a>
  <a href="https://pytest.org"><img src="https://img.shields.io/badge/Tests-CI%20%2B%20Regression%20Suite-brightgreen?style=for-the-badge&logo=pytest&logoColor=white" alt="Pytest"></a>
  <a href="https://openrouter.ai"><img src="https://img.shields.io/badge/Tribunal-Live%20LLM%20Multi--Agent-8B5CF6?style=for-the-badge" alt="Multi-Agent"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg?style=for-the-badge" alt="License: MIT"></a>
</p>

---

## 📌 Executive Summary

Every year, municipal governments and state institutions disburse over **\$13 Trillion (15–20% of global GDP)** in public procurement. According to the United Nations Office on Drugs and Crime (UNODC) and the World Bank, **20% to 30% of public procurement budgets are siphoned off** due to fraudulent price-gouging, collusive supplier cartels, and disguised over-invoicing in voluminous Bill of Quantities (BOQ) spreadsheets.

**CivicAudit AI - Agentic (v4.0)** introduces a **True Autonomous Multi-Agent Cognitive Tribunal** where three specialized LLM agents debate each procurement line-item in real-time, cross-referencing fresh live web market telemetry, weighing statutory public procurement allowances (VAT, AIT, warranty), and issuing binding judicial consensus rulings.

---

## 🚀 Key Architectural Innovations (v4.0 Agentic)

### 1. 🏛️ True Cognitive 3-Agent Deliberation Tribunal
Unlike static prompt architectures, the Tribunal executes a multi-turn adversarial deliberation among three distinct AI agents:
- **🕵️‍♂️ Agent Scout (Market Data Investigator):** Calls LLM with wholesale floor telemetry to vigorously challenge the vendor's quoted markup.
- **💼 Agent Advocate (Supplier Economics Counsel):** Counters Scout's challenge by presenting legitimate statutory cost additions under Public Procurement Rules (15% VAT, 7.5% Advance Income Tax, 3-year enterprise warranty, bank guarantees, delivery logistics)—granting a **25% statutory cushion**.
- **⚖️ Chief Forensic Auditor (Judicial Arbiter):** Weighs both arguments and returns a structured JSON verdict with a legally binding **Consensus Fair Ceiling**, accompanied by an authoritative judicial declaration.

### 2. 🎛️ Tri-Mode Council Architecture
Configurable via `COUNCIL_MODE` in `.env`, the Web UI Settings Modal, or the CLI `--mode` flag:
1. **`llm` (Full Cognitive Mode):** Every line-item undergoes a complete multi-turn LLM debate.
2. **`hybrid` (Intelligent Adaptive Mode):** Suspected price-gouging items trigger full LLM tribunal debates; compliant items pass via millisecond statutory formulas (saving tokens and latency).
3. **`deterministic` (Statutory Fallback Mode):** High-speed zero-token mathematical formula calculation, ensuring the system functions flawlessly even in air-gapped environments or API timeouts.

### 2. ⚡ Zero-Cache Contemporaneous Web Telemetry + Obscura CDP
In forensic jurisprudence, audits based on stale cached databases are easily dismissed in court. CivicAudit AI supports **fresh, uncached live web inquiries** with configurable search priority (`SEARCH_PRIORITY=obscura_first` or `serper_first`):
$$\text{Obscura Rust CDP} \longleftrightarrow \text{Serper.dev (Google Shopping)} \longrightarrow \text{DuckDuckGo Lite} \longrightarrow \text{Tavily AI}$$
- **BDT / USD Auto-Detection & PWD SoR 2022:** Automatically detects whether a tender is priced in **BDT (`৳`)** or **USD (`$`)**. BDT tenders are matched first against **Bangladesh PWD Schedule of Rates 2022** (`core/tools/engine_sor/`: 4,147 civil + 2,954 E/M items, zone-aware), while live USD web prices are converted at `FX_BDT_PER_USD` (`124.75`). Unresolved items are honestly flagged as `NO_BENCHMARK` / `UNVERIFIED` instead of synthetic estimates.

### 3. 🛡️ Forensic Price Sanity Guard & Multi-Pack Normalization
Industrial assets (e.g., \$58,000 hydraulic excavators) often match \$6,000 toy mini-models, while single-unit consumables (e.g., 2m Cat6 patch cords) match multi-pack boxes ("Box of 25") or full-building project totals. Our Sanity Guard enforces:
- **Multi-Pack Scaling:** Detects `"Box of 25"`, `"10-pack"`, etc., and divides by pack count to compute true single-unit floors.
- **Lower & Upper Sanity Caps:** Rejects mini-models/salvage (`< 35%` on assets $\ge \$25\text{k}$) and project/lot totals (`> 12x` quoted on uncategorized items), with Chief Auditor consensus strictly bounded to `[0.9x, 1.5x]` of the verified floor at `temperature=0.0`.

### 4. 📂 Universal Multi-Format Document Ingestion
Equipped with a zero-crash extraction pipeline that processes:
- **Table-Aware BoQ PDFs (`core/tools/boq_parser.py`):** Uses `pdfplumber` with English + Bengali header/digit (`০-৯`) recognition, multi-line/cross-page continuation joins, PG3 junk filtering, fractional (`float`) quantities, and Rate-in-Words column-bleed stripping.
- **Excel & CSV Spreadsheets:** Zero-token Pandas ingestion with header auto-detection and automatic **Unit vs. Total Price** reconciliation.
- **JSON & Unstructured / OCR Text:** Direct structured JSON ingestion and resilient object-level LLM recovery for messy/scanned paper dockets.

### 5. 🧠 Universal Multi-Provider AI Cascade
- Integrated with **OpenRouter Free Tier** (automatically cycling through `openrouter/free`, `llama-3.3-70b`, `gemini-2.0-flash`, `qwen-2.5`).
- Automatic failover handling for HTTP 429 rate limits in under 200ms.
- Built-in support for **Groq**, **DeepSeek**, **Google Gemini**, **OpenAI**, **Anthropic**, and **Local Offline LLMs** (Ollama / vLLM at `http://localhost:11434/v1`).

---

## 🔄 End-to-End Execution Pipeline

```
  [ Tender Docket: PDF / Excel / CSV / JSON / OCR ]
                         │
                         ▼
  ┌─────────────────────────────────────────────────────────┐
  │  STAGE 1: Ingestion & Zero-Crash Normalization          │
  │  • Multi-stage extraction (LLM Semantic / Pandas Table) │
  │  • Separates Item ID ('CIV-049') from Product Name      │
  │  • Cleans currency symbols ($/€/৳), commas, dirty values│
  └──────────────────────────┬──────────────────────────────┘
                             │
                             ▼
  ┌─────────────────────────────────────────────────────────┐
  │  STAGE 2: Fresh Live Market Verification                │
  │  • Live Web Search (DuckDuckGo Lite / Google Serper)    │
  │  • Mandatory currency regex (Filters bare Lux/BTU specs)│
  │  • Forensic Sanity Guard (35% Floor Guard for Machinery)│
  └──────────────────────────┬──────────────────────────────┘
                             │
                             ▼
  ┌─────────────────────────────────────────────────────────┐
  │  STAGE 3: Adversarial Multi-Agent Deliberation Council  │
  │  • 🕵️‍♂️ Scout: Wholesale Factory Floor                   │
  │  • 💼 Advocate: Commercial Defense (25% Statutory Buffer)│
  │  • ⚖️ Arbiter: Final Binding Consensus Ruling           │
  └──────────────────────────┬──────────────────────────────┘
                             │
                             ▼
  ┌─────────────────────────────────────────────────────────┐
  │  STAGE 4: Statistical Anomaly & Fiscal Loss Engine      │
  │  • Gouging % = ((Quoted - Consensus) / Consensus) * 100 │
  │  • Risk Tiers: CRITICAL (>75%), WARNING (>30%), NORMAL  │
  │  • Cumulative Taxpayer Loss Computation                 │
  └──────────────────────────┬──────────────────────────────┘
                             │
                             ▼
  ┌─────────────────────────────────────────────────────────┐
  │  STAGE 5: Forensic Dossier Synthesis & Presentation     │
  │  • Real-time Glassmorphism Web Dashboard (Tailwind CSS) │
  │  • Multi-Agent Debate Transcript Cards with Avatars     │
  │  • Legally Cited Markdown / PDF Exportable Audit Dossier│
  └─────────────────────────────────────────────────────────┘
```

---

## 📊 Core Mathematical & Forensic Formulas

### 1. Price Gouging Variance
$$\text{Gouging Percentage} = \left( \frac{\text{Quoted Unit Price} - \text{Consensus Fair Price}}{\text{Consensus Fair Price}} \right) \times 100$$

### 2. Taxpayer Fiscal Loss
$$\text{Taxpayer Loss} = \max(0, \; (\text{Quoted Unit Price} - \text{Consensus Fair Price}) \times \text{Quantity})$$

### 3. Statutory Public Procurement Tolerance
$$\text{Fair Ceiling} = \text{Factory Wholesale Floor} \times 1.25 \quad (\text{15\% VAT} + \text{7.5\% AIT} + \text{Overhead})$$
$$\text{Consensus Price} = \text{Factory Wholesale Floor} \times 1.22$$
$$\text{If Quoted Price} \le \text{Fair Ceiling} \implies \mathbf{COMPLIANT}$$

### 4. Docket Composite Risk Score (0 to 100)
$$\text{Risk Score} = (N_{\text{critical}} \times 25) + (N_{\text{warning}} \times 10) + \left( \frac{\text{Total Loss}}{\text{Total Budget}} \times 40 \right)$$

---

## 🛠️ Project Structure

```text
civicaudit-ai/
├── config.py                     # Central audit thresholds & AI provider settings
├── conftest.py                   # Pytest configuration
├── requirements.txt              # Production Python dependencies
├── run_audit.py                  # Headless Forensic CLI Entry Point
├── web_server.py                 # FastAPI Production Web Platform & UI
├── .env.example                  # Environment configuration template
├── .gitignore                    # Security exclusions (Secrets & Bytecode)
├── core/
│   ├── models.py                 # Pydantic v2 schemas with safe type coercions
│   ├── llm_client.py             # Universal multi-provider AI cascade + EXTRACTION_MODEL chunking
│   ├── agents/
│   │   ├── auditor_orchestrator.py # Multi-stage pipeline orchestrator
│   │   └── consensus_council.py    # 3-Agent adversarial debate tribunal
│   ├── prompts/
│   │   └── system_prompts.py       # Specialized forensic persona prompts
│   └── tools/
│       ├── anomaly_engine.py       # Statistical variance, low-bid notice & risk calculator
│       ├── boq_parser.py           # Table-aware PDF BoQ parser (pdfplumber + Bengali digits)
│       ├── domain_skills.py        # Zero-token domain routing, unit norm & BOQ math checks
│       ├── dossier_generator.py    # Legal audit dossier synthesizer + arithmetic/FX warnings
│       ├── engine_sor/             # Bangladesh PWD Schedule of Rates 2022 (civil + E/M)
│       ├── file_extractor.py       # PDF (pypdf/pdfplumber/scanned check), multi-sheet XLSX, CSV
│       ├── market_verifier.py      # Obscura CDP, Serper/DDG/Tavily, FX & sanity guards
│       ├── procurement_parser.py   # Header-aware CSV, Bengali headers & semantic parser
│       └── type_utils.py           # Safe type converters (Currency, commas, blanks)
├── benchmarks/
│   ├── EVALUATION_REPORT.md      # Labelled 20-line benchmark report & raw run proofs
│   ├── evaluate_models.py        # 10-case ablation & multi-model latency runner
│   └── run_eval_20.py            # Reproducible 20-line evaluation harness
├── data/
│   └── sample_tenders/           # Ready-to-audit demo procurement dockets
├── mcp_server.py                 # Zero-dependency stdio JSON-RPC 2.0 MCP Server
├── Dockerfile                    # Production container (Obscura CDP + FastAPI)
├── start.sh                      # Startup wrapper (Obscura + Uvicorn)
└── tests/                        # Automated unit, security, domain & MCP tests
    ├── test_anomaly_engine.py
    ├── test_audit_overhaul.py
    ├── test_dirty_data_edge_cases.py
    ├── test_file_extractor.py
    ├── test_llm_council.py
    ├── test_mcp_server.py
    ├── test_micro_batching.py
    ├── test_orchestrator.py
    ├── test_procurement_parser.py
    └── test_real_world_domain_fixes.py
```

---

## ⚡ Quickstart Guide

### 1. Prerequisites
- **Python 3.11+** installed on your system.
- Git.
- *(Optional, for Obscura headless CDP search)* `obscura` binary ([h4ckf0r0day/obscura Releases](https://github.com/h4ckf0r0day/obscura/releases)) + `pip install playwright`.

### 2. Installation
```bash
# Clone the repository
git clone https://github.com/TeamZulfikar/CivicAudit-AI-Backend.git
cd CivicAudit-AI-Backend

# Install production dependencies (includes pdfplumber for table-aware PDF BoQs)
pip install -r requirements.txt
```

### 3. Environment Setup
```bash
# Copy the environment template
cp .env.example .env
```
*(Optional)* Add your **OpenRouter**, **Groq**, **Serper**, or **Google Gemini** API keys to `.env`, and configure search priority (`SEARCH_PRIORITY=obscura_first` or `serper_first`) and `FX_BDT_PER_USD=124.75`. Alternatively, configure keys on the fly directly inside the Web Dashboard!

### 4. Run the Web Backend (and Optional Obscura CDP)
```bash
# Optional Terminal 1: Start Obscura Rust Headless Browser on port 9222
obscura serve --port 9222

# Terminal 2: Start FastAPI Backend on port 8000
python -m uvicorn web_server:app --host 127.0.0.1 --port 8000 --reload
```
API available at **[http://127.0.0.1:8000](http://127.0.0.1:8000)** (connect with `CivicAudit-AI-Frontend` on `http://localhost:3000`).
- **Upload File:** Drag & drop any tender PDF, Excel (`.xlsx`), CSV, or JSON.
- **Paste Raw Text:** Paste unformatted Bill of Quantities text.
- **Preloaded Dockets:** Click to audit sample municipal dockets instantly.
- **AI Settings:** Configure providers, test connections, and switch models in real-time.

### 5. Run the Headless CLI
```bash
# Audit with Full Autonomous LLM Council
python run_audit.py --mode llm

# Audit with Smart Hybrid Council (LLM on anomalies, fast on compliant)
python run_audit.py --file data/sample_tenders/real_world_tender.csv --mode hybrid

# Audit with High-Speed Statutory Deterministic Formulas
python run_audit.py --file data/sample_tenders/real_world_tender.csv --mode deterministic
```

### 6. Run the Test Suite & Model Evaluation Benchmark
```bash
# Execute offline deterministic regression, security, parser, and MCP tests
COUNCIL_MODE=deterministic pytest -v tests/test_audit_overhaul.py tests/test_anomaly_engine.py tests/test_procurement_parser.py tests/test_llm_council.py tests/test_dirty_data_edge_cases.py tests/test_mcp_server.py

# Run reproducible multi-model evaluation benchmark (add --live to query live Groq/DeepSeek APIs)
python benchmarks/evaluate_models.py --live
```

### 7. Model Context Protocol (MCP) Server
CivicAudit AI ships a zero-dependency stdio JSON-RPC 2.0 MCP server ([`mcp_server.py`](mcp_server.py)):
```bash
python mcp_server.py
```
Exposed MCP tools: `list_sample_tenders`, `check_boq_item_math`, `lookup_pwd_sor_rate`, `audit_sample_tender`, and `audit_tender_text`.

### 8. Security, Extraction & Known Limitations
- **Production Security:** Set `ENVIRONMENT=production`, `FRONTEND_URL` / `ALLOWED_ORIGINS` (disables wildcard CORS), `ADMIN_API_SECRET` (`/api/save_settings` fails closed in production when unset), `API_ACCESS_TOKEN` (optional Bearer/`X-API-Key` guard on compute endpoints), `RATE_LIMIT_PER_MINUTE` (default `30/min` per IP), and `ALLOW_ENV_PERSISTENCE=false`.
- **Two-Model Extraction:** Set `EXTRACTION_MODEL` (e.g., `llama-3.1-8b-instant`) to route chunked unstructured-text parsing (`<= 30,000` chars across 5 chunks) to a lightweight model while keeping your main reasoning model for the 3-agent council.
- **Search Priority:** Default is `SEARCH_PRIORITY=obscura_first` (not `obscura_only`) because headless browsers can be challenged by DuckDuckGo CAPTCHAs, Bing hidden decoy cards, or Cloudflare interstitials; `obscura_first` falls back cleanly to `Serper` when configured.
- **Scanned PDFs (No OCR):** Image-only scanned PDFs with no embedded text layer are rejected cleanly with `SCANNED_PDF_REQUIRES_OCR` (HTTP `422` on `/api/upload_tender`). Run OCR/Vision extraction before uploading.
- **Multi-Worker Note:** `start.sh` uses `--workers 2`; in-memory rate limits and unpersisted runtime `/api/save_settings` updates are per-worker process.

---

## 📊 Multi-Model Evaluation & Ablation Benchmark

Evaluated on the standardized 10-case multi-domain golden suite (`benchmarks/evaluate_models.py`, covering BDT PWD SoR civil works, USD IT bundles & bulk 305m cabling, heavy machinery, arithmetic BOQ mismatches, and `NO_BENCHMARK → UNVERIFIED` isolation under controlled market-floor baselines):

| Model / Configuration | Accuracy % | Precision % | Recall % | F1 % | UNVERIFIED Acc | BOQ Math Audit | Median Latency (ms/item) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Ablation: Legacy Raw Heuristic** *(No UNVERIFIED / No Math Skill)* | 90.0% | 100.0% | 100.0% | 100.0% | 0.0% | 0/1 | 0.01 ms |
| **Deterministic Statutory Council** *(Zero-Token, PWD SoR + Domain Skills)* | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 1/1 | 1.61 ms |
| **Groq `openai/gpt-oss-20b` + Domain Skills** *(Live Micro-Batch)* | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 1/1 | 593.40 ms |
| **Groq `qwen/qwen3.8-27b` + Domain Skills** *(Live Micro-Batch)* | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 1/1 | 795.11 ms |
| **DeepSeek `deepseek-chat` + Domain Skills** *(Live Micro-Batch)* | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 1/1 | 2345.82 ms |

> **Key Takeaway:** Adding the deterministic `NO_BENCHMARK → UNVERIFIED` isolation and zero-token BOQ arithmetic check raised overall classification accuracy from **90.0% to 100.0%** (fixing `0.0% → 100.0%` on unknown items and catching arithmetic discrepancies), while **Groq `openai/gpt-oss-20b`** achieved full parity at **~4× lower latency (`593 ms` vs `2,346 ms`)** than DeepSeek V3.

---

## 🛡️ Edge Cases Solved (The 10 Forensic Case Studies)

| # | Challenge | Root Cause | Engineering Solution |
|---|---|---|---|
| 1 | **Corrupt String Crashes** | Blank cells, `$`, `€`, `৳`, or commas in numbers. | Built `type_utils.py` and connected `@field_validator(..., mode='before')`. |
| 2 | **Code Masquerading as Name** | `CIV-049` searched on Google instead of `Excavator`. | Regex separates item codes from genuine product descriptions. |
| 3 | **Hyphenated Name Truncation** | `20-Ton Excavator` parsed as `Ton Excavator`. | Constrained code prefix stripping to require explicit spaces around hyphens (`\s+-\s+`). |
| 4 | **Specs Captured as Prices** | `160,000 Lux` light intensity captured as \$160,000. | Rewrote price regex to require mandatory currency markers (`$`, `USD`). |
| 5 | **Toy Machinery Matches** | \$58,000 Excavator matched \$6,000 toy mini-models. | Built 35% Sanity Guard: machinery $\ge \$25\text{k}$ rejects scraped prices $< 35\%$. |
| 6 | **Keyword Collisions** | \$82,000 Asphalt Paver matched \$1.75 Paving Block. | Magnitude boundary checks separating masonry blocks from heavy equipment. |
| 7 | **Packaging Unit Anomalies** | 1km Optical Fiber Cable (\$1,180) vs per-meter rate (\$1.20). | Indexed 1km spool packaging directly in the forensic benchmark catalog. |
| 8 | **False Positive Mitigation** | Honest vendors penalized for statutory VAT and taxes. | Multi-Agent Council grants 25% statutory procurement cushion. |
| 9 | **Double Sign Display Bug** | UI displayed `+-7.3%`. | Normalized signed string formatting across backend and frontend templates. |
| 10 | **Universal Model Resilience** | OpenRouter free model 429 rate limit errors. | Built dynamic auto-cascade cycling across 5 free LLM providers in $<200\text{ms}$. |

---

## ⚖️ Legal & Anti-Corruption Citations

CivicAudit AI structures all audit dossiers according to internationally recognized procurement integrity standards:
- **United Nations Convention against Corruption (UNCAC):** Article 9 (Public Procurement and Management of Public Finances).
- **World Bank Procurement Framework:** Value for Money (VfM) and Integrity Compliance Guidelines.
- **Public Procurement Rules (PPR):** Statutory provisions for Contractor Overhead, VAT, Advance Income Tax (AIT), and Fair Market Ceilings.

---

## 🤝 Contributing

We welcome contributions from public finance auditors, forensic accountants, and software engineers!
1. Fork the Project (`https://github.com/TeamZulfikar/CivicAudit-AI-Backend/fork`)
2. Create your Feature Branch (`git checkout -b feature/ForensicModule`)
3. Commit your Changes (`git commit -m 'feat: Add Vision OCR for handwritten receipts'`)
4. Push to the Branch (`git push origin feature/ForensicModule`)
5. Open a Pull Request

---

## 📜 License

Distributed under the **MIT License**. See [`LICENSE`](LICENSE) for more information.

---

<p align="center">
  <b>Built with public integrity in mind. Protect taxpayer money with autonomous intelligence. 🏛️</b>
</p>
