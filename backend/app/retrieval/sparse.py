from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from app.db.models.document import Document
from app.db.models.document_chunk import DocumentChunk
from app.db.models.ingestion_job import IngestionJob
from app.retrieval.lexical import filtered_or_query
from app.retrieval.settings import MAX_DOCUMENT_FILTERS
from app.schemas.retrieval import normalize_query


@dataclass(frozen=True, slots=True)
class SparseHit:
    document_id: UUID
    original_filename: str
    chunk_index: int
    page_number: int
    chunk_start_char: int
    chunk_end_char: int
    text: str
    text_source: str
    normalization_status: str
    score: float


def sparse_search(
    session: Session,
    workspace_id: UUID,
    query: str,
    *,
    limit: int = 50,
    document_ids: tuple[UUID, ...] | None = None,
    match_mode: Literal["strict", "filtered_or"] = "strict",
) -> tuple[SparseHit, ...]:
    if not isinstance(workspace_id, UUID):
        raise ValueError("INVALID_WORKSPACE_ID")

    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("INVALID_RETRIEVAL_LIMIT")

    if document_ids is not None:
        if (
            not isinstance(document_ids, tuple)
            or not 1 <= len(document_ids) <= MAX_DOCUMENT_FILTERS
            or not all(isinstance(value, UUID) for value in document_ids)
            or len(set(document_ids)) != len(document_ids)
        ):
            raise ValueError("INVALID_DOCUMENT_FILTER")

    if match_mode not in ("strict", "filtered_or"):
        raise ValueError("INVALID_SPARSE_MATCH_MODE")

    normalized = normalize_query(query)

    chunk = DocumentChunk

    configuration = literal_column("'simple'::regconfig")

    search_vector = func.to_tsvector(
        configuration,
        chunk.text,
    )

    if match_mode == "filtered_or":
        search_query = filtered_or_query(
            session,
            normalized,
        )

        if search_query is None:
            return ()

    else:
        search_query = func.plainto_tsquery(
            configuration,
            normalized,
        )

    score = func.ts_rank_cd(
        search_vector,
        search_query,
        32,
    ).label("score")

    statement = (
        select(
            chunk.document_id,
            Document.original_filename,
            chunk.chunk_index,
            chunk.page_number,
            chunk.start_char.label("chunk_start_char"),
            chunk.end_char.label("chunk_end_char"),
            chunk.text,
            chunk.text_source,
            chunk.normalization_status,
            score,
        )
        .select_from(chunk)
        .join(
            Document,
            Document.id == chunk.document_id,
        )
        .join(
            IngestionJob,
            IngestionJob.document_id == Document.id,
        )
        .where(
            Document.workspace_id == workspace_id,
            Document.status == "stored",
            IngestionJob.status == "succeeded",
            search_vector.bool_op("@@")(search_query),
        )
    )

    if document_ids is not None:
        statement = statement.where(Document.id.in_(document_ids))

    statement = statement.order_by(
        score.desc(),
        chunk.document_id.asc(),
        chunk.chunk_index.asc(),
    ).limit(limit)

    return tuple(SparseHit(**row._mapping) for row in session.execute(statement))
