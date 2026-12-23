import hashlib
import subprocess
import sys
import unicodedata
from collections.abc import AsyncIterable, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import BinaryIO

from starlette.concurrency import run_in_threadpool

from app.documents.exceptions import (
    DocumentValidationError,
    PDFValidationError,
    UnsupportedMediaType,
    UploadTooLarge,
    ValidationUnavailable,
)
from app.storage.base import DEFAULT_MAX_BYTES

DEFAULT_MAX_PAGES = 500
VALIDATION_TIMEOUT = 8


@dataclass(frozen=True, slots=True)
class PreparedPDF:
    filename: str
    size_bytes: int
    sha256: str
    page_count: int
    stream: BinaryIO

    content_type: str = "application/pdf"


def validate_filename(filename: str) -> str:
    filename = unicodedata.normalize(
        "NFC",
        filename,
    )

    allowed = all(
        char.isalnum() or char in " _-.()" or unicodedata.category(char).startswith("M")
        for char in filename
    )

    if (
        not filename
        or not allowed
        or filename != filename.strip()
        or filename.startswith((".", "-"))
        or ".." in filename
        or not filename.lower().endswith(".pdf")
        or len(filename.encode("utf-8")) > 255
    ):
        raise DocumentValidationError("Invalid PDF filename.")

    return filename


def validate_media_type(
    content_type: str | None,
) -> None:
    media_type = (content_type or "").split(";", 1)[0].strip().lower()

    if media_type != "application/pdf":
        raise UnsupportedMediaType("Only application/pdf is supported.")


def _inspect_pdf(
    path: Path,
    max_pages: int,
) -> int:
    worker = Path(__file__).with_name("pdf_worker.py")

    try:
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                str(worker),
                str(path),
                str(max_pages),
            ],
            cwd=path.parent,
            env={"PATH": "/usr/bin:/bin"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=VALIDATION_TIMEOUT,
            check=False,
        )

    except subprocess.TimeoutExpired as exc:
        raise PDFValidationError("PDF validation timed out.") from exc

    except OSError as exc:
        raise ValidationUnavailable("PDF validation service unavailable.") from exc

    errors = {
        2: "Malformed or invalid PDF.",
        3: "Encrypted PDFs are not supported.",
        4: "Document page count exceeds permitted limits.",
    }

    if result.returncode in errors:
        raise PDFValidationError(errors[result.returncode])

    if result.returncode != 0:
        raise PDFValidationError("PDF validation could not complete.")

    try:
        page_count = int(result.stdout.strip())

        if not 1 <= page_count <= max_pages:
            raise ValueError

    except ValueError as exc:
        raise PDFValidationError("Invalid parser response.") from exc

    return page_count


@asynccontextmanager
async def prepare_pdf(
    chunks: AsyncIterable[bytes],
    *,
    filename: str,
    content_type: str | None,
    declared_length: int | None = None,
    max_size_bytes: int = DEFAULT_MAX_BYTES,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> AsyncIterator[PreparedPDF]:
    filename = validate_filename(filename)
    validate_media_type(content_type)

    if max_size_bytes <= 0 or max_pages <= 0:
        raise ValueError("Document limits must be positive.")

    if declared_length is not None:
        if declared_length > max_size_bytes:
            raise UploadTooLarge("Document exceeds upload limit.")

        if declared_length <= 0:
            raise DocumentValidationError("Document must not be empty.")

    digest = hashlib.sha256()
    size_bytes = 0

    with TemporaryDirectory(prefix="documind-upload-") as directory:
        with NamedTemporaryFile(
            mode="w+b",
            suffix=".pdf",
            dir=directory,
        ) as temporary:
            async for chunk in chunks:
                if not chunk:
                    continue

                size_bytes += len(chunk)

                if size_bytes > max_size_bytes:
                    raise UploadTooLarge("Document exceeds upload limit.")

                if declared_length is not None and size_bytes > declared_length:
                    raise DocumentValidationError("Content length mismatch.")

                digest.update(chunk)

                await run_in_threadpool(
                    temporary.write,
                    chunk,
                )

            if size_bytes == 0:
                raise DocumentValidationError("Document must not be empty.")

            if declared_length is not None and size_bytes != declared_length:
                raise DocumentValidationError("Content length mismatch.")

            await run_in_threadpool(temporary.flush)

            page_count = await run_in_threadpool(
                _inspect_pdf,
                Path(temporary.name),
                max_pages,
            )

            temporary.seek(0)

            yield PreparedPDF(
                filename=filename,
                size_bytes=size_bytes,
                sha256=digest.hexdigest(),
                page_count=page_count,
                stream=temporary,
            )
