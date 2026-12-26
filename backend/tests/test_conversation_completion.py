from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, event, select
from sqlalchemy.exc import IntegrityError
from test_conversation_auth import auth_case as auth_case
from test_conversation_leases import read_turn
from test_conversation_reservation import (
    expire_lease,
    make_request,
    reserve,
)
from test_conversation_reservation import (
    reservation_case as reservation_case,
)
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_sources import (
    QUOTE,
    make_citation,
    make_response,
)
from test_conversation_sources import source_case as source_case
from test_retrieval_dense import create_document

from app.db.models import Document, WorkspaceMember
from app.db.models.conversation_turn_source import (
    ConversationTurnSource,
)
from app.schemas.generation import (
    AnswerClaim,
    EvidenceReference,
    GenerationResponse,
)
from app.services.conversation_completion import (
    ConversationCompletionService,
    complete_turn,
)
from app.services.conversation_sources import (
    ConversationSourceUnavailable,
)


@pytest.fixture
def completion_case(
    reservation_case,
    source_case,
):
    return SimpleNamespace(
        reservation_case=reservation_case,
        source=source_case,
        reservation=reserve(
            reservation_case,
            make_request(),
        ),
        service=ConversationCompletionService(reservation_case.auth.factory),
    )


def complete(case, response, **overrides):
    reservation_case = case.reservation_case

    arguments = {
        "identity": reservation_case.auth.owner,
        "workspace_id": reservation_case.auth.workspace_id,
        "conversation_id": reservation_case.conversation_id,
        "turn_id": case.reservation.turn_id,
        "lease_token": case.reservation.lease_token,
        "response": response,
    }

    arguments.update(overrides)

    return case.service.complete(**arguments)


def complete_in_transaction(session, case, response):
    reservation_case = case.reservation_case

    complete_turn(
        session,
        reservation_case.auth.owner_id,
        reservation_case.auth.workspace_id,
        reservation_case.conversation_id,
        case.reservation.turn_id,
        case.reservation.lease_token,
        response,
    )


def get_turn(case):
    return read_turn(
        case.reservation_case,
        case.reservation.turn_id,
    )


def get_sources(case):
    with case.source.factory() as session:
        return list(
            session.scalars(
                select(ConversationTurnSource)
                .where(ConversationTurnSource.turn_id == case.reservation.turn_id)
                .order_by(ConversationTurnSource.citation_id)
            )
        )


def assert_processing(case):
    turn = get_turn(case)

    assert turn.status == "processing"
    assert turn.response_payload is None
    assert turn.completed_at is None
    assert turn.error_code is None
    assert turn.lease_token == case.reservation.lease_token
    assert get_sources(case) == []


def test_answer_persisted_with_sources(completion_case):
    case = completion_case
    response = make_response(case.source)

    complete(case, response)

    turn = get_turn(case)

    assert turn.status == "answered"
    assert turn.completed_at >= turn.created_at
    assert turn.lease_token is None
    assert turn.lease_expires_at is None
    assert turn.error_code is None

    assert turn.response_payload == response.model_dump(
        mode="json",
        exclude={"answer"},
    )

    assert "answer" not in turn.response_payload

    restored = GenerationResponse.model_validate(turn.response_payload)

    assert restored.answer == response.answer

    sources = get_sources(case)

    assert len(sources) == 1

    source = sources[0]
    citation = response.citations[0]

    assert source.workspace_id == case.source.workspace_id
    assert source.document_id == citation.document_id
    assert source.citation_id == citation.citation_id
    assert source.page_number == citation.page_number
    assert source.chunk_index == citation.chunk_index
    assert source.start_char == citation.start_char
    assert source.end_char == citation.end_char


def test_abstention_persisted(completion_case):
    case = completion_case

    response = GenerationResponse(
        status="insufficient_evidence",
        claims=(),
        citations=(),
    )

    complete(case, response)

    turn = get_turn(case)

    assert turn.status == "insufficient_evidence"
    assert turn.completed_at is not None
    assert turn.response_payload["claims"] == []
    assert turn.response_payload["citations"] == []
    assert turn.lease_token is None
    assert turn.lease_expires_at is None
    assert get_sources(case) == []


def test_multiple_sources_persisted(completion_case):
    case = completion_case

    citations = (
        make_citation(case.source),
        make_citation(
            case.source,
            citation_id="S2",
            page_number=2,
            chunk_index=2,
        ),
    )

    response = GenerationResponse(
        status="answered",
        claims=(
            AnswerClaim(
                text=QUOTE,
                evidence=tuple(
                    EvidenceReference(
                        citation_id=citation.citation_id,
                        quote=QUOTE,
                    )
                    for citation in citations
                ),
            ),
        ),
        citations=citations,
    )

    complete(case, response)

    assert get_turn(case).status == "answered"

    assert [source.citation_id for source in get_sources(case)] == ["S1", "S2"]


def test_fabricated_quote_rejected(completion_case):
    case = completion_case

    response = make_response(
        case.source,
        quote="Fabricated evidence.",
    )

    with pytest.raises(ConversationSourceUnavailable):
        complete(case, response)

    assert_processing(case)


def test_invalid_response_type(completion_case):
    case = completion_case

    with pytest.raises(
        ValueError,
        match="^INVALID_GENERATION_RESPONSE$",
    ):
        complete(case, None)

    assert_processing(case)


