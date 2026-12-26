import os
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from test_conversation_auth import auth_case as auth_case
from test_conversation_reservation import (
    make_request,
    reserve,
)
from test_conversation_reservation import reservation_case as reservation_case
from test_conversation_schema import worker_factory as worker_factory
from test_conversation_sources import make_response
from test_conversation_sources import source_case as source_case

from app.db.models.conversation import Conversation
from app.db.models.conversation_turn import ConversationTurn
from app.db.models.document import Document
from app.db.models.workspace import Workspace
from app.db.models.workspace_member import WorkspaceMember
from app.generation.engine import (
    GenerationUnavailableError,
    InvalidGenerationOutput,
)
from app.retrieval.query import RetrievalUnavailableError
from app.schemas.generation import GenerationResponse
from app.services.conversation_answer import ConversationAnswerService
from app.services.conversation_heartbeat import ConversationLeaseLost

pytestmark = pytest.mark.skipif(
    os.environ.get("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="PostgreSQL integration tests disabled",
)


class FakeRuntime:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def answer_authorized(
        self,
        identity,
        workspace_id,
        request,
    ):
        self.calls.append((identity, workspace_id, request))

        if isinstance(self.result, Exception):
            raise self.result

        if callable(self.result):
            return self.result()

        return self.result


def submit(case, runtime, request, *, service=None):
    auth = case.auth

    if service is None:
        service = ConversationAnswerService(
            auth.factory,
            runtime,
        )

    return service.submit(
        auth.owner,
        auth.workspace_id,
        case.conversation_id,
        request,
    )


def test_answer_persisted_without_inference_transaction(
    reservation_case,
    source_case,
):
    case = reservation_case
    auth = case.auth

    request = make_request(
        document_ids=(source_case.document_id,),
        answer_language="en",
        top_k=3,
    )

    def generate():
        # An independent transaction must be able to lock the
        # workspace and conversation during generation.
        with auth.factory.begin() as session:
            assert (
                session.scalar(
                    select(Workspace.id)
                    .where(Workspace.id == auth.workspace_id)
                    .with_for_update(nowait=True)
                )
                == auth.workspace_id
            )

            assert (
                session.scalar(
                    select(Conversation.id)
                    .where(
                        Conversation.id == case.conversation_id,
                    )
                    .with_for_update(nowait=True)
                )
                == case.conversation_id
            )

        return make_response(source_case)

    runtime = FakeRuntime(generate)

    result = submit(case, runtime, request)

    assert result.status == "answered"
    assert result.response is not None
    assert result.response.claims
    assert result.response.citations
    assert len(runtime.calls) == 1

    assert runtime.calls[0][2] == (request.to_generation_request())

    payload = result.model_dump()

    assert "lease_token" not in payload
    assert "request_fingerprint" not in payload

    with auth.factory.begin() as session:
        turn = session.get(
            ConversationTurn,
            result.id,
        )

        assert turn.status == "answered"
        assert turn.response_payload is not None
        assert turn.lease_token is None


def test_completed_request_is_replayed(
    reservation_case,
    source_case,
):
    case = reservation_case

    runtime = FakeRuntime(
        make_response(source_case),
    )

    request = make_request()

    first = submit(case, runtime, request)
    second = submit(case, runtime, request)

    assert first == second
    assert first.status == "answered"
    assert len(runtime.calls) == 1


def test_processing_request_is_replayed(
    reservation_case,
):
    case = reservation_case

    request = make_request()
    reservation = reserve(case, request)

    runtime = FakeRuntime(None)

    result = submit(case, runtime, request)

    assert result.id == reservation.turn_id
    assert result.status == "processing"
    assert not runtime.calls


def test_changed_payload_conflicts(reservation_case):
    case = reservation_case

    request = make_request()
    reserve(case, request)

    changed = request.model_copy(
        update={"query": "Different question"},
    )

    runtime = FakeRuntime(None)

    with pytest.raises(HTTPException) as error:
        submit(case, runtime, changed)

    assert error.value.status_code == 409
    assert not runtime.calls


def test_other_active_request_conflicts(
    reservation_case,
):
    case = reservation_case

    reserve(case, make_request())

    runtime = FakeRuntime(None)

    with pytest.raises(HTTPException) as error:
        submit(case, runtime, make_request())

    assert error.value.status_code == 409
    assert not runtime.calls


def test_abstention_persisted(reservation_case):
    runtime = FakeRuntime(
        GenerationResponse(
            status="insufficient_evidence",
            claims=(),
            citations=(),
        )
    )

    result = submit(
        reservation_case,
        runtime,
        make_request(),
    )

    assert result.status == "insufficient_evidence"
    assert result.response is not None
    assert result.response.answer is None


def test_invalid_request_type(reservation_case):
    runtime = FakeRuntime(None)

    with pytest.raises(
        ValueError,
        match="INVALID_CONVERSATION_TURN_REQUEST",
    ):
        submit(
            reservation_case,
            runtime,
            None,
        )

    assert not runtime.calls


@pytest.mark.parametrize(
    "exception,expected_code",
    [
        (
            TimeoutError("private timeout details"),
            "GENERATION_TIMEOUT",
        ),
        (
            GenerationUnavailableError(
                "GENERATION_REQUEST_TIMEOUT",
            ),
            "GENERATION_TIMEOUT",
        ),
        (
            GenerationUnavailableError(
                "GENERATION_TIMEOUT",
            ),
            "GENERATION_TIMEOUT",
        ),
        (
            GenerationUnavailableError(
                "GENERATION_DISABLED",
            ),
            "GENERATION_UNAVAILABLE",
        ),
        (
            GenerationUnavailableError(
                "GENERATION_CAPACITY_EXCEEDED",
            ),
            "GENERATION_UNAVAILABLE",
        ),
        (
            RetrievalUnavailableError(
                "private retrieval details",
            ),
            "GENERATION_UNAVAILABLE",
        ),
        (
            InvalidGenerationOutput(
                "private model output",
            ),
            "GENERATION_FAILED",
        ),
        (
            RuntimeError("private internal details"),
            "GENERATION_FAILED",
        ),
        (
            HTTPException(
                status_code=503,
                detail="private upstream details",
            ),
            "GENERATION_UNAVAILABLE",
        ),
    ],
)
def test_generation_failure_persisted(
    reservation_case,
    exception,
    expected_code,
):
    case = reservation_case
    runtime = FakeRuntime(exception)
    request = make_request()

    result = submit(case, runtime, request)

    assert result.status == "failed"
    assert result.error_code == expected_code
    assert result.response is None
    assert result.completed_at is not None

    replay = submit(case, runtime, request)

    assert replay == result
    assert len(runtime.calls) == 1


def test_invalid_runtime_output(reservation_case):
    result = submit(
        reservation_case,
        FakeRuntime({"invalid": "response"}),
        make_request(),
    )

    assert result.status == "failed"
    assert result.error_code == "GENERATION_FAILED"
    assert result.response is None


def test_source_removed_during_generation(
    reservation_case,
    source_case,
):
    response = make_response(source_case)

    def generate():
        with source_case.factory.begin() as session:
            session.execute(
                delete(Document).where(
                    Document.id == source_case.document_id,
                    Document.workspace_id == source_case.workspace_id,
                )
            )

        return response

    result = submit(
        reservation_case,
        FakeRuntime(generate),
        make_request(),
    )

    assert result.status == "failed"
    assert result.error_code == "SOURCE_UNAVAILABLE"
    assert result.response is None


def test_membership_revoked_during_generation(
    reservation_case,
    source_case,
):
    case = reservation_case
    auth = case.auth

    response = make_response(source_case)

    def generate():
        with auth.factory.begin() as session:
            session.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == auth.workspace_id,
                    WorkspaceMember.user_id == auth.owner_id,
                )
            )

        return response

    with pytest.raises(HTTPException) as error:
        submit(
            case,
            FakeRuntime(generate),
            make_request(),
        )

    assert error.value.status_code in (403, 404)

    with auth.factory.begin() as session:
        turn = session.scalar(
            select(ConversationTurn).where(
                ConversationTurn.workspace_id == auth.workspace_id,
                ConversationTurn.conversation_id == case.conversation_id,
            )
        )

        assert turn.response_payload is None
        assert turn.status == "processing"


