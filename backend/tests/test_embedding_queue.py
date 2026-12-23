import os
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import document as document
from test_document_chunk_schema import session as session
from test_embedding_schema import (
    embedding_source as embedding_source,
)

from app.db.models import EmbeddingJob
from app.services.embedding_queue import (
    active_job,
    claim_next_job,
    enqueue_job,
)
from app.services.ingestion_queue import database_now

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database tests require explicit opt-in",
)


def enqueue(session, source, **kwargs):
    chunk, profile = source

    return enqueue_job(
        session,
        chunk.document_id,
        chunk.chunk_index,
        profile.profile_id,
        **kwargs,
    )


def claim(session, source, **kwargs):
    _, profile = source

    return claim_next_job(
        session,
        profile.profile_id,
        **kwargs,
    )


def test_enqueue_embedding_job(session, embedding_source):
    chunk, profile = embedding_source

    job_id = enqueue(session, embedding_source)
    job = session.get(EmbeddingJob, job_id)

    assert job.status == "queued"
    assert job.attempts == 0
    assert job.document_id == chunk.document_id
    assert job.chunk_index == chunk.chunk_index
    assert job.chunk_sha256 == chunk.sha256
    assert job.profile_id == profile.profile_id


def test_enqueue_idempotent(session, embedding_source):
    first = enqueue(session, embedding_source)

    second = enqueue(
        session,
        embedding_source,
        max_attempts=5,
    )

    assert first == second
    assert session.get(EmbeddingJob, first).max_attempts == 3


def test_unknown_document(session, embedding_source):
    _, profile = embedding_source

    with pytest.raises(ValueError, match="Document"):
        enqueue_job(
            session,
            uuid4(),
            1,
            profile.profile_id,
        )


def test_unknown_chunk(session, embedding_source):
    chunk, profile = embedding_source

    with pytest.raises(ValueError, match="chunk"):
        enqueue_job(
            session,
            chunk.document_id,
            20000,
            profile.profile_id,
        )


def test_unknown_profile(session, embedding_source):
    chunk, _ = embedding_source

    with pytest.raises(ValueError, match="profile"):
        enqueue_job(
            session,
            chunk.document_id,
            chunk.chunk_index,
            "f" * 64,
        )


@pytest.mark.parametrize("value", [0, -1, 11, True, 1.5])
def test_invalid_max_attempts(session, embedding_source, value):
    with pytest.raises(ValueError, match="attempts"):
        enqueue(
            session,
            embedding_source,
            max_attempts=value,
        )


@pytest.mark.parametrize("value", [0, -1, 20001, True])
def test_invalid_chunk_index(session, embedding_source, value):
    chunk, profile = embedding_source

    with pytest.raises(ValueError, match="chunk index"):
        enqueue_job(
            session,
            chunk.document_id,
            value,
            profile.profile_id,
        )


@pytest.mark.parametrize(
    "value",
    ["invalid", "", "A" * 64, None],
)
def test_invalid_profile_id(session, embedding_source, value):
    chunk, _ = embedding_source

    with pytest.raises(ValueError, match="profile ID"):
        enqueue_job(
            session,
            chunk.document_id,
            chunk.chunk_index,
            value,
        )


def test_claim_embedding_job(session, embedding_source, document):
    job_id = enqueue(session, embedding_source)

    result = claim(
        session,
        embedding_source,
        lease_seconds=120,
        workspace_id=document.workspace_id,
    )

    assert result is not None
    assert result.job_id == job_id
    assert result.attempt == 1
    assert result.workspace_id == document.workspace_id
    assert result.lease_expires_at > database_now(session)

    job = session.get(EmbeddingJob, job_id)

    assert job.status == "running"
    assert job.lease_token == result.lease_token


def test_running_job_cannot_claim_twice(session, embedding_source):
    enqueue(session, embedding_source)

    assert claim(session, embedding_source) is not None
    assert claim(session, embedding_source) is None


def test_delayed_job_not_claimable(session, embedding_source):
    job_id = enqueue(session, embedding_source)
    job = session.get(EmbeddingJob, job_id)

    job.available_at = database_now(session) + timedelta(hours=1)

    session.flush()

    assert claim(session, embedding_source) is None


def test_workspace_filter(session, embedding_source):
    enqueue(session, embedding_source)

    assert (
        claim(
            session,
            embedding_source,
            workspace_id=uuid4(),
        )
        is None
    )


def test_profile_filter(session, embedding_source):
    enqueue(session, embedding_source)

    assert claim_next_job(session, "f" * 64) is None


def test_active_claim(session, embedding_source):
    job_id = enqueue(session, embedding_source)
    result = claim(session, embedding_source)

    assert result is not None
    assert active_job(session, result).id == job_id


@pytest.mark.parametrize(
    "field",
    [
        "job_id",
        "lease_token",
        "workspace_id",
        "profile_id",
        "chunk_sha256",
        "chunk_index",
        "attempt",
        "max_attempts",
    ],
)
def test_invalid_claim(session, embedding_source, field):
    enqueue(session, embedding_source)
    result = claim(session, embedding_source)

    assert result is not None

    values = {
        "job_id": uuid4(),
        "lease_token": uuid4(),
        "workspace_id": uuid4(),
        "profile_id": "f" * 64,
        "chunk_sha256": "f" * 64,
        "chunk_index": result.chunk_index + 1,
        "attempt": result.attempt + 1,
        "max_attempts": result.max_attempts + 1,
    }

    invalid = replace(result, **{field: values[field]})

    assert active_job(session, invalid) is None


def test_expired_lease(session, embedding_source):
    job_id = enqueue(session, embedding_source)
    result = claim(session, embedding_source)

    assert result is not None

    job = session.get(EmbeddingJob, job_id)

    job.lease_expires_at = database_now(session) - timedelta(seconds=1)

    session.flush()

    assert active_job(session, result) is None


@pytest.mark.parametrize("value", [0, -1, 3601, True, 1.5])
def test_invalid_lease_duration(session, embedding_source, value):
    with pytest.raises(ValueError, match="lease"):
        claim(
            session,
            embedding_source,
            lease_seconds=value,
        )


def test_deleting_document_not_claimed(session, embedding_source, document):
    enqueue(session, embedding_source)

    document.status = "deleting"
    session.flush()

    assert claim(session, embedding_source) is None


def test_deleting_document_invalidates_claim(session, embedding_source, document):
    enqueue(session, embedding_source)
    result = claim(session, embedding_source)

    assert result is not None

    document.status = "deleting"
    session.flush()

    assert active_job(session, result) is None
