import os
import time
from threading import Event
from threading import enumerate as active_threads

import pytest
from sqlalchemy import func, select
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import document as document
from test_document_chunk_schema import session as session
from test_embedding_persistence import make_result
from test_embedding_worker import (
    FakeEngine,
    read_status,
)
from test_embedding_worker import worker_source as worker_source

from app.db.models import DocumentChunkEmbedding, EmbeddingJob
from app.services import embedding_heartbeat
from app.services.embedding_worker import run_one
from app.services.ingestion_queue import database_now

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


def assert_thread_stopped(job_id):
    name = f"embedding-heartbeat-{job_id}"

    assert not any(thread.name == name for thread in active_threads())


def vector_count(factory, document_id):
    with factory() as session:
        return session.scalar(
            select(func.count())
            .select_from(DocumentChunkEmbedding)
            .where(DocumentChunkEmbedding.document_id == document_id)
        )


def test_heartbeat_keeps_long_inference_alive(worker_source):
    factory, spec, workspace_id, document_id, job_id = worker_source

    def infer(text):
        with factory() as session:
            job = session.get(EmbeddingJob, job_id)
            original_expiry = job.lease_expires_at

        deadline = time.monotonic() + 10
        renewed = False

        while time.monotonic() < deadline:
            with factory() as session:
                job = session.get(EmbeddingJob, job_id)
                now = database_now(session)

                if now >= original_expiry and job.lease_expires_at > now:
                    renewed = True
                    break

            time.sleep(0.1)

        assert renewed, "Heartbeat did not extend the original lease."

        return (make_result(text, 0, len(text)),)

    result = run_one(
        factory,
        FakeEngine(spec, infer),
        workspace_id=workspace_id,
        lease_seconds=3,
    )

    assert result.status == "succeeded"
    assert result.segment_count == 1

    assert read_status(factory, job_id) == (
        "succeeded",
        1,
        None,
    )

    assert vector_count(factory, document_id) == 1

    assert_thread_stopped(job_id)


@pytest.mark.parametrize("database_error", [False, True])
def test_heartbeat_failure_discards_inference(
    worker_source,
    monkeypatch,
    database_error,
):
    factory, spec, workspace_id, document_id, job_id = worker_source

    attempted = Event()

    def failed_renewal(*args, **kwargs):
        attempted.set()

        if database_error:
            raise RuntimeError("Simulated database failure")

        return False

    monkeypatch.setattr(
        embedding_heartbeat,
        "renew_lease",
        failed_renewal,
    )

    def infer(text):
        assert attempted.wait(timeout=8)

        return (make_result(text, 0, len(text)),)

    result = run_one(
        factory,
        FakeEngine(spec, infer),
        workspace_id=workspace_id,
        lease_seconds=3,
    )

    assert attempted.is_set(), "Heartbeat never attempted renewal."
    assert result.status == "lease_lost"
    assert vector_count(factory, document_id) == 0

    assert read_status(factory, job_id)[0] == "running"

    assert_thread_stopped(job_id)


def test_heartbeat_stops_after_success(worker_source):
    factory, spec, workspace_id, _, job_id = worker_source

    result = run_one(
        factory,
        FakeEngine(spec),
        workspace_id=workspace_id,
    )

    assert result.status == "succeeded"

    assert_thread_stopped(job_id)


def test_heartbeat_stops_after_inference_failure(worker_source):
    factory, spec, workspace_id, document_id, job_id = worker_source

    def fail(text):
        raise RuntimeError("Simulated inference failure")

    result = run_one(
        factory,
        FakeEngine(spec, fail),
        workspace_id=workspace_id,
    )

    assert result.status == "retry_scheduled"
    assert vector_count(factory, document_id) == 0

    assert_thread_stopped(job_id)


def test_heartbeat_stops_after_keyboard_interrupt(worker_source):
    factory, spec, workspace_id, document_id, job_id = worker_source

    def interrupt(text):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_one(
            factory,
            FakeEngine(spec, interrupt),
            workspace_id=workspace_id,
        )

    assert vector_count(factory, document_id) == 0
    assert read_status(factory, job_id)[0] == "running"

    assert_thread_stopped(job_id)


@pytest.mark.parametrize("duration", [0, 3601, True, 1.5])
def test_heartbeat_invalid_lease_duration(duration):
    with pytest.raises(ValueError, match="Invalid lease duration"):
        with embedding_heartbeat.keep_lease_alive(
            None,
            None,
            lease_seconds=duration,
        ):
            pytest.fail("Invalid heartbeat was started.")
