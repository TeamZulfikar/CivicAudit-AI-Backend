"""
CivicAudit AI — Lightweight Model Context Protocol (MCP) Server (stdio JSON-RPC 2.0)

Zero extra dependencies: runs directly with the existing Python environment and exposes
CivicAudit AI procurement auditing tools to MCP clients (Claude Desktop, Cursor,
Antigravity, e-GP integration agents, etc.).

Usage:
    python mcp_server.py
"""

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List

# Route all logs strictly to stderr so stdout stays valid JSON-RPC 2.0 frames.
logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="[CivicAudit-MCP] %(levelname)s: %(message)s")
logger = logging.getLogger("CivicAudit.MCP")

from config import AuditConfig
from core.agents.auditor_orchestrator import CivicAuditOrchestrator
from core.tools.domain_skills import check_boq_arithmetic, classify_domain, normalize_unit
from core.tools.dossier_generator import DossierGeneratorTool
from core.tools.file_extractor import FileExtractor
from core.tools.market_verifier import MarketVerifierTool
from core.tools.procurement_parser import ProcurementParserTool

PROTOCOL_VERSION = "2024-11-05"

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "list_sample_tenders",
        "description": "List preloaded sample procurement tender dockets available in CivicAudit AI.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "check_boq_item_math",
        "description": "Zero-token domain classification, unit canonicalization, and Qty * Unit Rate == Quoted Total verification for a single BoQ line item.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Line item description or product name."},
                "specification": {"type": "string", "default": ""},
                "unit": {"type": "string", "default": ""},
                "quantity": {"type": "number"},
                "quoted_unit_price": {"type": "number"},
                "quoted_total_price": {"type": "number"},
            },
            "required": ["name", "quantity", "quoted_unit_price", "quoted_total_price"],
        },
    },
    {
        "name": "lookup_pwd_sor_rate",
        "description": "Look up a civil or electrical/mechanical item rate from the bundled Bangladesh PWD Schedule of Rates 2022.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "description": {"type": "string", "description": "Work item description, e.g. 'Mass concrete 1:2:4 in foundation'."},
                "unit": {"type": "string", "default": ""},
                "zone": {"type": "string", "default": "dhaka"},
            },
            "required": ["description"],
        },
    },
    {
        "name": "audit_sample_tender",
        "description": "Run CivicAudit AI on a bundled sample tender docket and return structured findings, risk score, and markdown dossier.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sample": {"type": "string", "default": "municipal_it_tender_2025.json"},
                "currency": {"type": "string", "enum": ["USD", "BDT"]},
                "mode": {"type": "string", "enum": ["deterministic", "hybrid", "llm"], "default": "deterministic"},
            },
        },
    },
    {
        "name": "audit_tender_text",
        "description": "Audit raw BoQ text (CSV, pipe table, JSON, or unstructured tender text) and return structured forensic findings and dossier.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_text": {"type": "string"},
                "tender_id": {"type": "string", "default": "MCP-TND-001"},
                "title": {"type": "string", "default": "MCP Procurement Audit"},
                "procuring_entity": {"type": "string", "default": "Public Procurement Authority"},
                "currency": {"type": "string", "enum": ["USD", "BDT"]},
                "mode": {"type": "string", "enum": ["deterministic", "hybrid", "llm"], "default": "deterministic"},
            },
            "required": ["raw_text"],
        },
    },
]


def _run_with_mode(mode: str, fn):
    prev_mode = getattr(AuditConfig, "COUNCIL_MODE", "llm")
    allowed_mode = (mode or "deterministic").strip().lower()
    if allowed_mode not in ("deterministic", "hybrid", "llm"):
        allowed_mode = "deterministic"
    AuditConfig.COUNCIL_MODE = allowed_mode
    try:
        return fn()
    finally:
        AuditConfig.COUNCIL_MODE = prev_mode


