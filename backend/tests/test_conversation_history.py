import os
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, update
from test_conversation_auth import auth_case as auth_case
from test_conversation_completion import (
    complete,
    get_sources,
    get_turn,
)
from test_conversation_completion import completion_case as completion_case
from test_conversation_reservation import expire_lease
from test_conversation_reservation import reservation_case as reservation_case
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_sources import make_response
from test_conversation_sources import source_case as source_case

from app.db.models.conversation_turn import ConversationTurn
from app.db.models.conversation_turn_source import ConversationTurnSource
from app.db.models.document import Document
from app.db.models.workspace_member import WorkspaceMember
from app.schemas.generation import GenerationResponse
from app.services.conversation_history import ConversationHistoryService
from app.services.conversation_leases import ConversationLeaseService

pytestmark = pytest.mark.skipif(
    os.environ.get("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="PostgreSQL integration tests disabled",
)


def history(case, **overrides):
    reservation_case = case.reservation_case
    auth = reservation_case.auth

    service = ConversationHistoryService(auth.factory)

    arguments = {
        "identity": auth.owner,
        "workspace_id": auth.workspace_id,
        "conversation_id": reservation_case.conversation_id,
        "turn_id": case.reservation.turn_id,
    }

    arguments.update(overrides)

    return service.get(**arguments)


def test_processing_turn(completion_case):
    result = history(completion_case)

    assert result.status == "processing"
    assert result.response is None
    assert result.error_code is None

    payload = result.model_dump()

    assert "lease_token" not in payload
    assert "lease_expires_at" not in payload
    assert "request_fingerprint" not in payload
    assert "response_payload" not in payload


def test_answered_turn(completion_case):
    case = completion_case

    complete(case, make_response(case.source))

    result = history(case)

    assert result.status == "answered"
    assert result.response is not None
    assert result.response.claims
    assert result.response.citations
    assert result.response.answer
    assert result.response.citations[0].document_id == (case.source.document_id)


def test_abstention_turn(completion_case):
    case = completion_case

    complete(
        case,
        GenerationResponse(
            status="insufficient_evidence",
            claims=(),
            citations=(),
        ),
    )

    result = history(case)

    assert result.status == "insufficient_evidence"
    assert result.response is not None
    assert result.response.answer is None
    assert not result.response.citations


def test_failed_turn(completion_case):
    case = completion_case
    reservation_case = case.reservation_case
    auth = reservation_case.auth

    service = ConversationLeaseService(auth.factory)

    service.fail(
        auth.owner,
        auth.workspace_id,
        reservation_case.conversation_id,
        case.reservation.turn_id,
        case.reservation.lease_token,
        "GENERATION_FAILED",
    )

    result = history(case)

    assert result.status == "failed"
    assert result.error_code == "GENERATION_FAILED"
    assert result.response is None


def test_expired_turn_recovered(completion_case):
    case = completion_case

    expire_lease(
        case.reservation_case,
        case.reservation,
    )

    result = history(case)

    assert result.status == "failed"
    assert result.error_code == "TURN_LEASE_EXPIRED"
    assert result.completed_at is not None
    assert result.response is None
    assert get_turn(case).lease_token is None


def test_deleted_source_is_redacted(completion_case):
    case = completion_case

    complete(case, make_response(case.source))

    with case.source.factory.begin() as session:
        session.execute(
            delete(Document).where(
                Document.id == case.source.document_id,
                Document.workspace_id == case.source.workspace_id,
            )
        )

    result = history(case)

    assert result.status == "redacted"
    assert result.error_code == "SOURCE_DELETED"
    assert result.response is None
    assert not get_sources(case)


def test_missing_registry_is_permanently_redacted(
    completion_case,
):
    case = completion_case

    complete(case, make_response(case.source))

    with case.source.factory.begin() as session:
        session.execute(
            delete(ConversationTurnSource).where(
                ConversationTurnSource.turn_id == case.reservation.turn_id,
                ConversationTurnSource.workspace_id == case.source.workspace_id,
            )
        )

    result = history(case)

    assert result.status == "redacted"
    assert result.response is None
    assert result.error_code == "SOURCE_UNAVAILABLE"
    assert get_turn(case).response_payload is None
    assert history(case).status == "redacted"


def test_changed_source_is_permanently_redacted(
    completion_case,
):
    case = completion_case

    complete(case, make_response(case.source))

    with case.source.factory.begin() as session:
        session.execute(
            update(Document)
            .where(
                Document.id == case.source.document_id,
                Document.workspace_id == case.source.workspace_id,
            )
            .values(
                original_filename="modified-source.pdf",
            )
        )

    result = history(case)

    assert result.status == "redacted"
    assert result.response is None
    assert not get_sources(case)

    # Restoring the source must not restore a redacted answer.
    with case.source.factory.begin() as session:
        session.execute(
            update(Document)
            .where(
                Document.id == case.source.document_id,
                Document.workspace_id == case.source.workspace_id,
            )
            .values(
                original_filename=case.source.filename,
            )
        )

    result = history(case)

    assert result.status == "redacted"
    assert result.response is None


def test_invalid_stored_response(completion_case):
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
                }
            )
        )

    result = history(case)

    assert result.status == "redacted"
    assert result.response is None
    assert not get_sources(case)


def test_unknown_turn(completion_case):
    with pytest.raises(HTTPException) as error:
        history(
            completion_case,
            turn_id=uuid4(),
        )

    assert error.value.status_code == 404


def test_unknown_conversation(completion_case):
    with pytest.raises(HTTPException) as error:
        history(
            completion_case,
            conversation_id=uuid4(),
        )

    assert error.value.status_code == 404


def test_peer_cannot_read_private_history(completion_case):
    case = completion_case
    auth = case.reservation_case.auth

    complete(case, make_response(case.source))

    with pytest.raises(HTTPException) as error:
        history(case, identity=auth.peer)

    assert error.value.status_code == 404


def test_outsider_cannot_read_history(completion_case):
    case = completion_case

    with pytest.raises(HTTPException) as error:
        history(
            case,
            identity=case.reservation_case.auth.outsider,
        )

    assert error.value.status_code in (403, 404)


def test_revoked_membership_cannot_read_history(
    completion_case,
):
    case = completion_case
    auth = case.reservation_case.auth

    complete(case, make_response(case.source))

    with auth.factory.begin() as session:
        session.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == auth.workspace_id,
                WorkspaceMember.user_id == auth.owner_id,
            )
        )

    with pytest.raises(HTTPException) as error:
        history(case)

    assert error.value.status_code in (403, 404)


def test_stored_response_status_mismatch(completion_case):
    from app.services.conversation_history import (
        _validate_stored_response,
    )

    case = completion_case

    turn = get_turn(case)

    # Modify only the detached test object.
    turn.status = "answered"

    turn.response_payload = GenerationResponse(
        status="insufficient_evidence",
        claims=(),
        citations=(),
    ).model_dump(
        mode="json",
        exclude={"answer"},
    )

    with case.source.factory.begin() as session:
        result = _validate_stored_response(
            session,
            turn,
        )

    assert result is None


def test_invalid_history_projection_is_sanitized(
    completion_case,
):
    from app.services.conversation_history import (
        _project_turn,
    )

    case = completion_case

    turn = get_turn(case)

    # Invalid sequence number on a detached object only.
    turn.sequence_number = 0

    with pytest.raises(HTTPException) as error:
        _project_turn(turn, None)

    assert error.value.status_code == 503
    assert error.value.detail == ("Conversation history unavailable.")
