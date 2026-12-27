from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, exists, func, not_, select
from sqlalchemy.orm import Session, aliased

from app.db.models import (
    Document,
    DocumentChunk,
    DocumentChunkEmbedding,
    DocumentPage,
    EmbeddingJob,
    IngestionJob,
    WorkspaceMember,
)
from app.embeddings.profile import EMBEDDING_PROFILE
from app.schemas.document_processing import (
    DocumentProcessingResponse,
    ProcessingStatus,
)
from app.security.permissions import (
    WorkspacePermission,
    has_permission,
)


def resolve_processing_status(
    *,
    storage_status: str,
    ingestion_status: str,
    chunk_count: int,
    embedded_chunks: int,
    queued_embeddings: int,
    running_embeddings: int,
    failed_embeddings: int,
) -> ProcessingStatus:
    if storage_status == "pending":
        return "storage_pending"

    if storage_status == "failed":
        return "storage_failed"

    if storage_status == "deleting":
        return "deleting"

    if ingestion_status == "not_queued":
        return "ingestion_not_queued"

    if ingestion_status == "queued":
        return "ingestion_queued"

    if ingestion_status == "running":
        return "ingesting"

    if ingestion_status == "failed":
        return "ingestion_failed"

    if chunk_count == 0:
        return "no_text"

    if failed_embeddings > 0:
        return "embedding_failed"

    if queued_embeddings > 0 or running_embeddings > 0:
        return "embedding"

    if embedded_chunks == chunk_count:
        return "indexed"

    return "awaiting_embeddings"


def get_document_processing(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    document_id: UUID,
) -> DocumentProcessingResponse:
    profile = EMBEDDING_PROFILE.profile_id

    def count_rows(model):
        return (
            select(func.count())
            .select_from(model)
            .where(model.document_id == Document.id)
            .correlate(Document)
            .scalar_subquery()
        )

    def count_embedding_jobs(status: str):
        return (
            select(func.count())
            .select_from(EmbeddingJob)
            .where(
                EmbeddingJob.document_id == Document.id,
                EmbeddingJob.profile_id == profile,
                EmbeddingJob.status == status,
            )
            .correlate(Document)
            .scalar_subquery()
        )

    seg = DocumentChunkEmbedding
    prev_seg = aliased(DocumentChunkEmbedding)

    has_head = exists(
        select(1).where(
            seg.document_id == DocumentChunk.document_id,
            seg.chunk_index == DocumentChunk.chunk_index,
            seg.chunk_sha256 == DocumentChunk.sha256,
            seg.profile_id == profile,
            seg.start_char == 0,
            seg.end_char <= func.char_length(DocumentChunk.text),
        )
    )

    has_tail = exists(
        select(1).where(
            seg.document_id == DocumentChunk.document_id,
            seg.chunk_index == DocumentChunk.chunk_index,
            seg.chunk_sha256 == DocumentChunk.sha256,
            seg.profile_id == profile,
            seg.end_char == func.char_length(DocumentChunk.text),
        )
    )

    has_out_of_bounds = exists(
        select(1).where(
            seg.document_id == DocumentChunk.document_id,
            seg.chunk_index == DocumentChunk.chunk_index,
            seg.chunk_sha256 == DocumentChunk.sha256,
            seg.profile_id == profile,
            seg.end_char > func.char_length(DocumentChunk.text),
        )
    )

    has_gap = exists(
        select(1).where(
            seg.document_id == DocumentChunk.document_id,
            seg.chunk_index == DocumentChunk.chunk_index,
            seg.chunk_sha256 == DocumentChunk.sha256,
            seg.profile_id == profile,
            seg.start_char > 0,
            not_(
                exists(
                    select(1).where(
                        prev_seg.document_id == seg.document_id,
                        prev_seg.chunk_index == seg.chunk_index,
                        prev_seg.chunk_sha256 == seg.chunk_sha256,
                        prev_seg.profile_id == seg.profile_id,
                        prev_seg.start_char < seg.start_char,
                        prev_seg.end_char >= seg.start_char,
                    )
                )
            ),
        )
    )

    embedded_chunks = (
        select(func.count())
        .select_from(DocumentChunk)
        .where(
            DocumentChunk.document_id == Document.id,
            has_head,
            has_tail,
            not_(has_out_of_bounds),
            not_(has_gap),
        )
        .correlate(Document)
        .scalar_subquery()
    )

    statement = (
        select(
            Document.id.label("document_id"),
            Document.workspace_id,
            Document.status.label("storage_status"),
            WorkspaceMember.role,
            IngestionJob.status.label("ingestion_status"),
            count_rows(DocumentPage).label("page_count"),
            count_rows(DocumentChunk).label("chunk_count"),
            embedded_chunks.label("embedded_chunks"),
            count_embedding_jobs("queued").label("queued_embeddings"),
            count_embedding_jobs("running").label("running_embeddings"),
            count_embedding_jobs("failed").label("failed_embeddings"),
        )
        .select_from(Document)
        .join(
            WorkspaceMember,
            and_(
                WorkspaceMember.workspace_id == Document.workspace_id,
                WorkspaceMember.user_id == user_id,
            ),
        )
        .outerjoin(
            IngestionJob,
            IngestionJob.document_id == Document.id,
        )
        .where(
            Document.id == document_id,
            Document.workspace_id == workspace_id,
        )
    )

    row = session.execute(statement).one_or_none()

    if row is None:
        raise HTTPException(
            status_code=404,
            detail="Document not found.",
            headers={"Cache-Control": "no-store"},
        )

    if not has_permission(
        row.role,
        WorkspacePermission.READ_DOCUMENTS,
    ):
        raise HTTPException(
            status_code=403,
            detail="Access denied.",
            headers={"Cache-Control": "no-store"},
        )

    ingestion_status = row.ingestion_status or "not_queued"

    status = resolve_processing_status(
        storage_status=row.storage_status,
        ingestion_status=ingestion_status,
        chunk_count=row.chunk_count,
        embedded_chunks=row.embedded_chunks,
        queued_embeddings=row.queued_embeddings,
        running_embeddings=row.running_embeddings,
        failed_embeddings=row.failed_embeddings,
    )

    return DocumentProcessingResponse(
        document_id=row.document_id,
        workspace_id=row.workspace_id,
        storage_status=row.storage_status,
        ingestion_status=ingestion_status,
        status=status,
        page_count=row.page_count,
        chunk_count=row.chunk_count,
        embedded_chunks=row.embedded_chunks,
        queued_embeddings=row.queued_embeddings,
        running_embeddings=row.running_embeddings,
        failed_embeddings=row.failed_embeddings,
    )
