import hashlib
import os
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url

from app.db.models import Document, Workspace
from app.db.models.document_chunk import (
    DocumentChunk as StoredDocumentChunk,
)
from app.db.models.document_page import DocumentPage
from app.db.models.ingestion_job import IngestionJob
from app.db.session import build_engine, build_session_factory
from app.db.settings import DatabaseSettings
from app.documents.chunking import (
    MAX_CHUNKS,
    ChunkingPolicy,
    DocumentChunk,
    chunk_document,
)
from app.documents.normalization import normalize_pages
from app.documents.ocr_pipeline import ProcessedPage
from app.services import document_chunks
from app.services.document_chunks import (
    prepare_chunk_records,
    replace_document_chunks,
)
from app.services.document_pages import (
    replace_processed_document_pages,
)
from app.services.ingestion_queue import (
    claim_next_job,
    complete_job,
    database_now,
    enqueue_job,
)
from app.storage.base import document_storage_key

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


POLICY = ChunkingPolicy(
    max_characters=256,
    overlap_characters=64,
)

ALTERNATIVE_POLICY = ChunkingPolicy(
    max_characters=512,
    overlap_characters=100,
)


@pytest.fixture(scope="module")
def chunk_engine():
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
def session(chunk_engine):
    factory = build_session_factory(chunk_engine)

    with factory() as db_session:
        try:
            yield db_session
        finally:
            db_session.rollback()


def create_case(session, workspace=None):
    if workspace is None:
        workspace = Workspace(name="Chunk Persistence Integration Test")

        session.add(workspace)
        session.flush()

    document_id = uuid4()

    document = Document(
        id=document_id,
        workspace_id=workspace.id,
        original_filename="chunk-persistence.pdf",
        content_type="application/pdf",
        size_bytes=1024,
        sha256=hashlib.sha256(document_id.bytes).hexdigest(),
        storage_key=document_storage_key(
            workspace.id,
            document_id,
        ),
        status="stored",
    )

    session.add(document)
    session.flush()

    job_id = enqueue_job(
        session,
        document.id,
    )

    claim = claim_next_job(
        session,
        workspace_id=workspace.id,
    )

    assert claim is not None
    assert claim.job_id == job_id

    native_text = (
        "DocuMind AI processes multilingual documents. বাংলা ভাষা। हिंदी भाषा। "
    ) * 35

    ocr_text = ("Text recovered from a scanned document. বাংলা हिंदी English. ") * 30

    ocr_text = ocr_text.strip()

    normalized = normalize_pages(
        [
            (1, native_text),
            (2, ocr_text),
        ]
    )

    pages = (
        ProcessedPage(
            page_number=1,
            raw_text=native_text,
            normalized_text=normalized[0].text,
            normalization_status=normalized[0].quality.status,
            text_source="native",
            ocr_status="not_required",
        ),
        ProcessedPage(
            page_number=2,
            raw_text="",
            normalized_text=normalized[1].text,
            normalization_status=normalized[1].quality.status,
            text_source="ocr",
            ocr_status="recognized",
            ocr_text=ocr_text,
            ocr_languages=("eng", "ben", "hin"),
        ),
    )

    assert replace_processed_document_pages(
        session,
        claim,
        pages,
    )

    return claim, pages


@pytest.fixture
def case(session):
    return create_case(session)


def read_chunks(session, document_id):
    rows = session.scalars(
        select(StoredDocumentChunk)
        .where(StoredDocumentChunk.document_id == document_id)
        .order_by(StoredDocumentChunk.chunk_index)
        .execution_options(populate_existing=True)
    ).all()

    return tuple(
        DocumentChunk(
            chunk_index=row.chunk_index,
            page_number=row.page_number,
            page_chunk_index=row.page_chunk_index,
            start_char=row.start_char,
            end_char=row.end_char,
            text=row.text,
            sha256=row.sha256,
            text_source=row.text_source,
            normalization_status=row.normalization_status,
            chunking_version=row.chunking_version,
        )
        for row in rows
    )


