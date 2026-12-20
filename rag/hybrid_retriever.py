import re
from typing import Any

# Matches technical identifiers/codes such as ERR_CHROMA_4091, DOC120-P095, SVC-DOC-042, d_model
_IDENTIFIER_RE = re.compile(r"\b(?:[A-Za-z0-9]+[-_][A-Za-z0-9_-]+|[A-Z]{2,}[0-9]+)\b")


class HybridRetriever:
    """Weighted Reciprocal Rank Fusion retriever with relevance gating & exact-ID support."""

    def __init__(
        self,
        dense_retriever,
        bm25_retriever,
        dense_weight: float = 0.7,
        bm25_weight: float = 0.3,
        rrf_k: int = 60,
        bm25_min_score_ratio: float = 0.25,
    ):
        if dense_retriever is None:
            raise ValueError("Dense retriever cannot be None.")
        if bm25_retriever is None:
            raise ValueError("BM25 retriever cannot be None.")
        if not isinstance(dense_weight, (int, float)) or not isinstance(bm25_weight, (int, float)):
            raise TypeError("Retrieval weights must be numeric.")
        if dense_weight < 0 or bm25_weight < 0 or (dense_weight + bm25_weight) <= 0:
            raise ValueError("Retrieval weights must be non-negative with positive sum.")
        if not isinstance(rrf_k, int) or rrf_k <= 0:
            raise ValueError("rrf_k must be greater than 0.")

        total_weight = float(dense_weight + bm25_weight)
        self.dense_retriever = dense_retriever
        self.bm25_retriever = bm25_retriever
        self.dense_weight = float(dense_weight) / total_weight
        self.bm25_weight = float(bm25_weight) / total_weight
        self.rrf_k = rrf_k
        self.bm25_min_score_ratio = bm25_min_score_ratio

    @staticmethod
    def _document_key(document: dict[str, Any]):
        if not isinstance(document, dict):
            raise TypeError("Retriever result must be a dictionary.")
        doc_id = document.get("id")
        if doc_id:
            return ("id", str(doc_id))
        metadata = document.get("metadata") or {}
        return (
            str(metadata.get("source", "unknown")),
            metadata.get("page", 0),
            metadata.get("chunk_index", 0),
            str(document.get("document", "")),
        )

    @staticmethod
    def _has_exact_identifier_match(query: str, text: str) -> bool:
        ids = _IDENTIFIER_RE.findall(query)
        if not ids:
            return False
        lowered = text.lower()
        return any(code.lower() in lowered for code in ids)

    def _fuse(self, query: str, dense_results: list[dict], bm25_results: list[dict], apply_gate: bool) -> list[dict]:
        fused: dict[Any, dict[str, Any]] = {}
        dense_ids = {self._document_key(d) for d in dense_results}
        top_bm25 = max((float(b.get("bm25_score", 0.0)) for b in bm25_results), default=0.0)

        for dense_rank, doc in enumerate(dense_results, start=1):
            key = self._document_key(doc)
            entry = fused.setdefault(
                key,
                {"document": doc, "hybrid_score": 0.0, "dense_rank": None, "bm25_rank": None},
            )
            entry["hybrid_score"] += self.dense_weight / (self.rrf_k + dense_rank)
            entry["dense_rank"] = dense_rank

        for bm25_rank, doc in enumerate(bm25_results, start=1):
            key = self._document_key(doc)
            exact_id = self._has_exact_identifier_match(query, doc.get("document", ""))
            bm25_score = float(doc.get("bm25_score", 0.0))
            if (
                apply_gate
                and key not in dense_ids
                and not exact_id
                and (not dense_results or bm25_score < max(1.5, top_bm25 * self.bm25_min_score_ratio))
            ):
                continue
            entry = fused.setdefault(
                key,
                {"document": doc, "hybrid_score": 0.0, "dense_rank": None, "bm25_rank": None},
            )
            boost = (self.dense_weight / (self.rrf_k + 1)) if exact_id else 0.0
            entry["hybrid_score"] += (self.bm25_weight / (self.rrf_k + bm25_rank)) + boost
            entry["bm25_rank"] = bm25_rank

        return sorted(fused.values(), key=lambda item: item["hybrid_score"], reverse=True)

    def retrieve(
        self,
        query: str,
        top_k: int = 5,
        score_threshold: float = 0.0,
        document_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        if not isinstance(query, str):
            raise TypeError("Query must be a string.")
        query = query.strip()
        if not query:
            raise ValueError("Query cannot be empty.")
        if not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be greater than 0.")
        if not isinstance(score_threshold, (int, float)):
            raise TypeError("score_threshold must be numeric.")

        candidate_k = max(top_k * 4, 20)
        dense_results = self.dense_retriever.retrieve(
            query=query,
            top_k=candidate_k,
            score_threshold=score_threshold,
            document_filter=document_filter,
        )
        bm25_results = self.bm25_retriever.retrieve(
            query=query,
            top_k=candidate_k,
            document_filter=document_filter,
        )

        ranked = self._fuse(
            query=query,
            dense_results=dense_results,
            bm25_results=bm25_results,
            apply_gate=score_threshold > 0.0,
        )

        output: list[dict[str, Any]] = []
        for hybrid_rank, item in enumerate(ranked[:top_k], start=1):
            result = dict(item["document"])
            result["hybrid_score"] = float(item["hybrid_score"])
            result["dense_rank"] = item["dense_rank"]
            result["bm25_rank"] = item["bm25_rank"]
            result["rank"] = hybrid_rank
            output.append(result)
        return output
