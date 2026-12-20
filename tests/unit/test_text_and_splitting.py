"""Unit tests for text cleaning, splitting, context building, prompt templates, and config."""
from __future__ import annotations

import hashlib
import pytest
from langchain_core.documents import Document

import config
import documind_api as api
from rag.context_builder import ContextBuilder
from rag.prompt_template import RAGPromptTemplate
from rag.text_cleaner import clean_documents, clean_text
from rag.text_splitter import split_documents
from services.document_service import DocumentService


pytestmark = pytest.mark.unit


class TestTextCleaner:
    def test_clean_non_string_returns_empty(self):
        assert clean_text(None) == ""
        assert clean_text(123) == ""
        assert clean_text(["abc"]) == ""

    def test_removes_null_bytes(self):
        assert clean_text("hello\x00world") == "hello world"

    def test_collapses_spaces_and_tabs(self):
        assert clean_text("a   b\t\tc") == "a b c"

    def test_collapses_excessive_newlines(self):
        assert clean_text("p1\n\n\n\np2") == "p1\n\np2"

    def test_removes_space_before_punctuation(self):
        assert clean_text("Hello , world ! Yes ? No ; ok : end .") == "Hello, world! Yes? No; ok: end."

    def test_preserves_unicode_text(self):
        sample = "Résumé naïve façade élève Überprüfung Größe 日本語"
        assert clean_text(sample) == sample

    def test_newline_before_punctuation_preserved(self):
        # BUG-032 fixed: horizontal whitespace only before punctuation, preserving newline
        out = clean_text("Heading\n. Next sentence")
        assert out == "Heading\n. Next sentence"

    def test_clean_documents_none_raises(self):
        with pytest.raises(ValueError, match="None"):
            clean_documents(None)

    def test_clean_documents_skips_empty_pages_and_preserves_metadata(self):
        docs = [
            Document(page_content="   \n\t\x00  ", metadata={"page": 0}),
            Document(page_content="Valid   text .", metadata={"page": 1, "source": "a.pdf"}),
        ]
        cleaned = clean_documents(docs)
        assert len(cleaned) == 1
        assert cleaned[0].page_content == "Valid text."
        assert cleaned[0].metadata["page"] == 1


class TestTextSplitter:
    def test_split_validation_errors(self):
        doc = [Document(page_content="hello world", metadata={"page": 0})]
        with pytest.raises(ValueError, match="None"):
            split_documents(None)
        with pytest.raises(ValueError, match="empty"):
            split_documents([])
        with pytest.raises(ValueError, match="greater than 0"):
            split_documents(doc, chunk_size=0)
        with pytest.raises(ValueError, match="negative"):
            split_documents(doc, chunk_size=100, chunk_overlap=-1)
        with pytest.raises(ValueError, match="smaller"):
            split_documents(doc, chunk_size=100, chunk_overlap=100)
        with pytest.raises(ValueError, match="smaller"):
            split_documents(doc, chunk_size=100, chunk_overlap=150)

    def test_split_assigns_chunk_index_and_overlap(self):
        text = ("Sentence number one with enough words to exceed chunk limits. " * 25).strip()
        docs = [Document(page_content=text, metadata={"source": "doc.pdf", "page": 2})]
        chunks = split_documents(docs, chunk_size=300, chunk_overlap=50)
        assert len(chunks) > 1
        assert [c.metadata["chunk_index"] for c in chunks] == list(range(len(chunks)))
        assert all(c.metadata["page"] == 2 and c.metadata["source"] == "doc.pdf" for c in chunks)
        assert all(len(c.page_content) <= 300 for c in chunks)

    def test_split_preserves_multilingual_text(self):
        text = "La documentación del año 2026 describe la búsqueda híbrida. " * 20
        chunks = split_documents([Document(page_content=text, metadata={"page": 0})], chunk_size=200, chunk_overlap=30)
        assert len(chunks) >= 2
        assert "documentación" in chunks[0].page_content


