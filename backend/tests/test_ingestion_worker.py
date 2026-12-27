from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.documents.download import DownloadIntegrityError
from app.documents.extraction import PDFExtractionError
from app.documents.ingestion import (
    ProcessedDocument,
    ProcessingDecision,
)
from app.documents.ocr_pipeline import ProcessedPage
from app.services.ingestion_queue import JobClaim
from app.storage.base import (
    InvalidStorageKey,
    StorageError,
    StorageNotFound,
    document_storage_key,
)
from app.workers import ingestion as worker


class FakeSessionFactory:
    def __init__(self):
        self.session = Mock()
        self.active = False
        self.events = []

    @contextmanager
    def begin(self):
        assert not self.active

        self.active = True
        self.events.append("begin")

        try:
            yield self.session

        except BaseException:
            self.events.append("rollback")
            raise

        else:
            self.events.append("commit")

        finally:
            self.active = False


@pytest.fixture
def worker_context(monkeypatch):
    factory = FakeSessionFactory()
    workspace_id = uuid4()
    document_id = uuid4()

    claim = JobClaim(
        job_id=uuid4(),
        document_id=document_id,
        workspace_id=workspace_id,
        lease_token=uuid4(),
        lease_expires_at=datetime.now(timezone.utc),
        attempt=1,
        max_attempts=3,
    )

    document = SimpleNamespace(
        id=document_id,
        workspace_id=workspace_id,
        status="stored",
        storage_key=document_storage_key(
            workspace_id,
            document_id,
        ),
        original_filename="sample.pdf",
        size_bytes=100,
        sha256="a" * 64,
    )

    factory.session.get.return_value = document

    page = ProcessedPage(
        page_number=1,
        raw_text="Native text",
        normalized_text="Native text",
        normalization_status="usable",
        text_source="native",
        ocr_status="not_required",
    )

    result = ProcessedDocument(
        pages=(page,),
        decision=ProcessingDecision(succeeded=True),
    )

    def process(storage, ticket):
        assert not factory.active
        assert ticket.storage_key == document.storage_key
        return result

    claim_mock = Mock(return_value=claim)
    process_mock = Mock(side_effect=process)
    persist_mock = Mock(return_value=True)
    chunks_mock = Mock(return_value=True)
    complete_mock = Mock(return_value=True)
    fail_mock = Mock(return_value=True)

    monkeypatch.setattr(worker, "claim_next_job", claim_mock)
    monkeypatch.setattr(worker, "process_stored_document", process_mock)
    monkeypatch.setattr(
        worker,
        "replace_processed_document_pages",
        persist_mock,
    )
    monkeypatch.setattr(
        worker,
        "replace_document_chunks",
        chunks_mock,
    )
    monkeypatch.setattr(worker, "complete_job", complete_mock)
    monkeypatch.setattr(worker, "fail_job", fail_mock)

    return SimpleNamespace(
        factory=factory,
        storage=Mock(),
        claim=claim,
        document=document,
        result=result,
        claim_mock=claim_mock,
        process_mock=process_mock,
        persist_mock=persist_mock,
        chunks_mock=chunks_mock,
        complete_mock=complete_mock,
        fail_mock=fail_mock,
    )


def test_worker_idle(worker_context):
    ctx = worker_context

    ctx.claim_mock.return_value = None

    result = worker.run_once(ctx.factory, ctx.storage)

    assert result.status == "idle"

    ctx.process_mock.assert_not_called()
    ctx.persist_mock.assert_not_called()


def test_worker_success(worker_context):
    ctx = worker_context

    result = worker.run_once(
        ctx.factory,
        ctx.storage,
        workspace_id=ctx.claim.workspace_id,
    )

    assert result.status == "succeeded"
    assert result.job_id == ctx.claim.job_id

    assert ctx.factory.events == [
        "begin",
        "commit",
        "begin",
        "commit",
    ]

    ctx.persist_mock.assert_called_once()
    ctx.chunks_mock.assert_called_once()
    ctx.complete_mock.assert_called_once()
    ctx.fail_mock.assert_not_called()


