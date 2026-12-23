import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Document,
    DocumentChunk,
    EmbeddingJob,
    EmbeddingProfile,
    IngestionJob,
)
from app.services.ingestion_queue import (
    database_now,
    lock_document,
    retry_delay_seconds,
    validate_lease_seconds,
)

DEFAULT_LEASE_SECONDS = 120

PROFILE_PATTERN = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class EmbeddingJobClaim:
    job_id: UUID
    document_id: UUID
    workspace_id: UUID
    chunk_index: int
    chunk_sha256: str
    profile_id: str
    lease_token: UUID
    lease_expires_at: datetime
    attempt: int
    max_attempts: int


def validate_profile_id(profile_id: str) -> None:
    if not isinstance(profile_id, str):
        raise ValueError("Invalid embedding profile ID.")

    if not PROFILE_PATTERN.fullmatch(profile_id):
        raise ValueError("Invalid embedding profile ID.")


def ingestion_completed(
    session: Session,
    document_id: UUID,
) -> bool:
    statement = select(IngestionJob.id).where(
        IngestionJob.document_id == document_id,
        IngestionJob.status == "succeeded",
    )

    return session.scalar(statement) is not None


def source_checksum(
    session: Session,
    document_id: UUID,
    chunk_index: int,
) -> str | None:
    statement = select(DocumentChunk.sha256).where(
        DocumentChunk.document_id == document_id,
        DocumentChunk.chunk_index == chunk_index,
    )

    return session.scalar(statement)


