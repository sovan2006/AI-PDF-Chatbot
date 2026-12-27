"""Secure batched keyset pagination for conversation turns."""

import hashlib
from collections import defaultdict
from collections.abc import Sequence
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Row, delete, func, select, tuple_
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import DocumentChunk, DocumentPage
from app.db.models.conversation_turn import ConversationTurn
from app.db.models.conversation_turn_source import ConversationTurnSource
from app.db.models.document import Document
from app.db.models.ingestion_job import IngestionJob
from app.schemas.conversation import ConversationTurnListQuery
from app.schemas.conversation_turn import ConversationTurnListResponse
from app.schemas.generation import GenerationResponse
from app.security.jwt import AuthenticatedIdentity
from app.services.conversation_auth import conversation_transaction
from app.services.conversation_history import _project_turn
from app.services.conversations import require_owned_conversation


def _parse_responses(rows: Sequence[Row]) -> dict[UUID, GenerationResponse]:
    parsed: dict[UUID, GenerationResponse] = {}

    for row in rows:
        if row.status not in ("answered", "insufficient_evidence"):
            continue

        try:
            response = GenerationResponse.model_validate(row.response_payload)
        except ValidationError:
            continue

        if response.status == row.status:
            parsed[row.id] = response

    return parsed


def _load_locked_sources(
    session: Session,
    workspace_id: UUID,
    rows: Sequence[Row],
    parsed: dict[UUID, GenerationResponse],
):
    """Acquire shared locks in canonical order: documents, jobs, pages, chunks."""

    turn_ids = [row.id for row in rows]

    registry_rows = session.execute(
        select(
            ConversationTurnSource.turn_id,
            ConversationTurnSource.citation_id,
            ConversationTurnSource.document_id,
            ConversationTurnSource.page_number,
            ConversationTurnSource.chunk_index,
            ConversationTurnSource.start_char,
            ConversationTurnSource.end_char,
        ).where(
            ConversationTurnSource.workspace_id == workspace_id,
            ConversationTurnSource.turn_id.in_(turn_ids),
        )
    ).all()

    document_ids = {row.document_id for row in registry_rows}
    page_keys: set[tuple[UUID, int]] = set()
    chunk_keys: set[tuple[UUID, int]] = set()

    for response in parsed.values():
        for citation in response.citations:
            document_ids.add(citation.document_id)
            page_keys.add((citation.document_id, citation.page_number))
            chunk_keys.add((citation.document_id, citation.chunk_index))

    documents: dict[UUID, Document] = {}
    ingested_ids: set[UUID] = set()
    pages: dict[tuple[UUID, int], DocumentPage] = {}
    chunks: dict[tuple[UUID, int], DocumentChunk] = {}

    if document_ids:
        documents = {
            doc.id: doc
            for doc in session.scalars(
                select(Document)
                .where(
                    Document.workspace_id == workspace_id,
                    Document.id.in_(document_ids),
                    Document.status == "stored",
                )
                .order_by(Document.id)
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
        }

        if documents:
            ingested_ids = set(
                session.scalars(
                    select(IngestionJob.document_id)
                    .where(
                        IngestionJob.document_id.in_(documents.keys()),
                        IngestionJob.status == "succeeded",
                    )
                    .order_by(IngestionJob.document_id)
                    .with_for_update(read=True)
                )
            )

    if page_keys:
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
                .order_by(DocumentPage.document_id, DocumentPage.page_number)
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
        }

    if chunk_keys:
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
                .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
        }

    return documents, ingested_ids, pages, chunks


def _response_sources_valid(
    response: GenerationResponse,
    document_ids: Sequence[UUID] | None,
    documents: dict[UUID, Document],
    ingested_ids: set[UUID],
    pages: dict[tuple[UUID, int], DocumentPage],
    chunks: dict[tuple[UUID, int], DocumentChunk],
) -> bool:
    if not response.citations:
        return True

    source_ids = {citation.document_id for citation in response.citations}

    if document_ids is not None and not source_ids.issubset(document_ids):
        return False

    if not source_ids.issubset(documents) or not source_ids.issubset(ingested_ids):
        return False

    verified_ranges: dict[str, str] = {}

    for citation in response.citations:
        document = documents[citation.document_id]
        page = pages.get((citation.document_id, citation.page_number))
        chunk = chunks.get((citation.document_id, citation.chunk_index))

        if page is None or chunk is None:
            return False

        if (
            document.original_filename != citation.original_filename
            or chunk.page_number != citation.page_number
            or chunk.text_source != citation.text_source
            or chunk.normalization_status != citation.normalization_status
            or page.text_source != citation.text_source
            or page.normalization_status != citation.normalization_status
            or page.normalized_text is None
        ):
            return False

        if not (
            0
            <= chunk.start_char
            <= citation.start_char
            < citation.end_char
            <= chunk.end_char
            <= len(page.normalized_text)
        ):
            return False

        persisted_chunk = page.normalized_text[chunk.start_char : chunk.end_char]

        if persisted_chunk != chunk.text:
            return False

        digest = hashlib.sha256(chunk.text.encode("utf-8")).hexdigest()

        if digest != chunk.sha256:
            return False

        verified_ranges[citation.citation_id] = page.normalized_text[
            citation.start_char : citation.end_char
        ]

    for claim in response.claims:
        for evidence in claim.evidence:
            if evidence.quote not in verified_ranges.get(evidence.citation_id, ""):
                return False

    return True


