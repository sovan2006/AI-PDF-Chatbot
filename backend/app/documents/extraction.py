import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from app.documents.download import DownloadTicket, verify_document
from app.storage.base import DEFAULT_MAX_BYTES, DocumentStorage

MAX_OUTPUT_BYTES = 32 * 1024 * 1024
COPY_CHUNK_SIZE = 64 * 1024


class PDFExtractionError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class ExtractionLimits:
    max_size_bytes: int = DEFAULT_MAX_BYTES
    max_pages: int = 500
    max_chars_per_page: int = 100_000
    max_total_chars: int = 2_000_000
    timeout_seconds: int = 30

    def __post_init__(self) -> None:
        if not 1 <= self.max_size_bytes <= 100 * 1024 * 1024:
            raise ValueError("Invalid PDF input size limit.")

        if not 1 <= self.max_pages <= 500:
            raise ValueError("Invalid PDF page limit.")

        if not 1 <= self.max_chars_per_page <= 200_000:
            raise ValueError("Invalid page character limit.")

        if not 1 <= self.max_total_chars <= 2_000_000:
            raise ValueError("Invalid document character limit.")

        if not 1 <= self.timeout_seconds <= 60:
            raise ValueError("Invalid extraction timeout.")


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    page_number: int
    text: str
    needs_ocr: bool

    @property
    def character_count(self) -> int:
        return len(self.text)


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    pages: tuple[ExtractedPage, ...]

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def character_count(self) -> int:
        return sum(page.character_count for page in self.pages)

    @property
    def ocr_page_count(self) -> int:
        return sum(page.needs_ocr for page in self.pages)


def stage_pdf(
    stream: BinaryIO,
    destination: Path,
    limits: ExtractionLimits,
) -> None:
    stream.seek(0)

    total_bytes = 0

    with destination.open("xb") as target:
        while chunk := stream.read(COPY_CHUNK_SIZE):
            total_bytes += len(chunk)

            if total_bytes > limits.max_size_bytes:
                raise PDFExtractionError("PDF_SIZE_LIMIT")

            target.write(chunk)

    if total_bytes == 0:
        raise PDFExtractionError("EMPTY_PDF")


def read_extraction_result(
    output_path: Path,
    limits: ExtractionLimits,
) -> ExtractionResult:
    try:
        with output_path.open("rb") as output:
            content = output.read(MAX_OUTPUT_BYTES + 1)

        if len(content) > MAX_OUTPUT_BYTES:
            raise ValueError("Output limit exceeded.")

        pages = json.loads(content)

        if not isinstance(pages, list):
            raise ValueError("Invalid extraction result.")

        if not 1 <= len(pages) <= limits.max_pages:
            raise ValueError("Invalid extraction page count.")

        if any(not isinstance(page, str) for page in pages):
            raise ValueError("Invalid extraction page.")

        if any(len(page) > limits.max_chars_per_page for page in pages):
            raise ValueError("Invalid extraction page size.")

        if sum(map(len, pages)) > limits.max_total_chars:
            raise ValueError("Invalid extraction result size.")

    except (ValueError, OSError):
        raise PDFExtractionError("INVALID_EXTRACTION_RESPONSE") from None

    return ExtractionResult(
        pages=tuple(
            ExtractedPage(
                page_number=index,
                text=text,
                needs_ocr=not bool(text.strip()),
            )
            for index, text in enumerate(pages, start=1)
        )
    )


def extract_pdf(
    stream: BinaryIO,
    *,
    limits: ExtractionLimits | None = None,
) -> ExtractionResult:
    limits = limits or ExtractionLimits()

    worker = Path(__file__).with_name("extraction_worker.py")

    with TemporaryDirectory(
        prefix="documind-extraction-",
    ) as directory:
        root = Path(directory)

        input_path = root / "input.pdf"
        output_path = root / "result.json"

        stage_pdf(
            stream,
            input_path,
            limits,
        )

        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(worker),
                    str(input_path),
                    str(output_path),
                    str(limits.max_pages),
                    str(limits.max_chars_per_page),
                    str(limits.max_total_chars),
                    str(limits.timeout_seconds),
                ],
                cwd=root,
                env={"PATH": "/usr/bin:/bin"},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=limits.timeout_seconds,
                check=False,
            )

        except subprocess.TimeoutExpired:
            raise PDFExtractionError("EXTRACTION_TIMEOUT") from None

        except OSError:
            raise PDFExtractionError("EXTRACTION_UNAVAILABLE") from None

        errors = {
            2: "INVALID_PDF",
            3: "ENCRYPTED_PDF",
            4: "PDF_PAGE_LIMIT",
            5: "PDF_TEXT_LIMIT",
            6: "EXTRACTION_RESOURCE_LIMIT",
            7: "EXTRACTION_OUTPUT_FAILED",
        }

        if result.returncode != 0:
            raise PDFExtractionError(
                errors.get(
                    result.returncode,
                    "EXTRACTION_FAILED",
                )
            )

        return read_extraction_result(
            output_path,
            limits,
        )


def extract_stored_pdf(
    storage: DocumentStorage,
    ticket: DownloadTicket,
    *,
    limits: ExtractionLimits | None = None,
) -> ExtractionResult:
    limits = limits or ExtractionLimits()

    with verify_document(
        storage,
        ticket,
        max_size_bytes=limits.max_size_bytes,
    ) as stream:
        return extract_pdf(
            stream,
            limits=limits,
        )
