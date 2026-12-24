import math
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.db.models.document import Document
from app.db.models.document_chunk import DocumentChunk
from app.db.models.document_chunk_embedding import (
    DocumentChunkEmbedding,
)
from app.db.models.ingestion_job import IngestionJob
from app.embeddings.profile import EMBEDDING_PROFILE
from app.retrieval.query import QueryEmbedding
from app.retrieval.settings import MAX_DOCUMENT_FILTERS


@dataclass(frozen=True, slots=True)
class DenseHit:
    document_id: UUID
    original_filename: str
    chunk_index: int
    page_number: int
    chunk_start_char: int
    chunk_end_char: int
    text: str
    text_source: str
    normalization_status: str
    segment_index: int
    segment_start_char: int
    segment_end_char: int
    distance: float

    @property
    def similarity(self) -> float:
        return 1.0 - self.distance


def dense_search(
    session: Session,
    workspace_id: UUID,
    query: QueryEmbedding,
    *,
    limit: int = 50,
    document_ids: tuple[UUID, ...] | None = None,
) -> tuple[DenseHit, ...]:
    if not isinstance(workspace_id, UUID):
        raise ValueError("INVALID_WORKSPACE_ID")

    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("INVALID_RETRIEVAL_LIMIT")

    if not isinstance(query, QueryEmbedding):
        raise ValueError("INVALID_QUERY_EMBEDDING")

    if query.profile_id != EMBEDDING_PROFILE.profile_id:
        raise ValueError("INVALID_EMBEDDING_PROFILE")

    vector = query.vector

    if (
        not isinstance(vector, tuple)
        or len(vector) != EMBEDDING_PROFILE.dimensions
        or not all(type(value) is float and math.isfinite(value) for value in vector)
    ):
        raise ValueError("INVALID_QUERY_VECTOR")

    if not 0.999 <= math.hypot(*vector) <= 1.001:
        raise ValueError("INVALID_QUERY_VECTOR_NORM")

    if document_ids is not None:
        if (
            not isinstance(document_ids, tuple)
            or not 1 <= len(document_ids) <= MAX_DOCUMENT_FILTERS
            or not all(isinstance(value, UUID) for value in document_ids)
            or len(set(document_ids)) != len(document_ids)
        ):
            raise ValueError("INVALID_DOCUMENT_FILTER")

    embedding = DocumentChunkEmbedding
    chunk = DocumentChunk

    distance = embedding.embedding.cosine_distance(list(vector))

    statement = (
        select(
            embedding.document_id.label("document_id"),
            embedding.chunk_index.label("chunk_index"),
            embedding.segment_index.label("segment_index"),
            embedding.start_char.label("segment_start_char"),
            embedding.end_char.label("segment_end_char"),
            distance.label("distance"),
            func.row_number()
            .over(
                partition_by=(
                    embedding.document_id,
                    embedding.chunk_index,
                ),
                order_by=(
                    distance.asc(),
                    embedding.segment_index.asc(),
                ),
            )
            .label("segment_rank"),
        )
        .select_from(embedding)
        .join(
            chunk,
            and_(
                chunk.document_id == embedding.document_id,
                chunk.chunk_index == embedding.chunk_index,
                chunk.sha256 == embedding.chunk_sha256,
            ),
        )
        .join(
            Document,
            Document.id == embedding.document_id,
        )
        .join(
            IngestionJob,
            IngestionJob.document_id == Document.id,
        )
        .where(
            Document.workspace_id == workspace_id,
            Document.status == "stored",
            IngestionJob.status == "succeeded",
            embedding.profile_id == query.profile_id,
            embedding.end_char <= func.char_length(chunk.text),
        )
    )

    if document_ids is not None:
        statement = statement.where(Document.id.in_(document_ids))

    ranked = statement.subquery()

    best = (
        select(
            ranked.c.document_id,
            ranked.c.chunk_index,
            ranked.c.segment_index,
            ranked.c.segment_start_char,
            ranked.c.segment_end_char,
            ranked.c.distance,
        )
        .where(ranked.c.segment_rank == 1)
        .order_by(
            ranked.c.distance.asc(),
            ranked.c.document_id.asc(),
            ranked.c.chunk_index.asc(),
        )
        .limit(limit)
        .subquery()
    )

    results = (
        select(
            best.c.document_id,
            Document.original_filename,
            best.c.chunk_index,
            chunk.page_number,
            chunk.start_char.label("chunk_start_char"),
            chunk.end_char.label("chunk_end_char"),
            chunk.text,
            chunk.text_source,
            chunk.normalization_status,
            best.c.segment_index,
            best.c.segment_start_char,
            best.c.segment_end_char,
            best.c.distance,
        )
        .select_from(best)
        .join(
            chunk,
            and_(
                chunk.document_id == best.c.document_id,
                chunk.chunk_index == best.c.chunk_index,
            ),
        )
        .join(
            Document,
            Document.id == best.c.document_id,
        )
        .order_by(
            best.c.distance.asc(),
            best.c.document_id.asc(),
            best.c.chunk_index.asc(),
        )
    )

    return tuple(DenseHit(**row._mapping) for row in session.execute(results))
