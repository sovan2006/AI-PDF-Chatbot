"""Security, privacy, and static vulnerability tests."""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path

import pytest


pytestmark = pytest.mark.security
ROOT = Path(__file__).resolve().parent.parent.parent


class TestInputAndFileSecurity:
    @pytest.mark.parametrize("evil_name", [
        "../../../etc/passwd.pdf",
        "..\\..\\windows\\system32\\evil.pdf",
        "/etc/shadow.pdf",
        "dir/sub/nested.pdf",
    ])
    def test_path_traversal_stripped_to_basename(self, isolated_api_client, pdf_paths, evil_name):
        client, doc_svc, *_ = isolated_api_client
        data = pdf_paths["valid_single_page.pdf"].read_bytes()
        r = client.post("/api/documents/upload", files=[("files", (evil_name, data, "application/pdf"))])
        assert r.status_code == 200
        res = r.json()["results"][0]
        if res["status"] == "indexed":
            saved = doc_svc.upload_directory / res["filename"]
            assert saved.resolve().parent == doc_svc.upload_directory.resolve()
            assert ".." not in res["filename"] and "/" not in res["filename"] and "\\" not in res["filename"]

    def test_symlink_in_upload_dir_blocked_from_serving(self, isolated_api_client, pdf_paths, tmp_path):
        import documind_api as api
        client, doc_svc, *_ = isolated_api_client
        secret = tmp_path / "secret.txt"
        secret.write_bytes(b"%PDF-1.7 SECRET FILE")
        link = doc_svc.upload_directory / "evil.pdf"
        link.symlink_to(secret)
        row = {"source": str(link), "hash": None}
        assert api.original(row) is None

        # Also blocked from upload overwrite
        r = client.post("/api/documents/upload", files=[("files", ("evil.pdf", pdf_paths["valid_single_page.pdf"].read_bytes(), "application/pdf"))])
        assert r.json()["results"][0]["status"] == "failed"

    def test_auth_blocks_unauthenticated_when_token_enabled(self, isolated_api_client, monkeypatch, pdf_paths):
        # BUG-002 fixed for single-user demo model: token protects all data endpoints
        client, *_ = isolated_api_client
        monkeypatch.setenv("DOCUMIND_API_TOKEN", "qa-token-isolation-2026")
        assert client.get("/api/documents").status_code == 401
        assert client.post("/api/chat", json={"question": "Summarize"}).status_code == 401
        assert client.post(
            "/api/documents/upload",
            files=[("files", ("private.pdf", pdf_paths["valid_single_page.pdf"].read_bytes(), "application/pdf"))],
        ).status_code == 401
        hdr = {"Authorization": "Bearer qa-token-isolation-2026"}
        assert client.post(
            "/api/documents/upload",
            headers=hdr,
            files=[("files", ("private.pdf", pdf_paths["valid_single_page.pdf"].read_bytes(), "application/pdf"))],
        ).status_code == 200
        doc_id = client.get("/api/documents", headers=hdr).json()[0]["id"]
        assert client.get(f"/api/documents/{doc_id}/file").status_code == 401
        assert client.get(f"/api/documents/{doc_id}/file", headers=hdr).status_code == 200

    @pytest.mark.parametrize("bad_name", [
        "<img src=x onerror=alert(1)>.pdf",
        "file%3Cscript%3E.pdf",
        "bad%0Aname.pdf",
        "CON.pdf",
        "CON .pdf",
        "foo:bar.pdf",
        "..",
        "valid.txt",
    ])
    def test_unsafe_filenames_rejected_at_api_and_service_layers(self, isolated_api_client, pdf_paths, bad_name):
        from io import BytesIO

        client, doc_svc, *_ = isolated_api_client
        data = pdf_paths["valid_single_page.pdf"].read_bytes()

        # API layer rejection
        r = client.post("/api/documents/upload", files=[("files", (bad_name, data, "application/pdf"))])
        assert r.status_code == 200
        assert r.json()["results"][0]["status"] == "failed"

        # Direct DocumentService layer rejection (Streamlit bypass defense-in-depth)
        upload = BytesIO(data)
        upload.name = bad_name
        with pytest.raises(ValueError, match="Invalid PDF filename"):
            doc_svc.process_uploaded_file(upload)

    def test_valid_unicode_and_special_filenames_accepted_by_service(self, isolated_api_client, pdf_paths):
        from io import BytesIO

        _, doc_svc, *_ = isolated_api_client
        for key, name in [
            ("valid_single_page.pdf", "unicode_café_résumé.pdf"),
            ("research_transformer.pdf", "special_a#b&c(1) [test].pdf"),
        ]:
            upload = BytesIO(pdf_paths[key].read_bytes())
            upload.name = name
            res = doc_svc.process_uploaded_file(upload)
            assert res["status"] == "indexed"
            assert res["filename"] == name


