import os
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url

from app.db.models import Document, Workspace
from app.db.models.ingestion_job import IngestionJob
from app.db.session import build_engine, build_session_factory
from app.db.settings import DatabaseSettings
from app.services.ingestion_queue import (
    claim_next_job,
    complete_job,
    database_now,
    enqueue_job,
    fail_job,
    recover_expired_job,
    renew_lease,
    retry_delay_seconds,
)
from app.storage.base import document_storage_key

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


@pytest.fixture(scope="module")
def queue_engine():
    settings = DatabaseSettings()
    url = make_url(settings.database_url.get_secret_value())

    assert url.host in {"localhost", "127.0.0.1"}
    assert url.database == "documind"
    assert url.username == "documind_app"

    engine = build_engine(settings)

    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def session(queue_engine):
    factory = build_session_factory(queue_engine)

    with factory() as db_session:
        try:
            yield db_session
        finally:
            db_session.rollback()


@pytest.fixture
def document(session):
    workspace = Workspace(name="Queue Integration Test")

    session.add(workspace)
    session.flush()

    document_id = uuid4()

    value = Document(
        id=document_id,
        workspace_id=workspace.id,
        original_filename="queue-test.pdf",
        content_type="application/pdf",
        size_bytes=1024,
        sha256="a" * 64,
        storage_key=document_storage_key(
            workspace.id,
            document_id,
        ),
        status="stored",
    )

    session.add(value)
    session.flush()

    return value


def enqueue_and_claim(session, document, max_attempts=3):
    job_id = enqueue_job(
        session,
        document.id,
        max_attempts=max_attempts,
    )

    claim = claim_next_job(
        session,
        workspace_id=document.workspace_id,
    )

    assert claim is not None
    assert claim.job_id == job_id

    return claim


def test_enqueue_is_idempotent(session, document):
    first = enqueue_job(session, document.id)
    second = enqueue_job(session, document.id)

    assert first == second

    job = session.get(IngestionJob, first)

    assert job.status == "queued"
    assert job.attempts == 0


def test_pending_document_cannot_enqueue(session, document):
    document.status = "pending"
    session.flush()

    with pytest.raises(ValueError):
        enqueue_job(session, document.id)


def test_claim_job(session, document):
    claim = enqueue_and_claim(session, document)

    job = session.get(IngestionJob, claim.job_id)

    assert job.status == "running"
    assert job.attempts == 1
    assert job.lease_token == claim.lease_token

    assert job.lease_expires_at > database_now(session)


def test_running_job_cannot_claim_twice(session, document):
    enqueue_and_claim(session, document)

    second = claim_next_job(
        session,
        workspace_id=document.workspace_id,
    )

    assert second is None


def test_wrong_lease_token_rejected(session, document):
    claim = enqueue_and_claim(session, document)

    invalid_claim = replace(
        claim,
        lease_token=uuid4(),
    )

    assert complete_job(session, invalid_claim) is False
    assert renew_lease(session, invalid_claim) is False


def test_complete_job(session, document):
    claim = enqueue_and_claim(session, document)

    assert complete_job(session, claim) is True

    job = session.get(IngestionJob, claim.job_id)

    assert job.status == "succeeded"
    assert job.finished_at is not None
    assert job.lease_token is None
    assert job.lease_expires_at is None
    assert job.last_error_code is None


def test_renew_lease(session, document):
    claim = enqueue_and_claim(session, document)

    assert (
        renew_lease(
            session,
            claim,
            lease_seconds=300,
        )
        is True
    )

    job = session.get(IngestionJob, claim.job_id)

    assert job.lease_expires_at > claim.lease_expires_at


def test_retry_with_backoff(session, document):
    claim = enqueue_and_claim(session, document)
    before = database_now(session)

    assert (
        fail_job(
            session,
            claim,
            error_code="EXTRACTION_TIMEOUT",
        )
        is True
    )

    job = session.get(IngestionJob, claim.job_id)

    assert job.status == "queued"
    assert job.last_error_code == "EXTRACTION_TIMEOUT"
    assert job.finished_at is None
    assert job.lease_token is None
    assert job.available_at >= before + timedelta(seconds=5)


def test_attempts_exhausted(session, document):
    claim = enqueue_and_claim(
        session,
        document,
        max_attempts=1,
    )

    assert (
        fail_job(
            session,
            claim,
            error_code="EXTRACTION_TIMEOUT",
        )
        is True
    )

    job = session.get(IngestionJob, claim.job_id)

    assert job.status == "failed"
    assert job.finished_at is not None