def test_expired_lease_cannot_persist_answer(
    reservation_case,
    source_case,
):
    case = reservation_case
    auth = case.auth

    def generate():
        with auth.factory.begin() as session:
            turn = session.scalar(
                select(ConversationTurn).where(
                    ConversationTurn.workspace_id == auth.workspace_id,
                    ConversationTurn.conversation_id == case.conversation_id,
                )
            )

            turn.lease_expires_at = turn.created_at + timedelta(microseconds=1)

        return make_response(source_case)

    result = submit(
        case,
        FakeRuntime(generate),
        make_request(),
    )

    assert result.status == "failed"
    assert result.error_code == "TURN_LEASE_EXPIRED"
    assert result.response is None


def test_heartbeat_loss_discards_generated_output(
    reservation_case,
    source_case,
    monkeypatch,
):
    from app.services import conversation_answer

    class LostHeartbeat:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def ensure_active(self):
            raise ConversationLeaseLost()

    monkeypatch.setattr(
        conversation_answer,
        "create_conversation_heartbeat",
        lambda *args, **kwargs: LostHeartbeat(),
    )

    result = submit(
        reservation_case,
        FakeRuntime(make_response(source_case)),
        make_request(),
    )

    assert result.status == "failed"
    assert result.error_code == "GENERATION_UNAVAILABLE"
    assert result.response is None


def test_failure_persistence_error(
    reservation_case,
    monkeypatch,
):
    case = reservation_case

    runtime = FakeRuntime(
        RuntimeError("private runtime failure"),
    )

    service = ConversationAnswerService(
        case.auth.factory,
        runtime,
    )

    def unavailable(*args, **kwargs):
        raise HTTPException(
            status_code=503,
            detail="Conversation service unavailable.",
        )

    monkeypatch.setattr(
        service._leases,
        "fail",
        unavailable,
    )

    with pytest.raises(HTTPException) as error:
        submit(
            case,
            runtime,
            make_request(),
            service=service,
        )

    assert error.value.status_code == 503


def test_final_history_redaction_after_completion(
    reservation_case,
    source_case,
    monkeypatch,
):
    case = reservation_case

    runtime = FakeRuntime(
        make_response(source_case),
    )

    service = ConversationAnswerService(
        case.auth.factory,
        runtime,
    )

    original_complete = service._completion.complete

    def complete_then_delete(*args, **kwargs):
        original_complete(*args, **kwargs)

        with source_case.factory.begin() as session:
            session.execute(
                delete(Document).where(
                    Document.id == source_case.document_id,
                    Document.workspace_id == source_case.workspace_id,
                )
            )

    monkeypatch.setattr(
        service._completion,
        "complete",
        complete_then_delete,
    )

    result = submit(
        case,
        runtime,
        make_request(),
        service=service,
    )

    assert result.status == "redacted"
    assert result.error_code == "SOURCE_DELETED"
    assert result.response is None
