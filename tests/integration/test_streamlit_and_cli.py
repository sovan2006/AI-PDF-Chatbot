"""Integration tests for index_documents.py CLI pipeline and Streamlit app.py."""
from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

import documind_api as api
import index_documents as cli


pytestmark = pytest.mark.integration


def test_cli_index_documents_sets_file_hash_and_total_pages(tmp_dirs, det_embedder, pdf_paths):
    # BUG-014 fixed: index_documents.py attaches SHA-256 file_hash & total_pages metadata
    uploads, vectorstore = tmp_dirs
    src_pdf = pdf_paths["research_transformer.pdf"]
    shutil.copy2(src_pdf, uploads / src_pdf.name)

    with patch.object(cli, "UPLOAD_DIRECTORY", str(uploads)), \
         patch.object(cli, "VECTORSTORE_DIRECTORY", str(vectorstore)), \
         patch.object(cli, "EmbeddingManager", return_value=det_embedder):
        cli.index_documents()

    from rag.vector_store import VectorStoreManager
    vs = VectorStoreManager(persist_directory=str(vectorstore))
    assert vs.get_collection_count() >= 1
    meta = vs.collection.get(include=["metadatas"])["metadatas"][0]
    assert isinstance(meta.get("file_hash"), str) and len(meta["file_hash"]) == 64
    assert meta.get("total_pages") == 6
    # Because file_hash is present, api.original() resolves safely across moved dirs/hosts!
    row = {"source": "/other-host/uploads/" + src_pdf.name, "hash": meta["file_hash"]}
    from types import SimpleNamespace
    fake_docs = SimpleNamespace(upload_directory=uploads)
    with patch.object(api, "services", SimpleNamespace(documents=fake_docs)):
        resolved = api.original(row)
        assert resolved is not None and resolved.name == src_pdf.name


def test_cli_index_documents_empty_upload_dir(tmp_dirs, capsys):
    uploads, vectorstore = tmp_dirs
    with patch.object(cli, "UPLOAD_DIRECTORY", str(uploads)), \
         patch.object(cli, "VECTORSTORE_DIRECTORY", str(vectorstore)):
        cli.index_documents()
    out = capsys.readouterr().out
    assert "No PDF files found" in out


def test_streamlit_app_headless_missing_key_shows_error(monkeypatch):
    # Streamlit AppTest smoke test with no GOOGLE_API_KEY
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    from streamlit.testing.v1 import AppTest
    from unittest.mock import patch as mock_patch
    from conftest import DeterministicEmbeddingManager

    with mock_patch("services.document_service.EmbeddingManager", return_value=DeterministicEmbeddingManager()):
        at = AppTest.from_file(str(Path(__file__).resolve().parent.parent.parent / "app.py"), default_timeout=20)
        at.run()
    assert len(at.error) >= 1
    assert "GOOGLE_API_KEY" in at.error[0].value
