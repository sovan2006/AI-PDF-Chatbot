import hashlib
import subprocess
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
)

from app.documents.download import (
    DownloadIntegrityError,
    DownloadTicket,
)
from app.documents.extraction import (
    ExtractionLimits,
    PDFExtractionError,
    extract_pdf,
    extract_stored_pdf,
)
from app.storage.base import document_storage_key
from app.storage.local import LocalDocumentStorage


def make_pdf(
    page_texts,
    *,
    encrypted=False,
):
    writer = PdfWriter()

    for text in page_texts:
        page = writer.add_blank_page(
            width=595,
            height=842,
        )

        if text is None:
            continue

        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )

        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {
                        NameObject("/F1"): font,
                    }
                ),
            }
        )

        stream = DecodedStreamObject()

        content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET"

        stream.set_data(content.encode("ascii"))

        page.replace_contents(stream)

    if encrypted:
        writer.encrypt("test-only-password")

    output = BytesIO()
    writer.write(output)

    return output.getvalue()


def test_extract_page_order_and_ocr_candidates():
    pdf = make_pdf(
        [
            "DocuMind AI",
            None,
            "Retrieval Augmented Generation",
        ]
    )

    result = extract_pdf(BytesIO(pdf))

    assert result.page_count == 3
    assert result.ocr_page_count == 1

    assert result.pages[0].page_number == 1
    assert "DocuMind AI" in result.pages[0].text
    assert result.pages[0].needs_ocr is False

    assert result.pages[1].page_number == 2
    assert result.pages[1].needs_ocr is True

    assert result.pages[2].page_number == 3
    assert "Retrieval Augmented Generation" in result.pages[2].text

    assert result.character_count > 0


def test_empty_pdf_rejected():
    with pytest.raises(
        PDFExtractionError,
        match="EMPTY_PDF",
    ):
        extract_pdf(BytesIO())


@pytest.mark.parametrize(
    "content",
    [
        b"not a PDF",
        b"%PDF-1.7\ninvalid structure",
    ],
)
def test_invalid_pdf_rejected(content):
    with pytest.raises(
        PDFExtractionError,
        match="INVALID_PDF",
    ):
        extract_pdf(BytesIO(content))


def test_encrypted_pdf_rejected():
    pdf = make_pdf(
        ["Encrypted test"],
        encrypted=True,
    )

    with pytest.raises(
        PDFExtractionError,
        match="ENCRYPTED_PDF",
    ):
        extract_pdf(BytesIO(pdf))


def test_page_limit():
    pdf = make_pdf(
        [
            "Page one",
            "Page two",
        ]
    )

    with pytest.raises(
        PDFExtractionError,
        match="PDF_PAGE_LIMIT",
    ):
        extract_pdf(
            BytesIO(pdf),
            limits=ExtractionLimits(max_pages=1),
        )


def test_page_text_limit():
    pdf = make_pdf(["ABCDEFGHIJ"])

    with pytest.raises(
        PDFExtractionError,
        match="PDF_TEXT_LIMIT",
    ):
        extract_pdf(
            BytesIO(pdf),
            limits=ExtractionLimits(max_chars_per_page=5),
        )


def test_total_text_limit():
    pdf = make_pdf(
        [
            "ABCDE",
            "FGHIJ",
        ]
    )

    with pytest.raises(
        PDFExtractionError,
        match="PDF_TEXT_LIMIT",
    ):
        extract_pdf(
            BytesIO(pdf),
            limits=ExtractionLimits(max_total_chars=8),
        )


def test_file_size_limit():
    pdf = make_pdf(["Size limit"])

    with pytest.raises(
        PDFExtractionError,
        match="PDF_SIZE_LIMIT",
    ):
        extract_pdf(
            BytesIO(pdf),
            limits=ExtractionLimits(max_size_bytes=len(pdf) - 1),
        )


def test_extraction_timeout(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(
            cmd="extraction-worker",
            timeout=30,
        )

    monkeypatch.setattr(
        subprocess,
        "run",
        timeout,
    )

    with pytest.raises(
        PDFExtractionError,
        match="EXTRACTION_TIMEOUT",
    ):
        extract_pdf(BytesIO(make_pdf(["Timeout"])))


def test_extraction_worker_unavailable(monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError("Worker unavailable")

    monkeypatch.setattr(
        subprocess,
        "run",
        unavailable,
    )

    with pytest.raises(
        PDFExtractionError,
        match="EXTRACTION_UNAVAILABLE",
    ):
        extract_pdf(BytesIO(make_pdf(["Unavailable"])))


@pytest.mark.parametrize(
    "content",
    [
        b"invalid JSON",
        b"[]",
        b"[123]",
    ],
)
def test_invalid_worker_response(
    monkeypatch,
    content,
):
    def invalid_response(command, **kwargs):
        Path(command[4]).write_bytes(content)

        return subprocess.CompletedProcess(
            args=command,
            returncode=0,
        )

    monkeypatch.setattr(
        subprocess,
        "run",
        invalid_response,
    )

    with pytest.raises(
        PDFExtractionError,
        match="INVALID_EXTRACTION_RESPONSE",
    ):
        extract_pdf(BytesIO(make_pdf(["Response validation"])))


def test_extract_stored_pdf(tmp_path):
    storage = LocalDocumentStorage(tmp_path / "objects")

    pdf = make_pdf(["Verified stored PDF"])

    key = document_storage_key(
        uuid4(),
        uuid4(),
    )

    storage.put(
        key,
        BytesIO(pdf),
        size_bytes=len(pdf),
    )

    ticket = DownloadTicket(
        storage_key=key,
        filename="test.pdf",
        size_bytes=len(pdf),
        sha256=hashlib.sha256(pdf).hexdigest(),
    )

    result = extract_stored_pdf(storage, ticket)

    assert result.page_count == 1
    assert "Verified stored PDF" in result.pages[0].text


def test_stored_pdf_checksum_mismatch(tmp_path):
    storage = LocalDocumentStorage(tmp_path / "objects")

    pdf = make_pdf(["Checksum test"])

    key = document_storage_key(
        uuid4(),
        uuid4(),
    )

    storage.put(
        key,
        BytesIO(pdf),
        size_bytes=len(pdf),
    )

    ticket = DownloadTicket(
        storage_key=key,
        filename="test.pdf",
        size_bytes=len(pdf),
        sha256="0" * 64,
    )

    with pytest.raises(DownloadIntegrityError):
        extract_stored_pdf(storage, ticket)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_pages": 0},
        {"max_total_chars": 2_000_001},
        {"timeout_seconds": 0},
        {"max_chars_per_page": 0},
    ],
)
def test_invalid_extraction_limits(kwargs):
    with pytest.raises(ValueError):
        ExtractionLimits(**kwargs)
