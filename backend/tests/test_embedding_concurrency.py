import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import func, select, text
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import document as document
from test_document_chunk_schema import make_chunk
from test_document_chunk_schema import session as session
from test_embedding_worker import worker_source as worker_source

from app.db.models import EmbeddingJob
from app.services.embedding_queue import claim_next_job
from app.services.embedding_scheduler import enqueue_next_missing_job

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


def configure_connection(session):
    session.execute(text("SET LOCAL lock_timeout = '2s'"))
    return session.scalar(select(func.pg_backend_pid()))


def add_second_chunk(factory, document_id):
    with factory.begin() as session:
        session.add(
            make_chunk(
                document_id,
                chunk_index=2,
                page_number=2,
                page_chunk_index=1,
            )
        )


def test_concurrent_claim_independent_connections(worker_source):
    factory, profile, workspace_id, _, job_id = worker_source

    start = Barrier(2, timeout=10)
    finish = Barrier(2, timeout=10)

    def claim():
        with factory.begin() as session:
            pid = configure_connection(session)

            start.wait()

            result = claim_next_job(
                session,
                profile_id=profile.profile_id,
                workspace_id=workspace_id,
                lease_seconds=120,
            )

            finish.wait()

            return pid, result

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(claim)
        second = executor.submit(claim)

        results = [
            first.result(timeout=20),
            second.result(timeout=20),
        ]

    assert results[0][0] != results[1][0]

    claims = [claim for _, claim in results if claim is not None]

    assert len(claims) == 1
    assert claims[0].job_id == job_id

    with factory() as session:
        job = session.get(EmbeddingJob, job_id)

        assert job.status == "running"
        assert job.attempts == 1
        assert job.lease_token == claims[0].lease_token


def test_concurrent_scheduler_independent_connections(worker_source):
    factory, profile, workspace_id, document_id, _ = worker_source

    add_second_chunk(factory, document_id)

    start = Barrier(2, timeout=10)
    finish = Barrier(2, timeout=10)

    def schedule():
        with factory.begin() as session:
            pid = configure_connection(session)

            start.wait()

            job_id = enqueue_next_missing_job(
                session,
                profile.profile_id,
                workspace_id=workspace_id,
            )

            finish.wait()

            return pid, job_id

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(schedule)
        second = executor.submit(schedule)

        results = [
            first.result(timeout=20),
            second.result(timeout=20),
        ]

    assert results[0][0] != results[1][0]

    jobs = [job_id for _, job_id in results if job_id is not None]

    assert len(jobs) == 1

    with factory() as session:
        rows = session.scalars(
            select(EmbeddingJob)
            .where(
                EmbeddingJob.document_id == document_id,
                EmbeddingJob.profile_id == profile.profile_id,
            )
            .order_by(EmbeddingJob.chunk_index)
        ).all()

        assert len(rows) == 2
        assert [row.chunk_index for row in rows] == [1, 2]
        assert rows[1].id == jobs[0]


def test_claim_rollback_releases_job(worker_source):
    factory, profile, workspace_id, _, job_id = worker_source

    with factory() as first:
        first_pid = configure_connection(first)

        claim = claim_next_job(
            first,
            profile_id=profile.profile_id,
            workspace_id=workspace_id,
        )

        assert claim is not None

        with factory.begin() as second:
            second_pid = configure_connection(second)

            assert first_pid != second_pid

            assert (
                claim_next_job(
                    second,
                    profile_id=profile.profile_id,
                    workspace_id=workspace_id,
                )
                is None
            )

        first.rollback()

    with factory.begin() as session:
        recovered = claim_next_job(
            session,
            profile_id=profile.profile_id,
            workspace_id=workspace_id,
        )

        assert recovered is not None
        assert recovered.job_id == job_id
        assert recovered.attempt == 1
        assert recovered.lease_token != claim.lease_token


def test_scheduler_rollback_allows_rescheduling(worker_source):
    factory, profile, workspace_id, document_id, _ = worker_source

    add_second_chunk(factory, document_id)

    with factory() as first:
        configure_connection(first)

        first_job = enqueue_next_missing_job(
            first,
            profile.profile_id,
            workspace_id=workspace_id,
        )

        assert first_job is not None

        with factory.begin() as second:
            configure_connection(second)

            assert (
                enqueue_next_missing_job(
                    second,
                    profile.profile_id,
                    workspace_id=workspace_id,
                )
                is None
            )

        first.rollback()

    with factory.begin() as session:
        second_job = enqueue_next_missing_job(
            session,
            profile.profile_id,
            workspace_id=workspace_id,
        )

        assert second_job is not None

        assert (
            enqueue_next_missing_job(
                session,
                profile.profile_id,
                workspace_id=workspace_id,
            )
            is None
        )

        assert session.get(EmbeddingJob, first_job) is None


def test_scheduler_skips_document_locked_by_claim(worker_source):
    factory, profile, workspace_id, document_id, _ = worker_source

    add_second_chunk(factory, document_id)

    with factory.begin() as worker:
        configure_connection(worker)

        claim = claim_next_job(
            worker,
            profile_id=profile.profile_id,
            workspace_id=workspace_id,
        )

        assert claim is not None

        with factory.begin() as scheduler:
            configure_connection(scheduler)

            assert (
                enqueue_next_missing_job(
                    scheduler,
                    profile.profile_id,
                    workspace_id=workspace_id,
                )
                is None
            )

    with factory.begin() as scheduler:
        job_id = enqueue_next_missing_job(
            scheduler,
            profile.profile_id,
            workspace_id=workspace_id,
        )

        assert job_id is not None

        job = scheduler.get(EmbeddingJob, job_id)

        assert job.chunk_index == 2
        assert job.status == "queued"
