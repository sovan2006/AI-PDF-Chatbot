from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock

from app.embeddings.engine import EmbeddingEngine
from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.runtime import load_embedding_engine
from app.embeddings.settings import EmbeddingSettings
from app.retrieval.settings import RetrievalSettings
from app.schemas.retrieval import normalize_query


class InvalidRetrievalQuery(ValueError):
    pass


class RetrievalUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class QueryEmbedding:
    profile_id: str
    vector: tuple[float, ...]


class QueryEmbedder:
    def __init__(
        self,
        settings: RetrievalSettings | None = None,
        embedding_settings: EmbeddingSettings | None = None,
        *,
        loader: Callable[
            [EmbeddingSettings],
            EmbeddingEngine,
        ] = load_embedding_engine,
    ):
        self.settings = settings or RetrievalSettings()
        self.embedding_settings = embedding_settings or EmbeddingSettings()

        self._loader = loader
        self._engine: EmbeddingEngine | None = None
        self._lock = Lock()

    def _get_engine(self) -> EmbeddingEngine:
        with self._lock:
            if self._engine is not None:
                return self._engine

            try:
                engine = self._loader(self.embedding_settings)
                profile_id = engine.profile.profile_id
            except Exception:
                raise RetrievalUnavailableError(
                    "QUERY_EMBEDDING_MODEL_UNAVAILABLE"
                ) from None

            if profile_id != EMBEDDING_PROFILE.profile_id:
                raise RetrievalUnavailableError("QUERY_EMBEDDING_PROFILE_MISMATCH")

            self._engine = engine
            return engine

    def count_context_tokens(self, text: str) -> int:
        if not self.settings.enabled:
            raise RetrievalUnavailableError("RETRIEVAL_DISABLED")

        if not self.embedding_settings.enabled:
            raise RetrievalUnavailableError("EMBEDDING_DISABLED")

        engine = self._get_engine()

        try:
            return engine.count_tokens(text)
        except Exception:
            raise RetrievalUnavailableError("CONTEXT_TOKENIZATION_FAILED") from None

    def embed(self, query: str) -> QueryEmbedding:
        if not self.settings.enabled:
            raise RetrievalUnavailableError("RETRIEVAL_DISABLED")

        if not self.embedding_settings.enabled:
            raise RetrievalUnavailableError("EMBEDDING_DISABLED")

        try:
            normalized = normalize_query(query)
        except ValueError as exc:
            raise InvalidRetrievalQuery(str(exc)) from None

        engine = self._get_engine()

        try:
            vector = engine.embed_query(normalized)
        except ValueError as exc:
            if str(exc) in {
                "INVALID_EMBEDDING_QUERY",
                "QUERY_TOKEN_LIMIT_EXCEEDED",
            }:
                raise InvalidRetrievalQuery(str(exc)) from None

            raise RetrievalUnavailableError("QUERY_EMBEDDING_FAILED") from None
        except Exception:
            raise RetrievalUnavailableError("QUERY_EMBEDDING_FAILED") from None

        return QueryEmbedding(
            profile_id=engine.profile.profile_id,
            vector=vector,
        )