def test_non_retryable_failure(session, document):
    claim = enqueue_and_claim(session, document)

    assert (
        fail_job(
            session,
            claim,
            error_code="INVALID_PDF",
            retryable=False,
        )
        is True
    )

    job = session.get(IngestionJob, claim.job_id)

    assert job.status == "failed"


def test_recover_expired_lease(session, document):
    claim = enqueue_and_claim(session, document)

    job = session.get(IngestionJob, claim.job_id)

    job.lease_expires_at = database_now(session) - timedelta(seconds=1)

    session.flush()

    assert complete_job(session, claim) is False

    recovered = recover_expired_job(
        session,
        workspace_id=document.workspace_id,
    )

    assert recovered == claim.job_id
    assert job.status == "queued"
    assert job.last_error_code == "LEASE_EXPIRED"
    assert job.lease_token is None


def test_expired_final_attempt_fails(session, document):
    claim = enqueue_and_claim(
        session,
        document,
        max_attempts=1,
    )

    job = session.get(IngestionJob, claim.job_id)

    job.lease_expires_at = database_now(session) - timedelta(seconds=1)

    session.flush()

    assert (
        recover_expired_job(
            session,
            workspace_id=document.workspace_id,
        )
        == claim.job_id
    )

    assert job.status == "failed"


def test_stale_worker_after_new_claim(session, document):
    first = enqueue_and_claim(session, document)

    assert fail_job(
        session,
        first,
        error_code="RETRY_TEST",
    )

    job = session.get(IngestionJob, first.job_id)

    job.available_at = database_now(session) - timedelta(seconds=1)

    session.flush()

    second = claim_next_job(
        session,
        workspace_id=document.workspace_id,
    )

    assert second is not None
    assert second.attempt == 2
    assert second.lease_token != first.lease_token

    assert complete_job(session, first) is False
    assert complete_job(session, second) is True


def test_deleting_document_not_claimed(session, document):
    enqueue_job(session, document.id)

    document.status = "deleting"
    session.flush()

    assert (
        claim_next_job(
            session,
            workspace_id=document.workspace_id,
        )
        is None
    )


def test_workspace_filter(session, document):
    enqueue_job(session, document.id)

    assert (
        claim_next_job(
            session,
            workspace_id=uuid4(),
        )
        is None
    )


def test_invalid_error_code(session, document):
    claim = enqueue_and_claim(session, document)

    with pytest.raises(ValueError):
        fail_job(
            session,
            claim,
            error_code="invalid error message",
        )


@pytest.mark.parametrize(
    ("attempt", "expected"),
    [
        (1, 5),
        (2, 10),
        (3, 20),
        (4, 40),
        (5, 80),
        (6, 160),
        (7, 300),
        (10, 300),
    ],
)
def test_retry_delay(attempt, expected):
    assert retry_delay_seconds(attempt) == expected


@pytest.fixture
def committed_documents(queue_engine):
    from sqlalchemy import delete

    factory = build_session_factory(queue_engine)

    workspace_id = uuid4()
    document_ids = (uuid4(), uuid4())

    try:
        with factory.begin() as session:
            session.add(
                Workspace(
                    id=workspace_id,
                    name="Queue Concurrency Test",
                )
            )

            session.flush()

            for index, document_id in enumerate(document_ids):
                session.add(
                    Document(
                        id=document_id,
                        workspace_id=workspace_id,
                        original_filename=f"test-{index}.pdf",
                        content_type="application/pdf",
                        size_bytes=1024,
                        sha256=f"{index + 1:064x}",
                        storage_key=document_storage_key(
                            workspace_id,
                            document_id,
                        ),
                        status="stored",
                    )
                )

        yield factory, workspace_id, document_ids

    finally:
        with factory.begin() as session:
            session.execute(
                delete(Document).where(Document.workspace_id == workspace_id)
            )

            session.execute(delete(Workspace).where(Workspace.id == workspace_id))