def handle_tool_call(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    args = arguments or {}
    if name == "list_sample_tenders":
        samples_dir = AuditConfig.SAMPLES_DIR
        files = sorted(
            p.name for p in samples_dir.iterdir()
            if p.is_file() and p.suffix.lower() in (".json", ".csv")
        )
        return {"samples": files}

    if name == "check_boq_item_math":
        item_name = str(args.get("name", ""))
        spec = str(args.get("specification", ""))
        raw_unit = str(args.get("unit", ""))
        unit_norm = normalize_unit(raw_unit)
        domain = classify_domain(item_name, spec, unit_norm)
        qty = float(args.get("quantity", 1.0))
        rate = float(args.get("quoted_unit_price", 0.0))
        total = float(args.get("quoted_total_price", 0.0))
        ok, detail = check_boq_arithmetic(rate, qty, total)
        return {
            "domain": domain,
            "normalized_unit": unit_norm,
            "arithmetic_ok": ok,
            "detail": detail or "Qty * Unit Rate matches Quoted Total.",
        }

    if name == "lookup_pwd_sor_rate":
        desc = str(args.get("description", "")).strip()
        unit = str(args.get("unit", "")).strip()
        zone = str(args.get("zone") or getattr(AuditConfig, "DEFAULT_ZONE", "dhaka")).strip()
        match = MarketVerifierTool._match_pwd_sor(desc, unit=unit, zone=zone)
        if not match:
            return {"matched": False, "source": "NO_BENCHMARK", "message": "No compatible PWD SoR 2022 match found."}
        return {"matched": True, "source": "PWD_SOR_2022", "result": match}

    if name == "audit_sample_tender":
        requested = Path(str(args.get("sample") or "municipal_it_tender_2025.json")).name
        samples_root = AuditConfig.SAMPLES_DIR.resolve()
        sample_path = (samples_root / requested).resolve()
        if not sample_path.is_relative_to(samples_root) or not sample_path.exists():
            raise ValueError(f"Sample tender not found: {requested}")

        if sample_path.suffix.lower() == ".csv":
            items = ProcurementParserTool.parse_from_csv(sample_path)
            tender_data: Dict[str, Any] = {
                "tender_id": f"CSV-{sample_path.stem.upper()}",
                "title": f"Government Bill of Quantities ({sample_path.name})",
                "procuring_entity": "Municipal Public Works Department",
                "items": [it.model_dump() for it in items],
            }
        else:
            with open(sample_path, "r", encoding="utf-8") as f:
                tender_data = json.load(f)

        cur = str(args.get("currency") or "").strip().upper()
        if cur in ("BDT", "USD"):
            tender_data["currency"] = cur

        def _exec():
            orch = CivicAuditOrchestrator()
            dossier = orch.audit_tender(
                tender_id=tender_data.get("tender_id", "TND-SAMPLE"),
                title=tender_data.get("title", sample_path.name),
                procuring_entity=tender_data.get("procuring_entity", "Public Authority"),
                tender_source_data=tender_data,
            )
            return {
                "dossier": dossier.model_dump(),
                "markdown": DossierGeneratorTool.render_markdown(dossier),
            }

        return _run_with_mode(str(args.get("mode", "deterministic")), _exec)

    if name == "audit_tender_text":
        raw_text = str(args.get("raw_text", ""))
        if FileExtractor.is_scanned_pdf_marker(raw_text):
            raise ValueError("SCANNED_PDF_REQUIRES_OCR: Embedded text layer missing.")
        tender_data = {
            "tender_id": str(args.get("tender_id") or "MCP-TND-001"),
            "title": str(args.get("title") or "MCP Procurement Audit"),
            "procuring_entity": str(args.get("procuring_entity") or "Public Procurement Authority"),
            "raw_text": raw_text,
        }
        cur = str(args.get("currency") or "").strip().upper()
        if cur in ("BDT", "USD"):
            tender_data["currency"] = cur

        def _exec():
            orch = CivicAuditOrchestrator()
            dossier = orch.audit_tender(
                tender_id=tender_data["tender_id"],
                title=tender_data["title"],
                procuring_entity=tender_data["procuring_entity"],
                tender_source_data=tender_data,
            )
            return {
                "dossier": dossier.model_dump(),
                "markdown": DossierGeneratorTool.render_markdown(dossier),
            }

        return _run_with_mode(str(args.get("mode", "deterministic")), _exec)

    raise KeyError(f"Unknown tool: {name}")


def handle_request(message: Dict[str, Any]) -> Dict[str, Any] | None:
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    # Notifications have no id and expect no reply.
    if method == "notifications/initialized" or msg_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "civicaudit-ai", "version": AuditConfig.VERSION},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        try:
            payload = handle_tool_call(tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        except KeyError as ke:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": str(ke)},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> None:
    logger.info("CivicAudit AI MCP server listening on stdio (JSON-RPC 2.0).")
    while True:
        raw_line = sys.stdin.readline()
        if not raw_line:
            break
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue

        reply = handle_request(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
