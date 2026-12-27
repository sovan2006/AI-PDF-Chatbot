from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.core.config import Settings
from app.generation.engine import (
    GenerationUnavailableError,
    InvalidGenerationPrompt,
)
from app.generation.runtime import GenerationRuntime
from app.generation.settings import GenerationSettings
from app.main import create_app
from app.retrieval.query import (
    InvalidRetrievalQuery,
    RetrievalUnavailableError,
)
from app.retrieval.settings import RetrievalSettings
from app.schemas.generation import (
    GenerationRequest,
    GenerationResponse,
)
from app.security.exceptions import (
    IdentityProviderUnavailable,
    InsufficientScope,
    InvalidAccessToken,
)
from app.security.jwt import (
    AuthenticatedIdentity,
    JWTVerifier,
)

WORKSPACE_ID = uuid4()

URL = f"/api/v1/workspaces/{WORKSPACE_ID}/generation/answer"

HEADERS = {"Authorization": "Bearer test-token"}

PRIVATE = "PRIVATE_GENERATION_DATA_12345"


@pytest.fixture
def verifier():
    mock = MagicMock(spec=JWTVerifier)

    mock.verify.return_value = AuthenticatedIdentity(
        issuer="https://identity.example/",
        subject="generation-test-user",
    )

    return mock


@pytest.fixture
def service():
    mock = MagicMock(spec=GenerationRuntime)

    mock.answer_authorized.return_value = GenerationResponse(
        status="insufficient_evidence",
        claims=(),
        citations=(),
    )

    return mock


@pytest.fixture
def client(verifier, service):
    app = create_app(
        Settings(
            environment="testing",
            _env_file=None,
        ),
        database_engine=MagicMock(spec=Engine),
        auth_verifier=verifier,
    )

    with TestClient(
        app,
        raise_server_exceptions=False,
    ) as test_client:
        app.state.generation_runtime = service

        yield test_client


def assert_safe_response(response, status):
    assert response.status_code == status

    assert response.headers["Cache-Control"] == "no-store"

    assert response.headers["X-Request-ID"]

    assert PRIVATE not in response.text


def test_authorized_generation(
    client,
    verifier,
    service,
):
    response = client.post(
        URL,
        headers=HEADERS,
        json={
            "query": "Explain machine learning",
            "answer_language": "en",
        },
    )

    assert_safe_response(response, 200)

    service.answer_authorized.assert_called_once_with(
        verifier.verify.return_value,
        WORKSPACE_ID,
        GenerationRequest(
            query="Explain machine learning",
            answer_language="en",
        ),
    )

    assert response.json() == {
        "status": "insufficient_evidence",
        "claims": [],
        "citations": [],
        "answer": None,
    }


def test_missing_token(client, service):
    response = client.post(
        URL,
        json={"query": "machine learning"},
    )

    assert_safe_response(response, 401)

    assert response.headers["WWW-Authenticate"] == "Bearer"

    service.answer_authorized.assert_not_called()


@pytest.mark.parametrize(
    "error,status",
    [
        (InvalidAccessToken(PRIVATE), 401),
        (InsufficientScope(PRIVATE), 403),
        (IdentityProviderUnavailable(PRIVATE), 503),
    ],
)
def test_invalid_identity(
    client,
    verifier,
    service,
    error,
    status,
):
    verifier.verify.side_effect = error

    response = client.post(
        URL,
        headers=HEADERS,
        json={"query": "machine learning"},
    )

    assert_safe_response(response, status)

    service.answer_authorized.assert_not_called()


def test_generation_disabled(client):
    client.app.state.generation_runtime = None

    response = client.post(
        URL,
        headers=HEADERS,
        json={"query": "machine learning"},
    )

    assert_safe_response(response, 503)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": ""},
        {"query": "   "},
        {"query": 123},
        {"query": "machine", "answer_language": "invalid"},
        {"query": "machine", "top_k": 0},
        {"query": "machine", "top_k": 21},
        {"query": "machine", "top_k": True},
        {"query": "machine", "document_ids": ["invalid"]},
        {"query": "machine", "unknown_field": PRIVATE},
    ],
)
def test_invalid_request(client, service, payload):
    response = client.post(
        URL,
        headers=HEADERS,
        json=payload,
    )

    assert_safe_response(response, 422)

    service.answer_authorized.assert_not_called()


