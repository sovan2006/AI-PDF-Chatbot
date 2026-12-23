from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import EmbeddingProfile
from app.embeddings.engine import (
    EmbeddingEngine,
    EmbeddingEngineError,
)
from app.embeddings.profile import EmbeddingProfileSpec
from app.services.embedding_heartbeat import keep_lease_alive
from app.services.embedding_persistence import (
    load_claimed_chunk,
    persist_embeddings,
)
from app.services.embedding_queue import (
    DEFAULT_LEASE_SECONDS,
    EmbeddingJobClaim,
    claim_next_job,
    fail_job,
    recover_expired_job,
    renew_lease,
)

WorkerStatus = Literal[
    "idle",
    "succeeded",
    "retry_scheduled",
    "failed",
    "lease_lost",
]


@dataclass(frozen=True, slots=True)
class WorkerResult:
    status: WorkerStatus
    job_id: UUID | None = None
    recovered_job_id: UUID | None = None
    segment_count: int = 0
    error_code: str | None = None


def register_profile(
    session: Session,
    profile: EmbeddingProfileSpec,
) -> str:
    values = profile.database_values()

    statement = insert(EmbeddingProfile).values(**values).on_conflict_do_nothing()

    session.execute(statement)

    stored = session.get(
        EmbeddingProfile,
        profile.profile_id,
        populate_existing=True,
    )

    if stored is None:
        raise ValueError("EMBEDDING_PROFILE_VERSION_CONFLICT")

    if any(getattr(stored, field) != expected for field, expected in values.items()):
        raise ValueError("EMBEDDING_PROFILE_METADATA_MISMATCH")

    return profile.profile_id


def _record_failure(
    factory: sessionmaker[Session],
    claim: EmbeddingJobClaim,
    *,
    error_code: str,
    retryable: bool,
    recovered_job_id: UUID | None,
) -> WorkerResult:
    with factory.begin() as session:
        recorded = fail_job(
            session,
            claim,
            error_code=error_code,
            retryable=retryable,
        )

    if not recorded:
        return WorkerResult(
            status="lease_lost",
            job_id=claim.job_id,
            recovered_job_id=recovered_job_id,
        )

    status: WorkerStatus = (
        "retry_scheduled"
        if retryable and claim.attempt < claim.max_attempts
        else "failed"
    )

    return WorkerResult(
        status=status,
        job_id=claim.job_id,
        recovered_job_id=recovered_job_id,
        error_code=error_code,
    )


def run_one(
    factory: sessionmaker[Session],
    engine: EmbeddingEngine,
    *,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    workspace_id: UUID | None = None,
) -> WorkerResult:
    if type(lease_seconds) is not int or not 1 <= lease_seconds <= 3600:
        raise ValueError("Invalid lease duration.")

    profile = engine.profile

    # Recover one expired job per iteration.
    with factory.begin() as session:
        recovered = recover_expired_job(
            session,
            profile.profile_id,
            workspace_id=workspace_id,
        )

    # Claim and commit before loading source text.
    with factory.begin() as session:
        claim = claim_next_job(
            session,
            profile.profile_id,
            lease_seconds=lease_seconds,
            workspace_id=workspace_id,
        )

    if claim is None:
        return WorkerResult(
            status="idle",
            recovered_job_id=recovered,
        )

    try:
        with factory.begin() as session:
            source = load_claimed_chunk(
                session,
                claim,
            )

            if source is not None:
                renewed = renew_lease(
                    session,
                    claim,
                    lease_seconds=lease_seconds,
                )
            else:
                renewed = False

    except ValueError:
        return _record_failure(
            factory,
            claim,
            error_code="EMBEDDING_SOURCE_INVALID",
            retryable=False,
            recovered_job_id=recovered,
        )

    if source is None or not renewed:
        return WorkerResult(
            status="lease_lost",
            job_id=claim.job_id,
            recovered_job_id=recovered,
        )

    failure = None

    with keep_lease_alive(
        factory, claim, lease_seconds=lease_seconds
    ) as heartbeat_lost:
        try:
            results = engine.embed_chunk(source)
        except EmbeddingEngineError as exc:
            failure = (
                "EMBEDDING_ENGINE_ERROR",
                str(exc) == "EMBEDDING_INFERENCE_FAILED",
            )
        except ValueError:
            failure = ("INVALID_EMBEDDING_INPUT", False)
        except Exception:
            failure = ("EMBEDDING_INFERENCE_FAILED", True)

    if heartbeat_lost.is_set():
        return WorkerResult(
            status="lease_lost",
            job_id=claim.job_id,
            recovered_job_id=recovered,
        )

    if failure is not None:
        return _record_failure(
            factory,
            claim,
            error_code=failure[0],
            retryable=failure[1],
            recovered_job_id=recovered,
        )

    try:
        with factory.begin() as session:
            completed = persist_embeddings(
                session,
                claim,
                results,
                profile=profile,
            )

    except ValueError:
        return _record_failure(
            factory,
            claim,
            error_code="EMBEDDING_VALIDATION_FAILED",
            retryable=False,
            recovered_job_id=recovered,
        )

    if not completed:
        return WorkerResult(
            status="lease_lost",
            job_id=claim.job_id,
            recovered_job_id=recovered,
        )

    return WorkerResult(
        status="succeeded",
        job_id=claim.job_id,
        recovered_job_id=recovered,
        segment_count=len(results),
    )