def read_pages(session, document_id):
    return session.scalars(
        select(DocumentPage)
        .where(DocumentPage.document_id == document_id)
        .order_by(DocumentPage.page_number)
    ).all()


def test_canonical_chunk_persistence(session, case):
    claim, pages = case

    chunks = chunk_document(pages, POLICY)

    assert len(chunks) > 2

    assert replace_document_chunks(
        session,
        claim,
        chunks,
        POLICY,
    )

    assert (
        read_chunks(
            session,
            claim.document_id,
        )
        == chunks
    )

    assert {chunk.text_source for chunk in chunks} == {
        "native",
        "ocr",
    }

    assert complete_job(session, claim)

    job = session.get(IngestionJob, claim.job_id)

    assert job.status == "succeeded"


def test_idempotent_replacement(session, case):
    claim, pages = case

    chunks = chunk_document(pages, POLICY)

    for _ in range(2):
        assert replace_document_chunks(
            session,
            claim,
            chunks,
            POLICY,
        )

        assert (
            read_chunks(
                session,
                claim.document_id,
            )
            == chunks
        )


def test_replace_using_alternative_policy(session, case):
    claim, pages = case

    original = chunk_document(pages, POLICY)
    replacement = chunk_document(
        pages,
        ALTERNATIVE_POLICY,
    )

    assert len(replacement) < len(original)

    assert replace_document_chunks(
        session,
        claim,
        original,
        POLICY,
    )

    assert replace_document_chunks(
        session,
        claim,
        replacement,
        ALTERNATIVE_POLICY,
    )

    assert (
        read_chunks(
            session,
            claim.document_id,
        )
        == replacement
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"text": "Tampered text"},
        {"sha256": "0" * 64},
        {"start_char": 1},
        {"end_char": 1},
        {"page_number": 2},
        {"chunk_index": 999},
        {"page_chunk_index": 999},
        {"text_source": "ocr"},
        {"normalization_status": "review"},
        {"chunking_version": 999},
    ],
)
def test_modified_chunk_rejected(session, case, changes):
    claim, pages = case
    chunks = chunk_document(pages, POLICY)

    assert replace_document_chunks(
        session,
        claim,
        chunks,
        POLICY,
    )

    modified = (
        replace(chunks[0], **changes),
        *chunks[1:],
    )

    with pytest.raises(
        ValueError,
        match="INVALID_CHUNK_PLAN",
    ):
        replace_document_chunks(
            session,
            claim,
            modified,
            POLICY,
        )

    assert (
        read_chunks(
            session,
            claim.document_id,
        )
        == chunks
    )


@pytest.mark.parametrize(
    "modification",
    ["partial", "reversed", "duplicated"],
)
def test_invalid_chunk_sequence(
    session,
    case,
    modification,
):
    claim, pages = case
    chunks = chunk_document(pages, POLICY)

    if modification == "partial":
        modified = chunks[:-1]
    elif modification == "reversed":
        modified = tuple(reversed(chunks))
    else:
        modified = (*chunks, chunks[-1])

    with pytest.raises(
        ValueError,
        match="INVALID_CHUNK_PLAN",
    ):
        replace_document_chunks(
            session,
            claim,
            modified,
            POLICY,
        )

    assert not read_chunks(
        session,
        claim.document_id,
    )


@pytest.mark.parametrize("oversized", [False, True])
def test_invalid_chunk_count(
    session,
    case,
    oversized,
):
    claim, pages = case
    chunks = chunk_document(pages, POLICY)

    invalid = (chunks[0],) * (MAX_CHUNKS + 1) if oversized else ()

    with pytest.raises(
        ValueError,
        match="INVALID_CHUNK_COUNT",
    ):
        replace_document_chunks(
            session,
            claim,
            invalid,
            POLICY,
        )


