from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Document
from app.documents.download import (
    DownloadIntegrityError,
    DownloadTicket,
    verify_document,
)
from app.services.ingestion_queue import enqueue_job
from app.storage.base import (
    DocumentStorage,
    StorageError,
    StorageNotFound,
    document_storage_key,
)


@dataclass(frozen=True, slots=True)
class ReconciliationCandidate:
    document_id: UUID
    workspace_id: UUID
    status: str
    storage_key: str
    filename: str
    size_bytes: int
    sha256: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    document_id: UUID
    workspace_id: UUID
    previous_status: str
    action: str


def snapshot(document: Document) -> ReconciliationCandidate:
    return ReconciliationCandidate(
        document_id=document.id,
        workspace_id=document.workspace_id,
        status=document.status,
        storage_key=document.storage_key,
        filename=document.original_filename,
        size_bytes=document.size_bytes,
        sha256=document.sha256,
        updated_at=document.updated_at,
    )


def result(
    candidate: ReconciliationCandidate,
    action: str,
) -> ReconciliationResult:
    return ReconciliationResult(
        document_id=candidate.document_id,
        workspace_id=candidate.workspace_id,
        previous_status=candidate.status,
        action=action,
    )


def find_candidates(
    factory: sessionmaker[Session],
    *,
    older_than_minutes: int,
    limit: int,
    workspace_id: UUID | None = None,
) -> list[ReconciliationCandidate]:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=older_than_minutes)

    statement = (
        select(Document)
        .where(
            Document.status.in_(("pending", "deleting")),
            Document.updated_at <= cutoff,
        )
        .order_by(Document.updated_at, Document.id)
        .limit(limit)
    )

    if workspace_id is not None:
        statement = statement.where(Document.workspace_id == workspace_id)

    with factory() as session:
        return [snapshot(document) for document in session.scalars(statement).all()]


def transition_candidate(
    factory: sessionmaker[Session],
    candidate: ReconciliationCandidate,
    *,
    new_status: str | None,
) -> bool:
    with factory.begin() as session:
        statement = (
            select(Document)
            .where(
                Document.id == candidate.document_id,
                Document.workspace_id == candidate.workspace_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

        document = session.scalars(statement).one_or_none()

        if document is None or snapshot(document) != candidate:
            return False

        if new_status is None:
            session.delete(document)
        else:
            document.status = new_status

            if new_status == "stored":
                session.flush()
                enqueue_job(session, document.id)

        return True


def reconcile_candidate(
    factory: sessionmaker[Session],
    storage: DocumentStorage,
    candidate: ReconciliationCandidate,
    *,
    max_size_bytes: int,
) -> ReconciliationResult:
    expected_key = document_storage_key(
        candidate.workspace_id,
        candidate.document_id,
    )

    if candidate.storage_key != expected_key:
        return result(candidate, "deferred")

    if candidate.status == "pending":
        if not 0 < candidate.size_bytes <= max_size_bytes:
            return result(candidate, "deferred")

        ticket = DownloadTicket(
            storage_key=candidate.storage_key,
            filename=candidate.filename,
            size_bytes=candidate.size_bytes,
            sha256=candidate.sha256,
        )

        try:
            with verify_document(
                storage,
                ticket,
                max_size_bytes=max_size_bytes,
            ):
                pass

            new_status = "stored"
            action = "restored"

        except (StorageNotFound, DownloadIntegrityError):
            new_status = "failed"
            action = "marked_failed"

        except (
            StorageError,
            OSError,
            BotoCoreError,
            ClientError,
        ):
            return result(candidate, "deferred")

    elif candidate.status == "deleting":
        try:
            storage.delete(expected_key)

        except (
            StorageError,
            OSError,
            BotoCoreError,
            ClientError,
        ):
            return result(candidate, "deferred")

        new_status = None
        action = "deleted"

    else:
        return result(candidate, "skipped")

    try:
        changed = transition_candidate(
            factory,
            candidate,
            new_status=new_status,
        )

    except SQLAlchemyError:
        return result(candidate, "deferred")

    if not changed:
        return result(candidate, "changed")

    return result(candidate, action)


def reconcile_documents(
    factory: sessionmaker[Session],
    storage: DocumentStorage | None,
    *,
    apply: bool = False,
    older_than_minutes: int = 60,
    limit: int = 100,
    workspace_id: UUID | None = None,
    max_size_bytes: int = 25 * 1024 * 1024,
) -> list[ReconciliationResult]:
    if not 1 <= older_than_minutes <= 10080:
        raise ValueError("Invalid minimum document age.")

    if not 1 <= limit <= 500:
        raise ValueError("Invalid reconciliation batch size.")

    if apply and storage is None:
        raise ValueError("Storage required for reconciliation.")

    candidates = find_candidates(
        factory,
        older_than_minutes=older_than_minutes,
        limit=limit,
        workspace_id=workspace_id,
    )

    if not apply:
        return [
            result(
                candidate,
                "would_inspect_pending"
                if candidate.status == "pending"
                else "would_retry_delete",
            )
            for candidate in candidates
        ]

    assert storage is not None

    return [
        reconcile_candidate(
            factory,
            storage,
            candidate,
            max_size_bytes=max_size_bytes,
        )
        for candidate in candidates
    ]
