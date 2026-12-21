"""PDF text extraction using pypdf directly (no deprecated langchain-community loader)."""
from __future__ import annotations

import logging
import os

from langchain_core.documents import Document
from pypdf import PdfReader

log = logging.getLogger(__name__)


def _decrypt_if_needed(reader: PdfReader) -> None:
    if not reader.is_encrypted:
        return
    try:
        decrypted = reader.decrypt("")
    except Exception as error:
        raise ValueError("This PDF is password-protected and cannot be indexed.") from error
    if not decrypted:
        raise ValueError("This PDF is password-protected and cannot be indexed.")


def load_pdf_file(
    pdf_path: str,
    source_path: str | None = None,
    filename: str | None = None,
) -> list[Document]:
    """Load selectable text page-by-page from a PDF using pypdf.

    Detects password-protected and scanned/image-only PDFs explicitly so callers
    can return clear user-facing errors without corrupting indexes.
    """
    resolved = os.path.abspath(pdf_path)
    source = source_path or resolved
    display_name = filename or os.path.basename(source)

    try:
        reader = PdfReader(resolved)
    except Exception as error:
        raise RuntimeError(f"Failed to load PDF: {error}") from error

    _decrypt_if_needed(reader)

    try:
        pages = list(reader.pages)
    except Exception as error:
        raise RuntimeError(f"Failed to read PDF pages: {error}") from error

    if not pages:
        raise ValueError("No readable text found in PDF.")

    documents: list[Document] = []
    has_text = False
    for page_index, page in enumerate(pages):
        try:
            text = page.extract_text() or ""
        except Exception as error:
            log.warning("Page %d text extraction failed in %s (%s)", page_index + 1, display_name, type(error).__name__)
            text = ""
        if text.strip():
            has_text = True
        documents.append(
            Document(
                page_content=text,
                metadata={
                    "source": source,
                    "filename": display_name,
                    "page": page_index,
                },
            )
        )

    if not has_text:
        raise ValueError(
            "This PDF appears to be scanned or image-only (no selectable text found). OCR is not enabled."
        )
    return documents


def load_all_pdfs(folder_path: str) -> list[Document]:
    """Load all readable PDF files from a folder."""
    if not folder_path:
        raise ValueError("PDF folder path cannot be empty.")

    folder_path = os.path.abspath(folder_path)
    if not os.path.isdir(folder_path):
        raise FileNotFoundError(f"PDF folder not found: {folder_path}")

    all_documents: list[Document] = []
    total_pdfs = 0

    for filename in sorted(os.listdir(folder_path)):
        if not filename.lower().endswith(".pdf"):
            continue
        pdf_path = os.path.abspath(os.path.join(folder_path, filename))
        try:
            print(f"Loading PDF: {filename}")
            documents = load_pdf_file(pdf_path, source_path=pdf_path, filename=filename)
            all_documents.extend(documents)
            total_pdfs += 1
            print(f"Loaded PDF: {filename} ({len(documents)} pages)")
        except Exception as error:
            print(f"Failed to load PDF '{filename}': {error}")

    print(f"\nTotal PDFs loaded: {total_pdfs}")
    print(f"Total pages loaded: {len(all_documents)}")
    return all_documents