@pytest.mark.parametrize(
    "invalid_claim",
    [
        "wrong_token",
        "wrong_workspace",
        "expired",
        "deleting",
        "completed",
    ],
)
def test_inactive_lease_rejected(
    session,
    case,
    invalid_claim,
):
    claim, pages = case
    chunks = chunk_document(pages, POLICY)

    assert replace_document_chunks(
        session,
        claim,
        chunks,
        POLICY,
    )

    if invalid_claim == "wrong_token":
        claim = replace(
            claim,
            lease_token=uuid4(),
        )

    elif invalid_claim == "wrong_workspace":
        claim = replace(
            claim,
            workspace_id=uuid4(),
        )

    elif invalid_claim == "expired":
        job = session.get(
            IngestionJob,
            claim.job_id,
        )

        job.lease_expires_at = database_now(session) - timedelta(seconds=1)

    elif invalid_claim == "deleting":
        document = session.get(
            Document,
            claim.document_id,
        )

        document.status = "deleting"

    elif invalid_claim == "completed":
        assert complete_job(session, claim)

    session.flush()

    assert not replace_document_chunks(
        session,
        claim,
        chunks,
        POLICY,
    )

    assert (
        read_chunks(
            session,
            claim.document_id,
        )
        == chunks
    )


def test_late_lease_loss_rolls_back(
    session,
    case,
    monkeypatch,
):
    claim, pages = case

    original = chunk_document(pages, POLICY)

    replacement = chunk_document(
        pages,
        ALTERNATIVE_POLICY,
    )

    assert replace_document_chunks(
        session,
        claim,
        original,
        POLICY,
    )

    original_active_job = document_chunks.active_job

    calls = 0

    def lose_lease(db_session, job_claim):
        nonlocal calls

        calls += 1

        if calls == 1:
            return original_active_job(
                db_session,
                job_claim,
            )

        return None

    monkeypatch.setattr(
        document_chunks,
        "active_job",
        lose_lease,
    )

    assert not replace_document_chunks(
        session,
        claim,
        replacement,
        ALTERNATIVE_POLICY,
    )

    assert calls == 2

    assert (
        read_chunks(
            session,
            claim.document_id,
        )
        == original
    )


def test_outer_transaction_rollback(session, case):
    claim, pages = case

    original = chunk_document(pages, POLICY)

    replacement = chunk_document(
        pages,
        ALTERNATIVE_POLICY,
    )

    assert replace_document_chunks(
        session,
        claim,
        original,
        POLICY,
    )

    with pytest.raises(
        RuntimeError,
        match="ROLLBACK_TEST",
    ):
        with session.begin_nested():
            assert replace_document_chunks(
                session,
                claim,
                replacement,
                ALTERNATIVE_POLICY,
            )

            raise RuntimeError("ROLLBACK_TEST")

    assert (
        read_chunks(
            session,
            claim.document_id,
        )
        == original
    )


def test_workspace_isolation(session, case):
    first_claim, first_pages = case

    second_claim, second_pages = create_case(session)

    first_chunks = chunk_document(
        first_pages,
        POLICY,
    )

    second_chunks = chunk_document(
        second_pages,
        ALTERNATIVE_POLICY,
    )

    assert replace_document_chunks(
        session,
        first_claim,
        first_chunks,
        POLICY,
    )

    assert not read_chunks(
        session,
        second_claim.document_id,
    )

    assert replace_document_chunks(
        session,
        second_claim,
        second_chunks,
        ALTERNATIVE_POLICY,
    )

    assert (
        read_chunks(
            session,
            first_claim.document_id,
        )
        == first_chunks
    )

    assert (
        read_chunks(
            session,
            second_claim.document_id,
        )
        == second_chunks
    )


def test_missing_pages_rejected(session, case):
    claim, pages = case
    chunks = chunk_document(pages, POLICY)

    session.execute(
        delete(DocumentPage).where(DocumentPage.document_id == claim.document_id)
    )

    session.flush()

    with pytest.raises(
        ValueError,
        match="DOCUMENT_PAGES_NOT_READY",
    ):
        replace_document_chunks(
            session,
            claim,
            chunks,
            POLICY,
        )


