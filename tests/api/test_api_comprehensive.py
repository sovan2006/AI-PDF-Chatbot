"""Comprehensive FastAPI REST API, OpenAPI schema, boundary, CORS, and error tests."""
from __future__ import annotations

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest

import documind_api as api


pytestmark = pytest.mark.api


class TestOpenAPIAndHealth:
    def test_openapi_discovers_all_expected_routes(self, isolated_api_client):
        client, *_ = isolated_api_client
        schema = client.get("/openapi.json").json()
        paths = schema["paths"]
        assert set(paths.keys()) == {
            "/api/health",
            "/api/ready",
            "/api/auth/verify",
            "/api/documents",
            "/api/knowledge-base/stats",
            "/api/documents/upload",
            "/api/documents/{key}/file",
            "/api/documents/{key}",
            "/api/chat",
        }
        assert "get" in paths["/api/health"]
        assert "get" in paths["/api/ready"]
        assert "get" in paths["/api/documents"]
        assert "delete" in paths["/api/documents/{key}"]
        assert "get" in paths["/api/knowledge-base/stats"]
        assert "post" in paths["/api/documents/upload"]
        assert "get" in paths["/api/documents/{key}/file"]
        assert "post" in paths["/api/chat"]

    def test_health_and_readiness_endpoints(self, isolated_api_client, monkeypatch):
        # BUG-016 fixed: /api/health stays fast liveness; /api/ready checks key & storage
        client, *_ = isolated_api_client
        assert client.get("/api/health").json() == {"status": "online"}
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        assert client.get("/api/ready").status_code == 503

    def test_security_headers_present_on_json_api(self, isolated_api_client):
        # BUG-024 fixed: X-Content-Type-Options, X-Frame-Options, Referrer-Policy, Permissions-Policy
        client, *_ = isolated_api_client
        hdrs = {k.lower(): v for k, v in client.get("/api/health").headers.items()}
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["x-frame-options"] == "DENY"
        assert hdrs["referrer-policy"] == "no-referrer"
        assert "permissions-policy" in hdrs

    def test_unknown_route_returns_404_json(self, isolated_api_client):
        client, *_ = isolated_api_client
        r = client.get("/api/nonexistent")
        assert r.status_code == 404
        assert r.headers["content-type"].startswith("application/json")


class TestZeroStateAndDocuments:
    def test_empty_documents_and_stats(self, isolated_api_client):
        client, *_ = isolated_api_client
        docs = client.get("/api/documents")
        assert docs.status_code == 200 and docs.json() == []
        stats = client.get("/api/knowledge-base/stats")
        assert stats.status_code == 200
        assert stats.json() == {"documents": 0, "chunks": 0, "embedding_model": "deterministic-qa-embed-384"}

    def test_chat_on_zero_documents_returns_409(self, isolated_api_client):
        client, *_ = isolated_api_client
        r = client.post("/api/chat", json={"question": "Hello?"})
        assert r.status_code == 409

    def test_delete_document_endpoint(self, isolated_api_client, pdf_paths):
        # BUG-023 fixed: DELETE /api/documents/{key} removes vectors + original file
        client, doc_svc, *_ = isolated_api_client
        assert client.delete("/api/documents/nonexistent").status_code == 404
        client.post("/api/documents/upload", files=[("files", ("rm.pdf", pdf_paths["valid_single_page.pdf"].read_bytes(), "application/pdf"))])
        doc_id = client.get("/api/documents").json()[0]["id"]
        d = client.delete(f"/api/documents/{doc_id}")
        assert d.status_code == 200 and d.json()["chunks_removed"] >= 1
        assert not (doc_svc.upload_directory / "rm.pdf").exists()
        assert client.get("/api/documents").json() == []


