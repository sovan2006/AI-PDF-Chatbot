from collections.abc import Sequence
from dataclasses import dataclass

from app.documents.download import (
    DownloadIntegrityError,
    DownloadTicket,
    verify_document,
)
from app.documents.extraction import (
    ExtractionLimits,
    extract_pdf,
)
from app.documents.ocr_pipeline import (
    OCRPolicy,
    ProcessedPage,
    process_document_pages,
)
from app.storage.base import DocumentStorage

RETRYABLE_OCR_ERRORS = frozenset(
    {
        "OCR_RENDER_TIMEOUT",
        "OCR_RECOGNITION_TIMEOUT",
        "OCR_TEMP_STORAGE_FAILED",
    }
)


@dataclass(frozen=True, slots=True)
class ProcessingDecision:
    succeeded: bool
    error_code: str | None = None
    retryable: bool = False


@dataclass(frozen=True, slots=True)
class ProcessedDocument:
    pages: tuple[ProcessedPage, ...]
    decision: ProcessingDecision


def evaluate_processing_outcome(
    pages: Sequence[ProcessedPage],
) -> ProcessingDecision:
    """Prevent incomplete OCR from being silently accepted."""

    if not pages:
        raise ValueError("INVALID_PAGE_COUNT")

    if any(page.ocr_status == "skipped_budget" for page in pages):
        return ProcessingDecision(
            succeeded=False,
            error_code="OCR_BUDGET_EXHAUSTED",
            retryable=False,
        )

    failed = [page for page in pages if page.ocr_status == "failed"]

    if failed:
        return ProcessingDecision(
            succeeded=False,
            error_code="OCR_PAGE_FAILED",
            retryable=all(page.ocr_error in RETRYABLE_OCR_ERRORS for page in failed),
        )

    if any(page.ocr_status == "empty" for page in pages):
        return ProcessingDecision(
            succeeded=False,
            error_code="OCR_EMPTY_RESULT",
            retryable=False,
        )

    if any(
        page.ocr_status not in ("not_required", "recognized") or page.needs_ocr
        for page in pages
    ):
        return ProcessingDecision(
            succeeded=False,
            error_code="INCOMPLETE_PAGE_PROCESSING",
            retryable=False,
        )

    return ProcessingDecision(succeeded=True)


def process_stored_document(
    storage: DocumentStorage,
    ticket: DownloadTicket,
    *,
    limits: ExtractionLimits | None = None,
    policy: OCRPolicy | None = None,
) -> ProcessedDocument:
    """Process one verified document without database locks."""

    limits = limits or ExtractionLimits()
    policy = policy or OCRPolicy()

    with verify_document(
        storage,
        ticket,
        max_size_bytes=limits.max_size_bytes,
    ) as verified_stream:
        pdf_bytes = verified_stream.read(ticket.size_bytes + 1)

        if len(pdf_bytes) != ticket.size_bytes:
            raise DownloadIntegrityError("Verified document size mismatch.")

        verified_stream.seek(0)

        extracted = extract_pdf(
            verified_stream,
            limits=limits,
        )

    pages = process_document_pages(
        pdf_bytes,
        [(page.page_number, page.text) for page in extracted.pages],
        policy=policy,
    )

    return ProcessedDocument(
        pages=pages,
        decision=evaluate_processing_outcome(pages),
    )