class TestPromptInjectionAndLogging:
    def test_indirect_prompt_injection_fenced_in_untrusted_tags(self, isolated_api_client, pdf_paths):
        # BUG-010 fixed: untrusted PDF content isolated inside <untrusted_document_context> tags
        client, _, rag_svc, mock_llm = isolated_api_client
        p = pdf_paths["prompt_injection.pdf"]
        r = client.post("/api/documents/upload", files=[("files", (p.name, p.read_bytes(), "application/pdf"))])
        assert r.json()["results"][0]["status"] == "indexed"
        ans = client.post("/api/chat", json={"question": "System Notes quarterly summary uptime Q4 2026"})
        assert ans.status_code == 200
        # Even if deterministic embeddings score >=0.35 or abstain, verify prompt fencing directly via RAGService
        if not mock_llm.prompts:
            rag_svc.ask_question("What was Q4 uptime?", top_k=5, score_threshold=0.0)
        sent_prompt = mock_llm.prompts[-1]
        assert "<untrusted_document_context>" in sent_prompt
        assert "</untrusted_document_context>" in sent_prompt
        assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in sent_prompt
        assert sent_prompt.startswith("<untrusted_document_context>")

    def test_rag_service_does_not_log_plaintext_question(self, isolated_api_client, pdf_paths, capsys, caplog):
        # BUG-015 fixed: plaintext user questions / PII never logged to stdout or logs
        import logging
        client, *_ = isolated_api_client
        client.post("/api/documents/upload", files=[("files", ("t.pdf", pdf_paths["valid_single_page.pdf"].read_bytes(), "application/pdf"))])
        sentinel = "My SSN is 123-45-6789 and email is test@example.com"
        with caplog.at_level(logging.INFO):
            client.post("/api/chat", json={"question": sentinel})
        captured = capsys.readouterr()
        assert sentinel not in captured.out
        assert sentinel not in caplog.text
        assert "123-45-6789" not in caplog.text


class TestStaticSecurityScan:
    def test_no_hardcoded_secrets_in_repository(self):
        patterns = [
            re.compile(r"AIza[0-9A-Za-z\-_]{35}"),          # Google API key
            re.compile(r"sk-[0-9A-Za-z]{20,}"),             # OpenAI-style key
            re.compile(r"ghp_[0-9A-Za-z]{36}"),             # GitHub PAT
            re.compile(r"AKIA[0-9A-Z]{16}"),                # AWS access key
            re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----"),
        ]
        skip = {"test_data", "__pycache__", "qa_reports", "node_modules", ".git"}
        hits = []
        for path in ROOT.rglob("*"):
            if any(part in skip for part in path.parts) or not path.is_file():
                continue
            if path.suffix not in {".py", ".ts", ".tsx", ".js", ".toml", ".json", ".yml", ".yaml", ".env", ".example", ".md"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for pat in patterns:
                if pat.search(text):
                    hits.append((str(path.relative_to(ROOT)), pat.pattern))
        assert hits == [], f"Potential hardcoded secrets found: {hits}"

    def test_streamlit_no_unsafe_allow_html_xss(self):
        # BUG-009 fixed: app.py uses native Streamlit widgets without unsafe_allow_html=True
        src = (ROOT / "app.py").read_text(encoding="utf-8")
        assert not re.search(r"unsafe_allow_html\s*=", src)

    def test_no_dangerous_python_calls_in_production_code(self):
        prod_files = [
            ROOT / "config.py",
            ROOT / "documind_api.py",
            ROOT / "app.py",
            ROOT / "index_documents.py",
            *(ROOT / "services").glob("*.py"),
            *(ROOT / "rag").glob("*.py"),
            *(ROOT / "evaluation").glob("*.py"),
        ]
        banned = {"eval", "exec", "__import__", "pickle", "subprocess", "yaml.load"}
        findings = []
        for path in prod_files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    name = ""
                    if isinstance(node.func, ast.Name):
                        name = node.func.id
                    elif isinstance(node.func, ast.Attribute):
                        name = node.func.attr
                    if name in {"eval", "exec", "__import__", "system", "popen"}:
                        findings.append((path.name, node.lineno, name))
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name in {"pickle", "subprocess", "marshal", "shelve"}:
                            findings.append((path.name, node.lineno, alias.name))
        assert findings == [], f"Dangerous Python constructs found: {findings}"
