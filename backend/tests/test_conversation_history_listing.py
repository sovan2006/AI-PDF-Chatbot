import os
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, update
from test_conversation_auth import auth_case as auth_case
from test_conversation_auth import create_owned
from test_conversation_completion import (
    complete,
    get_turn,
)
from test_conversation_completion import completion_case as completion_case
from test_conversation_reservation import (
    make_request,
    reserve,
)
from test_conversation_reservation import reservation_case as reservation_case
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_sources import make_response
from test_conversation_sources import source_case as source_case

from app.db.models.conversation_turn import ConversationTurn
from app.db.models.conversation_turn_source import ConversationTurnSource
from app.db.models.document import Document
from app.db.models.workspace_member import WorkspaceMember
from app.schemas.conversation import ConversationTurnListQuery
from app.schemas.generation import GenerationResponse
from app.services.conversation_completion import (
    ConversationCompletionService,
)
from app.services.conversation_history_listing import (
    ConversationHistoryListingService,
)
from app.services.conversation_leases import ConversationLeaseService

pytestmark = pytest.mark.skipif(
    os.environ.get("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="PostgreSQL integration tests disabled",
)


def read_page(
    case,
    *,
    limit=20,
    before_sequence=None,
    **overrides,
):
    auth = case.auth

    service = ConversationHistoryListingService(
        auth.factory,
    )

    arguments = {
        "identity": auth.owner,
        "workspace_id": auth.workspace_id,
        "conversation_id": case.conversation_id,
        "query": ConversationTurnListQuery(
            limit=limit,
            before_sequence=before_sequence,
        ),
    }

    arguments.update(overrides)

    return service.list(**arguments)


def append_failed(case, question):
    reservation = reserve(
        case,
        make_request(query=question),
    )

    auth = case.auth

    ConversationLeaseService(auth.factory).fail(
        auth.owner,
        auth.workspace_id,
        case.conversation_id,
        reservation.turn_id,
        reservation.lease_token,
        "GENERATION_FAILED",
    )

    return reservation


def sequences(page):
    return [item.sequence_number for item in page.items]


def test_empty_history(reservation_case):
    page = read_page(reservation_case)

    assert not page.items
    assert page.next_before_sequence is None


def test_keyset_pagination(reservation_case):
    case = reservation_case

    for index in range(5):
        append_failed(
            case,
            f"History question {index + 1}",
        )

    first = read_page(case, limit=2)

    assert sequences(first) == [5, 4]
    assert first.next_before_sequence == 4

    second = read_page(
        case,
        limit=2,
        before_sequence=first.next_before_sequence,
    )

    assert sequences(second) == [3, 2]
    assert second.next_before_sequence == 2

    third = read_page(
        case,
        limit=2,
        before_sequence=second.next_before_sequence,
    )

    assert sequences(third) == [1]
    assert third.next_before_sequence is None

    empty = read_page(
        case,
        before_sequence=1,
    )

    assert not empty.items
    assert empty.next_before_sequence is None

    all_ids = {item.id for page in (first, second, third) for item in page.items}

    assert len(all_ids) == 5


def test_new_turn_does_not_shift_older_pages(
    reservation_case,
):
    case = reservation_case

    for index in range(3):
        append_failed(
            case,
            f"Question {index + 1}",
        )

    first = read_page(case, limit=2)

    append_failed(case, "New question")

    older = read_page(
        case,
        limit=2,
        before_sequence=first.next_before_sequence,
    )

    assert sequences(first) == [3, 2]
    assert sequences(older) == [1]
    assert older.next_before_sequence is None

    latest = read_page(case, limit=2)

    assert sequences(latest) == [4, 3]


def test_other_conversation_excluded(reservation_case):
    case = reservation_case
    auth = case.auth

    local = append_failed(case, "Local question")
    other = create_owned(auth)

    case.service.reserve(
        auth.owner,
        auth.workspace_id,
        other.id,
        make_request(query="Other conversation question"),
    )

    page = read_page(case)

    assert len(page.items) == 1
    assert page.items[0].id == local.turn_id


def test_processing_turn_projected(completion_case):
    page = read_page(
        completion_case.reservation_case,
    )

    assert len(page.items) == 1
    assert page.items[0].status == "processing"
    assert page.items[0].response is None


def test_multiple_answered_turns(completion_case):
    case = completion_case
    reservation_case = case.reservation_case
    auth = reservation_case.auth

    complete(
        case,
        make_response(case.source),
    )

    second = reserve(
        reservation_case,
        make_request(query="Second grounded question"),
    )

    service = ConversationCompletionService(auth.factory)

    service.complete(
        auth.owner,
        auth.workspace_id,
        reservation_case.conversation_id,
        second.turn_id,
        second.lease_token,
        make_response(case.source),
    )

    page = read_page(reservation_case)

    assert sequences(page) == [2, 1]

    for item in page.items:
        assert item.status == "answered"
        assert item.response is not None
        assert item.response.claims
        assert item.response.citations
        assert item.response.citations[0].document_id == (case.source.document_id)


def test_missing_registry_redacted_in_page(
    completion_case,
):
    case = completion_case

    complete(case, make_response(case.source))

    with case.source.factory.begin() as session:
        session.execute(
            delete(ConversationTurnSource).where(
                ConversationTurnSource.workspace_id == case.source.workspace_id,
                ConversationTurnSource.turn_id == case.reservation.turn_id,
            )
        )

    page = read_page(case.reservation_case)

    assert page.items[0].status == "redacted"
    assert page.items[0].response is None
    assert get_turn(case).response_payload is None


def test_malformed_response_redacted_in_page(
    completion_case,
):
    case = completion_case

    complete(case, make_response(case.source))

    with case.source.factory.begin() as session:
        session.execute(
            update(ConversationTurn)
            .where(
                ConversationTurn.id == case.reservation.turn_id,
                ConversationTurn.workspace_id == case.source.workspace_id,
            )
            .values(
                response_payload={
                    "status": "answered",
                    "claims": [],
                    "citations": [],
                },
            )
        )

    page = read_page(case.reservation_case)

    assert page.items[0].status == "redacted"
    assert page.items[0].response is None


def test_deleted_source_redacted_in_page(
    completion_case,
):
    case = completion_case

    complete(case, make_response(case.source))

    with case.source.factory.begin() as session:
        session.execute(
            delete(Document).where(
                Document.id == case.source.document_id,
                Document.workspace_id == case.source.workspace_id,
            )
        )

    page = read_page(case.reservation_case)

    assert page.items[0].status == "redacted"
    assert page.items[0].error_code == "SOURCE_DELETED"
    assert page.items[0].response is None


def test_abstention_in_page(completion_case):
    case = completion_case

    complete(
        case,
        GenerationResponse(
            status="insufficient_evidence",
            claims=(),
            citations=(),
        ),
    )

    page = read_page(case.reservation_case)

    assert page.items[0].status == "insufficient_evidence"
    assert page.items[0].response is not None
    assert page.items[0].response.answer is None


def test_membership_revoked_between_pages(
    reservation_case,
):
    case = reservation_case
    auth = case.auth

    append_failed(case, "First question")
    append_failed(case, "Second question")

    first = read_page(case, limit=1)

    with auth.factory.begin() as session:
        session.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == auth.workspace_id,
                WorkspaceMember.user_id == auth.owner_id,
            )
        )

    with pytest.raises(HTTPException) as error:
        read_page(
            case,
            limit=1,
            before_sequence=first.next_before_sequence,
        )

    assert error.value.status_code in (403, 404)


