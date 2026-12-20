"""Unit tests for Dense, BM25, Hybrid retrievers, RAGGenerator, and RAGService."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langchain_core.documents import Document

from rag.bm25_retriever import BM25Retriever
from rag.context_builder import ContextBuilder
from rag.hybrid_retriever import HybridRetriever
from rag.prompt_template import RAGPromptTemplate
from rag.rag_generator import RAGGenerator
from rag.retriever import RAGRetriever
from rag.vector_store import VectorStoreManager
from services.rag_service import RAGService
from conftest import DeterministicEmbeddingManager, MockLLMManager


pytestmark = pytest.mark.unit


def _populated_store(tmp_path, embedder, texts_and_meta):
    store = VectorStoreManager(persist_directory=str(tmp_path / "vs"))
    docs = [Document(page_content=t, metadata=m) for t, m in texts_and_meta]
    embs = embedder.generate_embeddings([d.page_content for d in docs])
    store.add_documents(docs, embs)
    return store


class TestBM25Retriever:
    def test_init_requires_store(self):
        with pytest.raises(ValueError):
            BM25Retriever(None)

    def test_tokenizer_behavior_multilingual(self):
        # BUG-007 fixed: Unicode, accented Latin, Bengali, Hindi, and Japanese bigrams supported
        assert BM25Retriever._tokenize("Hello, WORLD! d_model=512") == ["hello", "world", "d_model", "512"]
        assert BM25Retriever._tokenize(None) == []
        assert BM25Retriever._tokenize("self-attention") == ["self", "attention"]
        lat = BM25Retriever._tokenize("Résumé naïve Überprüfung Größe")
        assert "résumé" in lat and "resume" in lat
        assert "naïve" in lat and "naive" in lat
        assert "überprüfung" in lat and "uberprufung" in lat
        assert "größe" in lat and "grosse" in lat
        ja = BM25Retriever._tokenize("人工知能")
        assert "人工" in ja and "知能" in ja
        bn = BM25Retriever._tokenize("কৃত্রিম বুদ্ধিমত্তা")
        assert len(bn) == 2
        hi = BM25Retriever._tokenize("कृत्रिम बुद्धिमत्ता")
        assert len(hi) == 2

    def test_retrieve_empty_store_and_validation(self, tmp_path):
        store = VectorStoreManager(persist_directory=str(tmp_path / "vs"))
        bm25 = BM25Retriever(store)
        assert bm25.retrieve("query", top_k=3) == []
        with pytest.raises(TypeError):
            bm25.retrieve(123)
        with pytest.raises(ValueError):
            bm25.retrieve("   ")
        with pytest.raises(ValueError):
            bm25.retrieve("ok", top_k=0)

    def test_retrieve_ranks_exact_keyword_match_and_filters(self, tmp_path, det_embedder):
        store = _populated_store(tmp_path, det_embedder, [
            ("Error code ERR_CHROMA_4091 indicates batch overflow.", {"source": "/d/a.pdf", "page": 0, "chunk_index": 0}),
            ("Quarterly revenue grew 25 percent in FY2026.", {"source": "/d/b.pdf", "page": 0, "chunk_index": 1}),
            ("Residual connections use LayerNorm around each sublayer.", {"source": "/d/c.pdf", "page": 1, "chunk_index": 2}),
        ])
        bm25 = BM25Retriever(store)
        res = bm25.retrieve("ERR_CHROMA_4091", top_k=2)
        assert len(res) == 1
        assert res[0]["metadata"]["source"] == "/d/a.pdf"
        assert res[0]["bm25_score"] > 0

        filtered = bm25.retrieve("revenue", top_k=5, document_filter="/d/a.pdf")
        assert filtered == []

    def test_single_chunk_corpus_bm25_fallback_returns_match(self, tmp_path, det_embedder):
        # Single-doc BM25Okapi negative/zero IDF edge case now returns match via overlap fallback
        store = _populated_store(tmp_path, det_embedder, [
            ("alpha beta gamma delta epsilon", {"source": "/d/one.pdf", "page": 0, "chunk_index": 0}),
        ])
        bm25 = BM25Retriever(store)
        res = bm25.retrieve("alpha beta", top_k=5)
        assert len(res) == 1 and res[0]["bm25_score"] > 0


class TestDenseRetriever:
    def test_init_and_validation(self, tmp_path, det_embedder):
        store = VectorStoreManager(persist_directory=str(tmp_path / "vs"))
        with pytest.raises(ValueError):
            RAGRetriever(None, store)
        with pytest.raises(ValueError):
            RAGRetriever(det_embedder, None)
        r = RAGRetriever(det_embedder, store)
        assert r.retrieve("test") == []
        with pytest.raises(TypeError):
            r.retrieve(42)
        with pytest.raises(ValueError):
            r.retrieve(" ")
        with pytest.raises(ValueError):
            r.retrieve("test", top_k=0)

    def test_retrieve_with_threshold_and_filter(self, tmp_path, det_embedder):
        store = _populated_store(tmp_path, det_embedder, [
            ("Transformer encoder decoder self attention mechanism", {"source": "/d/t.pdf", "page": 0, "chunk_index": 0}),
            ("Bananas apples oranges fruit market grocery", {"source": "/d/f.pdf", "page": 0, "chunk_index": 1}),
        ])
        r = RAGRetriever(det_embedder, store)
        res = r.retrieve("Transformer attention", top_k=2, score_threshold=0.0)
        assert len(res) >= 1
        assert res[0]["metadata"]["source"] == "/d/t.pdf"
        scoped = r.retrieve("Transformer attention", top_k=2, score_threshold=-1.0, document_filter="/d/f.pdf")
        assert all(x["metadata"]["source"] == "/d/f.pdf" for x in scoped)


class TestHybridRetriever:
    def _mock_retrievers(self, dense_docs, bm25_docs):
        d = SimpleNamespace(retrieve=Mock(return_value=dense_docs))
        b = SimpleNamespace(retrieve=Mock(return_value=bm25_docs))
        return d, b

    def test_init_validation(self):
        ok = SimpleNamespace(retrieve=Mock(return_value=[]))
        with pytest.raises(ValueError):
            HybridRetriever(None, ok)
        with pytest.raises(ValueError):
            HybridRetriever(ok, None)
        with pytest.raises(ValueError):
            HybridRetriever(ok, ok, dense_weight=-1, bm25_weight=1)
        with pytest.raises(ValueError):
            HybridRetriever(ok, ok, dense_weight=0, bm25_weight=0)
        with pytest.raises(ValueError):
            HybridRetriever(ok, ok, rrf_k=0)
        with pytest.raises(TypeError):
            HybridRetriever(ok, ok, dense_weight="0.7")

    def test_weighted_rrf_math_and_normalization(self):
        d1 = {"id": "c1", "document": "doc1", "metadata": {"source": "a.pdf"}, "similarity_score": 0.9}
        d2 = {"id": "c2", "document": "doc2", "metadata": {"source": "b.pdf"}, "similarity_score": 0.8}
        b1 = {"id": "c2", "document": "doc2", "metadata": {"source": "b.pdf"}, "bm25_score": 5.0}
        b2 = {"id": "c3", "document": "doc3", "metadata": {"source": "c.pdf"}, "bm25_score": 4.0}
        dense, bm25 = self._mock_retrievers([d1, d2], [b1, b2])
        hyb = HybridRetriever(dense, bm25, dense_weight=7.0, bm25_weight=3.0, rrf_k=60)
        assert hyb.dense_weight == pytest.approx(0.7)
        assert hyb.bm25_weight == pytest.approx(0.3)

        out = hyb.retrieve("query", top_k=3)
        assert [x["id"] for x in out] == ["c2", "c1", "c3"]
        assert out[0]["hybrid_score"] == pytest.approx(0.7 / 62 + 0.3 / 61)
        assert out[1]["hybrid_score"] == pytest.approx(0.7 / 61)
        assert out[2]["hybrid_score"] == pytest.approx(0.3 / 62)
        assert out[0]["dense_rank"] == 2 and out[0]["bm25_rank"] == 1
        assert out[2]["dense_rank"] is None and out[2]["bm25_rank"] == 2
        assert [x["rank"] for x in out] == [1, 2, 3]


class TestRAGGeneratorAndService:
    def test_score_threshold_is_forwarded_to_retriever(self):
        # BUG-006 fixed: RAGGenerator forwards score_threshold cleanly to HybridRetriever
        retriever = SimpleNamespace(retrieve=Mock(return_value=[
            {"id": "c1", "document": "relevant text", "metadata": {"source": "x.pdf", "page": 0}, "rank": 1}
        ]))
        gen = RAGGenerator(retriever, ContextBuilder(), RAGPromptTemplate(), MockLLMManager())
        gen.generate_answer("test question", top_k=3, score_threshold=0.95)
        call_kwargs = retriever.retrieve.call_args.kwargs
        assert call_kwargs["score_threshold"] == 0.95

    def test_no_results_skips_llm(self):
        llm = MockLLMManager()
        retriever = SimpleNamespace(retrieve=Mock(return_value=[]))
        gen = RAGGenerator(retriever, ContextBuilder(), RAGPromptTemplate(), llm)
        out = gen.generate_answer("missing?")
        assert out["sources"] == []
        assert "could not find" in out["answer"].lower()
        assert llm.prompts == []

    def test_blank_llm_answer_fallback(self):
        llm = MockLLMManager(response="   ")
        retriever = SimpleNamespace(retrieve=Mock(return_value=[
            {"id": "c1", "document": "fact", "metadata": {"source": "x.pdf", "page": 0}, "rank": 1}
        ]))
        gen = RAGGenerator(retriever, ContextBuilder(), RAGPromptTemplate(), llm)
        out = gen.generate_answer("question")
        assert out["answer"] == "I could not generate an answer."

    def test_rag_service_validation(self, tmp_path, det_embedder):
        from unittest.mock import patch
        store = VectorStoreManager(persist_directory=str(tmp_path / "vs"))
        with pytest.raises(ValueError):
            RAGService(None, det_embedder)
        with pytest.raises(ValueError):
            RAGService(store, None)
        with patch("services.rag_service.LLMManager", return_value=MockLLMManager()):
            svc = RAGService(store, det_embedder)
        with pytest.raises(TypeError):
            svc.ask_question(123)
        with pytest.raises(ValueError):
            svc.ask_question("  ")
        with pytest.raises(ValueError):
            svc.ask_question("ok", top_k=0)
        with pytest.raises(ValueError):
            svc.ask_question("ok", score_threshold=1.5)
        with pytest.raises(TypeError):
            svc.ask_question("ok", source_filter=999)
