from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models.document import Document
from app.db.models.ingestion_job import IngestionJob
from app.services.ingestion_queue import enqueue_job


@dataclass(frozen=True, slots=True)
class BackfillResult:
    selected: int
    enqueued: int
    skipped: int
    remaining: int


def eligible_documents(
    workspace_id: UUID | None = None,
):
    existing_job = (
        select(IngestionJob.id).where(IngestionJob.document_id == Document.id).exists()
    )

    statement = select(Document).where(
        Document.status == "stored",
        ~existing_job,
    )

    if workspace_id is not None:
        statement = statement.where(Document.workspace_id == workspace_id)

    return statement


def backfill_jobs(
    session: Session,
    *,
    workspace_id: UUID | None = None,
    apply: bool = False,
    limit: int = 100,
) -> BackfillResult:
    if not 1 <= limit <= 500:
        raise ValueError("Backfill limit must be between 1 and 500.")

    eligible = eligible_documents(workspace_id)

    statement = eligible.order_by(
        Document.created_at,
        Document.id,
    ).limit(limit)

    if apply:
        statement = statement.with_for_update(
            of=Document,
            skip_locked=True,
        ).execution_options(populate_existing=True)

    documents = session.scalars(statement).all()

    enqueued = 0
    skipped = 0

    if apply:
        for document in documents:
            if document.status != "stored":
                skipped += 1
                continue

            job_id = session.scalar(
                select(IngestionJob.id).where(IngestionJob.document_id == document.id)
            )

            if job_id is not None:
                skipped += 1
                continue

            enqueue_job(session, document.id)
            enqueued += 1

        session.flush()

    remaining = session.scalar(select(func.count()).select_from(eligible.subquery()))

    return BackfillResult(
        selected=len(documents),
        enqueued=enqueued,
        skipped=skipped,
        remaining=int(remaining or 0),
    )
