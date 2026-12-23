import os
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import document as document
from test_document_chunk_schema import session as session
from test_embedding_queue import claim, enqueue
from test_embedding_schema import (
    embedding_source as embedding_source,
)

from app.db.models import EmbeddingJob
from app.services.embedding_queue import (
    active_job,
    fail_job,
    recover_expired_job,
    renew_lease,
)
from app.services.ingestion_queue import database_now

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database tests require explicit opt-in",
)


@pytest.fixture
def running_job(session, embedding_source):
    job_id = enqueue(session, embedding_source)
    result = claim(session, embedding_source)

    assert result is not None

    return session.get(EmbeddingJob, job_id), result


def expire_job(session, job):
    job.lease_expires_at = database_now(session) - timedelta(seconds=1)
    session.flush()


def test_renew_lease(session, running_job):
    job, result = running_job
    old_expiry = job.lease_expires_at

    assert renew_lease(
        session,
        result,
        lease_seconds=300,
    )

    assert job.lease_expires_at > old_expiry
    assert job.lease_token == result.lease_token
    assert job.attempts == 1


def test_renew_lease_never_shortens(session, running_job):
    job, result = running_job
    old_expiry = job.lease_expires_at

    assert renew_lease(
        session,
        result,
        lease_seconds=1,
    )

    assert job.lease_expires_at == old_expiry


@pytest.mark.parametrize("condition", ["expired", "wrong_token"])
def test_renew_invalid_lease(session, running_job, condition):
    job, result = running_job

    if condition == "expired":
        expire_job(session, job)
    else:
        result = replace(result, lease_token=uuid4())

    assert not renew_lease(session, result)


@pytest.mark.parametrize("value", [0, 3601, True, 1.5])
def test_renew_invalid_duration(session, running_job, value):
    _, result = running_job

    with pytest.raises(ValueError, match="lease"):
        renew_lease(session, result, lease_seconds=value)


def test_retryable_failure(session, running_job):
    job, result = running_job
    before = database_now(session)

    assert fail_job(
        session,
        result,
        error_code="TEMPORARY_ERROR",
    )

    after = database_now(session)

    assert job.status == "queued"
    assert job.attempts == 1
    assert job.lease_token is None
    assert job.lease_expires_at is None
    assert job.finished_at is None
    assert job.last_error_code == "TEMPORARY_ERROR"

    assert (
        before + timedelta(seconds=5)
        <= job.available_at
        <= after + timedelta(seconds=5)
    )


def test_nonretryable_failure(session, running_job):
    job, result = running_job

    assert fail_job(
        session,
        result,
        error_code="INVALID_EMBEDDING_INPUT",
        retryable=False,
    )

    assert job.status == "failed"
    assert job.finished_at is not None
    assert job.lease_token is None
    assert job.lease_expires_at is None


def test_exhausted_attempts(session, embedding_source):
    job_id = enqueue(
        session,
        embedding_source,
        max_attempts=1,
    )

    result = claim(session, embedding_source)

    assert result is not None

    assert fail_job(
        session,
        result,
        error_code="TEMPORARY_ERROR",
    )

    job = session.get(EmbeddingJob, job_id)

    assert job.status == "failed"
    assert job.attempts == 1
    assert job.finished_at is not None


@pytest.mark.parametrize(
    "value",
    ["", "lowercase", "INVALID ERROR", "A" * 65, None],
)
def test_invalid_error_code(session, running_job, value):
    _, result = running_job

    with pytest.raises(ValueError, match="error code"):
        fail_job(session, result, error_code=value)


def test_invalid_retryable_flag(session, running_job):
    _, result = running_job

    with pytest.raises(ValueError, match="retryable"):
        fail_job(
            session,
            result,
            error_code="ERROR",
            retryable="yes",
        )


@pytest.mark.parametrize("condition", ["expired", "wrong_token"])
def test_failure_after_lease_loss(session, running_job, condition):
    job, result = running_job

    if condition == "expired":
        expire_job(session, job)
    else:
        result = replace(result, lease_token=uuid4())

    assert not fail_job(
        session,
        result,
        error_code="ERROR",
    )

    assert job.status == "running"


def test_recover_expired_job(session, running_job):
    job, result = running_job

    expire_job(session, job)

    recovered = recover_expired_job(
        session,
        result.profile_id,
    )

    assert recovered == job.id
    assert job.status == "queued"
    assert job.last_error_code == "LEASE_EXPIRED"
    assert job.lease_token is None
    assert job.lease_expires_at is None
    assert job.finished_at is None

    assert (
        recover_expired_job(
            session,
            result.profile_id,
        )
        is None
    )


def test_recover_last_attempt(session, embedding_source):
    job_id = enqueue(
        session,
        embedding_source,
        max_attempts=1,
    )

    result = claim(session, embedding_source)

    assert result is not None

    job = session.get(EmbeddingJob, job_id)
    expire_job(session, job)

    assert (
        recover_expired_job(
            session,
            result.profile_id,
        )
        == job_id
    )

    assert job.status == "failed"
    assert job.last_error_code == "LEASE_EXPIRED"
    assert job.finished_at is not None


def test_recovery_ignores_active_lease(session, running_job):
    job, result = running_job

    assert (
        recover_expired_job(
            session,
            result.profile_id,
        )
        is None
    )

    assert job.status == "running"


@pytest.mark.parametrize("filter_type", ["workspace", "profile"])
def test_recovery_filters(session, running_job, filter_type):
    job, result = running_job
    expire_job(session, job)

    profile_id = result.profile_id
    workspace_id = None

    if filter_type == "workspace":
        workspace_id = uuid4()
    else:
        profile_id = "f" * 64

    assert (
        recover_expired_job(
            session,
            profile_id,
            workspace_id=workspace_id,
        )
        is None
    )

    assert job.status == "running"


def test_recovery_ignores_deleting_document(session, running_job, document):
    job, result = running_job
    expire_job(session, job)

    document.status = "deleting"
    session.flush()

    assert (
        recover_expired_job(
            session,
            result.profile_id,
        )
        is None
    )


def test_reclaim_invalidates_stale_worker(session, running_job, embedding_source):
    job, first = running_job

    expire_job(session, job)

    assert (
        recover_expired_job(
            session,
            first.profile_id,
        )
        == job.id
    )

    job.available_at = database_now(session) - timedelta(seconds=1)

    session.flush()

    second = claim(session, embedding_source)

    assert second is not None
    assert second.job_id == first.job_id
    assert second.lease_token != first.lease_token
    assert second.attempt == 2

    assert active_job(session, first) is None
    assert not renew_lease(session, first)

    assert not fail_job(
        session,
        first,
        error_code="STALE_WORKER",
    )

    assert active_job(session, second) is not None
