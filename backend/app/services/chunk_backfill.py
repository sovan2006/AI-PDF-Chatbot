from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.db.models.document import Document
from app.db.models.document_chunk import DocumentChunk
from app.db.models.document_page import DocumentPage
from app.db.models.ingestion_job import IngestionJob
from app.services.document_chunks import (
    plan_document_chunks,
    prepare_chunk_records,
)

DEFAULT_BATCH_LIMIT = 10
MAX_BATCH_LIMIT = 100


@dataclass(frozen=True, slots=True)
class BackfillResult:
    scanned: int = 0
    eligible: int = 0
    backfilled: int = 0
    skipped_invalid: int = 0
    skipped_changed: int = 0
    chunks_planned: int = 0
    chunks_written: int = 0
    next_after_document_id: UUID | None = None


def backfill_chunks(
    session: Session,
    *,
    workspace_id: UUID | None = None,
    limit: int = DEFAULT_BATCH_LIMIT,
    after_document_id: UUID | None = None,
    dry_run: bool = True,
) -> BackfillResult:
    """
    Generate missing chunks for successfully ingested documents.

    The caller owns the transaction.

    Existing chunks, page records and ingestion job state
    are never modified by this service.
    """

    if type(limit) is not int or not 1 <= limit <= MAX_BATCH_LIMIT:
        raise ValueError("INVALID_BACKFILL_LIMIT")

    succeeded_job = (
        select(IngestionJob.id)
        .where(
            IngestionJob.document_id == Document.id,
            IngestionJob.status == "succeeded",
        )
        .exists()
    )

    existing_chunks = (
        select(DocumentChunk.document_id)
        .where(DocumentChunk.document_id == Document.id)
        .exists()
    )

    statement = select(Document).where(
        Document.status == "stored",
        succeeded_job,
        ~existing_chunks,
    )

    if workspace_id is not None:
        statement = statement.where(Document.workspace_id == workspace_id)

    if after_document_id is not None:
        statement = statement.where(Document.id > after_document_id)

    statement = (
        statement.order_by(Document.id)
        .limit(limit)
        .execution_options(populate_existing=True)
    )

    if not dry_run:
        statement = statement.with_for_update(
            of=Document,
            skip_locked=True,
        )

    documents = session.scalars(statement).all()

    eligible = 0
    backfilled = 0
    skipped_invalid = 0
    skipped_changed = 0
    chunks_planned = 0
    chunks_written = 0

    for document in documents:
        job_statement = (
            select(IngestionJob)
            .where(IngestionJob.document_id == document.id)
            .execution_options(populate_existing=True)
        )

        if not dry_run:
            job_statement = job_statement.with_for_update()

        job = session.scalar(job_statement)

        existing = session.scalar(
            select(DocumentChunk.document_id)
            .where(DocumentChunk.document_id == document.id)
            .limit(1)
        )

        if (
            document.status != "stored"
            or job is None
            or job.status != "succeeded"
            or existing is not None
        ):
            skipped_changed += 1
            continue

        pages = session.scalars(
            select(DocumentPage)
            .where(DocumentPage.document_id == document.id)
            .order_by(DocumentPage.page_number)
            .execution_options(populate_existing=True)
        ).all()

        try:
            chunks = plan_document_chunks(
                document.id,
                pages,
            )

            records = prepare_chunk_records(
                document.id,
                pages,
                chunks,
            )

        except ValueError:
            skipped_invalid += 1
            continue

        eligible += 1
        chunks_planned += len(records)

        if dry_run:
            continue

        session.execute(
            insert(DocumentChunk),
            records,
        )

        session.flush()

        backfilled += 1
        chunks_written += len(records)

    return BackfillResult(
        scanned=len(documents),
        eligible=eligible,
        backfilled=backfilled,
        skipped_invalid=skipped_invalid,
        skipped_changed=skipped_changed,
        chunks_planned=chunks_planned,
        chunks_written=chunks_written,
        next_after_document_id=(documents[-1].id if documents else None),
    )