@pytest.mark.parametrize(
    ("retryable", "attempt", "expected"),
    [
        (True, 1, "retry_queued"),
        (True, 3, "failed"),
        (False, 1, "failed"),
    ],
)
def test_worker_processing_failure(
    worker_context,
    retryable,
    attempt,
    expected,
):
    ctx = worker_context

    ctx.claim_mock.return_value = replace(
        ctx.claim,
        attempt=attempt,
    )

    ctx.process_mock.side_effect = None

    ctx.process_mock.return_value = replace(
        ctx.result,
        decision=ProcessingDecision(
            succeeded=False,
            error_code="OCR_PAGE_FAILED",
            retryable=retryable,
        ),
    )

    result = worker.run_once(ctx.factory, ctx.storage)

    assert result.status == expected

    ctx.persist_mock.assert_called_once()
    ctx.chunks_mock.assert_not_called()
    ctx.fail_mock.assert_called_once()
    ctx.complete_mock.assert_not_called()


@pytest.mark.parametrize(
    ("error", "code", "expected"),
    [
        (
            DownloadIntegrityError("bad checksum"),
            "DOCUMENT_INTEGRITY_FAILED",
            "failed",
        ),
        (
            StorageNotFound("missing"),
            "STORAGE_OBJECT_NOT_FOUND",
            "failed",
        ),
        (
            InvalidStorageKey("invalid"),
            "INVALID_STORAGE_METADATA",
            "failed",
        ),
        (
            StorageError("unavailable"),
            "STORAGE_UNAVAILABLE",
            "retry_queued",
        ),
        (
            PDFExtractionError("EXTRACTION_TIMEOUT"),
            "EXTRACTION_TIMEOUT",
            "retry_queued",
        ),
        (
            PDFExtractionError("EMPTY_PDF"),
            "EMPTY_PDF",
            "failed",
        ),
        (
            PDFExtractionError("UNKNOWN_ERROR"),
            "PDF_EXTRACTION_FAILED",
            "failed",
        ),
        (
            OSError("temporary error"),
            "INGESTION_IO_ERROR",
            "retry_queued",
        ),
    ],
)
def test_worker_error_classification(
    worker_context,
    error,
    code,
    expected,
):
    ctx = worker_context
    ctx.process_mock.side_effect = error

    result = worker.run_once(ctx.factory, ctx.storage)

    assert result.status == expected
    assert result.error_code == code

    ctx.persist_mock.assert_not_called()
    ctx.complete_mock.assert_not_called()
    ctx.fail_mock.assert_called_once()


def test_worker_storage_key_mismatch(worker_context):
    ctx = worker_context

    ctx.document.storage_key = document_storage_key(
        uuid4(),
        ctx.claim.document_id,
    )

    result = worker.run_once(ctx.factory, ctx.storage)

    assert result.status == "failed"
    assert result.error_code == "STORAGE_KEY_MISMATCH"

    ctx.process_mock.assert_not_called()


@pytest.mark.parametrize(
    "stage",
    ["persist", "chunks", "complete", "fail"],
)
def test_worker_lease_loss_rolls_back(
    worker_context,
    stage,
):
    ctx = worker_context

    if stage == "persist":
        ctx.persist_mock.return_value = False

    elif stage == "chunks":
        ctx.chunks_mock.return_value = False

    elif stage == "complete":
        ctx.complete_mock.return_value = False

    else:
        ctx.process_mock.side_effect = None

        ctx.process_mock.return_value = replace(
            ctx.result,
            decision=ProcessingDecision(
                succeeded=False,
                error_code="OCR_PAGE_FAILED",
                retryable=True,
            ),
        )

        ctx.fail_mock.return_value = False

    result = worker.run_once(ctx.factory, ctx.storage)

    assert result.status == "lease_lost"
    assert ctx.factory.events[-1] == "rollback"


def test_worker_failure_after_lease_loss(
    worker_context,
):
    ctx = worker_context
    ctx.process_mock.side_effect = StorageError("failure")
    ctx.fail_mock.return_value = False

    result = worker.run_once(ctx.factory, ctx.storage)

    assert result.status == "lease_lost"