def test_peer_denied(reservation_case):
    case = reservation_case

    with pytest.raises(HTTPException) as error:
        read_page(
            case,
            identity=case.auth.peer,
        )

    assert error.value.status_code == 404


def test_outsider_denied(reservation_case):
    case = reservation_case

    with pytest.raises(HTTPException) as error:
        read_page(
            case,
            identity=case.auth.outsider,
        )

    assert error.value.status_code in (403, 404)


def test_unknown_conversation(reservation_case):
    with pytest.raises(HTTPException) as error:
        read_page(
            reservation_case,
            conversation_id=uuid4(),
        )

    assert error.value.status_code == 404


def test_invalid_query_type(reservation_case):
    with pytest.raises(
        ValueError,
        match="INVALID_CONVERSATION_TURN_LIST_QUERY",
    ):
        read_page(
            reservation_case,
            query=None,
        )


def test_invalid_page_projection_is_sanitized(
    reservation_case,
    monkeypatch,
):
    from app.services import conversation_history_listing

    schema = conversation_history_listing.ConversationTurnListResponse

    def invalid_response(**kwargs):
        return schema.model_validate(
            {
                "items": [{}],
                "next_before_sequence": None,
            }
        )

    monkeypatch.setattr(
        conversation_history_listing,
        "ConversationTurnListResponse",
        invalid_response,
    )

    with pytest.raises(HTTPException) as error:
        read_page(reservation_case)

    assert error.value.status_code == 503
    assert error.value.detail == ("Conversation history unavailable.")


def test_history_listing_query_count_is_batched(completion_case):
    from sqlalchemy import event

    case = completion_case
    reservation_case = case.reservation_case
    auth = reservation_case.auth

    complete(case, make_response(case.source))

    service = ConversationCompletionService(auth.factory)
    for index in range(19):
        reservation = reserve(
            reservation_case,
            make_request(query=f"Batched history question {index + 2}"),
        )
        service.complete(
            auth.owner,
            auth.workspace_id,
            reservation_case.conversation_id,
            reservation.turn_id,
            reservation.lease_token,
            make_response(case.source),
        )

    engine = auth.factory.kw["bind"]
    query_count = 0

    def count_queries(conn, cursor, statement, parameters, context, executemany):
        nonlocal query_count
        query_count += 1

    event.listen(engine, "before_cursor_execute", count_queries)
    try:
        page = read_page(reservation_case, limit=20)
    finally:
        event.remove(engine, "before_cursor_execute", count_queries)

    assert len(page.items) == 20
    assert all(item.status == "answered" for item in page.items)
    # Batched projection stays constant regardless of page size (vs ~180+ N+1).
    assert query_count <= 20, f"Expected batched query count <= 20, got {query_count}"
