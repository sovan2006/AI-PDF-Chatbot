import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from threading import Lock
from typing import Any

from app.embeddings.profile import (
    EMBEDDING_PROFILE,
    EmbeddingProfileSpec,
)
from app.embeddings.segmentation import (
    EmbeddingSegment,
    plan_segments,
)


class EmbeddingEngineError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class EmbeddedSegment:
    segment: EmbeddingSegment
    vector: tuple[float, ...]


BatchEncoder = Callable[
    [tuple[str, ...], tuple[int, ...]],
    Sequence[Sequence[float]],
]


class EmbeddingEngine:
    def __init__(
        self,
        tokenizer: Any,
        encoder: BatchEncoder,
        *,
        profile: EmbeddingProfileSpec = EMBEDDING_PROFILE,
        batch_size: int = 4,
        max_batch_tokens: int = 2048,
        max_segments_per_chunk: int = 128,
    ):
        if type(batch_size) is not int or not 1 <= batch_size <= 16:
            raise ValueError("INVALID_EMBEDDING_BATCH_SIZE")

        if (
            type(max_batch_tokens) is not int
            or not profile.max_tokens <= max_batch_tokens <= 8192
        ):
            raise ValueError("INVALID_BATCH_TOKEN_BUDGET")

        if (
            type(max_segments_per_chunk) is not int
            or not 1 <= max_segments_per_chunk <= 512
        ):
            raise ValueError("INVALID_SEGMENT_LIMIT")

        self.max_batch_tokens = max_batch_tokens
        self.max_segments_per_chunk = max_segments_per_chunk

        self.tokenizer = tokenizer
        self.encoder = encoder
        self.profile = profile
        self.batch_size = batch_size
        self._lock = Lock()

    def _validate_vector(
        self,
        raw: Sequence[float],
    ) -> tuple[float, ...]:
        if (
            not isinstance(raw, Sequence)
            or isinstance(raw, (str, bytes))
            or len(raw) != self.profile.dimensions
        ):
            raise EmbeddingEngineError("INVALID_EMBEDDING_DIMENSIONS")

        try:
            vector = tuple(float(value) for value in raw)
        except (TypeError, ValueError, OverflowError):
            raise EmbeddingEngineError("INVALID_EMBEDDING_VALUES") from None

        if not all(math.isfinite(value) for value in vector):
            raise EmbeddingEngineError("NON_FINITE_EMBEDDING")

        norm = math.hypot(*vector)

        if not 0.999 <= norm <= 1.001:
            raise EmbeddingEngineError("INVALID_EMBEDDING_NORM")

        return vector

    def _embed(
        self,
        items: Sequence[tuple[str, int]],
    ) -> tuple[tuple[float, ...], ...]:
        vectors = []
        position = 0

        while position < len(items):
            batch_end = position
            largest = 0

            while batch_end < len(items) and batch_end - position < self.batch_size:
                count = items[batch_end][1]

                if not 1 <= count <= self.profile.max_tokens:
                    raise EmbeddingEngineError("INVALID_EMBEDDING_TOKEN_COUNT")

                proposed_max = max(largest, count)
                proposed_size = batch_end - position + 1

                if proposed_max * proposed_size > self.max_batch_tokens:
                    break

                largest = proposed_max
                batch_end += 1

            batch = items[position:batch_end]

            if not batch:
                raise EmbeddingEngineError("EMBEDDING_BATCH_BUDGET_EXCEEDED")

            texts = tuple(value for value, _ in batch)
            counts = tuple(count for _, count in batch)

            try:
                result = self.encoder(texts, counts)
            except EmbeddingEngineError:
                raise
            except Exception:
                raise EmbeddingEngineError("EMBEDDING_INFERENCE_FAILED") from None

            if not isinstance(result, Sequence) or len(result) != len(batch):
                raise EmbeddingEngineError("INVALID_EMBEDDING_BATCH_RESULT")

            vectors.extend(self._validate_vector(vector) for vector in result)

            position = batch_end

        return tuple(vectors)

    def embed_chunk(
        self,
        text: str,
    ) -> tuple[EmbeddedSegment, ...]:
        with self._lock:
            segments = plan_segments(
                text,
                self.tokenizer,
                self.profile,
            )

            if len(segments) > self.max_segments_per_chunk:
                raise EmbeddingEngineError("EMBEDDING_SEGMENT_LIMIT_EXCEEDED")

            items = [
                (
                    self.profile.passage_prefix + segment.text,
                    segment.token_count,
                )
                for segment in segments
            ]

            vectors = self._embed(items)

            return tuple(
                EmbeddedSegment(
                    segment=segment,
                    vector=vector,
                )
                for segment, vector in zip(
                    segments,
                    vectors,
                    strict=True,
                )
            )

    def count_tokens(self, text: str) -> int:
        if not isinstance(text, str) or len(text) > 4000 or chr(0) in text:
            raise ValueError("INVALID_CONTEXT_TEXT")

        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("INVALID_CONTEXT_TEXT") from None

        with self._lock:
            try:
                encoded = self.tokenizer(
                    text,
                    add_special_tokens=False,
                    truncation=False,
                    verbose=False,
                )

                ids = encoded["input_ids"]

                if not isinstance(ids, list) or not all(
                    type(value) is int and value >= 0 for value in ids
                ):
                    raise ValueError("INVALID_TOKENIZER_RESULT")

                return len(ids)

            except Exception:
                raise EmbeddingEngineError("CONTEXT_TOKENIZATION_FAILED") from None

    def embed_query(
        self,
        query: str,
    ) -> tuple[float, ...]:
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query) > 4000
            or chr(0) in query
        ):
            raise ValueError("INVALID_EMBEDDING_QUERY")

        try:
            query.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("INVALID_EMBEDDING_QUERY") from exc

        with self._lock:
            value = self.profile.query_prefix + query

            encoded = self.tokenizer(
                value,
                add_special_tokens=True,
                truncation=False,
                return_offsets_mapping=True,
                verbose=False,
            )

            count = len(encoded["input_ids"])

            if not 1 <= count <= self.profile.max_tokens:
                raise ValueError("QUERY_TOKEN_LIMIT_EXCEEDED")

            return self._embed([(value, count)])[0]
