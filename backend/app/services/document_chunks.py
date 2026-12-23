from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from app.db.models.document_chunk import (
    DocumentChunk as StoredDocumentChunk,
)
from app.db.models.document_page import DocumentPage
from app.documents.chunking import (
    MAX_CHUNKS,
    ChunkingPolicy,
    DocumentChunk,
    chunk_document,
)
from app.documents.normalization import NORMALIZATION_VERSION
from app.documents.ocr_pipeline import ProcessedPage
from app.services.ingestion_queue import JobClaim, active_job


class _LeaseLostError(Exception):
    """The ingestion worker no longer owns the active lease."""


def plan_document_chunks(
    document_id: UUID,
    pages: Sequence[DocumentPage],
    policy: ChunkingPolicy = ChunkingPolicy(),
) -> tuple[DocumentChunk, ...]:
    """Generate canonical chunks from persisted normalized pages."""

    if not pages:
        raise ValueError("DOCUMENT_PAGES_NOT_READY")

    processed_pages = []

    for page in pages:
        if page.document_id != document_id:
            raise ValueError("CHUNK_PAGE_DOCUMENT_MISMATCH")

        if (
            page.normalized_text is None
            or page.normalization_version != NORMALIZATION_VERSION
            or page.normalization_status not in {"usable", "review"}
        ):
            raise ValueError("DOCUMENT_PAGES_NOT_READY")

        if page.text_source == "native" and page.ocr_status == "not_required":
            text_source = "native"
            ocr_status = "not_required"

        elif page.text_source == "ocr" and page.ocr_status == "recognized":
            text_source = "ocr"
            ocr_status = "recognized"

        else:
            raise ValueError("DOCUMENT_PAGES_NOT_READY")

        processed_pages.append(
            ProcessedPage(
                page_number=page.page_number,
                raw_text=page.raw_text,
                normalized_text=page.normalized_text,
                normalization_status=page.normalization_status,
                text_source=text_source,
                ocr_status=ocr_status,
            )
        )

    expected_chunks = chunk_document(
        processed_pages,
        policy,
    )

    return expected_chunks


def prepare_chunk_records(
    document_id: UUID,
    pages: Sequence[DocumentPage],
    chunks: Sequence[DocumentChunk],
    policy: ChunkingPolicy = ChunkingPolicy(),
) -> list[dict[str, object]]:
    """Verify the chunk plan against persisted normalized pages."""

    if not 1 <= len(chunks) <= MAX_CHUNKS:
        raise ValueError("INVALID_CHUNK_COUNT")

    expected_chunks = plan_document_chunks(
        document_id,
        pages,
        policy,
    )

    if tuple(chunks) != expected_chunks:
        raise ValueError("INVALID_CHUNK_PLAN")

    return [
        {
            "document_id": document_id,
            "chunk_index": chunk.chunk_index,
            "page_number": chunk.page_number,
            "page_chunk_index": chunk.page_chunk_index,
            "start_char": chunk.start_char,
            "end_char": chunk.end_char,
            "text": chunk.text,
            "sha256": chunk.sha256,
            "text_source": chunk.text_source,
            "normalization_status": chunk.normalization_status,
            "chunking_version": chunk.chunking_version,
        }
        for chunk in expected_chunks
    ]


def replace_document_chunks(
    session: Session,
    claim: JobClaim,
    chunks: Sequence[DocumentChunk],
    policy: ChunkingPolicy = ChunkingPolicy(),
) -> bool:
    """
    Atomically replace a document's chunks.

    The caller owns the outer database transaction.
    No commit is performed by this service.
    """

    if active_job(session, claim) is None:
        return False

    try:
        with session.begin_nested():
            pages = session.scalars(
                select(DocumentPage)
                .where(DocumentPage.document_id == claim.document_id)
                .order_by(DocumentPage.page_number)
                .execution_options(populate_existing=True)
            ).all()

            records = prepare_chunk_records(
                claim.document_id,
                pages,
                chunks,
                policy,
            )

            session.execute(
                delete(StoredDocumentChunk).where(
                    StoredDocumentChunk.document_id == claim.document_id
                )
            )

            session.execute(
                insert(StoredDocumentChunk),
                records,
            )

            session.flush()

            if active_job(session, claim) is None:
                raise _LeaseLostError()

    except _LeaseLostError:
        return False

    return True
