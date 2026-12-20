"""Database and ChromaDB vector store tests using real PersistentClient."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest
from langchain_core.documents import Document

from rag.vector_store import VectorStoreManager
from services.document_service import DocumentService


pytestmark = pytest.mark.database


class TestVectorStoreOperations:
    def test_insert_retrieve_metadata_and_persistence(self, tmp_path, det_embedder):
        vs_dir = tmp_path / "vs"
        vs = VectorStoreManager(persist_directory=str(vs_dir))
        docs = [
            Document(page_content="Transformer uses self-attention.", metadata={"source": "/tmp/a.pdf", "page": 0, "chunk_index": 0, "file_hash": "h1", "total_pages": 2}),
            Document(page_content="AES-256-GCM encrypts data at rest.", metadata={"source": "/tmp/b.pdf", "page": 1, "chunk_index": 0, "file_hash": "h2", "total_pages": 5}),
        ]
        embs = det_embedder.generate_embeddings([d.page_content for d in docs])
        vs.add_documents(docs, embs)
        assert vs.get_collection_count() == 2

        q = det_embedder.generate_query_embedding("self-attention")
        hits = vs.search(q, top_k=2)
        assert hits[0]["metadata"]["source"] == "/tmp/a.pdf"
        assert hits[0]["metadata"]["page"] == 0
        assert hits[0]["metadata"]["file_hash"] == "h1"
        assert 0.0 <= hits[0]["distance"] <= 2.0
        assert hits[0]["similarity_score"] == pytest.approx(1.0 - hits[0]["distance"])

        # Restart persistence check
        vs2 = VectorStoreManager(persist_directory=str(vs_dir))
        assert vs2.get_collection_count() == 2
        assert vs2.get_document_sources() == ["/tmp/a.pdf", "/tmp/b.pdf"]

    def test_upsert_idempotency_and_duplicate_chunk_ids(self, tmp_path, det_embedder):
        vs = VectorStoreManager(persist_directory=str(tmp_path / "vs"))
        doc = Document(page_content="Repeated text", metadata={"source": "/tmp/a.pdf", "page": 0, "chunk_index": 0})
        emb = det_embedder.generate_embeddings([doc.page_content])
        vs.add_documents([doc], emb)
        vs.add_documents([doc], emb)
        assert vs.get_collection_count() == 1

    def test_validation_errors(self, tmp_path, det_embedder):
        vs = VectorStoreManager(persist_directory=str(tmp_path / "vs"))
        doc = Document(page_content="x", metadata={})
        emb = det_embedder.generate_embeddings(["x"])
        with pytest.raises(ValueError):
            vs.add_documents(None, emb)
        with pytest.raises(ValueError):
            vs.add_documents([doc], None)
        with pytest.raises(ValueError):
            vs.add_documents([], [])
        with pytest.raises(ValueError):
            vs.add_documents([doc, doc], emb)
        with pytest.raises(ValueError):
            vs.search(None)
        assert vs.search(emb[0], top_k=5) == []
        # Empty metadata={} now fails fast with explicit ValueError (BUG-017 fixed)
        with pytest.raises(ValueError, match="non-empty metadata"):
            vs.add_documents([doc], emb)
        valid_doc = Document(page_content="x", metadata={"source": "/d/x.pdf"})
        vs.add_documents([valid_doc], emb)
        with pytest.raises(ValueError):
            vs.search(emb[0], top_k=0)

    def test_source_filter(self, tmp_path, det_embedder):
        vs = VectorStoreManager(persist_directory=str(tmp_path / "vs"))
        docs = [
            Document(page_content="Alpha token", metadata={"source": "/d/one.pdf", "page": 0, "chunk_index": 0}),
            Document(page_content="Alpha token", metadata={"source": "/d/two.pdf", "page": 0, "chunk_index": 0}),
        ]
        vs.add_documents(docs, det_embedder.generate_embeddings([d.page_content for d in docs]))
        res = vs.search(det_embedder.generate_query_embedding("Alpha"), top_k=5, source_filter="/d/two.pdf")
        assert len(res) == 1
        assert res[0]["metadata"]["source"] == "/d/two.pdf"

    def test_document_options_disambiguates_filename_collision(self, tmp_path, det_embedder):
        # BUG-018 fixed: basename collision is disambiguated with short hash suffix
        vs = VectorStoreManager(persist_directory=str(tmp_path / "vs"))
        docs = [
            Document(page_content="One", metadata={"source": "/dir1/report.pdf", "page": 0, "chunk_index": 0}),
            Document(page_content="Two", metadata={"source": "/dir2/report.pdf", "page": 0, "chunk_index": 0}),
        ]
        vs.add_documents(docs, det_embedder.generate_embeddings([d.page_content for d in docs]))
        options = vs.get_document_options()
        assert len(vs.get_document_sources()) == 2
        assert len(options) == 2
        assert set(options.values()) == {"/dir1/report.pdf", "/dir2/report.pdf"}

    def test_existing_l2_collection_metadata_not_migrated(self, tmp_path):
        # Documents BUG-014: get_or_create_collection keeps existing metric (L2) if pre-created
        import chromadb
        vs_dir = tmp_path / "vs_l2"
        client = chromadb.PersistentClient(path=str(vs_dir))
        col = client.create_collection(name="pdf_documents")  # defaults to L2
        assert col.metadata is None or col.metadata.get("hnsw:space") != "cosine"
        vs = VectorStoreManager(persist_directory=str(vs_dir))
        assert vs.collection.metadata is None or vs.collection.metadata.get("hnsw:space") != "cosine"

    def test_corrupted_sqlite_file_fails_cleanly(self, tmp_path):
        vs_dir = tmp_path / "vs_corrupt"
        vs_dir.mkdir()
        (vs_dir / "chroma.sqlite3").write_bytes(b"NOT A VALID SQLITE DATABASE" * 100)
        with pytest.raises(RuntimeError, match="Failed to initialize vector store"):
            VectorStoreManager(persist_directory=str(vs_dir))

    def test_large_batch_upsert_uses_max_batch_size(self, tmp_path, det_embedder):
        # BUG-017 fixed: add_documents slices upserts by client.get_max_batch_size()
        vs = VectorStoreManager(persist_directory=str(tmp_path / "vs_big"))
        docs = [Document(page_content=f"chunk {i}", metadata={"source": "/d/big.pdf", "page": i // 5, "chunk_index": i}) for i in range(200)]
        embs = det_embedder.generate_embeddings([d.page_content for d in docs])
        with patch.object(vs.client, "get_max_batch_size", return_value=64):
            vs.add_documents(docs, embs)
        assert vs.get_collection_count() == 200
        import inspect
        assert "get_max_batch_size" in inspect.getsource(vs.add_documents)

    def test_concurrent_reads_and_writes(self, tmp_path, det_embedder):
        vs = VectorStoreManager(persist_directory=str(tmp_path / "vs_conc"))
        lock = threading.Lock()
        docs_init = [Document(page_content="seed document", metadata={"source": "/d/seed.pdf", "page": 0, "chunk_index": 0})]
        vs.add_documents(docs_init, det_embedder.generate_embeddings(["seed document"]))
        q = det_embedder.generate_query_embedding("seed")

        def worker(i):
            if i % 3 == 0:
                d = Document(page_content=f"parallel doc {i}", metadata={"source": f"/d/p{i}.pdf", "page": 0, "chunk_index": i})
                e = det_embedder.generate_embeddings([d.page_content])
                with lock:
                    vs.add_documents([d], e)
                return "w"
            return len(vs.search(q, top_k=3))

        with ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(worker, range(24)))
        assert results.count("w") == 8
        assert vs.get_collection_count() == 9

    def test_document_service_dedup_and_collision_before_write(self, tmp_dirs, det_embedder, pdf_paths):
        # BUG-005 fixed: duplicate & collision checks run BEFORE writing; zero overwrites & zero orphans
        uploads, vectorstore = tmp_dirs
        with patch("services.document_service.EmbeddingManager", return_value=det_embedder):
            svc = DocumentService(str(uploads), str(vectorstore))

        class MemFile:
            def __init__(self, name, data):
                self.name = name
                self._data = data
            def getvalue(self):
                return self._data

        orig = pdf_paths["valid_single_page.pdf"].read_bytes()
        other = pdf_paths["research_transformer.pdf"].read_bytes()
        r1 = svc.process_uploaded_file(MemFile("shared.pdf", orig))
        assert r1["status"] == "indexed"
        saved = uploads / "shared.pdf"
        assert saved.read_bytes() == orig

        # Different content, SAME filename -> FileExistsError, original preserved!
        with pytest.raises(FileExistsError):
            svc.process_uploaded_file(MemFile("shared.pdf", other))
        assert saved.read_bytes() == orig

        # Duplicate content, NEW filename -> duplicate status, NO orphan file created!
        r3 = svc.process_uploaded_file(MemFile("orphan_copy.pdf", orig))
        assert r3["status"] == "duplicate"
        assert not (uploads / "orphan_copy.pdf").exists()

    def test_partial_write_failure_rolls_back_staged_file(self, tmp_dirs, det_embedder, pdf_paths):
        # BUG-005 fixed: temp staged file removed cleanly on failure
        uploads, vectorstore = tmp_dirs
        with patch("services.document_service.EmbeddingManager", return_value=det_embedder):
            svc = DocumentService(str(uploads), str(vectorstore))

        class MemFile:
            def __init__(self, name, data):
                self.name = name
                self._data = data
            def getvalue(self):
                return self._data

        data = pdf_paths["valid_single_page.pdf"].read_bytes()
        with patch.object(svc.vector_store, "add_documents", side_effect=RuntimeError("disk full")):
            with pytest.raises(RuntimeError, match="disk full"):
                svc.process_uploaded_file(MemFile("partial.pdf", data))
        assert not (uploads / "partial.pdf").exists()
        assert list(uploads.glob(".staging_*")) == []
        assert svc.vector_store.get_collection_count() == 0
