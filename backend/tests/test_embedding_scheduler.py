import os
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import document as document
from test_document_chunk_schema import make_chunk
from test_document_chunk_schema import session as session
from test_embedding_schema import (
    embedding_source as embedding_source,
)
from test_embedding_schema import profile_values

from app.db.models import EmbeddingJob, EmbeddingProfile, IngestionJob
from app.services.embedding_scheduler import enqueue_next_missing_job

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


def schedule(session, document, profile, **kwargs):
    return enqueue_next_missing_job(
        session,
        profile.profile_id,
        workspace_id=document.workspace_id,
        **kwargs,
    )


def job_count(session, document_id):
    return session.scalar(
        select(func.count())
        .select_from(EmbeddingJob)
        .where(EmbeddingJob.document_id == document_id)
    )


def test_schedule_missing_job(session, document, embedding_source):
    chunk, profile = embedding_source

    job_id = schedule(session, document, profile)

    assert job_id is not None

    job = session.get(EmbeddingJob, job_id)

    assert job is not None
    assert job.status == "queued"
    assert job.document_id == document.id
    assert job.chunk_index == chunk.chunk_index
    assert job.profile_id == profile.profile_id
    assert job.chunk_sha256 == chunk.sha256
    assert job.attempts == 0
    assert job.max_attempts == 3


def test_scheduler_is_idempotent(session, document, embedding_source):
    _, profile = embedding_source

    assert schedule(session, document, profile) is not None
    assert schedule(session, document, profile) is None
    assert job_count(session, document.id) == 1


def test_scheduler_workspace_isolation(session, document, embedding_source):
    _, profile = embedding_source

    result = enqueue_next_missing_job(
        session,
        profile.profile_id,
        workspace_id=uuid4(),
    )

    assert result is None
    assert job_count(session, document.id) == 0


def test_scheduler_excludes_deleting_document(session, document, embedding_source):
    _, profile = embedding_source

    document.status = "deleting"
    session.flush()

    assert schedule(session, document, profile) is None
    assert job_count(session, document.id) == 0


def test_scheduler_requires_completed_ingestion(session, document, embedding_source):
    _, profile = embedding_source

    ingestion = session.scalar(
        select(IngestionJob).where(IngestionJob.document_id == document.id)
    )

    assert ingestion is not None

    ingestion.status = "queued"
    ingestion.attempts = 0
    ingestion.finished_at = None
    ingestion.last_error_code = None

    session.flush()

    assert schedule(session, document, profile) is None
    assert job_count(session, document.id) == 0


def test_scheduler_handles_multiple_chunks(session, document, embedding_source):
    _, profile = embedding_source

    session.add(
        make_chunk(
            document.id,
            chunk_index=2,
            page_number=2,
            page_chunk_index=1,
        )
    )
    session.flush()

    first_id = schedule(session, document, profile)
    second_id = schedule(session, document, profile)

    assert first_id is not None
    assert second_id is not None
    assert first_id != second_id

    first_job = session.get(EmbeddingJob, first_id)
    second_job = session.get(EmbeddingJob, second_id)

    assert first_job.chunk_index == 1
    assert second_job.chunk_index == 2

    assert schedule(session, document, profile) is None
    assert job_count(session, document.id) == 2


def test_scheduler_is_profile_specific(session, document, embedding_source):
    _, first_profile = embedding_source

    second_profile = EmbeddingProfile(**profile_values())

    session.add(second_profile)
    session.flush()

    first_id = schedule(session, document, first_profile)
    second_id = schedule(session, document, second_profile)

    assert first_id is not None
    assert second_id is not None
    assert first_id != second_id

    assert job_count(session, document.id) == 2


def test_scheduler_preserves_existing_job_configuration(
    session, document, embedding_source
):
    _, profile = embedding_source

    job_id = schedule(session, document, profile, max_attempts=5)

    assert job_id is not None

    assert schedule(session, document, profile, max_attempts=2) is None

    job = session.get(EmbeddingJob, job_id)

    assert job.max_attempts == 5
    assert job_count(session, document.id) == 1


def test_scheduler_unknown_profile(session, document):
    with pytest.raises(ValueError, match="not registered"):
        enqueue_next_missing_job(
            session,
            "f" * 64,
            workspace_id=document.workspace_id,
        )


@pytest.mark.parametrize("profile_id", ["", "invalid", "z" * 64])
def test_scheduler_invalid_profile_id(session, profile_id):
    with pytest.raises(ValueError, match="Invalid embedding profile"):
        enqueue_next_missing_job(session, profile_id)


@pytest.mark.parametrize("max_attempts", [0, 11, -1, True, 1.5])
def test_scheduler_invalid_max_attempts(
    session, document, embedding_source, max_attempts
):
    _, profile = embedding_source

    with pytest.raises(ValueError, match="Invalid maximum attempts"):
        schedule(
            session,
            document,
            profile,
            max_attempts=max_attempts,
        )