def test_worker_unexpected_exception(
    worker_context,
):
    ctx = worker_context

    ctx.process_mock.side_effect = RuntimeError("Unexpected processing error")

    with pytest.raises(
        RuntimeError,
        match="Unexpected processing error",
    ):
        worker.run_once(ctx.factory, ctx.storage)

    ctx.persist_mock.assert_not_called()
    ctx.complete_mock.assert_not_called()
    ctx.fail_mock.assert_not_called()


@pytest.mark.parametrize(
    "processing_failed",
    [False, True],
)
def test_worker_heartbeat_loss_discards_result(
    worker_context,
    monkeypatch,
    processing_failed,
):
    from unittest.mock import MagicMock

    ctx = worker_context

    heartbeat = MagicMock()
    heartbeat.__enter__.return_value = heartbeat
    heartbeat.lost = True

    monkeypatch.setattr(
        worker,
        "LeaseHeartbeat",
        Mock(return_value=heartbeat),
    )

    if processing_failed:
        ctx.process_mock.side_effect = StorageError("Temporary storage failure")

    result = worker.run_once(
        ctx.factory,
        ctx.storage,
    )

    assert result.status == "lease_lost"

    heartbeat.__exit__.assert_called_once()

    ctx.persist_mock.assert_not_called()
    ctx.complete_mock.assert_not_called()
    ctx.fail_mock.assert_not_called()


def test_worker_claim_document_mismatch(
    worker_context,
):
    ctx = worker_context

    ctx.factory.session.get.return_value = None

    with pytest.raises(
        RuntimeError,
        match="CLAIM_DOCUMENT_MISMATCH",
    ):
        worker.run_once(ctx.factory, ctx.storage)

    assert ctx.factory.events[-1] == "rollback"
    ctx.process_mock.assert_not_called()


def test_worker_missing_failure_code(
    worker_context,
):
    ctx = worker_context
    ctx.process_mock.side_effect = None

    ctx.process_mock.return_value = replace(
        ctx.result,
        decision=ProcessingDecision(
            succeeded=False,
            error_code=None,
        ),
    )

    with pytest.raises(
        ValueError,
        match="Missing processing error code",
    ):
        worker.run_once(ctx.factory, ctx.storage)

    assert ctx.factory.events[-1] == "rollback"
    ctx.complete_mock.assert_not_called()


def test_worker_chunking_outside_transaction(
    worker_context,
    monkeypatch,
):
    ctx = worker_context
    real_chunk_document = worker.chunk_document

    def generate(pages):
        assert not ctx.factory.active
        return real_chunk_document(pages)

    chunk_mock = Mock(side_effect=generate)

    monkeypatch.setattr(
        worker,
        "chunk_document",
        chunk_mock,
    )

    result = worker.run_once(
        ctx.factory,
        ctx.storage,
    )

    assert result.status == "succeeded"

    chunk_mock.assert_called_once_with(ctx.result.pages)

    ctx.chunks_mock.assert_called_once_with(
        ctx.factory.session,
        ctx.claim,
        real_chunk_document(ctx.result.pages),
    )


def test_worker_atomic_write_order(worker_context):
    ctx = worker_context

    events = []

    def persist_pages(*args, **kwargs):
        assert ctx.factory.active
        events.append("pages")
        return True

    def persist_chunks(*args, **kwargs):
        assert ctx.factory.active
        events.append("chunks")
        return True

    def complete(*args, **kwargs):
        assert ctx.factory.active
        events.append("complete")
        return True

    ctx.persist_mock.side_effect = persist_pages
    ctx.chunks_mock.side_effect = persist_chunks
    ctx.complete_mock.side_effect = complete

    result = worker.run_once(
        ctx.factory,
        ctx.storage,
    )

    assert result.status == "succeeded"
    assert events == ["pages", "chunks", "complete"]