@pytest.mark.parametrize("job_count", [1, 2])
def test_independent_connections_skip_locked(
    committed_documents,
    job_count,
):
    from sqlalchemy import text

    factory, workspace_id, document_ids = committed_documents

    with factory.begin() as session:
        for document_id in document_ids[:job_count]:
            enqueue_job(session, document_id)

    with factory.begin() as first_session:
        first_session.execute(text("SET LOCAL statement_timeout = '5s'"))

        first_pid = first_session.scalar(text("SELECT pg_backend_pid()"))

        first_claim = claim_next_job(
            first_session,
            workspace_id=workspace_id,
        )

        assert first_claim is not None

        with factory.begin() as second_session:
            second_session.execute(text("SET LOCAL statement_timeout = '5s'"))

            second_pid = second_session.scalar(text("SELECT pg_backend_pid()"))

            assert first_pid != second_pid

            second_claim = claim_next_job(
                second_session,
                workspace_id=workspace_id,
            )

            if job_count == 1:
                assert second_claim is None
            else:
                assert second_claim is not None
                assert second_claim.job_id != first_claim.job_id
                assert second_claim.lease_token != first_claim.lease_token

    with factory() as session:
        from sqlalchemy import select

        jobs = session.scalars(
            select(IngestionJob).where(IngestionJob.document_id.in_(document_ids))
        ).all()

        assert len(jobs) == job_count

        for job in jobs:
            assert job.status == "running"
            assert job.attempts == 1