class TestContextBuilder:
    def test_invalid_max_length(self):
        with pytest.raises(ValueError, match="greater than 0"):
            ContextBuilder(max_context_length=0)
        with pytest.raises(ValueError, match="greater than 0"):
            ContextBuilder(max_context_length=-10)

    def test_none_and_empty_inputs(self):
        cb = ContextBuilder()
        with pytest.raises(ValueError, match="None"):
            cb.build_context(None)
        assert cb.build_context([]) == {"context": "", "sources": []}

    def test_skips_non_string_and_blank_content(self):
        cb = ContextBuilder()
        result = cb.build_context([
            {"document": None, "metadata": {}},
            {"document": "   ", "metadata": {}},
            {"document": "Good chunk", "metadata": {"source": "/tmp/paper.pdf", "page": 0, "chunk_index": 2},
             "rank": 1, "similarity_score": 0.81234, "hybrid_score": 0.016314, "bm25_score": 3.4567},
        ])
        assert "[SOURCE 1]" in result["context"]
        assert "Page: 1" in result["context"]
        s = result["sources"][0]
        assert s["file"] == "paper.pdf"
        assert s["page"] == 1
        assert s["chunk_index"] == 2
        assert s["similarity_score"] == 0.8123
        assert s["hybrid_score"] == 0.0163
        assert s["bm25_score"] == 3.4567

    def test_bm25_only_hit_omits_similarity_score(self):
        # BUG-019 fixed: missing similarity_score is not fabricated as 0.0
        cb = ContextBuilder()
        res = cb.build_context([{"document": "Keyword hit", "metadata": {"source": "a.pdf", "page": 0}, "rank": 1, "bm25_score": 2.5}])
        assert "similarity_score" not in res["sources"][0]

    def test_context_truncation_skips_oversized_chunk_and_keeps_smaller(self):
        # BUG-019 fixed: continues past oversized chunk to include smaller subsequent chunk
        cb = ContextBuilder(max_context_length=120)
        res = cb.build_context([
            {"document": "x" * 200, "metadata": {"source": "a.pdf", "page": 0}, "rank": 1},
            {"document": "tiny", "metadata": {"source": "b.pdf", "page": 0}, "rank": 2},
        ])
        assert "tiny" in res["context"]
        assert len(res["sources"]) == 1

    def test_unknown_page_type(self):
        cb = ContextBuilder()
        res = cb.build_context([{"document": "Text", "metadata": {"source": "a.pdf", "page": "bad"}, "rank": 1}])
        assert res["sources"][0]["page"] == "Unknown"


class TestPromptTemplate:
    def test_build_prompt_with_context(self):
        pt = RAGPromptTemplate()
        prompt = pt.build_prompt("What is d_model?", "[SOURCE 1]\nd_model = 512")
        assert "<untrusted_document_context>" in prompt
        assert "</untrusted_document_context>" in prompt
        assert "d_model = 512" in prompt
        assert "USER QUESTION:\nWhat is d_model?" in prompt
        assert "[Source 1]" in prompt

    def test_build_prompt_empty_context(self):
        pt = RAGPromptTemplate()
        prompt = pt.build_prompt("Anything?", "   ")
        assert "No relevant document context was retrieved." in prompt

    def test_build_prompt_validation(self):
        pt = RAGPromptTemplate()
        with pytest.raises(TypeError):
            pt.build_prompt(123, "ctx")
        with pytest.raises(TypeError):
            pt.build_prompt("q", 456)
        with pytest.raises(ValueError, match="empty"):
            pt.build_prompt("   ", "ctx")


class TestConfigAndHashing:
    def test_hash_consistency(self):
        data = b"%PDF-1.7 test content"
        expected = hashlib.sha256(data).hexdigest()
        assert DocumentService._calculate_file_hash(data) == expected
        assert len(api.document_id("/app/uploads/a.pdf")) == 64

    def test_config_and_document_service_defaults_aligned(self):
        import inspect
        sig = inspect.signature(DocumentService.__init__)
        assert config.CHUNK_SIZE == 1000
        assert config.CHUNK_OVERLAP == 200
        assert sig.parameters["chunk_size"].default == config.CHUNK_SIZE
        assert sig.parameters["chunk_overlap"].default == config.CHUNK_OVERLAP
        assert sig.parameters["collection_name"].default == config.COLLECTION_NAME