def test_mismatched_document_rejected(session, case):
    claim, pages = case

    stored_pages = read_pages(
        session,
        claim.document_id,
    )

    chunks = chunk_document(pages, POLICY)

    with pytest.raises(
        ValueError,
        match="CHUNK_PAGE_DOCUMENT_MISMATCH",
    ):
        prepare_chunk_records(
            uuid4(),
            stored_pages,
            chunks,
            POLICY,
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"normalized_text": None},
        {"normalization_version": None},
        {"normalization_version": 999},
        {"normalization_status": "empty"},
        {"ocr_status": "failed"},
    ],
)
def test_unready_pages_rejected(
    session,
    case,
    changes,
):
    claim, pages = case

    stored_pages = read_pages(
        session,
        claim.document_id,
    )

    chunks = chunk_document(pages, POLICY)

    for key, value in changes.items():
        setattr(stored_pages[0], key, value)

    with pytest.raises(
        ValueError,
        match="DOCUMENT_PAGES_NOT_READY",
    ):
        prepare_chunk_records(
            claim.document_id,
            stored_pages,
            chunks,
            POLICY,
        )


def test_chunk_backfill_dry_run(session, case):
    from app.services.chunk_backfill import backfill_chunks

    claim, pages = case

    assert complete_job(session, claim)

    result = backfill_chunks(
        session,
        workspace_id=claim.workspace_id,
    )

    expected = chunk_document(pages)

    assert result.scanned == 1
    assert result.eligible == 1
    assert result.chunks_planned == len(expected)

    assert result.backfilled == 0
    assert result.chunks_written == 0

    assert not read_chunks(
        session,
        claim.document_id,
    )


def test_chunk_backfill_apply(session, case):
    from app.services.chunk_backfill import backfill_chunks

    claim, pages = case

    assert complete_job(session, claim)

    job = session.get(
        IngestionJob,
        claim.job_id,
    )

    finished_at = job.finished_at
    attempts = job.attempts

    result = backfill_chunks(
        session,
        workspace_id=claim.workspace_id,
        dry_run=False,
    )

    expected = chunk_document(pages)

    assert result.scanned == 1
    assert result.eligible == 1
    assert result.backfilled == 1
    assert result.chunks_written == len(expected)

    assert (
        read_chunks(
            session,
            claim.document_id,
        )
        == expected
    )

    assert job.status == "succeeded"
    assert job.finished_at == finished_at
    assert job.attempts == attempts
    assert job.lease_token is None


def test_chunk_backfill_idempotent(session, case):
    from app.services.chunk_backfill import backfill_chunks

    claim, pages = case

    assert complete_job(session, claim)

    first = backfill_chunks(
        session,
        workspace_id=claim.workspace_id,
        dry_run=False,
    )

    second = backfill_chunks(
        session,
        workspace_id=claim.workspace_id,
        dry_run=False,
    )

    assert first.backfilled == 1
    assert second.scanned == 0
    assert second.backfilled == 0

    assert read_chunks(
        session,
        claim.document_id,
    ) == chunk_document(pages)


def test_backfill_preserves_existing_chunks(session, case):
    from app.services.chunk_backfill import backfill_chunks

    claim, pages = case

    existing = chunk_document(pages, POLICY)

    assert replace_document_chunks(
        session,
        claim,
        existing,
        POLICY,
    )

    assert complete_job(session, claim)

    result = backfill_chunks(
        session,
        workspace_id=claim.workspace_id,
        dry_run=False,
    )

    assert result.scanned == 0
    assert result.backfilled == 0

    assert (
        read_chunks(
            session,
            claim.document_id,
        )
        == existing
    )


@pytest.mark.parametrize(
    "status",
    ["running", "failed", "deleting"],
)
def test_chunk_backfill_excludes_ineligible(
    session,
    case,
    status,
):
    from app.services.chunk_backfill import backfill_chunks
    from app.services.ingestion_queue import fail_job

    claim, _ = case

    if status == "failed":
        assert fail_job(
            session,
            claim,
            error_code="OCR_PAGE_FAILED",
            retryable=False,
        )

    elif status == "deleting":
        assert complete_job(session, claim)

        document = session.get(
            Document,
            claim.document_id,
        )

        document.status = "deleting"
        session.flush()

    result = backfill_chunks(
        session,
        workspace_id=claim.workspace_id,
        dry_run=False,
    )

    assert result.scanned == 0
    assert result.backfilled == 0