class TestUploadBoundaries:
    def test_batch_limits_0_1_10_11(self, isolated_api_client, pdf_paths):
        client, *_ = isolated_api_client
        data = pdf_paths["valid_single_page.pdf"].read_bytes()

        # 0 files (missing field)
        assert client.post("/api/documents/upload").status_code == 422
        # 11 files
        too_many = [("files", (f"f{i}.pdf", data, "application/pdf")) for i in range(11)]
        assert client.post("/api/documents/upload", files=too_many).status_code == 422
        # 1 file
        one = client.post("/api/documents/upload", files=[("files", ("one.pdf", data, "application/pdf"))])
        assert one.status_code == 200
        assert one.json()["results"][0]["status"] == "indexed"
        # 10 files (all duplicates of one.pdf, still exercises batch=10 boundary)
        ten = [("files", (f"d{i}.pdf", data, "application/pdf")) for i in range(10)]
        r10 = client.post("/api/documents/upload", files=ten)
        assert r10.status_code == 200
        assert len(r10.json()["results"]) == 10
        assert all(res["status"] == "duplicate" for res in r10.json()["results"])

    def test_file_size_boundary_over_25mib(self, isolated_api_client):
        client, *_ = isolated_api_client
        oversized = b"%PDF-1.7\n" + b"0" * (api.MAX_PDF - 8)  # MAX_PDF + 1 bytes
        assert len(oversized) == api.MAX_PDF + 1
        r = client.post("/api/documents/upload", files=[("files", ("huge.pdf", oversized, "application/pdf"))])
        assert r.status_code == 200
        assert r.json()["results"][0]["status"] == "failed"
        assert "25 MiB" in r.json()["results"][0]["message"]

    def test_filename_boundaries(self, isolated_api_client, pdf_paths):
        client, *_ = isolated_api_client
        data = pdf_paths["valid_single_page.pdf"].read_bytes()
        # 201 chars -> rejected
        r201 = client.post("/api/documents/upload", files=[("files", ("x" * 197 + ".pdf", data, "application/pdf"))])
        assert r201.json()["results"][0]["status"] == "failed"
        # control char in multipart filename (encoded %0A) rejected (BUG-008 fixed)
        rctl = client.post("/api/documents/upload", files=[("files", ("bad\nname.pdf", data, "application/pdf"))])
        assert rctl.json()["results"][0]["status"] == "failed"
        # non-pdf extension -> rejected
        rtxt = client.post("/api/documents/upload", files=[("files", ("notes.txt", data, "text/plain"))])
        assert rtxt.json()["results"][0]["status"] == "failed"
        # 200 chars exact -> accepted (use distinct PDF bytes so rctl's duplicate hash doesn't mask it)
        other_data = pdf_paths["research_transformer.pdf"].read_bytes()
        r200 = client.post("/api/documents/upload", files=[("files", ("y" * 196 + ".pdf", other_data, "application/pdf"))])
        assert r200.json()["results"][0]["status"] == "indexed"

    def test_same_filename_different_content_rejected_without_overwrite(self, isolated_api_client, pdf_paths):
        client, doc_svc, *_ = isolated_api_client
        b1 = pdf_paths["valid_single_page.pdf"].read_bytes()
        b2 = pdf_paths["research_transformer.pdf"].read_bytes()
        r1 = client.post("/api/documents/upload", files=[("files", ("same.pdf", b1, "application/pdf"))])
        assert r1.json()["results"][0]["status"] == "indexed"
        r2 = client.post("/api/documents/upload", files=[("files", ("same.pdf", b2, "application/pdf"))])
        assert r2.json()["results"][0]["status"] == "failed"
        assert "already in use" in r2.json()["results"][0]["message"]
        assert (doc_svc.upload_directory / "same.pdf").read_bytes() == b1

    def test_fake_mime_type_valid_pdf_accepted(self, isolated_api_client, pdf_paths):
        # API validates extension + %PDF- magic bytes, not Content-Type header
        client, *_ = isolated_api_client
        data = pdf_paths["valid_single_page.pdf"].read_bytes()
        r = client.post("/api/documents/upload", files=[("files", ("mime.pdf", data, "application/octet-stream"))])
        assert r.json()["results"][0]["status"] == "indexed"


class TestDocumentFileAndRanges:
    def test_get_head_download_range_and_nosniff(self, isolated_api_client, pdf_paths):
        client, *_ = isolated_api_client
        data = pdf_paths["research_transformer.pdf"].read_bytes()
        up = client.post("/api/documents/upload", files=[("files", ("tx.pdf", data, "application/pdf"))])
        assert up.json()["results"][0]["status"] == "indexed"
        doc_id = client.get("/api/documents").json()[0]["id"]

        head = client.head(f"/api/documents/{doc_id}/file")
        assert head.status_code == 200
        assert head.headers["content-type"] == "application/pdf"
        assert head.headers["x-content-type-options"] == "nosniff"
        assert head.headers["cache-control"] == "private, no-store"
        assert "inline" in head.headers["content-disposition"]

        dl = client.get(f"/api/documents/{doc_id}/file?download=true")
        assert dl.status_code == 200 and dl.content == data
        assert "attachment" in dl.headers["content-disposition"]

        rng = client.get(f"/api/documents/{doc_id}/file", headers={"Range": "bytes=0-15"})
        assert rng.status_code == 206 and rng.content == data[:16]
        assert rng.headers["content-range"].startswith("bytes 0-15/")

        bad_rng = client.get(f"/api/documents/{doc_id}/file", headers={"Range": f"bytes={len(data)+10}-{len(data)+20}"})
        assert bad_rng.status_code == 416

    def test_missing_original_file_marks_unavailable_and_404s(self, isolated_api_client, pdf_paths):
        client, doc_svc, *_ = isolated_api_client
        data = pdf_paths["valid_single_page.pdf"].read_bytes()
        client.post("/api/documents/upload", files=[("files", ("gone.pdf", data, "application/pdf"))])
        doc = client.get("/api/documents").json()[0]
        assert doc["file_available"] is True
        (doc_svc.upload_directory / "gone.pdf").unlink()
        doc_after = client.get("/api/documents").json()[0]
        assert doc_after["file_available"] is False
        assert doc_after["bytes"] is None
        assert client.get(f"/api/documents/{doc['id']}/file").status_code == 404