def test_concurrent_enqueue_is_idempotent(
    committed_documents,
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import select, text

    factory, _, document_ids = committed_documents

    document_id = document_ids[0]
    barrier = Barrier(2)

    def enqueue():
        with factory.begin() as session:
            session.execute(text("SET LOCAL statement_timeout = '10s'"))

            barrier.wait(timeout=10)

            return enqueue_job(
                session,
                document_id,
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(enqueue)
        second = executor.submit(enqueue)

        first_id = first.result(timeout=20)
        second_id = second.result(timeout=20)

    assert first_id == second_id

    with factory() as session:
        jobs = session.scalars(
            select(IngestionJob).where(IngestionJob.document_id == document_id)
        ).all()

        assert len(jobs) == 1
        assert jobs[0].status == "queued"


def test_active_worker_cannot_complete_deleting_document(
    committed_documents,
):
    factory, workspace_id, document_ids = committed_documents

    with factory.begin() as session:
        enqueue_job(
            session,
            document_ids[0],
        )

        claim = claim_next_job(
            session,
            workspace_id=workspace_id,
        )

        assert claim is not None

    with factory.begin() as session:
        document = session.get(
            Document,
            claim.document_id,
        )

        document.status = "deleting"

    with factory.begin() as session:
        assert complete_job(session, claim) is False


def test_backfill_dry_run_no_writes(session, document):
    from sqlalchemy import select

    from app.services.ingestion_backfill import backfill_jobs

    result = backfill_jobs(
        session,
        workspace_id=document.workspace_id,
    )

    assert result.selected == 1
    assert result.enqueued == 0
    assert result.remaining == 1

    assert (
        session.scalar(
            select(IngestionJob.id).where(IngestionJob.document_id == document.id)
        )
        is None
    )


def test_backfill_is_idempotent(session, document):
    from app.services.ingestion_backfill import backfill_jobs

    first = backfill_jobs(
        session,
        workspace_id=document.workspace_id,
        apply=True,
    )

    second = backfill_jobs(
        session,
        workspace_id=document.workspace_id,
        apply=True,
    )

    assert first.enqueued == 1
    assert first.remaining == 0
    assert second.enqueued == 0
    assert second.remaining == 0


@pytest.mark.parametrize(
    "status",
    ["pending", "failed", "deleting"],
)
def test_backfill_excludes_ineligible_documents(
    session,
    document,
    status,
):
    from app.services.ingestion_backfill import backfill_jobs

    document.status = status
    session.flush()

    result = backfill_jobs(
        session,
        workspace_id=document.workspace_id,
        apply=True,
    )

    assert result.selected == 0
    assert result.enqueued == 0


def test_backfill_preserves_existing_job(session, document):
    from app.services.ingestion_backfill import backfill_jobs

    claim = enqueue_and_claim(session, document)

    result = backfill_jobs(
        session,
        workspace_id=document.workspace_id,
        apply=True,
    )

    job = session.get(IngestionJob, claim.job_id)

    assert result.enqueued == 0
    assert job.status == "running"
    assert job.attempts == 1
    assert job.lease_token == claim.lease_token


def test_backfill_workspace_scope(session, document):
    from app.services.ingestion_backfill import backfill_jobs

    result = backfill_jobs(
        session,
        workspace_id=uuid4(),
        apply=True,
    )

    assert result.selected == 0
    assert result.enqueued == 0


def test_backfill_batch_limit(committed_documents):
    from app.services.ingestion_backfill import backfill_jobs

    factory, workspace_id, _ = committed_documents

    with factory.begin() as session:
        first = backfill_jobs(
            session,
            workspace_id=workspace_id,
            apply=True,
            limit=1,
        )

        assert first.enqueued == 1
        assert first.remaining == 1

    with factory.begin() as session:
        second = backfill_jobs(
            session,
            workspace_id=workspace_id,
            apply=True,
            limit=1,
        )

        assert second.enqueued == 1
        assert second.remaining == 0


def test_backfill_batch_rollback(
    committed_documents,
    monkeypatch,
):
    from sqlalchemy import select
    from sqlalchemy.exc import SQLAlchemyError

    from app.services import ingestion_backfill

    factory, workspace_id, document_ids = committed_documents

    original = ingestion_backfill.enqueue_job
    calls = 0

    def fail_second_enqueue(session, document_id):
        nonlocal calls

        calls += 1

        job_id = original(session, document_id)

        if calls == 2:
            raise SQLAlchemyError("Simulated batch failure")

        return job_id

    monkeypatch.setattr(
        ingestion_backfill,
        "enqueue_job",
        fail_second_enqueue,
    )

    with pytest.raises(SQLAlchemyError):
        with factory.begin() as session:
            ingestion_backfill.backfill_jobs(
                session,
                workspace_id=workspace_id,
                apply=True,
            )

    with factory() as session:
        jobs = session.scalars(
            select(IngestionJob).where(IngestionJob.document_id.in_(document_ids))
        ).all()

        assert jobs == []


# Phase 4.3C - Document page persistence integration tests


def make_page_result(*texts):
    from app.documents.extraction import (
        ExtractedPage,
        ExtractionResult,
    )

    return ExtractionResult(
        pages=tuple(
            ExtractedPage(
                page_number=number,
                text=text,
                needs_ocr=not bool(text.strip()),
            )
            for number, text in enumerate(texts, start=1)
        )
    )


def claim_for_page_test(session, document):
    from app.services.ingestion_queue import (
        claim_next_job,
        enqueue_job,
    )

    enqueue_job(session, document_id=document.id)

    claim = claim_next_job(
        session,
        workspace_id=document.workspace_id,
    )

    assert claim is not None
    assert claim.document_id == document.id

    return claim


def read_document_pages(session, document_id):
    from sqlalchemy import select

    from app.db.models.document_page import DocumentPage

    return list(
        session.scalars(
            select(DocumentPage)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
        ).all()
    )


def test_document_pages_persist(session, document):
    from app.services.document_pages import replace_document_pages

    claim = claim_for_page_test(session, document)

    result = make_page_result(
        "First page",
        "",
        "English বাংলা हिन्दी",
    )

    assert replace_document_pages(
        session,
        claim,
        result,
    )

    pages = read_document_pages(session, document.id)

    assert len(pages) == 3
    assert [page.page_number for page in pages] == [1, 2, 3]

    assert pages[0].raw_text == "First page"
    assert pages[0].needs_ocr is False

    assert pages[1].raw_text == ""
    assert pages[1].needs_ocr is True

    assert pages[2].raw_text == "English বাংলা हिन्दी"

    assert pages[0].created_at is not None
    assert pages[0].updated_at is not None


def test_document_pages_replacement_is_idempotent(
    session,
    document,
):
    from app.services.document_pages import replace_document_pages

    claim = claim_for_page_test(session, document)

    assert replace_document_pages(
        session,
        claim,
        make_page_result("A", "B", "C"),
    )

    assert len(read_document_pages(session, document.id)) == 3

    result = make_page_result("Updated page")

    assert replace_document_pages(session, claim, result)
    assert replace_document_pages(session, claim, result)

    pages = read_document_pages(session, document.id)

    assert len(pages) == 1
    assert pages[0].page_number == 1
    assert pages[0].raw_text == "Updated page"


@pytest.mark.parametrize(
    "case",
    ["wrong_token", "wrong_workspace", "expired", "deleting"],
)
def test_document_pages_reject_inactive_lease(
    session,
    document,
    case,
):
    from dataclasses import replace
    from datetime import timedelta
    from uuid import uuid4

    from app.db.models.ingestion_job import IngestionJob
    from app.services.document_pages import replace_document_pages
    from app.services.ingestion_queue import database_now

    claim = claim_for_page_test(session, document)

    if case == "wrong_token":
        claim = replace(claim, lease_token=uuid4())

    elif case == "wrong_workspace":
        claim = replace(claim, workspace_id=uuid4())

    elif case == "expired":
        job = session.get(IngestionJob, claim.job_id)
        assert job is not None

        job.lease_expires_at = database_now(session) - timedelta(seconds=1)

    elif case == "deleting":
        document.status = "deleting"

    session.flush()

    assert not replace_document_pages(
        session,
        claim,
        make_page_result("Unauthorized content"),
    )

    assert read_document_pages(session, document.id) == []


def test_invalid_extraction_preserves_existing_pages(
    session,
    document,
):
    from app.services.document_pages import replace_document_pages

    claim = claim_for_page_test(session, document)

    assert replace_document_pages(
        session,
        claim,
        make_page_result("Original page"),
    )

    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_COUNT",
    ):
        replace_document_pages(
            session,
            claim,
            make_page_result(),
        )

    pages = read_document_pages(session, document.id)

    assert len(pages) == 1
    assert pages[0].raw_text == "Original page"


def test_document_pages_late_lease_loss(
    session,
    document,
    monkeypatch,
):
    from app.services import document_pages

    claim = claim_for_page_test(session, document)

    assert document_pages.replace_document_pages(
        session,
        claim,
        make_page_result("Original page"),
    )

    original_active_job = document_pages.active_job
    calls = 0

    def simulate_lease_loss(db_session, job_claim):
        nonlocal calls

        calls += 1

        if calls == 2:
            return None

        return original_active_job(db_session, job_claim)

    monkeypatch.setattr(
        document_pages,
        "active_job",
        simulate_lease_loss,
    )

    assert not document_pages.replace_document_pages(
        session,
        claim,
        make_page_result("Replacement page"),
    )

    pages = read_document_pages(session, document.id)

    assert calls == 2
    assert len(pages) == 1
    assert pages[0].raw_text == "Original page"


def test_document_pages_atomic_completion(
    session,
    document,
):
    from app.db.models.ingestion_job import IngestionJob
    from app.services.document_pages import replace_document_pages
    from app.services.ingestion_queue import complete_job

    claim = claim_for_page_test(session, document)

    result = make_page_result("Transactional page")

    with pytest.raises(
        RuntimeError,
        match="Simulated worker failure",
    ):
        with session.begin_nested():
            assert replace_document_pages(
                session,
                claim,
                result,
            )

            assert complete_job(session, claim)

            raise RuntimeError("Simulated worker failure")

    assert read_document_pages(session, document.id) == []

    job = session.get(IngestionJob, claim.job_id)

    assert job is not None
    assert job.status == "running"

    assert replace_document_pages(session, claim, result)
    assert complete_job(session, claim)

    session.refresh(job)

    assert job.status == "succeeded"
    assert len(read_document_pages(session, document.id)) == 1


def test_document_pages_cascade_delete(
    session,
    document,
):
    from app.services.document_pages import replace_document_pages

    document_id = document.id

    claim = claim_for_page_test(session, document)

    assert replace_document_pages(
        session,
        claim,
        make_page_result("A", "B"),
    )

    assert len(read_document_pages(session, document_id)) == 2

    session.delete(document)
    session.flush()

    assert read_document_pages(session, document_id) == []


@pytest.mark.parametrize(
    "case",
    ["zero", "too_many", "oversized", "duplicate", "orphan"],
)
def test_document_page_database_constraints(
    session,
    document,
    case,
):
    from uuid import uuid4

    from sqlalchemy import insert
    from sqlalchemy.exc import IntegrityError

    from app.db.models.document_page import DocumentPage
    from app.services.document_pages import replace_document_pages

    claim = claim_for_page_test(session, document)

    assert replace_document_pages(
        session,
        claim,
        make_page_result("Existing page"),
    )

    values = {
        "document_id": document.id,
        "page_number": 2,
        "raw_text": "New page",
        "needs_ocr": False,
    }

    if case == "zero":
        values["page_number"] = 0

    elif case == "too_many":
        values["page_number"] = 501

    elif case == "oversized":
        values["raw_text"] = "A" * 200_001

    elif case == "duplicate":
        values["page_number"] = 1

    elif case == "orphan":
        values["document_id"] = uuid4()

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.execute(insert(DocumentPage).values(**values))

    pages = read_document_pages(session, document.id)

    assert len(pages) == 1
    assert pages[0].raw_text == "Existing page"


# Phase 4.4B - Normalized page persistence


def test_normalized_page_persistence(session, document):
    from app.documents.normalization import NORMALIZATION_VERSION
    from app.services.document_pages import replace_document_pages

    claim = claim_for_page_test(session, document)

    raw = "\nCafé\u00a0বাংলা  \r\n"

    assert replace_document_pages(
        session,
        claim,
        make_page_result(raw, "\u200d", "\ufffd\ufffd"),
    )

    pages = read_document_pages(session, document.id)

    assert len(pages) == 3
    assert pages[0].raw_text == raw
    assert pages[0].normalized_text == "Café বাংলা"

    assert pages[0].normalization_status == "usable"
    assert pages[1].normalization_status == "empty"
    assert pages[2].normalization_status == "review"

    assert pages[0].needs_ocr is False
    assert pages[1].needs_ocr is True
    assert pages[2].needs_ocr is False

    for page in pages:
        assert page.normalization_version == NORMALIZATION_VERSION
        assert page.normalized_at is not None


def test_normalized_pages_replacement(session, document):
    from app.services.document_pages import replace_document_pages

    claim = claim_for_page_test(session, document)

    assert replace_document_pages(
        session,
        claim,
        make_page_result("Old page", "Second page"),
    )

    assert replace_document_pages(
        session,
        claim,
        make_page_result("New page   "),
    )

    pages = read_document_pages(session, document.id)

    assert len(pages) == 1
    assert pages[0].raw_text == "New page   "
    assert pages[0].normalized_text == "New page"


def test_normalization_failure_preserves_pages(
    session,
    document,
):
    from app.services.document_pages import replace_document_pages

    claim = claim_for_page_test(session, document)

    assert replace_document_pages(
        session,
        claim,
        make_page_result("Original page"),
    )

    with pytest.raises(
        ValueError,
        match="NORMALIZED_PAGE_TEXT_LIMIT_EXCEEDED",
    ):
        replace_document_pages(
            session,
            claim,
            make_page_result("\tX" * 60_000),
        )

    pages = read_document_pages(session, document.id)

    assert len(pages) == 1
    assert pages[0].normalized_text == "Original page"


def test_legacy_page_without_normalization(
    session,
    document,
):
    from sqlalchemy import insert

    from app.db.models.document_page import DocumentPage

    session.execute(
        insert(DocumentPage).values(
            document_id=document.id,
            page_number=1,
            raw_text="Legacy page",
            needs_ocr=False,
        )
    )

    pages = read_document_pages(session, document.id)

    assert len(pages) == 1
    assert pages[0].normalized_text is None
    assert pages[0].normalization_status is None
    assert pages[0].normalization_version is None
    assert pages[0].normalized_at is None


@pytest.mark.parametrize(
    "case",
    [
        "partial_metadata",
        "invalid_status",
        "invalid_version",
        "oversized_text",
        "ocr_mismatch",
    ],
)
def test_normalization_database_constraints(
    session,
    document,
    case,
):
    from sqlalchemy import func, insert
    from sqlalchemy.exc import IntegrityError

    from app.db.models.document_page import DocumentPage

    values = {
        "document_id": document.id,
        "page_number": 1,
        "raw_text": "Text",
        "normalized_text": "Text",
        "normalization_status": "usable",
        "normalization_version": 1,
        "normalized_at": func.now(),
        "needs_ocr": False,
    }

    if case == "partial_metadata":
        values["normalized_at"] = None

    elif case == "invalid_status":
        values["normalization_status"] = "unknown"

    elif case == "invalid_version":
        values["normalization_version"] = 0

    elif case == "oversized_text":
        values["normalized_text"] = "A" * 200_001

    elif case == "ocr_mismatch":
        values["needs_ocr"] = True

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.execute(insert(DocumentPage).values(**values))

    assert read_document_pages(session, document.id) == []


def test_normalization_transaction_rollback(
    session,
    document,
):
    from app.services.document_pages import replace_document_pages

    claim = claim_for_page_test(session, document)

    assert replace_document_pages(
        session,
        claim,
        make_page_result("Original text"),
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated rollback",
    ):
        with session.begin_nested():
            assert replace_document_pages(
                session,
                claim,
                make_page_result("Replacement text"),
            )

            raise RuntimeError("Simulated rollback")

    pages = read_document_pages(session, document.id)

    assert len(pages) == 1
    assert pages[0].raw_text == "Original text"
    assert pages[0].normalized_text == "Original text"
    assert pages[0].normalization_status == "usable"


def make_processed_ocr_pages(monkeypatch):
    from app.documents import ocr_pipeline
    from app.documents.ocr import OCRError, OCRResult

    def fake_recognition(pdf_bytes, page_number, settings):
        if page_number == 4:
            raise OCRError("OCR_RECOGNITION_TIMEOUT")

        return OCRResult(
            page_number=page_number,
            text=("Recognized English বাংলা हिन्दी" if page_number == 2 else ""),
            languages=settings.languages,
        )

    monkeypatch.setattr(
        ocr_pipeline,
        "recognize_pdf_page",
        fake_recognition,
    )

    monkeypatch.setattr(
        ocr_pipeline,
        "monotonic",
        lambda: 0.0,
    )

    return ocr_pipeline.process_document_pages(
        b"%PDF-1.4\nmock",
        [
            (1, "Original digital page"),
            (2, " \t"),
            (3, ""),
            (4, ""),
            (5, ""),
        ],
        ocr_pipeline.OCRPolicy(
            max_pages=3,
            time_budget_seconds=300,
        ),
    )


def test_ocr_metadata_persistence(session, document, monkeypatch):
    from app.services.document_pages import (
        replace_processed_document_pages,
    )

    claim = claim_for_page_test(session, document)
    processed = make_processed_ocr_pages(monkeypatch)

    assert replace_processed_document_pages(session, claim, processed)

    pages = read_document_pages(session, document.id)

    assert len(pages) == 5

    assert [page.ocr_status for page in pages] == [
        "not_required",
        "recognized",
        "empty",
        "failed",
        "skipped_budget",
    ]

    assert pages[0].text_source == "native"
    assert pages[0].ocr_text is None

    assert pages[1].raw_text == " \t"
    assert pages[1].text_source == "ocr"
    assert pages[1].ocr_text == ("Recognized English বাংলা हिन्दी")
    assert pages[1].normalized_text == pages[1].ocr_text
    assert pages[1].ocr_languages == "eng+ben+hin"
    assert pages[1].needs_ocr is False

    assert pages[2].ocr_text == ""
    assert pages[2].needs_ocr is True

    assert pages[3].ocr_error == "OCR_RECOGNITION_TIMEOUT"
    assert pages[3].needs_ocr is True

    assert pages[4].ocr_languages is None
    assert pages[4].needs_ocr is True

    assert all(page.ocr_processed_at is not None for page in pages)


def test_ocr_replacement_is_idempotent(session, document, monkeypatch):
    from app.services.document_pages import (
        replace_document_pages,
        replace_processed_document_pages,
    )

    claim = claim_for_page_test(session, document)

    assert replace_document_pages(
        session,
        claim,
        make_page_result("Previous page"),
    )

    processed = make_processed_ocr_pages(monkeypatch)

    assert replace_processed_document_pages(session, claim, processed)

    assert replace_processed_document_pages(session, claim, processed)

    pages = read_document_pages(session, document.id)

    assert len(pages) == 5
    assert pages[1].ocr_status == "recognized"


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        (
            {"ocr_status": "invalid"},
            "INVALID_OCR_STATUS",
        ),
        (
            {"ocr_languages": ("eng", "eng")},
            "INVALID_OCR_LANGUAGES",
        ),
        (
            {"text_source": "native"},
            "INVALID_OCR_TEXT_SOURCE",
        ),
        (
            {"ocr_text": ""},
            "INVALID_RECOGNIZED_TEXT",
        ),
        (
            {"normalized_text": "Altered text"},
            "INVALID_NORMALIZED_OCR_TEXT",
        ),
        (
            {"ocr_error": "OCR_RENDER_FAILED"},
            "UNEXPECTED_OCR_ERROR",
        ),
    ],
)
def test_invalid_ocr_metadata_preserves_pages(
    session,
    document,
    monkeypatch,
    changes,
    error,
):
    from dataclasses import replace

    from app.services.document_pages import (
        replace_document_pages,
        replace_processed_document_pages,
    )

    claim = claim_for_page_test(session, document)

    assert replace_document_pages(
        session,
        claim,
        make_page_result("Original page"),
    )

    processed = list(make_processed_ocr_pages(monkeypatch))

    processed[1] = replace(
        processed[1],
        **changes,
    )

    with pytest.raises(ValueError, match=error):
        replace_processed_document_pages(session, claim, processed)

    pages = read_document_pages(session, document.id)

    assert len(pages) == 1
    assert pages[0].raw_text == "Original page"


