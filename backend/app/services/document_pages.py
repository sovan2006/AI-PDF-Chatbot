import re
from collections.abc import Sequence

from sqlalchemy import delete, func
from sqlalchemy.orm import Session

from app.db.models.document_page import DocumentPage
from app.documents.extraction import ExtractionResult
from app.documents.normalization import (
    NORMALIZATION_VERSION,
    normalize_pages,
)
from app.documents.ocr_pipeline import ProcessedPage
from app.services.ingestion_queue import JobClaim, active_job

MAX_PAGES = 500
MAX_PAGE_CHARACTERS = 200_000
MAX_TOTAL_CHARACTERS = 2_000_000


class _LeaseLostError(RuntimeError):
    pass


def clean_storage_text(text: str) -> str:
    """Make extracted text safe for PostgreSQL storage."""
    text = text.replace("\x00", "")
    return re.sub(r"[\ud800-\udfff]", "\ufffd", text)


def prepare_pages(
    result: ExtractionResult,
) -> list[tuple[int, str, bool]]:

    if not 1 <= len(result.pages) <= MAX_PAGES:
        raise ValueError("INVALID_PAGE_COUNT")

    prepared = []
    total_characters = 0

    for expected_number, page in enumerate(
        result.pages,
        start=1,
    ):
        if page.page_number != expected_number:
            raise ValueError("INVALID_PAGE_SEQUENCE")

        if not isinstance(page.text, str):
            raise ValueError("INVALID_PAGE_TEXT")

        if len(page.text) > MAX_PAGE_CHARACTERS:
            raise ValueError("PAGE_TEXT_LIMIT_EXCEEDED")

        total_characters += len(page.text)

        if total_characters > MAX_TOTAL_CHARACTERS:
            raise ValueError("TOTAL_TEXT_LIMIT_EXCEEDED")

        text = clean_storage_text(page.text)

        prepared.append(
            (
                expected_number,
                text,
                not bool(text.strip()),
            )
        )

    return prepared


def _write_page_records(
    session: Session,
    claim: JobClaim,
    records: list[DocumentPage],
) -> bool:
    """Replace pages atomically under a valid ingestion lease."""

    if active_job(session, claim) is None:
        return False

    try:
        with session.begin_nested():
            session.execute(
                delete(DocumentPage).where(
                    DocumentPage.document_id == claim.document_id
                )
            )

            session.add_all(records)
            session.flush()

            if active_job(session, claim) is None:
                raise _LeaseLostError("INGESTION_LEASE_LOST")

    except _LeaseLostError:
        return False

    return True


def replace_document_pages(
    session: Session,
    claim: JobClaim,
    result: ExtractionResult,
) -> bool:
    """Persist native extraction results with legacy OCR metadata."""

    prepared = prepare_pages(result)

    normalized_pages = normalize_pages([(number, text) for number, text, _ in prepared])

    records = []

    for raw, normalized in zip(prepared, normalized_pages, strict=True):
        page_number, raw_text, _ = raw

        records.append(
            DocumentPage(
                document_id=claim.document_id,
                page_number=page_number,
                raw_text=raw_text,
                normalized_text=normalized.text,
                needs_ocr=normalized.needs_ocr,
                normalization_status=normalized.quality.status,
                normalization_version=NORMALIZATION_VERSION,
                normalized_at=func.now(),
            )
        )

    return _write_page_records(session, claim, records)


def _prepare_ocr_records(
    claim: JobClaim,
    pages: Sequence[ProcessedPage],
) -> list[DocumentPage]:
    """Validate OCR provenance before acquiring database locks."""

    native_pages = normalize_pages(
        [(page.page_number, page.raw_text) for page in pages]
    )

    records = []
    ocr_total = 0
    selected_total = 0

    for page, native in zip(pages, native_pages, strict=True):
        status = page.ocr_status
        languages = page.ocr_languages

        if status not in (
            "not_required",
            "recognized",
            "empty",
            "failed",
            "skipped_budget",
        ):
            raise ValueError("INVALID_OCR_STATUS")

        if (status == "not_required") != (native.quality.status != "empty"):
            raise ValueError("INVALID_OCR_NATIVE_STATE")

        if (
            not isinstance(languages, tuple)
            or len(languages) > 3
            or any(lang not in ("eng", "ben", "hin") for lang in languages)
            or len(set(languages)) != len(languages)
        ):
            raise ValueError("INVALID_OCR_LANGUAGES")

        attempted = status in ("recognized", "empty", "failed")

        if bool(languages) != attempted:
            raise ValueError("INVALID_OCR_LANGUAGE_STATE")

        if status == "failed":
            if not isinstance(page.ocr_error, str) or not re.fullmatch(
                r"OCR_[A-Z0-9_]{1,60}",
                page.ocr_error,
            ):
                raise ValueError("INVALID_OCR_ERROR")
        elif page.ocr_error is not None:
            raise ValueError("UNEXPECTED_OCR_ERROR")

        expected = native
        ocr_text = None
        expected_source = "native"

        if status in ("recognized", "empty"):
            if not isinstance(page.ocr_text, str):
                raise ValueError("INVALID_OCR_TEXT")

            ocr_total += len(page.ocr_text)

            if ocr_total > MAX_TOTAL_CHARACTERS:
                raise ValueError("OCR_TOTAL_TEXT_LIMIT_EXCEEDED")

            candidate = normalize_pages([(1, page.ocr_text)])[0]

            ocr_text = clean_storage_text(page.ocr_text)

            if status == "recognized":
                if candidate.quality.status == "empty":
                    raise ValueError("INVALID_RECOGNIZED_TEXT")

                expected = candidate
                expected_source = "ocr"

            elif candidate.quality.status != "empty":
                raise ValueError("INVALID_EMPTY_OCR_RESULT")

        elif page.ocr_text is not None:
            raise ValueError("UNEXPECTED_OCR_TEXT")

        if page.text_source != expected_source:
            raise ValueError("INVALID_OCR_TEXT_SOURCE")

        if (
            page.normalized_text != expected.text
            or page.normalization_status != expected.quality.status
        ):
            raise ValueError("INVALID_NORMALIZED_OCR_TEXT")

        selected_total += len(expected.text)

        if selected_total > MAX_TOTAL_CHARACTERS:
            raise ValueError("TOTAL_TEXT_LIMIT_EXCEEDED")

        records.append(
            DocumentPage(
                document_id=claim.document_id,
                page_number=page.page_number,
                raw_text=clean_storage_text(page.raw_text),
                normalized_text=expected.text,
                normalization_status=expected.quality.status,
                normalization_version=NORMALIZATION_VERSION,
                normalized_at=func.now(),
                needs_ocr=expected.needs_ocr,
                text_source=expected_source,
                ocr_status=status,
                ocr_text=ocr_text,
                ocr_error=page.ocr_error,
                ocr_languages=("+".join(languages) if languages else None),
                ocr_processed_at=func.now(),
            )
        )

    return records


def replace_processed_document_pages(
    session: Session,
    claim: JobClaim,
    pages: Sequence[ProcessedPage],
) -> bool:
    """Atomically persist validated native and OCR page results.

    The caller owns the outer transaction. No OCR subprocess
    executes while database locks are held.
    """

    records = _prepare_ocr_records(claim, pages)

    return _write_page_records(session, claim, records)