def lock_job(
    session: Session,
    document_id: UUID,
    job_id: UUID,
) -> EmbeddingJob | None:
    statement = (
        select(EmbeddingJob)
        .where(
            EmbeddingJob.id == job_id,
            EmbeddingJob.document_id == document_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    return session.scalars(statement).one_or_none()


def enqueue_job(
    session: Session,
    document_id: UUID,
    chunk_index: int,
    profile_id: str,
    *,
    max_attempts: int = 3,
) -> UUID:
    validate_profile_id(profile_id)

    if type(chunk_index) is not int or not 1 <= chunk_index <= 20000:
        raise ValueError("Invalid chunk index.")

    if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
        raise ValueError("Invalid maximum attempts.")

    document = lock_document(session, document_id)

    if document is None or document.status != "stored":
        raise ValueError("Document is not available for embedding.")

    if not ingestion_completed(session, document_id):
        raise ValueError("Document ingestion is not complete.")

    checksum = source_checksum(
        session,
        document_id,
        chunk_index,
    )

    if checksum is None:
        raise ValueError("Document chunk does not exist.")

    profile = session.scalar(
        select(EmbeddingProfile.profile_id).where(
            EmbeddingProfile.profile_id == profile_id
        )
    )

    if profile is None:
        raise ValueError("Embedding profile does not exist.")

    existing = session.scalars(
        select(EmbeddingJob)
        .where(
            EmbeddingJob.document_id == document_id,
            EmbeddingJob.chunk_index == chunk_index,
            EmbeddingJob.profile_id == profile_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()

    if existing is not None:
        return existing.id

    job = EmbeddingJob(
        document_id=document_id,
        chunk_index=chunk_index,
        chunk_sha256=checksum,
        profile_id=profile_id,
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
    profile_id: str,
    *,
    workspace_id: UUID | None = None,
) -> tuple[Document, UUID] | None:
    now = database_now(session)

    statement = (
        select(Document, EmbeddingJob.id)
        .select_from(Document)
        .join(
            EmbeddingJob,
            EmbeddingJob.document_id == Document.id,
        )
        .join(
            IngestionJob,
            IngestionJob.document_id == Document.id,
        )
        .where(
            Document.status == "stored",
            IngestionJob.status == "succeeded",
            EmbeddingJob.profile_id == profile_id,
            EmbeddingJob.status == "queued",
            EmbeddingJob.available_at <= now,
            EmbeddingJob.attempts < EmbeddingJob.max_attempts,
        )
        .order_by(
            EmbeddingJob.available_at,
            EmbeddingJob.id,
        )
    )

    if workspace_id is not None:
        statement = statement.where(Document.workspace_id == workspace_id)

    statement = (
        statement.limit(1)
        .with_for_update(
            of=Document,
            skip_locked=True,
        )
        .execution_options(populate_existing=True)
    )

    row = session.execute(statement).one_or_none()

    if row is None:
        return None

    document, job_id = row
    return document, job_id


def claim_next_job(
    session: Session,
    profile_id: str,
    *,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    workspace_id: UUID | None = None,
) -> EmbeddingJobClaim | None:
    validate_profile_id(profile_id)

    if type(lease_seconds) is not int:
        raise ValueError("Invalid lease duration.")

    validate_lease_seconds(lease_seconds)

    candidate = lock_candidate(
        session,
        profile_id,
        workspace_id=workspace_id,
    )

    if candidate is None:
        return None

    document, job_id = candidate

    if document.status != "stored":
        return None

    if not ingestion_completed(session, document.id):
        return None

    job = lock_job(session, document.id, job_id)

    now = database_now(session)

    if (
        job is None
        or job.profile_id != profile_id
        or job.status != "queued"
        or job.available_at > now
        or job.attempts >= job.max_attempts
    ):
        return None

    checksum = source_checksum(
        session,
        job.document_id,
        job.chunk_index,
    )

    if checksum != job.chunk_sha256:
        return None

    token = uuid4()
    expires_at = now + timedelta(seconds=lease_seconds)

    job.status = "running"
    job.attempts += 1
    job.lease_token = token
    job.lease_expires_at = expires_at
    job.finished_at = None

    session.flush()

    return EmbeddingJobClaim(
        job_id=job.id,
        document_id=job.document_id,
        workspace_id=document.workspace_id,
        chunk_index=job.chunk_index,
        chunk_sha256=job.chunk_sha256,
        profile_id=job.profile_id,
        lease_token=token,
        lease_expires_at=expires_at,
        attempt=job.attempts,
        max_attempts=job.max_attempts,
    )


def active_job(
    session: Session,
    claim: EmbeddingJobClaim,
) -> EmbeddingJob | None:
    document = lock_document(
        session,
        claim.document_id,
    )

    if (
        document is None
        or document.status != "stored"
        or document.workspace_id != claim.workspace_id
    ):
        return None

    if not ingestion_completed(session, document.id):
        return None

    job = lock_job(
        session,
        claim.document_id,
        claim.job_id,
    )

    now = database_now(session)

    if (
        job is None
        or job.status != "running"
        or job.lease_token != claim.lease_token
        or job.lease_expires_at is None
        or job.lease_expires_at <= now
        or job.profile_id != claim.profile_id
        or job.chunk_index != claim.chunk_index
        or job.chunk_sha256 != claim.chunk_sha256
        or job.attempts != claim.attempt
        or job.max_attempts != claim.max_attempts
    ):
        return None

    checksum = source_checksum(
        session,
        claim.document_id,
        claim.chunk_index,
    )

    if checksum != claim.chunk_sha256:
        return None

    return job


ERROR_CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


def renew_lease(
    session: Session,
    claim: EmbeddingJobClaim,
    *,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> bool:
    if type(lease_seconds) is not int:
        raise ValueError("Invalid lease duration.")

    validate_lease_seconds(lease_seconds)

    job = active_job(session, claim)

    if job is None:
        return False

    now = database_now(session)

    if job.lease_expires_at is None or job.lease_expires_at <= now:
        return False

    expires_at = now + timedelta(seconds=lease_seconds)

    job.lease_expires_at = max(
        job.lease_expires_at,
        expires_at,
    )

    session.flush()
    return True


def _clear_lease(job: EmbeddingJob) -> None:
    job.lease_token = None
    job.lease_expires_at = None


def _apply_failure(
    job: EmbeddingJob,
    *,
    now: datetime,
    error_code: str,
    retryable: bool,
) -> None:
    _clear_lease(job)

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
    claim: EmbeddingJobClaim,
    *,
    error_code: str,
    retryable: bool = True,
) -> bool:
    if not isinstance(error_code, str) or not ERROR_CODE_PATTERN.fullmatch(error_code):
        raise ValueError("Invalid embedding error code.")

    if type(retryable) is not bool:
        raise ValueError("Invalid retryable flag.")

    job = active_job(session, claim)

    if job is None:
        return False

    now = database_now(session)

    if job.lease_expires_at is None or job.lease_expires_at <= now:
        return False

    _apply_failure(
        job,
        now=now,
        error_code=error_code,
        retryable=retryable,
    )

    session.flush()
    return True


def lock_expired_candidate(
    session: Session,
    profile_id: str,
    *,
    workspace_id: UUID | None = None,
) -> tuple[Document, UUID] | None:
    now = database_now(session)

    statement = (
        select(Document, EmbeddingJob.id)
        .select_from(Document)
        .join(
            EmbeddingJob,
            EmbeddingJob.document_id == Document.id,
        )
        .join(
            IngestionJob,
            IngestionJob.document_id == Document.id,
        )
        .where(
            Document.status == "stored",
            IngestionJob.status == "succeeded",
            EmbeddingJob.profile_id == profile_id,
            EmbeddingJob.status == "running",
            EmbeddingJob.lease_expires_at <= now,
        )
        .order_by(
            EmbeddingJob.lease_expires_at,
            EmbeddingJob.id,
        )
    )

    if workspace_id is not None:
        statement = statement.where(Document.workspace_id == workspace_id)

    statement = (
        statement.limit(1)
        .with_for_update(
            of=Document,
            skip_locked=True,
        )
        .execution_options(populate_existing=True)
    )

    row = session.execute(statement).one_or_none()

    if row is None:
        return None

    document, job_id = row
    return document, job_id


def recover_expired_job(
    session: Session,
    profile_id: str,
    *,
    workspace_id: UUID | None = None,
) -> UUID | None:
    validate_profile_id(profile_id)

    candidate = lock_expired_candidate(
        session,
        profile_id,
        workspace_id=workspace_id,
    )

    if candidate is None:
        return None

    document, job_id = candidate

    if document.status != "stored":
        return None

    if not ingestion_completed(session, document.id):
        return None

    job = lock_job(session, document.id, job_id)

    now = database_now(session)

    if (
        job is None
        or job.profile_id != profile_id
        or job.status != "running"
        or job.lease_expires_at is None
        or job.lease_expires_at > now
    ):
        return None

    if (
        source_checksum(
            session,
            job.document_id,
            job.chunk_index,
        )
        != job.chunk_sha256
    ):
        return None

    _apply_failure(
        job,
        now=now,
        error_code="LEASE_EXPIRED",
        retryable=True,
    )

    session.flush()
    return job.id
