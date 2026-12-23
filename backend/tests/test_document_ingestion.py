from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from unittest.mock import Mock

import pytest

from app.documents import ingestion, ocr_pipeline
from app.documents.download import (
    DownloadIntegrityError,
    DownloadTicket,
)
from app.documents.extraction import (
    ExtractedPage,
    ExtractionResult,
)
from app.documents.ingestion import (
    evaluate_processing_outcome,
    process_stored_document,
)
from app.documents.ocr import OCRResult
from app.documents.ocr_pipeline import ProcessedPage
from app.storage.base import StorageNotFound

PDF = b"%PDF-1.4\nsample verified PDF"


class MemoryStorage:
    def __init__(self, content):
        self.content = content
        self.opens = 0

    @contextmanager
    def open(self, key):
        self.opens += 1

        with BytesIO(self.content) as stream:
            yield stream


def make_ticket(content=PDF):
    return DownloadTicket(
        storage_key="test.pdf",
        filename="test.pdf",
        size_bytes=len(content),
        sha256=sha256(content).hexdigest(),
    )


def make_extraction(*texts):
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


def test_verified_native_document(monkeypatch):
    storage = MemoryStorage(PDF)

    def fake_extract(stream, *, limits):
        assert stream.read() == PDF
        return make_extraction("Native PDF content")

    monkeypatch.setattr(
        ingestion,
        "extract_pdf",
        fake_extract,
    )

    ocr = Mock()

    monkeypatch.setattr(
        ocr_pipeline,
        "recognize_pdf_page",
        ocr,
    )

    result = process_stored_document(
        storage,
        make_ticket(),
    )

    assert result.decision.succeeded
    assert result.pages[0].text_source == "native"
    assert storage.opens == 1

    ocr.assert_not_called()


def test_same_verified_bytes_used_for_ocr(
    monkeypatch,
):
    storage = MemoryStorage(PDF)

    def fake_extract(stream, *, limits):
        assert stream.read() == PDF

        return make_extraction(
            "Native text",
            "",
        )

    def fake_ocr(pdf_bytes, page_number, settings):
        assert pdf_bytes == PDF
        assert page_number == 2

        return OCRResult(
            page_number=page_number,
            text="Recognized English বাংলা हिन्दी",
            languages=settings.languages,
        )

    monkeypatch.setattr(
        ingestion,
        "extract_pdf",
        fake_extract,
    )

    monkeypatch.setattr(
        ocr_pipeline,
        "recognize_pdf_page",
        fake_ocr,
    )

    result = process_stored_document(
        storage,
        make_ticket(),
    )

    assert result.decision.succeeded
    assert len(result.pages) == 2
    assert result.pages[1].text_source == "ocr"
    assert storage.opens == 1


@pytest.mark.parametrize(
    "content",
    [
        b"X" + PDF[1:],
        PDF + b"extra",
    ],
)
def test_invalid_storage_integrity(
    monkeypatch,
    content,
):
    storage = MemoryStorage(content)
    extract = Mock()

    monkeypatch.setattr(
        ingestion,
        "extract_pdf",
        extract,
    )

    with pytest.raises(DownloadIntegrityError):
        process_stored_document(
            storage,
            make_ticket(),
        )

    extract.assert_not_called()


def test_storage_not_found(monkeypatch):
    storage = Mock()

    storage.open.side_effect = StorageNotFound("Missing object")

    extract = Mock()

    monkeypatch.setattr(
        ingestion,
        "extract_pdf",
        extract,
    )

    with pytest.raises(StorageNotFound):
        process_stored_document(
            storage,
            make_ticket(),
        )

    extract.assert_not_called()


def make_page(status, error=None):
    normalized_status = (
        "usable" if status in ("not_required", "recognized") else "empty"
    )

    return ProcessedPage(
        page_number=1,
        raw_text=("Native text" if status == "not_required" else ""),
        normalized_text=("Text" if normalized_status == "usable" else ""),
        normalization_status=normalized_status,
        text_source=("ocr" if status == "recognized" else "native"),
        ocr_status=status,
        ocr_error=error,
    )


@pytest.mark.parametrize(
    (
        "statuses",
        "errors",
        "succeeded",
        "error_code",
        "retryable",
    ),
    [
        (
            ["not_required"],
            [None],
            True,
            None,
            False,
        ),
        (
            ["not_required", "recognized"],
            [None, None],
            True,
            None,
            False,
        ),
        (
            ["skipped_budget"],
            [None],
            False,
            "OCR_BUDGET_EXHAUSTED",
            False,
        ),
        (
            ["empty"],
            [None],
            False,
            "OCR_EMPTY_RESULT",
            False,
        ),
        (
            ["failed"],
            ["OCR_RECOGNITION_TIMEOUT"],
            False,
            "OCR_PAGE_FAILED",
            True,
        ),
        (
            ["failed"],
            ["OCR_ENGINE_UNAVAILABLE"],
            False,
            "OCR_PAGE_FAILED",
            False,
        ),
        (
            ["failed", "skipped_budget"],
            ["OCR_RENDER_TIMEOUT", None],
            False,
            "OCR_BUDGET_EXHAUSTED",
            False,
        ),
        (
            ["failed", "failed"],
            [
                "OCR_RENDER_TIMEOUT",
                "OCR_ENGINE_UNAVAILABLE",
            ],
            False,
            "OCR_PAGE_FAILED",
            False,
        ),
    ],
)
def test_processing_decision(
    statuses,
    errors,
    succeeded,
    error_code,
    retryable,
):
    pages = [
        make_page(status, error) for status, error in zip(statuses, errors, strict=True)
    ]

    decision = evaluate_processing_outcome(pages)

    assert decision.succeeded == succeeded
    assert decision.error_code == error_code
    assert decision.retryable == retryable


def test_empty_document_rejected():
    with pytest.raises(
        ValueError,
        match="INVALID_PAGE_COUNT",
    ):
        evaluate_processing_outcome([])


def test_unexpected_incomplete_page():
    from dataclasses import replace

    page = replace(
        make_page("recognized"),
        normalized_text="",
        normalization_status="empty",
    )

    decision = evaluate_processing_outcome([page])

    assert decision.succeeded is False
    assert decision.retryable is False
    assert decision.error_code == ("INCOMPLETE_PAGE_PROCESSING")


def test_verified_stream_size_mismatch(monkeypatch):
    storage = MemoryStorage(PDF)
    extract = Mock()

    monkeypatch.setattr(
        ingestion,
        "verify_document",
        lambda *args, **kwargs: BytesIO(PDF[:-1]),
    )

    monkeypatch.setattr(
        ingestion,
        "extract_pdf",
        extract,
    )

    with pytest.raises(DownloadIntegrityError):
        process_stored_document(
            storage,
            make_ticket(),
        )

    extract.assert_not_called()