def test_ocr_rejects_wrong_lease(session, document, monkeypatch):
    from dataclasses import replace
    from uuid import uuid4

    from app.services.document_pages import (
        replace_processed_document_pages,
    )

    claim = claim_for_page_test(session, document)
    processed = make_processed_ocr_pages(monkeypatch)

    invalid_claim = replace(
        claim,
        lease_token=uuid4(),
    )

    assert not replace_processed_document_pages(
        session,
        invalid_claim,
        processed,
    )

    assert read_document_pages(session, document.id) == []


def test_ocr_late_lease_loss_rolls_back(session, document, monkeypatch):
    from app.services import document_pages

    claim = claim_for_page_test(session, document)

    assert document_pages.replace_document_pages(
        session,
        claim,
        make_page_result("Original page"),
    )

    processed = make_processed_ocr_pages(monkeypatch)

    original_active_job = document_pages.active_job
    calls = 0

    def simulate_lease_loss(db_session, job_claim):
        nonlocal calls
        calls += 1

        if calls == 2:
            return None

        return original_active_job(db_session, job_claim)

    monkeypatch.setattr(
        document_pages,
        "active_job",
        simulate_lease_loss,
    )

    assert not document_pages.replace_processed_document_pages(
        session, claim, processed
    )

    pages = read_document_pages(session, document.id)

    assert calls == 2
    assert len(pages) == 1
    assert pages[0].raw_text == "Original page"


