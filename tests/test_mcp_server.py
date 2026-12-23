import base64
import json
import os
import pytest
from fastapi.testclient import TestClient

import mcp_server
import web_server
from config import AuditConfig
from core.llm_client import LLMClient
from core.tools.file_extractor import FileExtractor


def test_mcp_protocol_lifecycle_and_tools():
    init = mcp_server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init is not None
    assert init["result"]["serverInfo"]["name"] == "civicaudit-ai"
    assert init["result"]["protocolVersion"] == mcp_server.PROTOCOL_VERSION

    assert mcp_server.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert mcp_server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}

    tools_resp = mcp_server.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert {
        "list_sample_tenders",
        "check_boq_item_math",
        "lookup_pwd_sor_rate",
        "audit_sample_tender",
        "audit_tender_text",
    }.issubset(tool_names)

    samples_resp = mcp_server.handle_request(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_sample_tenders", "arguments": {}}}
    )
    assert samples_resp["result"]["isError"] is False
    samples_payload = json.loads(samples_resp["result"]["content"][0]["text"])
    assert "municipal_it_tender_2025.json" in samples_payload["samples"]

    math_resp = mcp_server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "check_boq_item_math",
                "arguments": {
                    "name": "Optical Mouse",
                    "unit": "pcs",
                    "quantity": 10,
                    "quoted_unit_price": 500,
                    "quoted_total_price": 9999,
                },
            },
        }
    )
    math_payload = json.loads(math_resp["result"]["content"][0]["text"])
    assert math_payload["arithmetic_ok"] is False

    sor_resp = mcp_server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "lookup_pwd_sor_rate",
                "arguments": {"description": "Mass concrete 1:2:4 in foundation", "unit": "cum", "zone": "dhaka"},
            },
        }
    )
    sor_payload = json.loads(sor_resp["result"]["content"][0]["text"])
    assert sor_payload["matched"] is True

    # Unknown method returns -32601
    unknown = mcp_server.handle_request({"jsonrpc": "2.0", "id": 7, "method": "does/not_exist"})
    assert unknown["error"]["code"] == -32601


def test_mcp_audit_text_and_path_traversal_and_scanned_guard(monkeypatch):
    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: False))

    csv_text = "Item Description,Unit,Quantity,Unit Rate,Total Amount\nMass concrete 1:2:4 in foundation,cum,10,7500,75000\n"
    audit_resp = mcp_server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "audit_tender_text",
                "arguments": {"raw_text": csv_text, "currency": "BDT", "mode": "deterministic"},
            },
        }
    )
    assert audit_resp["result"]["isError"] is False
    data = json.loads(audit_resp["result"]["content"][0]["text"])
    assert data["dossier"]["currency"] == "BDT"
    assert len(data["dossier"]["findings"]) == 1

    # Path traversal blocked cleanly
    trav = mcp_server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "audit_sample_tender", "arguments": {"sample": "../../.env"}},
        }
    )
    assert trav["result"]["isError"] is True

    # Scanned PDF marker rejected cleanly
    scanned = mcp_server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {"name": "audit_tender_text", "arguments": {"raw_text": FileExtractor.SCANNED_PDF_SENTINEL}},
        }
    )
    assert scanned["result"]["isError"] is True
    assert "SCANNED_PDF_REQUIRES_OCR" in scanned["result"]["content"][0]["text"]


def test_scanned_pdf_detection_and_upload_422():
    scanned_pdf = (
        b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n"
        b"4 0 obj << /Length 26 >> stream\nq 100 0 0 100 0 0 cm /Im0 Do Q\nendstream endobj\n"
    )
    extracted = FileExtractor.extract_text_from_pdf(scanned_pdf)
    assert extracted == FileExtractor.SCANNED_PDF_SENTINEL
    assert FileExtractor.is_scanned_pdf_marker(extracted) is True

    client = TestClient(web_server.app)
    res = client.post(
        "/api/upload_tender",
        json={
            "filename": "scan.pdf",
            "file_base64": base64.b64encode(scanned_pdf).decode("utf-8"),
            "tender_id": "SCAN-1",
        },
    )
    assert res.status_code == 422
    assert "SCANNED_PDF_REQUIRES_OCR" in res.json()["error"]


def test_security_prod_fail_closed_api_token_and_rate_limit(monkeypatch):
    web_server._reset_rate_limiter_for_tests()
    client = TestClient(web_server.app)

    # 1. Fail-closed /api/save_settings in production when ADMIN_API_SECRET is missing
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("ADMIN_API_SECRET", raising=False)
    res_prod = client.post("/api/save_settings", json={"council_mode": "deterministic"})
    assert res_prod.status_code == 403

    # 2. Optional API_ACCESS_TOKEN guards compute endpoints
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("API_ACCESS_TOKEN", "secret-token-123")
    res_no_tok = client.post("/api/test_ai")
    assert res_no_tok.status_code == 401

    monkeypatch.setattr(LLMClient, "complete", staticmethod(lambda *a, **kw: "Audit Brain Online"))
    res_ok_tok = client.post("/api/test_ai", headers={"Authorization": "Bearer secret-token-123"})
    assert res_ok_tok.status_code == 200

    # 3. Rate limit returns 429 once limit exceeded
    web_server._reset_rate_limiter_for_tests()
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    assert client.post("/api/test_ai", headers={"X-API-Key": "secret-token-123"}).status_code == 200
    assert client.post("/api/test_ai", headers={"X-API-Key": "secret-token-123"}).status_code == 200
    res_429 = client.post("/api/test_ai", headers={"X-API-Key": "secret-token-123"})
    assert res_429.status_code == 429
    assert "Retry-After" in res_429.headers
    web_server._reset_rate_limiter_for_tests()


def test_parse_messy_tender_text_chunks_and_extraction_model_override(monkeypatch):
    calls = []

    def fake_complete(prompt, system_instruction="", **kwargs):
        calls.append((len(prompt), kwargs.get("model_override")))
        idx = len(calls)
        return json.dumps([
            {
                "item_id": f"IT-{idx:03d}",
                "name": f"Chunk Item {idx}",
                "unit": "pcs",
                "quantity": 1,
                "quoted_unit_price": 100.0 * idx,
                "quoted_total_price": 100.0 * idx,
            }
        ])

    monkeypatch.setattr(AuditConfig, "EXTRACTION_MODEL", "llama-3.1-8b-instant")
    monkeypatch.setattr(LLMClient, "is_available", staticmethod(lambda: True))
    monkeypatch.setattr(LLMClient, "complete", staticmethod(fake_complete))

    # Build > 7,500 chars so chunking triggers 2 LLM calls using EXTRACTION_MODEL
    long_text = "\n".join(f"Line {i}: Supply of equipment item specification details." for i in range(160))
    assert len(long_text) > 7500
    parsed = LLMClient.parse_messy_tender_text(long_text)
    assert parsed is not None
    assert len(calls) >= 2
    assert all(m == "llama-3.1-8b-instant" for _, m in calls)
    assert len(parsed) == len(calls)
