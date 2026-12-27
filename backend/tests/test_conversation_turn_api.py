from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from test_conversation_auth import auth_case as auth_case
from test_conversation_schema import worker_factory as worker_factory

from app.core.config import Settings
from app.main import create_app
from app.schemas.conversation import ConversationTurnRequest
from app.schemas.generation import GenerationResponse
from app.services.conversation_reservation import (
    ConversationReservationService,
)

HEADERS = {"Authorization": "Bearer owner"}


@pytest.fixture
def api_case(auth_case):
    verifier = MagicMock()

    verifier.verify.side_effect = {
        "owner": auth_case.owner,
        "peer": auth_case.peer,
        "outsider": auth_case.outsider,
    }.__getitem__

    runtime = MagicMock()
    runtime.answer_authorized.return_value = GenerationResponse(
        status="insufficient_evidence",
        claims=(),
        citations=(),
    )

    application = create_app(
        Settings(
            environment="testing",
            cors_origins=["http://localhost:5173"],
            _env_file=None,
        ),
        database_engine=MagicMock(spec=Engine),
        auth_verifier=verifier,
    )

    with TestClient(
        application,
        raise_server_exceptions=False,
    ) as client:
        application.state.session_factory = auth_case.factory
        application.state.generation_runtime = runtime

        base = f"/api/v1/workspaces/{auth_case.workspace_id}/conversations"

        created = client.post(
            base,
            headers=HEADERS,
            json={"title": "Conversation API test"},
        )

        assert_safe(created, 201)

        conversation_id = created.json()["id"]

        yield SimpleNamespace(
            client=client,
            application=application,
            runtime=runtime,
            auth=auth_case,
            conversation_id=conversation_id,
            base=f"{base}/{conversation_id}/turns",
        )


def assert_safe(response, status):
    assert response.status_code == status, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Request-ID"]
    assert "private provider details" not in response.text


def payload(**overrides):
    values = {
        "client_request_id": str(uuid4()),
        "query": "Explain machine learning",
        "answer_language": "en",
    }

    values.update(overrides)
    return values


def submit(case, body, headers=HEADERS):
    return case.client.post(
        case.base,
        headers=headers,
        json=body,
    )


def test_submit_and_replay(api_case):
    case = api_case
    body = payload()

    first = submit(case, body)
    assert_safe(first, 200)

    result = first.json()

    assert result["status"] == "insufficient_evidence"
    assert result["sequence_number"] == 1

    replay = submit(case, body)
    assert_safe(replay, 200)
    assert replay.json() == result

    read = case.client.get(
        f"{case.base}/{result['id']}",
        headers=HEADERS,
    )
    assert_safe(read, 200)
    assert read.json() == result

    listing = case.client.get(
        case.base,
        headers=HEADERS,
    )
    assert_safe(listing, 200)
    assert listing.json()["items"] == [result]

    assert case.runtime.answer_authorized.call_count == 1


def test_peer_access_denied(api_case):
    response = submit(
        api_case,
        payload(),
        headers={"Authorization": "Bearer peer"},
    )

    assert_safe(response, 404)
    api_case.runtime.answer_authorized.assert_not_called()


def test_missing_authentication(api_case):
    response = submit(api_case, payload(), headers={})

    assert_safe(response, 401)
    api_case.runtime.answer_authorized.assert_not_called()


def test_changed_idempotent_payload(api_case):
    body = payload()

    assert_safe(submit(api_case, body), 200)

    changed = {
        **body,
        "query": "Different question",
    }

    response = submit(api_case, changed)

    assert_safe(response, 409)
    assert api_case.runtime.answer_authorized.call_count == 1


def test_processing_replay(api_case):
    from uuid import UUID

    case = api_case
    body = payload()

    reservation = ConversationReservationService(case.auth.factory).reserve(
        case.auth.owner,
        case.auth.workspace_id,
        UUID(case.conversation_id),
        ConversationTurnRequest.model_validate(body),
    )

    assert reservation.acquired

    response = submit(case, body)

    assert_safe(response, 202)
    assert response.json()["status"] == "processing"
    assert response.headers["Retry-After"] == "1"
    case.runtime.answer_authorized.assert_not_called()


def test_generation_disabled(api_case):
    case = api_case

    # Complete an earlier turn so we verify replays still work while disabled.
    completed_body = payload()
    completed = submit(case, completed_body)
    assert_safe(completed, 200)

    case.application.state.generation_runtime = None
    body = payload()

    response = submit(case, body)

    assert_safe(response, 503)
    case.runtime.answer_authorized.assert_called_once()

    # Replay of previously completed turn still succeeds while disabled.
    replay = submit(case, completed_body)
    assert_safe(replay, 200)
    assert replay.json() == completed.json()

    # Re-enabling generation lets the exact same client_request_id succeed.
    case.application.state.generation_runtime = case.runtime
    retried = submit(case, body)
    assert_safe(retried, 200)
    assert retried.json()["status"] == "insufficient_evidence"
    assert case.runtime.answer_authorized.call_count == 2


def test_shared_capacity(api_case):
    case = api_case

    slots = case.application.state.generation_slots
    assert slots.acquire(blocking=False)

    body = payload()

    try:
        response = submit(case, body)

        assert_safe(response, 503)
        assert response.headers["Retry-After"] == "1"

        case.runtime.answer_authorized.assert_not_called()

    finally:
        slots.release()

    # Exact same client_request_id succeeds once capacity frees up.
    retry = submit(case, body)

    assert_safe(retry, 200)
    assert retry.json()["status"] == "insufficient_evidence"
    assert case.runtime.answer_authorized.call_count == 1


def test_timeout_releases_capacity(api_case):
    case = api_case

    case.runtime.answer_authorized.side_effect = TimeoutError(
        "private provider details"
    )

    result = submit(case, payload())

    assert_safe(result, 200)
    assert result.json()["status"] == "failed"
    assert result.json()["error_code"] == "GENERATION_TIMEOUT"

    case.runtime.answer_authorized.side_effect = None

    retry = submit(case, payload())

    assert_safe(retry, 200)
    assert retry.json()["status"] == "insufficient_evidence"
