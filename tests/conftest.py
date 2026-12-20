"""Shared fixtures for DocuMind A-Z QA automated test suite."""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

# Never leak real API keys into tests
os.environ.pop("GOOGLE_API_KEY", None)

PDF_DATA_DIR = Path(__file__).resolve().parent / "test_data" / "pdfs"
EVAL_DATASET_PATH = Path(__file__).resolve().parent / "test_data" / "ai_eval_dataset.json"


def pytest_configure(config):
    config.addinivalue_line("markers", "unit: Fast isolated unit tests")
    config.addinivalue_line("markers", "integration: Multi-component integration tests")
    config.addinivalue_line("markers", "api: FastAPI REST endpoint tests")
    config.addinivalue_line("markers", "database: ChromaDB vector store tests")
    config.addinivalue_line("markers", "functional: End-to-end PDF and workflow tests")
    config.addinivalue_line("markers", "security: Security and privacy tests")
    config.addinivalue_line("markers", "rag: RAG pipeline and retrieval evaluation tests")
    config.addinivalue_line("markers", "llm: LLM manager and prompt/output tests")
    config.addinivalue_line("markers", "performance: Performance and concurrency benchmarks")
    config.addinivalue_line("markers", "smoke: Quick critical-path smoke tests")
    config.addinivalue_line("markers", "regression: Regression tests for confirmed defects")
    config.addinivalue_line("markers", "slow: Uses real MiniLM embedding model or large corpora")
    config.addinivalue_line("markers", "live: Requires live external Gemini API key (not run offline)")


class DeterministicEmbeddingManager:
    """Fast deterministic bag-of-n-grams embedding provider (384-d normalized vectors)."""

    def __init__(self, model_name: str = "deterministic-qa-embed-384", dim: int = 384):
        self.model_name = model_name
        self.embedding_dimension = dim

    def _embed_one(self, text: str) -> list[float]:
        vec = np.zeros(self.embedding_dimension, dtype=np.float32)
        lowered = text.lower()
        tokens = lowered.split()
        for tok in tokens:
            h = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest(), "little")
            vec[h % self.embedding_dimension] += 1.0
        for i in range(max(0, len(lowered) - 2)):
            tri = lowered[i : i + 3]
            h = int.from_bytes(hashlib.blake2b(tri.encode("utf-8"), digest_size=4).digest(), "little")
            vec[h % self.embedding_dimension] += 0.25
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        return vec.tolist()

    def generate_embeddings(self, texts: list[str]) -> list[list[float]]:
        if not isinstance(texts, list):
            raise TypeError("Texts must be provided as a list.")
        if not texts:
            raise ValueError("Texts list cannot be empty.")
        out = []
        for t in texts:
            if not isinstance(t, str):
                raise TypeError("Every text must be a string.")
            t = t.strip()
            if t:
                out.append(self._embed_one(t))
        if not out:
            raise ValueError("No valid text found for embedding.")
        return out

    def generate_query_embedding(self, query: str) -> list[float]:
        if not isinstance(query, str):
            raise TypeError("Query must be a string.")
        q = query.strip()
        if not q:
            raise ValueError("Query cannot be empty.")
        return self._embed_one(q)

    def get_embedding_dimension(self) -> int:
        return self.embedding_dimension


class MockLLMManager:
    """Deterministic mock LLM recording prompts and returning grounded stub answers."""

    def __init__(self, response: str | None = None, error: Exception | None = None):
        self.model_name = "mock-gemini-qa"
        self.response = response
        self.error = error
        self.prompts: list[str] = []

    def generate_response(self, prompt: str, system_instruction: str | None = None) -> str:
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        if self.response is not None:
            return self.response
        return "Grounded mock answer based on provided context [Source 1]."


