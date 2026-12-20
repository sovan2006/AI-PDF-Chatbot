import hashlib
import logging
import time

from config import BM25_WEIGHT, DENSE_WEIGHT, RRF_K, SCORE_THRESHOLD
from rag.bm25_retriever import BM25Retriever
from rag.context_builder import ContextBuilder
from rag.hybrid_retriever import HybridRetriever
from rag.prompt_template import RAGPromptTemplate
from rag.rag_generator import RAGGenerator
from rag.retriever import RAGRetriever
from services.llm_manager import LLMManager

log = logging.getLogger(__name__)


class RAGService:
    """Main service for the Retrieval-Augmented Generation pipeline."""

    def __init__(self, vector_store, embedding_manager):
        if vector_store is None:
            raise ValueError("Vector store cannot be None.")
        if embedding_manager is None:
            raise ValueError("Embedding manager cannot be None.")

        self.vector_store = vector_store
        self.embedding_manager = embedding_manager
        self.dense_retriever = RAGRetriever(
            embedding_manager=self.embedding_manager,
            vector_store=self.vector_store,
        )
        self.bm25_retriever = BM25Retriever(vector_store=self.vector_store)
        self.hybrid_retriever = HybridRetriever(
            dense_retriever=self.dense_retriever,
            bm25_retriever=self.bm25_retriever,
            dense_weight=DENSE_WEIGHT,
            bm25_weight=BM25_WEIGHT,
            rrf_k=RRF_K,
        )
        self.retriever = self.hybrid_retriever
        self.context_builder = ContextBuilder(max_context_length=6000)
        self.prompt_template = RAGPromptTemplate()
        self.llm_manager = LLMManager()
        self.rag_generator = RAGGenerator(
            retriever=self.retriever,
            context_builder=self.context_builder,
            prompt_template=self.prompt_template,
            llm_manager=self.llm_manager,
        )
        log.info("RAG Service Initialized (mode=HYBRID)")

    @staticmethod
    def _validate(question: str, top_k: int, score_threshold: float, source_filter: str | None):
        if not isinstance(question, str):
            raise TypeError("Question must be a string.")
        cleaned_q = question.strip()
        if not cleaned_q:
            raise ValueError("Question cannot be empty.")
        if not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        if not isinstance(score_threshold, (int, float)) or not 0 <= score_threshold <= 1:
            raise ValueError("score_threshold must be between 0 and 1.")
        cleaned_filter = None
        if source_filter is not None:
            if not isinstance(source_filter, str):
                raise TypeError("source_filter must be a string or None.")
            cleaned_filter = source_filter.strip() or None
        return cleaned_q, cleaned_filter

    def ask_question(
        self,
        question: str,
        top_k: int = 5,
        score_threshold: float = SCORE_THRESHOLD,
        source_filter: str | None = None,
    ):
        cleaned_q, cleaned_filter = self._validate(question, top_k, score_threshold, source_filter)
        # Never log plaintext user questions (may contain PII)
        q_hash = hashlib.sha256(cleaned_q.encode("utf-8")).hexdigest()[:8]
        t0 = time.perf_counter()
        result = self.rag_generator.generate_answer(
            query=cleaned_q,
            top_k=top_k,
            score_threshold=score_threshold,
            source_filter=cleaned_filter,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        log.info(
            "rag_query hash=%s len=%d top_k=%d threshold=%.2f scoped=%s sources=%d latency_ms=%.1f",
            q_hash,
            len(cleaned_q),
            top_k,
            score_threshold,
            bool(cleaned_filter),
            len(result.get("sources") or []),
            elapsed_ms,
        )
        return result