def test_bypassed_schema_validation_rejected(
    completion_case,
):
    case = completion_case

    response = make_response(case.source).model_copy(update={"citations": ()})

    with pytest.raises(
        ValueError,
        match="^INVALID_GENERATION_RESPONSE$",
    ):
        complete(case, response)

    assert_processing(case)


def test_oversized_response_rejected(completion_case):
    case = completion_case

    citations = tuple(
        make_citation(
            case.source,
            citation_id=f"S{index}",
        )
        for index in range(1, 21)
    )

    evidence = tuple(
        EvidenceReference(
            citation_id=citation.citation_id,
            quote="অ" * 1200,
        )
        for citation in citations
    )

    response = GenerationResponse(
        status="answered",
        claims=tuple(
            AnswerClaim(
                text=f"Claim {index}",
                evidence=evidence,
            )
            for index in range(1, 7)
        ),
        citations=citations,
    )

    with pytest.raises(
        ValueError,
        match="^GENERATION_RESPONSE_TOO_LARGE$",
    ):
        complete(case, response)

    assert_processing(case)


def test_wrong_lease_token(completion_case):
    case = completion_case

    with pytest.raises(HTTPException) as exc:
        complete(
            case,
            make_response(case.source),
            lease_token=uuid4(),
        )

    assert exc.value.status_code == 409
    assert_processing(case)


def test_unknown_turn(completion_case):
    case = completion_case

    with pytest.raises(HTTPException) as exc:
        complete(
            case,
            make_response(case.source),
            turn_id=uuid4(),
        )

    assert exc.value.status_code == 404
    assert_processing(case)


def test_expired_lease(completion_case):
    case = completion_case

    expire_lease(
        case.reservation_case,
        case.reservation,
    )

    with pytest.raises(HTTPException) as exc:
        complete(
            case,
            make_response(case.source),
        )

    assert exc.value.status_code == 409
    assert_processing(case)


def test_duplicate_completion_rejected(completion_case):
    case = completion_case
    response = make_response(case.source)

    complete(case, response)

    before = get_turn(case)

    with pytest.raises(HTTPException) as exc:
        complete(case, response)

    assert exc.value.status_code == 409

    after = get_turn(case)

    assert after.completed_at == before.completed_at
    assert after.response_payload == before.response_payload
    assert len(get_sources(case)) == 1


def test_peer_cannot_complete_private_turn(
    completion_case,
):
    case = completion_case

    with pytest.raises(HTTPException) as exc:
        complete(
            case,
            make_response(case.source),
            identity=case.reservation_case.auth.peer,
        )

    assert exc.value.status_code == 404
    assert_processing(case)


def test_revoked_membership_rejected(completion_case):
    case = completion_case

    with case.source.factory.begin() as session:
        session.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == case.source.workspace_id,
                WorkspaceMember.user_id == case.reservation_case.auth.owner_id,
            )
        )

    with pytest.raises(HTTPException) as exc:
        complete(
            case,
            make_response(case.source),
        )

    assert exc.value.status_code in {403, 404}
    assert_processing(case)


def test_original_document_filter_enforced(
    reservation_case,
    source_case,
):
    with source_case.factory.begin() as session:
        other = create_document(
            session,
            workspace_id=source_case.workspace_id,
        )
        other_id = other.id

    try:
        reservation = reserve(
            reservation_case,
            make_request(document_ids=[other_id]),
        )

        case = SimpleNamespace(
            reservation_case=reservation_case,
            source=source_case,
            reservation=reservation,
            service=ConversationCompletionService(source_case.factory),
        )

        with pytest.raises(ConversationSourceUnavailable):
            complete(
                case,
                make_response(source_case),
            )

        assert_processing(case)

    finally:
        with source_case.factory.begin() as session:
            session.execute(delete(Document).where(Document.id == other_id))


def test_transaction_rollback(completion_case):
    case = completion_case

    with pytest.raises(RuntimeError, match="rollback"):
        with case.source.factory.begin() as session:
            complete_in_transaction(
                session,
                case,
                make_response(case.source),
            )

            raise RuntimeError("rollback")

    assert_processing(case)


def test_registry_insert_failure_rolls_back_answer(
    completion_case,
):
    case = completion_case

    def corrupt_registry(session, *_):
        for record in session.new:
            if isinstance(
                record,
                ConversationTurnSource,
            ):
                record.citation_id = "S99"

    with pytest.raises(IntegrityError):
        with case.source.factory.begin() as session:
            event.listen(
                session,
                "before_flush",
                corrupt_registry,
            )

            complete_in_transaction(
                session,
                case,
                make_response(case.source),
            )

    assert_processing(case)


def test_stale_worker_cannot_complete_new_turn(
    completion_case,
):
    case = completion_case

    expire_lease(
        case.reservation_case,
        case.reservation,
    )

    replacement = reserve(
        case.reservation_case,
        make_request(),
    )

    with pytest.raises(HTTPException) as exc:
        complete(
            case,
            make_response(case.source),
            turn_id=replacement.turn_id,
        )

    assert exc.value.status_code == 409

    turn = read_turn(
        case.reservation_case,
        replacement.turn_id,
    )

    assert turn.status == "processing"
    assert turn.lease_token == replacement.lease_token
    assert turn.response_payload is None
