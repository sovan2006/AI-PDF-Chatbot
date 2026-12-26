import hashlib
from collections.abc import Collection
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.db.models import Document, DocumentChunk, DocumentPage
from app.db.models.ingestion_job import IngestionJob
from app.schemas.generation import GenerationResponse


class ConversationSourceUnavailable(ValueError):
    def __init__(self):
        super().__init__("SOURCE_UNAVAILABLE")


def validate_answer_sources(
    session: Session,
    workspace_id: UUID,
    response: GenerationResponse,
    *,
    document_ids: Collection[UUID] | None = None,
) -> None:
    """Validate live source records and retain shared locks.

    Caller must authorize and lock the conversation first.
    This function does not commit the transaction.
    """

    if not isinstance(response, GenerationResponse):
        raise ValueError("INVALID_GENERATION_RESPONSE")

    if not response.citations:
        return

    source_ids = {citation.document_id for citation in response.citations}

    if document_ids is not None and not source_ids.issubset(document_ids):
        raise ConversationSourceUnavailable()

    # Lock authorized documents before pages and chunks.
    documents = {
        document.id: document
        for document in session.scalars(
            select(Document)
            .where(
                Document.id.in_(source_ids),
                Document.workspace_id == workspace_id,
                Document.status == "stored",
            )
            .order_by(Document.id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    }

    if set(documents) != source_ids:
        raise ConversationSourceUnavailable()

    ingested_ids = set(
        session.scalars(
            select(IngestionJob.document_id)
            .where(
                IngestionJob.document_id.in_(source_ids),
                IngestionJob.status == "succeeded",
            )
            .order_by(IngestionJob.document_id)
            .with_for_update(read=True)
        )
    )

    if ingested_ids != source_ids:
        raise ConversationSourceUnavailable()

    page_keys = {
        (citation.document_id, citation.page_number) for citation in response.citations
    }

    pages = {
        (page.document_id, page.page_number): page
        for page in session.scalars(
            select(DocumentPage)
            .where(
                tuple_(
                    DocumentPage.document_id,
                    DocumentPage.page_number,
                ).in_(page_keys)
            )
            .order_by(
                DocumentPage.document_id,
                DocumentPage.page_number,
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    }

    chunk_keys = {
        (citation.document_id, citation.chunk_index) for citation in response.citations
    }

    chunks = {
        (chunk.document_id, chunk.chunk_index): chunk
        for chunk in session.scalars(
            select(DocumentChunk)
            .where(
                tuple_(
                    DocumentChunk.document_id,
                    DocumentChunk.chunk_index,
                ).in_(chunk_keys)
            )
            .order_by(
                DocumentChunk.document_id,
                DocumentChunk.chunk_index,
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    }

    verified_ranges: dict[str, str] = {}

    for citation in response.citations:
        document = documents[citation.document_id]

        page = pages.get((citation.document_id, citation.page_number))

        chunk = chunks.get((citation.document_id, citation.chunk_index))

        if page is None or chunk is None:
            raise ConversationSourceUnavailable()

        if (
            document.original_filename != citation.original_filename
            or chunk.page_number != citation.page_number
            or chunk.text_source != citation.text_source
            or chunk.normalization_status != citation.normalization_status
            or page.text_source != citation.text_source
            or page.normalization_status != citation.normalization_status
            or page.normalized_text is None
        ):
            raise ConversationSourceUnavailable()

        if not (
            0
            <= chunk.start_char
            <= citation.start_char
            < citation.end_char
            <= chunk.end_char
            <= len(page.normalized_text)
        ):
            raise ConversationSourceUnavailable()

        persisted_chunk = page.normalized_text[chunk.start_char : chunk.end_char]

        if persisted_chunk != chunk.text:
            raise ConversationSourceUnavailable()

        digest = hashlib.sha256(chunk.text.encode("utf-8")).hexdigest()

        if digest != chunk.sha256:
            raise ConversationSourceUnavailable()

        verified_ranges[citation.citation_id] = page.normalized_text[
            citation.start_char : citation.end_char
        ]

    for claim in response.claims:
        for evidence in claim.evidence:
            if evidence.quote not in verified_ranges.get(
                evidence.citation_id,
                "",
            ):
                raise ConversationSourceUnavailable()
