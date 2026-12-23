import os
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import document as document
from test_document_chunk_schema import make_chunk
from test_document_chunk_schema import session as session
from test_embedding_persistence import make_result

from app.db.models import (
    Document,
    DocumentChunkEmbedding,
    EmbeddingJob,
    EmbeddingProfile,
    Workspace,
)
from app.db.session import build_session_factory
from app.embeddings.engine import EmbeddingEngineError
from app.embeddings.profile import EMBEDDING_PROFILE
from app.services.embedding_queue import (
    claim_next_job,
    enqueue_job,
)
from app.services.embedding_worker import (
    register_profile,
    run_one,
)
from app.services.ingestion_queue import database_now

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database tests require explicit opt-in.",
)


class FakeEngine:
    def __init__(self, profile, operation=None):
        self.profile = profile
        self.operation = operation

    def embed_chunk(self, text):
        if self.operation is not None:
            return self.operation(text)

        return (make_result(text, 0, len(text)),)


@pytest.fixture
def worker_source(session, document, chunk_engine):
    factory = build_session_factory(chunk_engine)

    document_id = document.id
    workspace_id = document.workspace_id

    spec = replace(
        EMBEDDING_PROFILE,
        model_id=f"test/worker-{uuid4().hex}",
    )

    chunk = make_chunk(document_id)
    session.add(chunk)
    session.flush()

    profile_id = register_profile(session, spec)

    job_id = enqueue_job(
        session,
        document_id,
        chunk.chunk_index,
        profile_id,
    )

    session.commit()

    try:
        yield factory, spec, workspace_id, document_id, job_id

    finally:
        session.rollback()

        with factory.begin() as cleanup:
            cleanup.execute(
                delete(Document).where(
                    Document.id == document_id,
                    Document.workspace_id == workspace_id,
                )
            )

            cleanup.execute(delete(Workspace).where(Workspace.id == workspace_id))

            cleanup.execute(
                delete(EmbeddingProfile).where(
                    EmbeddingProfile.profile_id == profile_id
                )
            )


def read_status(factory, job_id):
    with factory() as session:
        job = session.get(EmbeddingJob, job_id)

        return job.status, job.attempts, job.last_error_code


def test_register_profile_idempotent(worker_source):
    factory, spec, _, _, _ = worker_source

    with factory.begin() as session:
        first = register_profile(session, spec)
        second = register_profile(session, spec)

        assert first == second == spec.profile_id


def test_worker_success(worker_source):
    factory, spec, workspace, document_id, job_id = worker_source

    result = run_one(
        factory,
        FakeEngine(spec),
        workspace_id=workspace,
    )

    assert result.status == "succeeded"
    assert result.job_id == job_id
    assert result.segment_count == 1

    assert read_status(factory, job_id) == (
        "succeeded",
        1,
        None,
    )

    with factory() as session:
        count = session.scalar(
            select(func.count())
            .select_from(DocumentChunkEmbedding)
            .where(DocumentChunkEmbedding.document_id == document_id)
        )

        assert count == 1


def test_worker_idle(worker_source):
    factory, spec, _, _, _ = worker_source

    result = run_one(
        factory,
        FakeEngine(spec),
        workspace_id=uuid4(),
    )

    assert result.status == "idle"
    assert result.job_id is None


def test_worker_retry(worker_source):
    factory, spec, workspace, _, job_id = worker_source

    def fail_inference(text):
        raise EmbeddingEngineError("EMBEDDING_INFERENCE_FAILED")

    result = run_one(
        factory,
        FakeEngine(spec, fail_inference),
        workspace_id=workspace,
    )

    assert result.status == "retry_scheduled"

    assert read_status(factory, job_id) == (
        "queued",
        1,
        "EMBEDDING_ENGINE_ERROR",
    )


def test_worker_nonretryable_error(worker_source):
    factory, spec, workspace, _, job_id = worker_source

    def fail_inference(text):
        raise ValueError("INVALID_CHUNK_TEXT")

    result = run_one(
        factory,
        FakeEngine(spec, fail_inference),
        workspace_id=workspace,
    )

    assert result.status == "failed"

    assert read_status(factory, job_id) == (
        "failed",
        1,
        "INVALID_EMBEDDING_INPUT",
    )


def test_unexpected_engine_error(worker_source):
    factory, spec, workspace, _, job_id = worker_source

    def fail_inference(text):
        raise RuntimeError("simulated runtime failure")

    result = run_one(
        factory,
        FakeEngine(spec, fail_inference),
        workspace_id=workspace,
    )

    assert result.status == "retry_scheduled"

    assert read_status(factory, job_id) == (
        "queued",
        1,
        "EMBEDDING_INFERENCE_FAILED",
    )


def test_worker_invalid_result(worker_source):
    factory, spec, workspace, _, job_id = worker_source

    result = run_one(
        factory,
        FakeEngine(spec, lambda text: ()),
        workspace_id=workspace,
    )

    assert result.status == "failed"

    assert read_status(factory, job_id) == (
        "failed",
        1,
        "EMBEDDING_VALIDATION_FAILED",
    )


def test_inference_runs_without_document_lock(worker_source):
    factory, spec, workspace, document_id, _ = worker_source

    def infer(text):
        with factory.begin() as session:
            locked = session.scalar(
                select(Document)
                .where(Document.id == document_id)
                .with_for_update(nowait=True)
            )

            assert locked is not None

        return (make_result(text, 0, len(text)),)

    result = run_one(
        factory,
        FakeEngine(spec, infer),
        workspace_id=workspace,
    )

    assert result.status == "succeeded"


def test_lease_lost_during_inference(worker_source):
    factory, spec, workspace, _, job_id = worker_source

    def infer(text):
        with factory.begin() as session:
            job = session.get(EmbeddingJob, job_id)

            job.lease_expires_at = database_now(session) - timedelta(seconds=1)

        return (make_result(text, 0, len(text)),)

    result = run_one(
        factory,
        FakeEngine(spec, infer),
        workspace_id=workspace,
    )

    assert result.status == "lease_lost"
    assert read_status(factory, job_id)[0] == "running"


def test_worker_recovers_expired_job(worker_source):
    factory, spec, workspace, _, job_id = worker_source

    with factory.begin() as session:
        claimed = claim_next_job(
            session,
            spec.profile_id,
            workspace_id=workspace,
        )

        assert claimed is not None

        job = session.get(EmbeddingJob, job_id)

        job.lease_expires_at = database_now(session) - timedelta(seconds=1)

    result = run_one(
        factory,
        FakeEngine(spec),
        workspace_id=workspace,
    )

    assert result.status == "idle"
    assert result.recovered_job_id == job_id

    assert read_status(factory, job_id) == (
        "queued",
        1,
        "LEASE_EXPIRED",
    )


@pytest.mark.parametrize("duration", [0, 3601, True, 1.5])
def test_worker_invalid_lease(worker_source, duration):
    factory, spec, workspace, _, _ = worker_source

    with pytest.raises(ValueError, match="lease"):
        run_one(
            factory,
            FakeEngine(spec),
            lease_seconds=duration,
            workspace_id=workspace,
        )
