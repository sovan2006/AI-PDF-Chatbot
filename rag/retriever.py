from typing import Any


class RAGRetriever:
    """Dense semantic retriever using embeddings and ChromaDB vector search."""

    def __init__(self, embedding_manager, vector_store):
        if embedding_manager is None:
            raise ValueError("Embedding manager cannot be None.")
        if vector_store is None:
            raise ValueError("Vector store cannot be None.")
        self.embedding_manager = embedding_manager
        self.vector_store = vector_store
        print("Dense Retriever Initialized.")

    @staticmethod
    def _validate(query: str, top_k: int, score_threshold: float) -> str:
        if not isinstance(query, str):
            raise TypeError("Query must be a string.")
        cleaned = query.strip()
        if not cleaned:
            raise ValueError("Query cannot be empty.")
        if not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        if not isinstance(score_threshold, (int, float)):
            raise TypeError("score_threshold must be numeric.")
        return cleaned

    @staticmethod
    def _normalize_filter(document_filter: str | None) -> dict | None:
        if not document_filter:
            return None
        if not isinstance(document_filter, str):
            raise TypeError("document_filter must be a string.")
        stripped = document_filter.strip()
        return {"source": stripped} if stripped else None

    def retrieve(
        self,
        query: str,
        top_k: int = 5,
        score_threshold: float = 0.0,
        document_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        cleaned_query = self._validate(query, top_k, score_threshold)
        collection_count = self.vector_store.get_collection_count()
        if collection_count == 0:
            return []

        query_embedding = self.embedding_manager.generate_query_embedding(cleaned_query)
        if hasattr(query_embedding, "tolist"):
            query_embedding = query_embedding.tolist()

        query_arguments: dict[str, Any] = {
            "query_embeddings": [query_embedding],
            "n_results": min(top_k, collection_count),
            "include": ["documents", "metadatas", "distances"],
        }
        where_filter = self._normalize_filter(document_filter)
        if where_filter is not None:
            query_arguments["where"] = where_filter

        try:
            results = self.vector_store.collection.query(**query_arguments)
        except Exception as error:
            raise RuntimeError(f"Dense vector retrieval failed: {error}") from error

        documents_batch = (results or {}).get("documents") or [[]]
        if not documents_batch or not documents_batch[0]:
            return []

        ids = results.get("ids", [[]])[0]
        documents = documents_batch[0]
        metadatas = results.get("metadatas", [[]])[0]
        distances = results.get("distances", [[]])[0]

        retrieved: list[dict[str, Any]] = []
        for rank, (doc_id, document, metadata, distance) in enumerate(
            zip(ids, documents, metadatas, distances, strict=True),
            start=1,
        ):
            dist_val = float(distance)
            similarity = 1.0 - dist_val
            if similarity < score_threshold:
                continue
            retrieved.append(
                {
                    "id": doc_id,
                    "document": document,
                    "metadata": metadata or {},
                    "distance": dist_val,
                    "similarity_score": similarity,
                    "rank": rank,
                }
            )
        return retrieved