def test_worker_chunk_generation_failure(
    worker_context,
    monkeypatch,
):
    ctx = worker_context

    generation = Mock(side_effect=ValueError("Invalid chunk plan"))

    monkeypatch.setattr(
        worker,
        "chunk_document",
        generation,
    )

    result = worker.run_once(
        ctx.factory,
        ctx.storage,
    )

    assert result.status == "failed"
    assert result.error_code == "CHUNKING_FAILED"

    ctx.persist_mock.assert_not_called()
    ctx.chunks_mock.assert_not_called()
    ctx.complete_mock.assert_not_called()

    ctx.fail_mock.assert_called_once_with(
        ctx.factory.session,
        ctx.claim,
        error_code="CHUNKING_FAILED",
        retryable=False,
    )


def test_worker_unexpected_chunking_exception(
    worker_context,
    monkeypatch,
):
    ctx = worker_context

    monkeypatch.setattr(
        worker,
        "chunk_document",
        Mock(side_effect=RuntimeError("Unexpected failure")),
    )

    with pytest.raises(
        RuntimeError,
        match="Unexpected failure",
    ):
        worker.run_once(
            ctx.factory,
            ctx.storage,
        )

    ctx.persist_mock.assert_not_called()
    ctx.chunks_mock.assert_not_called()
    ctx.complete_mock.assert_not_called()
    ctx.fail_mock.assert_not_called()


def test_worker_missing_chunk_plan(
    worker_context,
    monkeypatch,
):
    ctx = worker_context

    monkeypatch.setattr(
        worker,
        "chunk_document",
        Mock(return_value=()),
    )

    with pytest.raises(
        ValueError,
        match="MISSING_CHUNK_PLAN",
    ):
        worker.run_once(
            ctx.factory,
            ctx.storage,
        )

    assert ctx.factory.events[-1] == "rollback"

    ctx.chunks_mock.assert_not_called()
    ctx.complete_mock.assert_not_called()


def test_worker_chunk_persistence_lease_loss(
    worker_context,
):
    ctx = worker_context

    ctx.chunks_mock.return_value = False

    result = worker.run_once(
        ctx.factory,
        ctx.storage,
    )

    assert result.status == "lease_lost"
    assert ctx.factory.events[-1] == "rollback"

    ctx.persist_mock.assert_called_once()
    ctx.chunks_mock.assert_called_once()
    ctx.complete_mock.assert_not_called()
    ctx.fail_mock.assert_not_called()


def test_worker_chunk_persistence_exception(
    worker_context,
):
    ctx = worker_context

    ctx.chunks_mock.side_effect = RuntimeError("Chunk persistence failed")

    with pytest.raises(
        RuntimeError,
        match="Chunk persistence failed",
    ):
        worker.run_once(
            ctx.factory,
            ctx.storage,
        )

    assert ctx.factory.events[-1] == "rollback"

    ctx.complete_mock.assert_not_called()
    ctx.fail_mock.assert_not_called()


def test_worker_handles_normalization_value_error(worker_context):
    ctx = worker_context

    ctx.process_mock.side_effect = ValueError("NORMALIZED_PAGE_TEXT_LIMIT_EXCEEDED")

    result = worker.run_once(
        ctx.factory,
        ctx.storage,
    )

    assert result.status == "failed"
    assert result.error_code == "NORMALIZATION_FAILED"
    ctx.fail_mock.assert_called_once()


def test_worker_handles_botocore_stream_error(worker_context):
    from botocore.exceptions import EndpointConnectionError

    ctx = worker_context

    ctx.process_mock.side_effect = EndpointConnectionError(
        endpoint_url="https://s3.example.invalid"
    )

    result = worker.run_once(
        ctx.factory,
        ctx.storage,
    )

    assert result.status == "retry_queued"
    assert result.error_code == "STORAGE_UNAVAILABLE"
    ctx.fail_mock.assert_called_once()


def test_worker_forwards_max_size_bytes(worker_context):
    ctx = worker_context
    captured = {}

    def process(storage, ticket, *, limits=None, policy=None):
        captured["limits"] = limits
        captured["policy"] = policy
        return ctx.result

    ctx.process_mock.side_effect = process

    limit = 50 * 1024 * 1024
    result = worker.run_once(
        ctx.factory,
        ctx.storage,
        max_size_bytes=limit,
    )

    assert result.status == "succeeded"
    assert captured["limits"].max_size_bytes == limit
    assert captured["policy"].settings.max_pdf_bytes == limit