def test_ocr_atomic_job_completion(session, document, monkeypatch):
    from app.db.models.ingestion_job import IngestionJob
    from app.services.document_pages import (
        replace_processed_document_pages,
    )
    from app.services.ingestion_queue import complete_job

    claim = claim_for_page_test(session, document)

    processed = make_processed_ocr_pages(monkeypatch)

    with pytest.raises(
        RuntimeError,
        match="Simulated transaction failure",
    ):
        with session.begin_nested():
            assert replace_processed_document_pages(session, claim, processed)

            assert complete_job(session, claim)

            raise RuntimeError("Simulated transaction failure")

    assert read_document_pages(session, document.id) == []

    job = session.get(
        IngestionJob,
        claim.job_id,
    )

    assert job.status == "running"

    assert replace_processed_document_pages(session, claim, processed)

    assert complete_job(session, claim)

    session.refresh(job)

    assert job.status == "succeeded"
    assert len(read_document_pages(session, document.id)) == 5


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ocr_status", "invalid"),
        ("ocr_text", None),
        ("text_source", "native"),
        ("ocr_error", "OCR_RENDER_FAILED"),
        ("ocr_languages", None),
        ("ocr_processed_at", None),
        ("ocr_text", "x" * 200001),
    ],
    ids=[
        "invalid-status",
        "missing-ocr-text",
        "invalid-source",
        "unexpected-error",
        "missing-language",
        "missing-timestamp",
        "oversized-text",
    ],
)
def test_ocr_database_constraints(
    session,
    document,
    monkeypatch,
    field,
    value,
):
    from sqlalchemy.exc import IntegrityError

    from app.services.document_pages import (
        replace_processed_document_pages,
    )

    claim = claim_for_page_test(session, document)

    processed = make_processed_ocr_pages(monkeypatch)

    assert replace_processed_document_pages(session, claim, processed)

    pages = read_document_pages(session, document.id)

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            setattr(pages[1], field, value)
            session.flush()

    pages = read_document_pages(session, document.id)

    assert pages[1].ocr_status == "recognized"
    assert pages[1].text_source == "ocr"


def test_ocr_legacy_metadata_compatibility(session, document):
    from app.services.document_pages import (
        replace_document_pages,
    )

    claim = claim_for_page_test(session, document)

    assert replace_document_pages(
        session,
        claim,
        make_page_result("Legacy digital page"),
    )

    page = read_document_pages(session, document.id)[0]

    assert page.ocr_status is None
    assert page.ocr_text is None
    assert page.text_source is None
    assert page.ocr_error is None
    assert page.ocr_languages is None
    assert page.ocr_processed_at is None