def list_conversation_turns(
    session: Session,
    user_id: UUID,
    workspace_id: UUID,
    conversation_id: UUID,
    query: ConversationTurnListQuery,
) -> ConversationTurnListResponse:
    if not isinstance(query, ConversationTurnListQuery):
        raise ValueError(
            "INVALID_CONVERSATION_TURN_LIST_QUERY",
        )

    conversation = require_owned_conversation(
        session,
        user_id,
        workspace_id,
        conversation_id,
        lock_for_write=True,
    )

    statement = select(
        ConversationTurn.id,
        ConversationTurn.sequence_number,
        ConversationTurn.status,
        ConversationTurn.response_payload,
        ConversationTurn.document_ids,
    ).where(
        ConversationTurn.workspace_id == workspace_id,
        ConversationTurn.conversation_id == conversation_id,
    )

    if query.before_sequence is not None:
        statement = statement.where(
            ConversationTurn.sequence_number < query.before_sequence,
        )

    statement = statement.order_by(
        ConversationTurn.sequence_number.desc(),
    ).limit(query.limit + 1)

    rows = session.execute(statement).all()

    has_more = len(rows) > query.limit
    selected = rows[: query.limit]

    items = ()

    if selected:
        parsed = _parse_responses(selected)

        # Acquire all source locks before any turn row locks.
        documents, ingested_ids, pages, chunks = _load_locked_sources(
            session,
            workspace_id,
            selected,
            parsed,
        )

        selected_ids = [row.id for row in selected]
        original_by_id = {
            row.id: (row.response_payload, row.document_ids) for row in selected
        }

        turns_by_id = {
            turn.id: turn
            for turn in session.scalars(
                select(ConversationTurn)
                .where(
                    ConversationTurn.workspace_id == workspace_id,
                    ConversationTurn.conversation_id == conversation_id,
                    ConversationTurn.id.in_(selected_ids),
                )
                .order_by(ConversationTurn.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        }

        registry_by_turn: dict[UUID, set[tuple]] = defaultdict(set)
        for src in session.execute(
            select(
                ConversationTurnSource.turn_id,
                ConversationTurnSource.citation_id,
                ConversationTurnSource.document_id,
                ConversationTurnSource.page_number,
                ConversationTurnSource.chunk_index,
                ConversationTurnSource.start_char,
                ConversationTurnSource.end_char,
            )
            .where(
                ConversationTurnSource.workspace_id == workspace_id,
                ConversationTurnSource.turn_id.in_(selected_ids),
            )
            .with_for_update(read=True)
        ):
            registry_by_turn[src.turn_id].add(
                (
                    src.citation_id,
                    src.document_id,
                    src.page_number,
                    src.chunk_index,
                    src.start_char,
                    src.end_char,
                )
            )

        now = None
        redact_ids: list[UUID] = []
        projected = []

        for row in selected:
            turn = turns_by_id[row.id]
            original_payload, original_filter = original_by_id[row.id]
            response = None

            if turn.status in ("answered", "insufficient_evidence"):
                candidate = parsed.get(turn.id)
                expected_registry = (
                    {
                        (
                            c.citation_id,
                            c.document_id,
                            c.page_number,
                            c.chunk_index,
                            c.start_char,
                            c.end_char,
                        )
                        for c in candidate.citations
                    }
                    if candidate is not None
                    else set()
                )

                if (
                    candidate is not None
                    and candidate.status == turn.status
                    and turn.response_payload == original_payload
                    and turn.document_ids == original_filter
                    and registry_by_turn.get(turn.id, set()) == expected_registry
                    and _response_sources_valid(
                        candidate,
                        turn.document_ids,
                        documents,
                        ingested_ids,
                        pages,
                        chunks,
                    )
                ):
                    response = candidate
                else:
                    turn.status = "redacted"
                    turn.response_payload = None
                    turn.error_code = "SOURCE_UNAVAILABLE"
                    turn.lease_token = None
                    turn.lease_expires_at = None
                    redact_ids.append(turn.id)
                    response = None
            elif turn.status == "processing":
                if now is None:
                    now = session.scalar(select(func.clock_timestamp()))

                if turn.lease_expires_at <= now:
                    turn.status = "failed"
                    turn.error_code = "TURN_LEASE_EXPIRED"
                    turn.completed_at = now
                    turn.lease_token = None
                    turn.lease_expires_at = None
                    conversation.updated_at = max(conversation.updated_at, now)

            projected.append(_project_turn(turn, response))

        if redact_ids:
            session.execute(
                delete(ConversationTurnSource).where(
                    ConversationTurnSource.workspace_id == workspace_id,
                    ConversationTurnSource.turn_id.in_(redact_ids),
                )
            )
            session.flush()

        items = tuple(projected)

    next_before_sequence = items[-1].sequence_number if has_more else None

    try:
        return ConversationTurnListResponse(
            items=items,
            next_before_sequence=next_before_sequence,
        )

    except ValidationError:
        raise HTTPException(
            status_code=503,
            detail="Conversation history unavailable.",
        ) from None


class ConversationHistoryListingService:
    """Authenticated transaction boundary for paginated history."""

    def __init__(
        self,
        factory: sessionmaker[Session],
    ):
        self._factory = factory

    def list(
        self,
        identity: AuthenticatedIdentity,
        workspace_id: UUID,
        conversation_id: UUID,
        query: ConversationTurnListQuery,
    ) -> ConversationTurnListResponse:
        with conversation_transaction(
            self._factory,
            identity,
        ) as (session, user_id):
            return list_conversation_turns(
                session,
                user_id,
                workspace_id,
                conversation_id,
                query,
            )