class TestChatValidationAndErrors:
    def test_chat_input_boundaries_and_malformed_json(self, isolated_api_client, pdf_paths):
        client, *_ = isolated_api_client
        client.post("/api/documents/upload", files=[("files", ("doc.pdf", pdf_paths["research_transformer.pdf"].read_bytes(), "application/pdf"))])

        # Malformed JSON
        r_bad = client.post("/api/chat", content=b"{not json", headers={"Content-Type": "application/json"})
        assert r_bad.status_code == 422
        # Missing question
        assert client.post("/api/chat", json={}).status_code == 422
        # Empty / whitespace
        assert client.post("/api/chat", json={"question": ""}).status_code == 422
        assert client.post("/api/chat", json={"question": "   \t\n  "}).status_code == 422
        # Max length boundary: 8000 ok, 8001 -> 422
        assert client.post("/api/chat", json={"question": "q" * 8000}).status_code == 200
        assert client.post("/api/chat", json={"question": "q" * 8001}).status_code == 422
        # top_k boundaries: 0 -> 422, 1 ok, 20 ok, 21 -> 422, string -> 422
        assert client.post("/api/chat", json={"question": "ok", "top_k": 0}).status_code == 422
        assert client.post("/api/chat", json={"question": "ok", "top_k": 1}).status_code == 200
        assert client.post("/api/chat", json={"question": "ok", "top_k": 20}).status_code == 200
        assert client.post("/api/chat", json={"question": "ok", "top_k": 21}).status_code == 422
        assert client.post("/api/chat", json={"question": "ok", "top_k": "five"}).status_code == 422
        # document_id max_length=64 boundary
        assert client.post("/api/chat", json={"question": "ok", "document_id": "a" * 65}).status_code == 422
        assert client.post("/api/chat", json={"question": "ok", "document_id": "a" * 64}).status_code == 404

    def test_chat_response_shape_and_citation_document_id(self, isolated_api_client, pdf_paths):
        client, *_ = isolated_api_client
        client.post("/api/documents/upload", files=[("files", ("t.pdf", pdf_paths["research_transformer.pdf"].read_bytes(), "application/pdf"))])
        doc_id = client.get("/api/documents").json()[0]["id"]
        r = client.post("/api/chat", json={"question": "What is d_model?", "top_k": 3, "document_id": doc_id})
        assert r.status_code == 200
        body = r.json()
        assert "answer" in body and "sources" in body and len(body["sources"]) >= 1
        src = body["sources"][0]
        assert src["document_id"] == doc_id
        assert src["file"] == "t.pdf"
        assert isinstance(src["page"], int) and src["page"] >= 1
        assert isinstance(src["chunk_index"], int)

    def test_chat_hides_internal_exception_details(self, isolated_api_client, pdf_paths):
        client, _, rag_svc, mock_llm = isolated_api_client
        client.post("/api/documents/upload", files=[("files", ("t.pdf", pdf_paths["research_transformer.pdf"].read_bytes(), "application/pdf"))])
        mock_llm.error = RuntimeError("SUPER_SECRET_KEY_VALUE_12345 stack trace")
        r = client.post("/api/chat", json={"question": "What is d_model?"})
        assert r.status_code == 503
        assert "SUPER_SECRET_KEY_VALUE" not in r.text
        assert "stack trace" not in r.text


class TestCORSAndConcurrency:
    def test_production_netlify_origin_blocked_by_default_cors(self, isolated_api_client):
        # Confirms BUG-001b: DOCUMIND_ORIGINS default excludes https://documind-ai-sovan.netlify.app
        client, *_ = isolated_api_client
        r = client.options("/api/documents", headers={
            "Origin": "https://documind-ai-sovan.netlify.app",
            "Access-Control-Request-Method": "GET",
        })
        assert "access-control-allow-origin" not in {k.lower() for k in r.headers.keys()}

    def test_localhost_origin_allowed_without_credentials(self, isolated_api_client):
        # BUG-021 / BUG-004: explicit origin allowed, allow_credentials=False
        client, *_ = isolated_api_client
        r = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
        assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"
        assert r.headers.get("access-control-allow-credentials") != "true"

    def test_documents_endpoint_not_blocked_during_slow_chat(self, isolated_api_client, pdf_paths):
        # BUG-011 fixed: store_lock is NOT held during slow external LLM generation
        client, _, rag_svc, mock_llm = isolated_api_client
        client.post("/api/documents/upload", files=[("files", ("t.pdf", pdf_paths["research_transformer.pdf"].read_bytes(), "application/pdf"))])

        def slow_llm(prompt, system_instruction=None):
            time.sleep(0.35)
            return "slow answer"

        with patch.object(mock_llm, "generate_response", side_effect=slow_llm):
            with ThreadPoolExecutor(max_workers=2) as ex:
                f_chat = ex.submit(lambda: client.post("/api/chat", json={"question": "Wait?"}))
                time.sleep(0.05)
                t0 = time.perf_counter()
                r_docs = client.get("/api/documents")
                blocked_ms = (time.perf_counter() - t0) * 1000
                r_chat = f_chat.result()
        assert r_chat.status_code == 200
        assert r_docs.status_code == 200
        assert blocked_ms < 150.0  # Proves GET /api/documents did NOT wait on chat's LLM call!
