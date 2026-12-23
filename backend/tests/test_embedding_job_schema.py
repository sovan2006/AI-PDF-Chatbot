import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import document as document
from test_document_chunk_schema import session as session
from test_embedding_schema import (
    embedding_source as embedding_source,
)

from app.db.models import EmbeddingJob

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database tests require explicit opt-in",
)

NOW = datetime.now(UTC)


def job_values(source, **changes):
    chunk, profile = source

    values = {
        "document_id": chunk.document_id,
        "chunk_index": chunk.chunk_index,
        "chunk_sha256": chunk.sha256,
        "profile_id": profile.profile_id,
    }

    values.update(changes)
    return values


def add_job(session, source, **changes):
    job = EmbeddingJob(**job_values(source, **changes))
    session.add(job)
    session.flush()
    return job


def assert_invalid(session, statement, expected):
    with pytest.raises(IntegrityError) as error:
        with session.begin_nested():
            session.execute(statement)

    actual = error.value.orig.diag.constraint_name

    if isinstance(expected, tuple):
        assert actual in expected
    else:
        assert actual == expected


def test_embedding_job_defaults(session, embedding_source):
    job = add_job(session, embedding_source)

    assert job.id is not None
    assert job.status == "queued"
    assert job.attempts == 0
    assert job.max_attempts == 3
    assert job.lease_token is None
    assert job.lease_expires_at is None
    assert job.finished_at is None
    assert job.available_at is not None
    assert job.created_at is not None
    assert job.updated_at is not None


@pytest.mark.parametrize(
    "changes",
    [
        {
            "status": "running",
            "attempts": 1,
            "lease_token": uuid4(),
            "lease_expires_at": NOW,
        },
        {
            "status": "succeeded",
            "attempts": 1,
            "finished_at": NOW,
        },
        {
            "status": "failed",
            "attempts": 3,
            "finished_at": NOW,
            "last_error_code": "ATTEMPTS_EXHAUSTED",
        },
        {
            "status": "queued",
            "attempts": 1,
            "last_error_code": "RETRYABLE_ERROR",
        },
    ],
)
def test_valid_job_states(session, embedding_source, changes):
    job = add_job(session, embedding_source, **changes)

    assert job.status == changes["status"]
    assert job.attempts == changes["attempts"]


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        (
            {"status": "unknown", "attempts": 1},
            (
                "ck_embedding_jobs_valid_status",
                "ck_embedding_jobs_valid_finished_state",
            ),
        ),
        (
            {"attempts": -1},
            "ck_embedding_jobs_valid_attempts",
        ),
        (
            {"max_attempts": 11},
            "ck_embedding_jobs_valid_max_attempts",
        ),
        (
            {"status": "queued", "attempts": 3},
            "ck_embedding_jobs_valid_attempt_state",
        ),
        (
            {
                "status": "running",
                "attempts": 0,
                "lease_token": uuid4(),
                "lease_expires_at": NOW,
            },
            "ck_embedding_jobs_valid_attempt_state",
        ),
        (
            {"status": "running", "attempts": 1},
            "ck_embedding_jobs_valid_lease_state",
        ),
        (
            {"lease_token": uuid4()},
            "ck_embedding_jobs_valid_lease_state",
        ),
        (
            {"status": "succeeded", "attempts": 1},
            "ck_embedding_jobs_valid_finished_state",
        ),
        (
            {"finished_at": NOW},
            "ck_embedding_jobs_valid_finished_state",
        ),
        (
            {
                "status": "failed",
                "attempts": 1,
                "finished_at": NOW,
            },
            "ck_embedding_jobs_valid_terminal_error",
        ),
        (
            {
                "status": "succeeded",
                "attempts": 1,
                "finished_at": NOW,
                "last_error_code": "ERROR",
            },
            "ck_embedding_jobs_valid_terminal_error",
        ),
        (
            {"last_error_code": "invalid error"},
            "ck_embedding_jobs_valid_error_code",
        ),
        (
            {"chunk_sha256": "invalid"},
            "ck_embedding_jobs_valid_chunk_sha256",
        ),
        (
            {"chunk_index": 0},
            "ck_embedding_jobs_valid_chunk_index",
        ),
    ],
)
def test_job_constraints(session, embedding_source, changes, constraint):
    statement = insert(EmbeddingJob).values(**job_values(embedding_source, **changes))

    assert_invalid(session, statement, constraint)


def test_duplicate_chunk_profile(session, embedding_source):
    add_job(session, embedding_source)

    statement = insert(EmbeddingJob).values(**job_values(embedding_source))

    assert_invalid(
        session,
        statement,
        "uq_embedding_jobs_chunk_profile",
    )


def test_invalid_source_checksum(session, embedding_source):
    statement = insert(EmbeddingJob).values(
        **job_values(embedding_source, chunk_sha256="f" * 64)
    )

    assert_invalid(
        session,
        statement,
        "fk_embedding_jobs_source_chunk",
    )


def test_unknown_profile(session, embedding_source):
    statement = insert(EmbeddingJob).values(
        **job_values(embedding_source, profile_id="f" * 64)
    )

    assert_invalid(
        session,
        statement,
        "fk_embedding_jobs_profile",
    )


def test_chunk_deletion_cascades(session, embedding_source):
    chunk, _ = embedding_source
    job = add_job(session, embedding_source)
    job_id = job.id
    model = type(chunk)

    session.execute(
        delete(model).where(
            model.document_id == chunk.document_id,
            model.chunk_index == chunk.chunk_index,
        )
    )

    session.flush()

    assert (
        session.scalar(select(EmbeddingJob.id).where(EmbeddingJob.id == job_id)) is None
    )


def test_profile_deletion_restricted(session, embedding_source):
    _, profile = embedding_source
    add_job(session, embedding_source)
    model = type(profile)

    statement = delete(model).where(model.profile_id == profile.profile_id)

    assert_invalid(
        session,
        statement,
        "fk_embedding_jobs_profile",
    )
