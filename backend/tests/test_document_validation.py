import hashlib
import subprocess
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfWriter

from app.documents.exceptions import (
    DocumentValidationError,
    PDFValidationError,
    UnsupportedMediaType,
    UploadTooLarge,
    ValidationUnavailable,
)
from app.documents.validation import (
    prepare_pdf,
    validate_filename,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def make_pdf(pages=1, encrypted=False):
    writer = PdfWriter()

    for _ in range(pages):
        writer.add_blank_page(
            width=612,
            height=792,
        )

    if encrypted:
        writer.encrypt("test-password")

    output = BytesIO()
    writer.write(output)

    return output.getvalue()


async def stream_bytes(content):
    for start in range(0, len(content), 64):
        yield content[start : start + 64]


@pytest.mark.anyio
async def test_pdf_valid_round_trip():
    content = make_pdf()

    async with prepare_pdf(
        stream_bytes(content),
        filename="sample.pdf",
        content_type="application/pdf",
        declared_length=len(content),
    ) as document:
        assert document.filename == "sample.pdf"
        assert document.size_bytes == len(content)
        assert document.page_count == 1
        assert document.content_type == "application/pdf"

        assert document.sha256 == hashlib.sha256(content).hexdigest()

        assert document.stream.read() == content

        temporary_path = Path(document.stream.name)

        assert temporary_path.exists()

    assert not temporary_path.exists()


@pytest.mark.parametrize(
    "filename",
    [
        "",
        "sample.txt",
        "../secret.pdf",
        "folder\\sample.pdf",
        ".hidden.pdf",
        "bad\nname.pdf",
        "a" * 252 + ".pdf",
    ],
)
def test_pdf_unsafe_filename(filename):
    with pytest.raises(DocumentValidationError):
        validate_filename(filename)


@pytest.mark.parametrize(
    "content_type",
    ["text/plain", None],
)
@pytest.mark.anyio
async def test_pdf_invalid_media_type(content_type):
    with pytest.raises(UnsupportedMediaType):
        async with prepare_pdf(
            stream_bytes(make_pdf()),
            filename="sample.pdf",
            content_type=content_type,
        ):
            pass


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not a PDF",
        b"%PDF-1.7\ninvalid content",
    ],
)
@pytest.mark.anyio
async def test_pdf_invalid_content(content):
    with pytest.raises(DocumentValidationError):
        async with prepare_pdf(
            stream_bytes(content),
            filename="sample.pdf",
            content_type="application/pdf",
        ):
            pass


@pytest.mark.anyio
async def test_pdf_encrypted_rejected():
    with pytest.raises(
        PDFValidationError,
        match="Encrypted",
    ):
        async with prepare_pdf(
            stream_bytes(make_pdf(encrypted=True)),
            filename="sample.pdf",
            content_type="application/pdf",
        ):
            pass


@pytest.mark.anyio
async def test_pdf_page_limit():
    with pytest.raises(PDFValidationError):
        async with prepare_pdf(
            stream_bytes(make_pdf(pages=2)),
            filename="sample.pdf",
            content_type="application/pdf",
            max_pages=1,
        ):
            pass


@pytest.mark.anyio
async def test_pdf_stream_size_limit():
    with pytest.raises(UploadTooLarge):
        async with prepare_pdf(
            stream_bytes(make_pdf()),
            filename="sample.pdf",
            content_type="application/pdf",
            max_size_bytes=32,
        ):
            pass


@pytest.mark.anyio
async def test_pdf_declared_size_limit():
    content = make_pdf()

    with pytest.raises(UploadTooLarge):
        async with prepare_pdf(
            stream_bytes(content),
            filename="sample.pdf",
            content_type="application/pdf",
            declared_length=len(content),
            max_size_bytes=32,
        ):
            pass


@pytest.mark.parametrize(
    "declared_length",
    [1, 10000],
)
@pytest.mark.anyio
async def test_pdf_content_length_mismatch(
    declared_length,
):
    with pytest.raises(
        DocumentValidationError,
        match="Content length mismatch",
    ):
        async with prepare_pdf(
            stream_bytes(make_pdf()),
            filename="sample.pdf",
            content_type="application/pdf",
            declared_length=declared_length,
        ):
            pass


@pytest.mark.anyio
async def test_pdf_zero_pages_rejected():
    with pytest.raises(PDFValidationError):
        async with prepare_pdf(
            stream_bytes(make_pdf(pages=0)),
            filename="sample.pdf",
            content_type="application/pdf",
        ):
            pass


@pytest.mark.anyio
async def test_pdf_validation_timeout(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(
            cmd="pdf_worker",
            timeout=8,
        )

    monkeypatch.setattr(
        "app.documents.validation.subprocess.run",
        timeout,
    )

    with pytest.raises(
        PDFValidationError,
        match="timed out",
    ):
        async with prepare_pdf(
            stream_bytes(make_pdf()),
            filename="sample.pdf",
            content_type="application/pdf",
        ):
            pass


def test_pdf_unicode_filename():
    filename = "বাংলা document.pdf"

    assert validate_filename(filename) == filename


@pytest.mark.anyio
async def test_pdf_worker_unavailable(monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError("Worker unavailable")

    monkeypatch.setattr(
        "app.documents.validation.subprocess.run",
        unavailable,
    )

    with pytest.raises(ValidationUnavailable):
        async with prepare_pdf(
            stream_bytes(make_pdf()),
            filename="sample.pdf",
            content_type="application/pdf",
        ):
            pass
