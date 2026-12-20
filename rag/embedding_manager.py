from sentence_transformers import SentenceTransformer


class EmbeddingManager:
    """Handles document and query embedding generation across ST 3.x-5.x."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        self.model_name = model_name
        print("Loading embedding model:", self.model_name)

        try:
            try:
                self.model = SentenceTransformer(
                    self.model_name,
                    local_files_only=True,
                )
            except Exception:
                self.model = SentenceTransformer(self.model_name)
        except Exception as error:
            raise RuntimeError(f"Failed to load embedding model: {error}") from error

        # Support both sentence-transformers 5.x (get_embedding_dimension)
        # and 2.x-4.x (get_sentence_embedding_dimension).
        dim_fn = getattr(self.model, "get_embedding_dimension", None)
        if not callable(dim_fn):
            dim_fn = getattr(self.model, "get_sentence_embedding_dimension", None)
        if not callable(dim_fn):
            raise RuntimeError(
                "Failed to determine embedding dimension: model exposes neither "
                "get_embedding_dimension nor get_sentence_embedding_dimension."
            )

        try:
            raw_dim = dim_fn()
        except Exception as error:
            raise RuntimeError(f"Failed to determine embedding dimension: {error}") from error

        if raw_dim is None or int(raw_dim) <= 0:
            raise RuntimeError(f"Invalid embedding dimension: {raw_dim}")

        self.embedding_dimension = int(raw_dim)
        print("Embedding Dimension:", self.embedding_dimension)

    def generate_embeddings(self, texts: list[str], batch_size: int = 32) -> list[list[float]]:
        """Generate normalized embeddings preserving 1:1 alignment with `texts`."""
        if not isinstance(texts, list):
            raise TypeError("Texts must be provided as a list.")
        if not texts:
            raise ValueError("Texts list cannot be empty.")

        cleaned_texts: list[str] = []
        for idx, text in enumerate(texts):
            if not isinstance(text, str):
                raise TypeError("Every text must be a string.")
            stripped = text.strip()
            if not stripped:
                raise ValueError(f"Text at index {idx} is blank; cannot align embeddings.")
            cleaned_texts.append(stripped)

        try:
            embeddings = self.model.encode(
                cleaned_texts,
                batch_size=batch_size,
                convert_to_numpy=True,
                show_progress_bar=False,
                normalize_embeddings=True,
            )
        except Exception as error:
            raise RuntimeError(f"Failed to generate embeddings: {error}") from error

        print("Embedding Shape:", embeddings.shape)
        return embeddings.tolist()

    def generate_query_embedding(self, query: str) -> list[float]:
        """Generate a normalized embedding for a single query string."""
        if not isinstance(query, str):
            raise TypeError("Query must be a string.")
        cleaned = query.strip()
        if not cleaned:
            raise ValueError("Query cannot be empty.")

        try:
            embedding = self.model.encode(
                cleaned,
                convert_to_numpy=True,
                show_progress_bar=False,
                normalize_embeddings=True,
            )
        except Exception as error:
            raise RuntimeError(f"Failed to generate query embedding: {error}") from error

        return embedding.tolist()

    def get_embedding_dimension(self) -> int:
        """Return embedding vector dimension."""
        return self.embedding_dimension