def test_chunk_backfill_missing_pages(session, case):
    from app.services.chunk_backfill import backfill_chunks

    claim, _ = case

    assert complete_job(session, claim)

    session.execute(
        delete(DocumentPage).where(DocumentPage.document_id == claim.document_id)
    )

    result = backfill_chunks(
        session,
        workspace_id=claim.workspace_id,
        dry_run=False,
    )

    assert result.scanned == 1
    assert result.skipped_invalid == 1
    assert result.backfilled == 0

    assert not read_chunks(
        session,
        claim.document_id,
    )


def test_chunk_backfill_workspace_isolation(
    session,
    case,
):
    from app.services.chunk_backfill import backfill_chunks

    first_claim, first_pages = case
    second_claim, _ = create_case(session)

    assert complete_job(session, first_claim)
    assert complete_job(session, second_claim)

    result = backfill_chunks(
        session,
        workspace_id=first_claim.workspace_id,
        dry_run=False,
    )

    assert result.backfilled == 1

    assert read_chunks(
        session,
        first_claim.document_id,
    ) == chunk_document(first_pages)

    assert not read_chunks(
        session,
        second_claim.document_id,
    )


def test_chunk_backfill_batch_pagination(session, case):
    from app.services.chunk_backfill import backfill_chunks

    first_claim, _ = case

    assert complete_job(session, first_claim)

    workspace = session.get(
        Workspace,
        first_claim.workspace_id,
    )

    second_claim, _ = create_case(
        session,
        workspace=workspace,
    )

    assert complete_job(session, second_claim)

    first_batch = backfill_chunks(
        session,
        workspace_id=workspace.id,
        limit=1,
        dry_run=False,
    )

    assert first_batch.scanned == 1
    assert first_batch.backfilled == 1
    assert first_batch.next_after_document_id is not None

    second_batch = backfill_chunks(
        session,
        workspace_id=workspace.id,
        limit=1,
        after_document_id=(first_batch.next_after_document_id),
        dry_run=False,
    )

    assert second_batch.scanned == 1
    assert second_batch.backfilled == 1

    assert second_batch.next_after_document_id > first_batch.next_after_document_id


def test_chunk_backfill_transaction_rollback(
    session,
    case,
):
    from app.services.chunk_backfill import backfill_chunks

    claim, _ = case

    assert complete_job(session, claim)

    with pytest.raises(
        RuntimeError,
        match="ROLLBACK_BACKFILL",
    ):
        with session.begin_nested():
            result = backfill_chunks(
                session,
                workspace_id=claim.workspace_id,
                dry_run=False,
            )

            assert result.backfilled == 1

            raise RuntimeError("ROLLBACK_BACKFILL")

    assert not read_chunks(
        session,
        claim.document_id,
    )


@pytest.mark.parametrize(
    "limit",
    [0, -1, 101, True],
)
def test_invalid_chunk_backfill_limit(session, limit):
    from app.services.chunk_backfill import backfill_chunks

    with pytest.raises(
        ValueError,
        match="INVALID_BACKFILL_LIMIT",
    ):
        backfill_chunks(
            session,
            limit=limit,
        )


def test_backfill_preserves_partial_chunk_set(
    session,
    case,
):
    from app.services.chunk_backfill import backfill_chunks

    claim, pages = case

    original = chunk_document(
        pages,
        POLICY,
    )

    assert len(original) > 1

    assert replace_document_chunks(
        session,
        claim,
        original,
        POLICY,
    )

    assert complete_job(session, claim)

    session.execute(
        delete(StoredDocumentChunk).where(
            StoredDocumentChunk.document_id == claim.document_id,
            StoredDocumentChunk.chunk_index == len(original),
        )
    )

    partial = read_chunks(
        session,
        claim.document_id,
    )

    assert partial == original[:-1]

    result = backfill_chunks(
        session,
        workspace_id=claim.workspace_id,
        dry_run=False,
    )

    assert result.scanned == 0
    assert result.backfilled == 0

    assert (
        read_chunks(
            session,
            claim.document_id,
        )
        == partial
    )
