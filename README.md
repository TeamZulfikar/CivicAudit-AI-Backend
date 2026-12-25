# CivicAudit AI — Agentic Engine (v4.0)
### *Autonomous Public Procurement Oversight & Multi-Agent Forensic Tribunal*

<p align="center">
  <a href="https://civic-audit.vercel.app/"><img src="https://img.shields.io/badge/Live%20Platform-civic--audit.vercel.app-19c7e8?style=for-the-badge&logo=vercel&logoColor=white" alt="Live Platform"></a>
  <a href="https://python.org"><img src="https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.11+"></a>
  <a href="https://fastapi.tiangolo.com"><img src="https://img.shields.io/badge/FastAPI-Backend-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI"></a>
  <a href="https://github.com/TeamZulfikar/CivicAudit-AI-Backend/actions"><img src="https://img.shields.io/badge/Tests-75%20Verified%20(CI)-2ea44f?style=for-the-badge&logo=pytest&logoColor=white" alt="Pytest 75 Passing"></a>
  <a href="#6-model-context-protocol-mcp-server"><img src="https://img.shields.io/badge/MCP-JSON--RPC%202.0-8B5CF6?style=for-the-badge" alt="MCP Server"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg?style=for-the-badge" alt="License: MIT"></a>
</p>

> **Companion Frontend:** [`TeamZulfikar/CivicAudit-AI-Frontend`](https://github.com/TeamZulfikar/CivicAudit-AI-Frontend) · **Live App & Public Docs:** [civic-audit.vercel.app](https://civic-audit.vercel.app/) · [civic-audit.vercel.app/docs](https://civic-audit.vercel.app/docs)

---

## 📌 Problem & Mission

Public procurement represents over **\$13 Trillion globally** each year, and international oversight bodies (UNODC & World Bank) estimate **20%–30% leakage** through unit-rate inflation, vague specifications, accessory/kit swaps, and arithmetic padding inside multi-page Bills of Quantities (BoQs).

**CivicAudit AI (v4.0)** replaces opaque black-box guessing with an **auditable, evidence-first Multi-Agent Forensic Tribunal**. Every line item is parsed deterministically, routed through domain skills, checked against Bangladesh **PWD Schedule of Rates 2022 (`7,101` civil & E/M items)** or live vendor web pages (`Serper URL Discovery -> Obscura Deep Browser + Parallel HTTP JSON-LD`), bounded against hallucinations, and deliberated by three adversarial agents (**Scout**, **Advocate**, and **Chief Forensic Auditor**) to produce a tamper-evident **SHA-256 Oversight Dossier**.

---

## 🏗️ System Architecture

```mermaid
flowchart LR
    U["Tender Docket (PDF / XLSX / CSV / JSON / Text)"] --> E["1. FileExtractor & BoQ Parser (English + Bengali 0-9 / Scanned HTTP 422)"]
    E --> R["2. Zero-Token 6-Domain Skill Router & Arithmetic Check"]
    R --> S{"3. BDT PWD SoR 2022? (4,147 Civil + 2,954 E/M)"}
    S -- "Authoritative Match" --> C["5. Multi-Agent Tribunal (Scout / Advocate / Arbiter)"]
    S -- "Market Item / Global" --> M["4. Serper URLs -> Obscura Deep Browser + HTTP JSON-LD + Spread Check"]
    M -- "NO_BENCHMARK" --> UV["Honest UNVERIFIED (Zero Fabrication)"]
    M -- "Sanity Guard Passed" --> C
    C --> A["6. Anomaly Engine (Material Risk Score + Low-Bid + Spread Warnings)"]
    UV --> D["7. SHA-256 Evidence Dossier & SSE Stream"]
    A --> D
    MCP["mcp_server.py (stdio JSON-RPC 2.0)"] --> R
```

---

## 🚀 Key Engineering Innovations (v4.0)

### 1. Bounded 3-Agent Deliberation Tribunal
Each verified item passes through a structured three-role review (`core/agents/consensus_council.py`):
- **Agent Scout (Market Investigator):** Anchors the 1-unit wholesale/retail floor in the active tender currency (`BDT ৳` or `USD $`).
- **Agent Advocate (Commercial Economics Counsel):** Defends statutory procurement additions under public procurement law (VAT, Advance Income Tax, SLA warranty, inland freight, installation scope).
- **Chief Forensic Auditor (Judicial Arbiter):** Weighs both briefs at `temperature=0.0` and clamps the consensus fair rate strictly inside **`[Floor * 0.90, Floor * 1.50]`**, falling back cleanly to **`Floor * 1.22`** when uncontested.

### 2. Hybrid Zero-CAPTCHA Live Market Engine (`Serper -> Obscura + HTTP JSON-LD`)
Instead of trapping headless browsers in DuckDuckGo/Bing CAPTCHAs, `MarketVerifierTool` (`core/tools/market_verifier.py`) implements a multi-layer pipeline:
- **Zero-CAPTCHA URL Discovery + Organic-First Serper:** Queries localized commercial listings (`gl="bd"` for BDT tenders), prioritizes verified in-country retail domains (`startech.com.bd`, `ryans.com`, `techlandbd.com`, `hatil.com`, `otobi.com`, `transcomdigital.com`, etc.), and filters social/PDF/classified noise.
- **Obscura Deep Browser + Concurrent HTTP `JSON-LD` Reader:** Navigates into top product pages, scrolls DOM content, and extracts machine-readable `<script type="application/ld+json">` (`Product.offers.price`, `priceCurrency`, `availability`, `NewCondition`) and OpenGraph price metadata—falling back to concurrent `ThreadPoolExecutor` HTTP `JSON-LD` extraction if Playwright encounters a bot wall or runs offline.
- **Multi-Source Trimmed Median, Spread Guard & High-Stakes Double-Check:** Rejects `used/refurbished/EMI/accessory/4CH NVR kit/offline UPS/Celeron` listings (unless requested), computes a Python deterministic trimmed `median`, flags wide cross-site disagreement (`> 2.2x`) as **`Market Spread Warning`**, and runs a second provider verification probe automatically if a single web source accuses a vendor of `> 30%` overpricing.

### 3. Zero-Token 6-Domain Skill Router (`core/tools/domain_skills.py`)
Routes every item deterministically (zero LLM tokens) before extraction or council debate:
- `civil_works` — Strict Metric/Imperial (`1 Sqm = 10.764 Sqft`, `1 Cum = 35.315 Cft`) & mix-ratio/rebar grade rules (`1:2:4`, `Grade 500`).
- `it_electronics` — Multi-component bundles (PC + Monitor + OS), bulk `305m` boxes, CPU/Gen/PoE/4MP camera parity.
- `hvac_electrical` — Exact tonnage (`2.0 Ton`), `BTU`, `Online Double-Conversion kVA`, AVR, and pipe/installation scope.
- `furniture_office` — Commercial seating/desks, aluminum/mesh tiers, and 500-sheet A4 ream GSM parity.
- `medical_machinery` — Clinical/heavy industrial asset floors (blocks spare parts, consumables, and miniature models).
- `general_goods` — Wholesale pack normalization without single-unit/lot confusion.

### 4. Statutory Bangladesh `PWD SoR 2022` & Cross-System Guard
- Bundled offline SQLite/JSON matcher (`core/tools/engine_sor/sor_matcher.py`) covering **4,147 civil** and **2,954 E/M** items across Bangladesh geographic zones (`Dhaka`, `Chattogram` + `Sylhet` alias, `Rajshahi`, `Khulna`, etc.) with automatic unit family conversion.
- **Non-Civil Cross-System Gate:** Non-civil items require cosine `score >= 0.52` (preventing IT hardware from falsely matching niche civil/E&M assemblies such as `"Car Parking Management System"`), while `civil_works` retains full recall at `>= 0.30`.

### 5. Forensic Guardrails & Calibrated Legal Citations
- **`NO_BENCHMARK -> UNVERIFIED` (Zero Fabrication):** Unresolved proprietary items never fall back to synthetic ratios (`quoted * 0.85`) or LLM price guesses; they are isolated cleanly as `UNVERIFIED` and excluded from gouging totals.
- **Line-Total Padding & Low-Bid Alerts:** Detects `Qty * Quoted Rate != Quoted Total` arithmetic discrepancies and flags abnormally low bids (`<= -50%` below benchmark) for spec-compliance review without false `CRITICAL` penalties.
- **Calibrated `Section 409/420` & Tamper-Evident SHA-256 Hash (`core/tools/dossier_generator.py`):** Computes a canonical SHA-256 hash across metadata, totals, and every line finding. Possible Section `409/420` citations require `CRITICAL_RED_FLAG` (`> 100%`), material loss (`>= max(500, total_quoted * 0.02)`), non-high-spread status, and **either** authoritative `PWD_SOR_2022` **or** `>= 2` agreeing live web sources (never triggered by internal reference catalog fallbacks or single-site snippets).

### 6. Tri-Mode Council, Multi-Format Ingestion & Universal LLM Pool
- **`COUNCIL_MODE`:** `llm` (full 3-agent debate), `hybrid` (LLM debate on anomalies, fast deterministic formulas on compliant lines), `deterministic` (zero-token statutory audit), plus automatic **20-item micro-batching** when tenders exceed 50 items.
- **Universal Ingestion:** Table-aware PDF (`pdfplumber`/`pypdf`, Bengali digit normalization `০–৯`, rate-in-words bleed cleanup, HTTP `422` `SCANNED_PDF_REQUIRES_OCR` fail-closed guard on image-only scans), multi-sheet native XML `.xlsx`, unquoted-comma/lakh-aware `.csv`, `.json`, and chunked unstructured text (`<= 30,000` chars across 5 chunks via optional lightweight `EXTRACTION_MODEL`).
- **Multi-Provider LLM Rotation:** Groq 1–10 API key pool with instant HTTP 429 failover, OpenRouter free cascade, DeepSeek, Gemini, OpenAI, Anthropic, Mistral, and Ollama/custom OpenAI-compatible gateways.

---

## 📊 Mathematical & Risk Model (`core/tools/anomaly_engine.py`)

- **Gouging Percentage:** $\frac{\text{Quoted Unit Price} - \text{Consensus Fair Price}}{\text{Consensus Fair Price}} \times 100$ (or total-billed gouging when line-total arithmetic padding is detected).
- **Risk Classification:** `CRITICAL_RED_FLAG` when $> +75\%$, `SUSPICIOUS_WARNING` when $> +30\%$, `NORMAL` otherwise (with low-bid notice $\le -50\%$), `UNVERIFIED` when `NO_BENCHMARK`.
- **Material-Weighted Composite Risk Score (`0..100`):** Separates material flags ($\text{loss} \ge \max(50, 1\%\text{ of budget})$ for criticals; $\max(25, 0.5\%)$ for warnings) from minor low-value items:
  $$\text{Score} = \min\!\left(100,\; 30 \cdot C_{\text{mat}} + 5 \cdot C_{\text{minor}} + 12 \cdot W_{\text{mat}} + 2 \cdot W_{\text{minor}} + \left\lfloor 60 \cdot \min\!\left(1.0, \frac{\text{Total Variance}}{\text{Verified Quoted Budget}}\right) \right\rfloor \right)$$

---

## 🔌 API & MCP Integration

### HTTP Endpoints (`web_server.py`)
| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/` | Root service metadata and version |
| `GET` | `/api/health` | Health status and engine version |
| `GET` | `/api/settings` | Active LLM provider, model, council mode, and key status |
| `POST` | `/api/save_settings` | Runtime settings update (`X-Admin-Secret` required in production) |
| `POST` | `/api/test_ai` | Connectivity probe against active LLM provider |
| `GET` | `/api/audit` | Synchronous sample docket audit |
| `POST` | `/api/audit_custom` | Audit raw pasted plain-text BoQ lines |
| `POST` | `/api/upload_tender` | Base64 upload (`.pdf`, `.xlsx`, `.csv`, `.txt`, `.json`; returns `422` on image-only PDFs) |
| `POST` | `/api/audit_stream` | Server-Sent Events (SSE) stream emitting real-time stages & final dossier |

### Model Context Protocol (MCP) Server (`mcp_server.py`)
Zero-dependency stdio JSON-RPC 2.0 server exposing **5 procurement audit tools**:
`list_sample_tenders`, `check_boq_item_math`, `lookup_pwd_sor_rate`, `audit_sample_tender`, and `audit_tender_text`.

```json
{
  "mcpServers": {
    "civicaudit-ai": {
      "command": "python",
      "args": ["/absolute/path/to/CivicAudit-AI-Backend/mcp_server.py"]
    }
  }
}
```

---

## ⚡ Quickstart

### 1. Local Setup
```bash
git clone https://github.com/TeamZulfikar/CivicAudit-AI-Backend.git
cd CivicAudit-AI-Backend
pip install -r requirements.txt
cp .env.example .env
```

### 2. Run API Server & Optional Obscura Browser Daemon
```bash
# Optional: Obscura headless Chromium CDP on port 9222
obscura serve --port 9222

# Start FastAPI server on http://127.0.0.1:8000 (Swagger docs at /docs)
python -m uvicorn web_server:app --host 127.0.0.1 --port 8000 --reload
```

### 3. Docker Production Deployment
```bash
docker compose up -d --build
```
See [`DOCKER.md`](DOCKER.md) and [`start.sh`](start.sh) for resource limits, volume persistence (`./reports`), and Obscura CDP startup.

### 4. Headless CLI Usage
```bash
python run_audit.py --mode llm
python run_audit.py --file data/sample_tenders/real_world_tender.csv --mode hybrid
python run_audit.py --file data/sample_tenders/real_world_tender.csv --mode deterministic
```

---

## ✅ Automated Testing & Multi-Model Evaluation

### CI & Regression Test Suite (**75 / 75 Passing**)
```bash
COUNCIL_MODE=deterministic OBSCURA_ENABLED=false pytest -v \
  tests/test_market_pricing_universal.py \
  tests/test_audit_overhaul.py \
  tests/test_anomaly_engine.py \
  tests/test_procurement_parser.py \
  tests/test_llm_council.py \
  tests/test_dirty_data_edge_cases.py \
  tests/test_mcp_server.py \
  tests/test_forensic_auditor_fixes.py \
  tests/test_ai_smart_search.py
```
Latest offline verification across these 9 test modules: **`75 passed, 1 warning in 86.95s`**.

### 20-Line Labelled Evaluation (`benchmarks/EVALUATION_REPORT.md`)
Reproducible evaluation on `benchmarks/test_boq_20.json` (5 fair, 5 overpriced, 3 underpriced, 3 unit traps, 2 BDT/USD currency traps, 2 unknown items) at `temperature=0.0` (`benchmarks/run_eval_20.py`, raw traces in `benchmarks/raw_runs/`):

| Setup / Exact Model | Correct / 20 | False Criticals | Missed Overpricing | Unknown (`UNVERIFIED`) | Native LLM Council | Mean Time | Tokens (P + C) | Est. Cost |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Deterministic Statutory** (`PWD-SoR-2022 + Floor*1.22`, 3 runs) | **20.0 / 20** | **0** | **0** | **6/6** (`2/2` per run) | 0 (by design) | **12.61s** | **0** | **$0.0000** |
| **Alibaba Qwen 3.8 27B** (`qwen/qwen3.8-27b`) | **20 / 20** | **0** | **0** | **2 / 2** | **18 / 18** | 473.50s | 56,399 | $0.0799 |
| **OpenAI GPT-OSS 120B** (`openai/gpt-oss-120b`) | **20 / 20** | **0** | **0** | **2 / 2** | **18 / 18** | 489.87s | 71,429 | $0.0328 |
| **OpenAI GPT-OSS 20B** (`openai/gpt-oss-20b`, Pre-Fix Baseline) | 17.0 / 20 | 0 | 1 | 0 / 6 | 0.33 / 20 | 369.66s | 37,027 | $0.0088 |

> *Honest disclosure:* After completing 3 baseline runs and live suite runs, `openai/gpt-oss-20b` hit the Groq free-tier `100 RPD` organization cap before its post-fix re-run (`rate_limit_exceeded`). The deterministic suite, `qwen/qwen3.8-27b`, and `openai/gpt-oss-120b` all achieved **`20/20`** post-fix. Separate 10-case ablation (`benchmarks/evaluate_models.py`) improved accuracy from `90.0%` to `100.0%` with zero-token `UNVERIFIED` isolation and BOQ math checks.

---

## 🔒 Security Controls & Honest Limitations

- **Production Security:** Set `ENVIRONMENT=production`, `FRONTEND_URL` / `ALLOWED_ORIGINS` (disables wildcard CORS), `ADMIN_API_SECRET` (`/api/save_settings` fails closed in production when unset), `RATE_LIMIT_PER_MINUTE` (`30/min`), and `ALLOW_ENV_PERSISTENCE=false`. Optional `API_ACCESS_TOKEN` guards compute endpoints via Bearer or `X-API-Key` (leave unset when using an un-keyed frontend client).
- **Image-Only Scanned PDFs:** Rejects scanned PDFs lacking an embedded text layer cleanly with `SCANNED_PDF_REQUIRES_OCR` (HTTP `422`); external Tesseract/Vision OCR must be run beforehand.
- **PWD SoR Baseline Year:** Bundled PWD Schedule of Rates reflects **2022** published ceilings (`Dhaka` default zone) and emits an escalation-review disclaimer in dossiers whenever `PWD_SOR_2022` evidence is used.
- **Live Web Dependence:** Open-web accuracy relies on reachable vendor pages/schema (`JSON-LD`) and clear model/capacity specs in the BoQ; severe cross-source spread (`> 2.2x`) lowers confidence and emits a `Market Spread Warning` for human review.
- **Multi-Worker State:** `start.sh` launches `uvicorn --workers 2`; in-memory sliding-window rate limits and runtime `/api/save_settings` overrides apply per worker process.

---

## 🛠️ Project Structure

```text
CivicAudit-AI-Backend/
├── config.py                        # Thresholds, FX_BDT_PER_USD, LLM & search config
├── web_server.py                    # FastAPI server, CORS, SSE streaming, prod guards
├── mcp_server.py                    # Zero-dependency stdio JSON-RPC 2.0 MCP server
├── run_audit.py                     # Headless CLI entrypoint
├── Dockerfile / start.sh / DOCKER.md
├── core/
│   ├── models.py                    # Pydantic v2 models + coercion validators
│   ├── llm_client.py                # Multi-provider failover + Serper JSON-LD snippet parser
│   ├── agents/
│   │   ├── auditor_orchestrator.py  # 8-stage pipeline orchestrator
│   │   └── consensus_council.py     # Bounded Scout/Advocate/Auditor debate + micro-batching
│   ├── prompts/system_prompts.py
│   └── tools/
│       ├── anomaly_engine.py        # Risk tiers, padding fraud, low-bid, spread & score
│       ├── boq_parser.py            # Table-aware PDF parser + Bengali numerals + Rate-in-Words
│       ├── domain_skills.py         # 6-domain router + UoM normalizer + BOQ math check
│       ├── dossier_generator.py     # Canonical SHA-256 dossier + calibrated 409/420 gate
│       ├── engine_sor/              # PWD SoR 2022 (4,147 civil + 2,954 E/M items)
│       ├── file_extractor.py        # PDF/scanned-422, native multi-sheet XLSX, CSV
│       ├── market_verifier.py       # Serper URLs -> Obscura/HTTP JSON-LD + Sanity Guard
│       ├── procurement_parser.py    # Header-aware CSV/JSON/text parser & BDT/USD detector
│       └── type_utils.py            # South Asian lakh/crore & safe currency parsing
├── benchmarks/                      # EVALUATION_REPORT.md, 20-line harness & raw traces
├── data/sample_tenders/             # BDT & USD civil/IT sample tenders
└── tests/                           # 15 test modules (75-test deterministic CI suite)
```

---

## 📜 License

Distributed under the **MIT License**. See [`LICENSE`](LICENSE).
