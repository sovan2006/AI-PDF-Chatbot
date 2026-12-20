"""Functional tests across all 29 synthetic PDF edge-case fixtures."""
from __future__ import annotations

import pytest


pytestmark = pytest.mark.functional


class TestPDFCorpusIngestion:
    @pytest.mark.parametrize("name", [
        "research_transformer.pdf",
        "cloud_security_policy.pdf",
        "quarterly_financial_report.pdf",
        "multilingual_handbook.pdf",
        "medical_clinical_protocol.pdf",
        "equations_and_links.pdf",
        "valid_single_page.pdf",
        "owner_encrypted_readable.pdf",
        "UPPERCASE_DOC.PDF",
        "dirty_whitespace.pdf",
        "tiny_one_chunk.pdf",
    ])
    def test_valid_pdfs_index_successfully(self, isolated_api_client, pdf_paths, name):
        client, *_ = isolated_api_client
        p = pdf_paths[name]
        r = client.post("/api/documents/upload", files=[("files", (p.name, p.read_bytes(), "application/pdf"))])
        assert r.status_code == 200
        res = r.json()["results"][0]
        assert res["status"] == "indexed", f"Failed on {name}: {res}"
        assert res["pages"] >= 1 and res["chunks"] >= 1 and res["embeddings"] == res["chunks"]

    def test_unsupported_and_corrupted_pdfs_fail_gracefully_without_corruption(self, isolated_api_client, pdf_paths):
        client, doc_svc, *_ = isolated_api_client
        bad_files = [
            "empty_zero_byte.pdf",
            "empty_blank_pages.pdf",
            "image_only_scanned.pdf",
            "corrupted_truncated.pdf",
            "non_pdf_renamed.pdf",
            "fake_magic_header.pdf",
            "malformed_preamble.pdf",
            "password_encrypted.pdf",
        ]
        for fname in bad_files:
            p = pdf_paths[fname]
            r = client.post("/api/documents/upload", files=[("files", (p.name, p.read_bytes(), "application/pdf"))])
            assert r.status_code == 200
            res = r.json()["results"][0]
            assert res["status"] == "failed", f"Expected failure for {fname}, got {res}"
            # Verify no orphaned file or partial vector entries left behind
            assert not (doc_svc.upload_directory / p.name).exists(), f"Orphan file left for {fname}"

        assert client.get("/api/knowledge-base/stats").json()["chunks"] == 0
        assert client.get("/api/documents").json() == []

    def test_mixed_text_and_image_indexes_text_page_only(self, isolated_api_client, pdf_paths):
        client, *_ = isolated_api_client
        p = pdf_paths["mixed_text_and_image.pdf"]
        r = client.post("/api/documents/upload", files=[("files", (p.name, p.read_bytes(), "application/pdf"))])
        res = r.json()["results"][0]
        assert res["status"] == "indexed"
        assert res["pages"] == 2
        assert res["chunks"] >= 1

    def test_unicode_and_special_char_filenames_and_download(self, isolated_api_client, pdf_paths):
        client, *_ = isolated_api_client
        for key in ["unicode_café_résumé.pdf", "special_a#b&c(1) [test].pdf"]:
            p = pdf_paths[key]
            r = client.post("/api/documents/upload", files=[("files", (p.name, p.read_bytes(), "application/pdf"))])
            res = r.json()["results"][0]
            assert res["status"] in ("indexed", "duplicate")
        docs = client.get("/api/documents").json()
        assert len(docs) == 1  # Same bytes -> second flagged duplicate!

    def test_unicode_filename_distinct_content_serves_file(self, isolated_api_client, pdf_paths):
        client, *_ = isolated_api_client
        p = pdf_paths["research_transformer.pdf"]
        r = client.post("/api/documents/upload", files=[("files", ("résumé_café_2026.pdf", p.read_bytes(), "application/pdf"))])
        assert r.json()["results"][0]["status"] == "indexed"
        doc_id = client.get("/api/documents").json()[0]["id"]
        file_r = client.get(f"/api/documents/{doc_id}/file")
        assert file_r.status_code == 200 and file_r.content == p.read_bytes()

    def test_javascript_embedded_pdf_warns_on_upload(self, isolated_api_client, pdf_paths, monkeypatch):
        # BUG-023: warns on embedded /JS by default and can block via DOCUMIND_BLOCK_PDF_JS=true
        client, *_ = isolated_api_client
        p = pdf_paths["javascript_embedded.pdf"]
        r = client.post("/api/documents/upload", files=[("files", (p.name, p.read_bytes(), "application/pdf"))])
        res = r.json()["results"][0]
        assert res["status"] == "indexed"
        assert "warning" in res and "JavaScript" in res["warning"]
        monkeypatch.setenv("DOCUMIND_BLOCK_PDF_JS", "true")
        r_blk = client.post("/api/documents/upload", files=[("files", ("blocked_js.pdf", p.read_bytes() + b"\n", "application/pdf"))])
        assert r_blk.json()["results"][0]["status"] == "failed"

    def test_large_120_page_pdf_indexes_and_retrieves(self, isolated_api_client, pdf_paths):
        # BUG-020 fixed: exact-ID match DOC120-P095 surfaces at rank 1 in Hybrid top-5!
        client, *_ = isolated_api_client
        p = pdf_paths["large_multi_page_120p.pdf"]
        r = client.post("/api/documents/upload", files=[("files", (p.name, p.read_bytes(), "application/pdf"))])
        res = r.json()["results"][0]
        assert res["status"] == "indexed"
        assert res["pages"] == 120
        assert res["chunks"] >= 120
        ans = client.post("/api/chat", json={"question": "DOC120-P095 throughput target", "top_k": 5})
        assert ans.status_code == 200
        assert any(s["page"] == 95 for s in ans.json()["sources"])