@pytest.fixture(scope="session")
def pdf_paths() -> dict[str, Path]:
    if not PDF_DATA_DIR.exists() or not any(p.suffix.lower() == ".pdf" for p in PDF_DATA_DIR.iterdir()):
        import importlib.util
        spec = importlib.util.spec_from_file_location("pdf_factory", Path(__file__).resolve().parent / "fixtures" / "pdf_factory.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.generate_all_pdfs(PDF_DATA_DIR)
    return {p.name: p for p in sorted(PDF_DATA_DIR.iterdir()) if p.is_file() and p.suffix.lower() == ".pdf"}


@pytest.fixture
def tmp_dirs(tmp_path: Path):
    uploads = tmp_path / "uploads"
    vectorstore = tmp_path / "vectorstore"
    uploads.mkdir()
    vectorstore.mkdir()
    return uploads, vectorstore


@pytest.fixture
def det_embedder() -> DeterministicEmbeddingManager:
    return DeterministicEmbeddingManager()


@pytest.fixture
def mock_llm() -> MockLLMManager:
    return MockLLMManager()


@pytest.fixture
def isolated_doc_service(tmp_dirs, det_embedder):
    """Real DocumentService + real ChromaDB with fast deterministic embeddings."""
    uploads, vectorstore = tmp_dirs
    from services.document_service import DocumentService
    from rag.vector_store import VectorStoreManager

    with patch("services.document_service.EmbeddingManager", return_value=det_embedder):
        svc = DocumentService(
            upload_directory=str(uploads),
            vectorstore_directory=str(vectorstore),
        )
    return svc


@pytest.fixture
def isolated_api_client(isolated_doc_service, mock_llm):
    """FastAPI TestClient backed by real DocumentService/ChromaDB and MockLLMManager."""
    import documind_api as api
    from services.rag_service import RAGService

    with patch("services.rag_service.LLMManager", return_value=mock_llm):
        rag_svc = RAGService(isolated_doc_service.vector_store, isolated_doc_service.embedding_manager)
    # Apply the same CitationAdapter wrapping as documind_api.Services.rag
    builder = rag_svc.context_builder

    class CitationAdapter:
        def build_context(self, chunks):
            result = builder.build_context(chunks)
            by_rank = {c.get("rank", i + 1): c for i, c in enumerate(chunks)}
            for citation in result["sources"]:
                chunk = by_rank.get(citation["rank"]) or {}
                source = (chunk.get("metadata") or {}).get("source")
                citation["document_id"] = api.document_id(source) if source else None
                if chunk.get("similarity_score") is None:
                    citation.pop("similarity_score", None)
                for key in ("page", "chunk_index"):
                    if not isinstance(citation[key], int):
                        citation[key] = None
            return result

    rag_svc.rag_generator.context_builder = CitationAdapter()
    holder = SimpleNamespace(documents=isolated_doc_service, rag=rag_svc)
    api.rate_limiter.reset()
    with patch.object(api, "services", holder):
        with TestClient(api.app) as client:
            yield client, isolated_doc_service, rag_svc, mock_llm
    api.rate_limiter.reset()


@pytest.fixture(scope="session")
def real_embedding_manager():
    """Real cached all-MiniLM-L6-v2 loaded strictly offline.

    Note: sentence-transformers 3.4.1 lacks `get_embedding_dimension()` called by
    rag/embedding_manager.py:43 (added in newer 5.x). For RAG retrieval evaluation
    we wrap the real model with a dimension accessor shim while tracking that
    compatibility crash separately as BUG-023.
    """
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from sentence_transformers import SentenceTransformer

    class LocalMiniLMAdapter:
        def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
            self.model_name = model_name
            self.model = SentenceTransformer(model_name, local_files_only=True)
            dim_fn = getattr(self.model, "get_embedding_dimension", None) or self.model.get_sentence_embedding_dimension
            self.embedding_dimension = int(dim_fn())

        def generate_embeddings(self, texts: list[str]) -> list[list[float]]:
            cleaned = [t.strip() for t in texts if isinstance(t, str) and t.strip()]
            return self.model.encode(cleaned, convert_to_numpy=True, show_progress_bar=False, normalize_embeddings=True).tolist()

        def generate_query_embedding(self, query: str) -> list[float]:
            return self.model.encode(query.strip(), convert_to_numpy=True, show_progress_bar=False, normalize_embeddings=True).tolist()

        def get_embedding_dimension(self) -> int:
            return self.embedding_dimension

    return LocalMiniLMAdapter("all-MiniLM-L6-v2")
