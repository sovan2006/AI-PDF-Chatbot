"""Automatically schedule missing document chunk embedding jobs."""

import re
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Document,
    DocumentChunk,
    EmbeddingJob,
    EmbeddingProfile,
    IngestionJob,
)
from app.services.embedding_queue import enqueue_job


def enqueue_next_missing_job(
    session: Session,
    profile_id: str,
    *,
    workspace_id: UUID | None = None,
    max_attempts: int = 3,
) -> UUID | None:
    """Schedule one eligible chunk for the specified embedding profile.

    The caller owns the transaction. Existing jobs are never reset.
    """

    if not isinstance(profile_id, str) or not re.fullmatch(r"[a-f0-9]{64}", profile_id):
        raise ValueError("Invalid embedding profile ID.")

    if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
        raise ValueError("Invalid maximum attempts.")

    registered_profile = session.scalar(
        select(EmbeddingProfile.profile_id).where(
            EmbeddingProfile.profile_id == profile_id
        )
    )

    if registered_profile is None:
        raise ValueError("Embedding profile is not registered.")

    existing_job = (
        select(EmbeddingJob.id)
        .where(
            EmbeddingJob.document_id == DocumentChunk.document_id,
            EmbeddingJob.chunk_index == DocumentChunk.chunk_index,
            EmbeddingJob.profile_id == profile_id,
        )
        .correlate(DocumentChunk)
        .exists()
    )

    missing_chunks = select(DocumentChunk.chunk_index).where(~existing_job)

    completed_ingestion = (
        select(IngestionJob.id)
        .where(
            IngestionJob.document_id == Document.id,
            IngestionJob.status == "succeeded",
        )
        .correlate(Document)
        .exists()
    )

    statement = select(Document).where(
        Document.status == "stored",
        completed_ingestion,
        missing_chunks.where(DocumentChunk.document_id == Document.id)
        .correlate(Document)
        .exists(),
    )

    if workspace_id is not None:
        statement = statement.where(Document.workspace_id == workspace_id)

    document = session.scalar(
        statement.order_by(Document.id)
        .limit(1)
        .with_for_update(of=Document, skip_locked=True)
        .execution_options(populate_existing=True)
    )

    if document is None or document.status != "stored":
        return None

    # Recheck eligibility after acquiring the document lock.
    ingestion_status = session.scalar(
        select(IngestionJob.status).where(IngestionJob.document_id == document.id)
    )

    if ingestion_status != "succeeded":
        return None

    chunk_index = session.scalar(
        missing_chunks.where(DocumentChunk.document_id == document.id)
        .order_by(DocumentChunk.chunk_index)
        .limit(1)
    )

    if chunk_index is None:
        return None

    return enqueue_job(
        session,
        document_id=document.id,
        chunk_index=chunk_index,
        profile_id=profile_id,
        max_attempts=max_attempts,
    )
