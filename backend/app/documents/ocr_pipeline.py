from collections.abc import Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Literal

from app.documents.normalization import normalize_pages
from app.documents.ocr import (
    OCRError,
    OCRSettings,
    recognize_pdf_page,
)

MAX_DOCUMENT_TEXT = 2_000_000

OCRStatus = Literal[
    "not_required",
    "recognized",
    "empty",
    "failed",
    "skipped_budget",
]

TextSource = Literal["native", "ocr"]


@dataclass(frozen=True, slots=True)
class OCRPolicy:
    settings: OCRSettings = OCRSettings(languages=("eng", "ben", "hin"))
    max_pages: int = 10
    time_budget_seconds: int = 180

    def __post_init__(self) -> None:
        if type(self.max_pages) is not int or not 1 <= self.max_pages <= 20:
            raise ValueError("Invalid OCR page budget")

        if (
            type(self.time_budget_seconds) is not int
            or not 1 <= self.time_budget_seconds <= 300
        ):
            raise ValueError("Invalid OCR time budget")


@dataclass(frozen=True, slots=True)
class ProcessedPage:
    page_number: int
    raw_text: str
    normalized_text: str
    normalization_status: str
    text_source: TextSource
    ocr_status: OCRStatus
    ocr_text: str | None = None
    ocr_error: str | None = None
    ocr_languages: tuple[str, ...] = ()

    @property
    def needs_ocr(self) -> bool:
        return self.normalization_status == "empty"


def process_document_pages(
    pdf_bytes: bytes,
    pages: Sequence[tuple[int, str]],
    policy: OCRPolicy = OCRPolicy(),
) -> tuple[ProcessedPage, ...]:
    """Process pages from the same previously verified PDF."""

    native_pages = normalize_pages(pages)

    selected_chars = sum(len(page.text) for page in native_pages)
    ocr_chars = 0
    attempts = 0
    deadline = monotonic() + policy.time_budget_seconds

    # Reserve both subprocess timeouts plus a small overhead allowance.
    reserved_seconds = (
        policy.settings.render_timeout_seconds + policy.settings.ocr_timeout_seconds + 2
    )

    processed: list[ProcessedPage] = []

    for (_, raw_text), native in zip(pages, native_pages, strict=True):
        page_number = native.page_number
        normalized_text = native.text
        normalization_status = native.quality.status

        text_source: TextSource = "native"
        ocr_status: OCRStatus = "not_required"
        ocr_text = None
        ocr_error = None
        ocr_languages: tuple[str, ...] = ()

        if normalization_status == "empty":
            if (
                attempts >= policy.max_pages
                or deadline - monotonic() < reserved_seconds
            ):
                ocr_status = "skipped_budget"
            else:
                attempts += 1
                ocr_languages = policy.settings.languages

                try:
                    result = recognize_pdf_page(
                        pdf_bytes,
                        page_number,
                        settings=policy.settings,
                    )
                except OCRError as error:
                    ocr_status = "failed"
                    ocr_error = error.code
                else:
                    if (
                        result.page_number != page_number
                        or result.languages != ocr_languages
                    ):
                        ocr_status = "failed"
                        ocr_error = "OCR_RESULT_MISMATCH"
                    else:
                        # Normalize an individual OCR result.
                        try:
                            candidate = normalize_pages([(1, result.text)])[0]
                        except ValueError:
                            ocr_status = "failed"
                            ocr_error = "OCR_NORMALIZATION_LIMIT_EXCEEDED"
                            processed.append(
                                ProcessedPage(
                                    page_number=page_number,
                                    raw_text=raw_text,
                                    normalized_text=normalized_text,
                                    normalization_status=normalization_status,
                                    text_source=text_source,
                                    ocr_status=ocr_status,
                                    ocr_text=ocr_text,
                                    ocr_error=ocr_error,
                                    ocr_languages=ocr_languages,
                                )
                            )
                            continue

                        candidate_total = (
                            selected_chars - len(native.text) + len(candidate.text)
                        )

                        if (
                            ocr_chars + len(result.text) > MAX_DOCUMENT_TEXT
                            or candidate_total > MAX_DOCUMENT_TEXT
                        ):
                            ocr_status = "failed"
                            ocr_error = "OCR_DOCUMENT_TEXT_LIMIT_EXCEEDED"
                        else:
                            ocr_text = result.text
                            ocr_chars += len(ocr_text)

                            if candidate.quality.status == "empty":
                                ocr_status = "empty"
                            else:
                                ocr_status = "recognized"
                                text_source = "ocr"
                                normalized_text = candidate.text
                                normalization_status = candidate.quality.status
                                selected_chars = candidate_total

        processed.append(
            ProcessedPage(
                page_number=page_number,
                raw_text=raw_text,
                normalized_text=normalized_text,
                normalization_status=normalization_status,
                text_source=text_source,
                ocr_status=ocr_status,
                ocr_text=ocr_text,
                ocr_error=ocr_error,
                ocr_languages=ocr_languages,
            )
        )

    return tuple(processed)
