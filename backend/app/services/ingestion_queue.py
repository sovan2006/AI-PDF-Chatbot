import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models.document import Document
from app.db.models.ingestion_job import IngestionJob

DEFAULT_LEASE_SECONDS = 120

ERROR_CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


@dataclass(frozen=True, slots=True)
class JobClaim:
    job_id: UUID
    document_id: UUID
    workspace_id: UUID
    lease_token: UUID
    lease_expires_at: datetime
    attempt: int
    max_attempts: int


def database_now(session: Session) -> datetime:
    return session.execute(select(func.clock_timestamp())).scalar_one()


def validate_lease_seconds(lease_seconds: int) -> None:
    if not 1 <= lease_seconds <= 3600:
        raise ValueError("Invalid lease duration.")


def lock_document(
    session: Session,
    document_id: UUID,
) -> Document | None:
    statement = (
        select(Document)
        .where(Document.id == document_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    return session.scalars(statement).one_or_none()


def lock_job(
    session: Session,
    document_id: UUID,
) -> IngestionJob | None:
    statement = (
        select(IngestionJob)
        .where(IngestionJob.document_id == document_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    return session.scalars(statement).one_or_none()


def enqueue_job(
    session: Session,
    document_id: UUID,
    *,
    max_attempts: int = 3,
) -> UUID:
    if not 1 <= max_attempts <= 10:
        raise ValueError("Invalid maximum attempts.")

    document = lock_document(session, document_id)

    if document is None or document.status != "stored":
        raise ValueError("Document is not available for ingestion.")

    existing = lock_job(session, document_id)

    if existing is not None:
        return existing.id

    job = IngestionJob(
        document_id=document_id,
        status="queued",
        attempts=0,
        max_attempts=max_attempts,
        available_at=database_now(session),
    )

    session.add(job)
    session.flush()

    return job.id


def lock_candidate(
    session: Session,
    *,
    expired: bool = False,
    workspace_id: UUID | None = None,
) -> Document | None:
    now = database_now(session)

    statement = (
        select(Document)
        .join(
            IngestionJob,
            IngestionJob.document_id == Document.id,
        )
        .where(Document.status == "stored")
    )

    if expired:
        statement = statement.where(
            IngestionJob.status == "running",
            IngestionJob.lease_expires_at <= now,
        ).order_by(
            IngestionJob.lease_expires_at,
            IngestionJob.id,
        )
    else:
        statement = statement.where(
            IngestionJob.status == "queued",
            IngestionJob.available_at <= now,
            IngestionJob.attempts < IngestionJob.max_attempts,
        ).order_by(
            IngestionJob.available_at,
            IngestionJob.id,
        )

    if workspace_id is not None:
        statement = statement.where(Document.workspace_id == workspace_id)

    statement = (
        statement.limit(1)
        .with_for_update(of=Document, skip_locked=True)
        .execution_options(populate_existing=True)
    )

    return session.scalars(statement).one_or_none()


def claim_next_job(
    session: Session,
    *,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    workspace_id: UUID | None = None,
) -> JobClaim | None:
    validate_lease_seconds(lease_seconds)

    document = lock_candidate(
        session,
        workspace_id=workspace_id,
    )

    if document is None or document.status != "stored":
        return None

    job = lock_job(session, document.id)
    now = database_now(session)

    if (
        job is None
        or job.status != "queued"
        or job.available_at > now
        or job.attempts >= job.max_attempts
    ):
        return None

    token = uuid4()
    expires_at = now + timedelta(seconds=lease_seconds)

    job.status = "running"
    job.attempts += 1
    job.lease_token = token
    job.lease_expires_at = expires_at
    job.finished_at = None

    session.flush()

    return JobClaim(
        job_id=job.id,
        document_id=document.id,
        workspace_id=document.workspace_id,
        lease_token=token,
        lease_expires_at=expires_at,
        attempt=job.attempts,
        max_attempts=job.max_attempts,
    )


def active_job(
    session: Session,
    claim: JobClaim,
) -> IngestionJob | None:
    document = lock_document(
        session,
        claim.document_id,
    )

    if (
        document is None
        or document.workspace_id != claim.workspace_id
        or document.status != "stored"
    ):
        return None

    job = lock_job(session, document.id)
    now = database_now(session)

    if (
        job is None
        or job.id != claim.job_id
        or job.status != "running"
        or job.lease_token != claim.lease_token
        or job.lease_expires_at is None
        or job.lease_expires_at <= now
    ):
        return None

    return job


def renew_lease(
    session: Session,
    claim: JobClaim,
    *,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> bool:
    validate_lease_seconds(lease_seconds)

    job = active_job(session, claim)

    if job is None:
        return False

    job.lease_expires_at = database_now(session) + timedelta(seconds=lease_seconds)

    session.flush()
    return True


def clear_lease(job: IngestionJob) -> None:
    job.lease_token = None
    job.lease_expires_at = None


def complete_job(
    session: Session,
    claim: JobClaim,
) -> bool:
    job = active_job(session, claim)

    if job is None:
        return False

    job.status = "succeeded"
    job.finished_at = database_now(session)
    job.last_error_code = None

    clear_lease(job)
    session.flush()

    return True


def retry_delay_seconds(attempt: int) -> int:
    return min(300, 5 * 2 ** max(0, attempt - 1))


def apply_failure(
    job: IngestionJob,
    *,
    now: datetime,
    error_code: str,
    retryable: bool,
) -> None:
    clear_lease(job)

    job.last_error_code = error_code

    if retryable and job.attempts < job.max_attempts:
        job.status = "queued"
        job.finished_at = None
        job.available_at = now + timedelta(seconds=retry_delay_seconds(job.attempts))
    else:
        job.status = "failed"
        job.finished_at = now


def fail_job(
    session: Session,
    claim: JobClaim,
    *,
    error_code: str,
    retryable: bool = True,
) -> bool:
    if not ERROR_CODE_PATTERN.fullmatch(error_code):
        raise ValueError("Invalid ingestion error code.")

    job = active_job(session, claim)

    if job is None:
        return False

    apply_failure(
        job,
        now=database_now(session),
        error_code=error_code,
        retryable=retryable,
    )

    session.flush()

    return True


def recover_expired_job(
    session: Session,
    *,
    workspace_id: UUID | None = None,
) -> UUID | None:
    document = lock_candidate(
        session,
        expired=True,
        workspace_id=workspace_id,
    )

    if document is None or document.status != "stored":
        return None

    job = lock_job(session, document.id)
    now = database_now(session)

    if (
        job is None
        or job.status != "running"
        or job.lease_expires_at is None
        or job.lease_expires_at > now
    ):
        return None

    apply_failure(
        job,
        now=now,
        error_code="LEASE_EXPIRED",
        retryable=True,
    )

    session.flush()

    return job.id