def test_oversized_body(client, service):
    response = client.post(
        URL,
        headers={
            **HEADERS,
            "Content-Type": "application/json",
        },
        content=b"x" * 1_000_000,
    )

    assert_safe_response(response, 413)

    service.answer_authorized.assert_not_called()


@pytest.mark.parametrize(
    "error,status",
    [
        (InvalidGenerationPrompt(PRIVATE), 422),
        (InvalidRetrievalQuery(PRIVATE), 422),
        (GenerationUnavailableError(PRIVATE), 503),
        (RetrievalUnavailableError(PRIVATE), 503),
        (HTTPException(status_code=403, detail=PRIVATE), 403),
        (HTTPException(status_code=404, detail=PRIVATE), 404),
        (RuntimeError(PRIVATE), 500),
    ],
)
def test_service_failure_and_capacity_release(
    client,
    service,
    error,
    status,
):
    service.answer_authorized.side_effect = error

    response = client.post(
        URL,
        headers=HEADERS,
        json={"query": "machine learning"},
    )

    assert_safe_response(response, status)

    service.answer_authorized.side_effect = None

    response = client.post(
        URL,
        headers=HEADERS,
        json={"query": "machine learning"},
    )

    assert_safe_response(response, 200)


def test_shared_capacity_limit(client, service):
    slots = client.app.state.generation_slots

    assert slots.acquire(blocking=False)

    try:
        response = client.post(
            URL,
            headers=HEADERS,
            json={"query": "machine learning"},
        )

        assert_safe_response(response, 503)

        assert response.headers["Retry-After"] == "1"

        service.answer_authorized.assert_not_called()

        # Separate retrieval slot remains available during generation saturation.
        assert client.app.state.retrieval_slots.acquire(blocking=False)
        client.app.state.retrieval_slots.release()

    finally:
        slots.release()


def test_runtime_capacity_limit(client, service):
    service.answer_authorized.side_effect = GenerationUnavailableError(
        "GENERATION_CAPACITY_EXCEEDED"
    )

    response = client.post(
        URL,
        headers=HEADERS,
        json={"query": "machine learning"},
    )

    assert_safe_response(response, 503)

    assert response.headers["Retry-After"] == "1"


def test_invalid_response(client, service):
    service.answer_authorized.return_value = {
        "private": PRIVATE,
    }

    response = client.post(
        URL,
        headers=HEADERS,
        json={"query": "machine learning"},
    )

    assert_safe_response(response, 500)


@pytest.mark.parametrize(
    "generation_enabled,retrieval_enabled,expected",
    [
        (False, False, False),
        (False, True, False),
        (True, False, False),
        (True, True, True),
    ],
)
def test_application_runtime_configuration(
    generation_enabled,
    retrieval_enabled,
    expected,
):
    application = create_app(
        Settings(
            environment="testing",
            _env_file=None,
        ),
        database_engine=MagicMock(spec=Engine),
        generation_settings=GenerationSettings(
            _env_file=None,
            enabled=generation_enabled,
            max_output_tokens=512,
        ),
        retrieval_settings=RetrievalSettings(
            _env_file=None,
            enabled=retrieval_enabled,
        ),
    )

    with TestClient(application):
        runtime = application.state.generation_runtime

        assert isinstance(runtime, GenerationRuntime) is expected


def test_openapi_contract(client):
    schema = client.app.openapi()

    path = "/api/v1/workspaces/{workspace_id}/generation/answer"

    operation = schema["paths"][path]["post"]

    assert operation["security"]

    assert {
        "200",
        "401",
        "403",
        "404",
        "422",
        "503",
    }.issubset(operation["responses"])
