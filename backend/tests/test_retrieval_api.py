from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.api.v1 import retrieval
from app.core.config import Settings
from app.embeddings.profile import EMBEDDING_PROFILE
from app.main import create_app
from app.retrieval.citations import build_retrieval_response
from app.retrieval.context import ContextSelection
from app.retrieval.hybrid import (
    ContextSearchResult,
    HybridRetriever,
    HybridSearchResult,
)
from app.retrieval.query import (
    InvalidRetrievalQuery,
    RetrievalUnavailableError,
)
from app.schemas.retrieval import RetrievalRequest
from app.schemas.retrieval_response import RetrievalResponse
from app.security.exceptions import (
    IdentityProviderUnavailable,
    InsufficientScope,
    InvalidAccessToken,
)
from app.security.jwt import AuthenticatedIdentity, JWTVerifier

WORKSPACE_ID = uuid4()
DOCUMENT_ID = uuid4()

URL = f"/api/v1/workspaces/{WORKSPACE_ID}/retrieval/search"

HEADERS = {"Authorization": "Bearer test-token"}

PRIVATE = "PRIVATE_RETRIEVAL_DATA_12345"


@pytest.fixture
def verifier():
    mock = MagicMock(spec=JWTVerifier)

    mock.verify.return_value = AuthenticatedIdentity(
        issuer="https://identity.example/",
        subject="retrieval-api-test-user",
    )

    return mock


@pytest.fixture
def empty_result():
    return ContextSearchResult(
        retrieval=HybridSearchResult(
            profile_id=EMBEDDING_PROFILE.profile_id,
            dense_candidate_count=0,
            sparse_candidate_count=0,
            hits=(),
        ),
        context=ContextSelection(
            passages=(),
            total_tokens=0,
            token_budget=2048,
        ),
    )


@pytest.fixture
def service(empty_result):
    mock = MagicMock(spec=HybridRetriever)

    mock.search_authorized_with_context.return_value = empty_result

    return mock


@pytest.fixture
def client(verifier, service):
    application = create_app(
        Settings(
            environment="testing",
            _env_file=None,
        ),
        database_engine=MagicMock(spec=Engine),
        auth_verifier=verifier,
    )

    with TestClient(
        application,
        raise_server_exceptions=False,
    ) as test_client:
        application.state.retrieval_service = service

        yield test_client


def assert_safe_response(response, status_code):
    assert response.status_code == status_code
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Request-ID"]
    assert PRIVATE not in response.text


def test_authorized_retrieval(
    client,
    verifier,
    service,
    empty_result,
):
    payload = {
        "query": "machine learning",
        "top_k": 3,
        "document_ids": [str(DOCUMENT_ID)],
    }

    response = client.post(
        URL,
        json=payload,
        headers=HEADERS,
    )

    assert_safe_response(response, 200)

    service.search_authorized_with_context.assert_called_once_with(
        verifier.verify.return_value,
        WORKSPACE_ID,
        RetrievalRequest(
            query="machine learning",
            top_k=3,
            document_ids=(DOCUMENT_ID,),
        ),
    )

    parsed = RetrievalResponse.model_validate_json(response.content)

    assert parsed == build_retrieval_response(empty_result)
    assert parsed.passages == ()


def test_missing_token(client, verifier, service):
    response = client.post(
        URL,
        json={"query": "machine"},
    )

    assert_safe_response(response, 401)

    assert response.headers["WWW-Authenticate"] == "Bearer"

    verifier.verify.assert_not_called()
    service.search_authorized_with_context.assert_not_called()


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (InvalidAccessToken(), 401),
        (InsufficientScope(), 403),
        (IdentityProviderUnavailable(), 503),
    ],
)
def test_authentication_failure(
    client,
    verifier,
    service,
    error,
    status,
):
    verifier.verify.side_effect = error

    response = client.post(
        URL,
        json={"query": "machine"},
        headers=HEADERS,
    )

    assert_safe_response(response, status)

    service.search_authorized_with_context.assert_not_called()


def test_authentication_not_configured():
    application = create_app(
        Settings(
            environment="testing",
            _env_file=None,
        ),
        database_engine=MagicMock(spec=Engine),
    )

    with TestClient(application) as client:
        response = client.post(
            URL,
            json={"query": "machine"},
            headers=HEADERS,
        )

    assert_safe_response(response, 503)


def test_retrieval_disabled(verifier):
    application = create_app(
        Settings(
            environment="testing",
            _env_file=None,
        ),
        database_engine=MagicMock(spec=Engine),
        auth_verifier=verifier,
    )

    with TestClient(application) as client:
        response = client.post(
            URL,
            json={"query": "machine"},
            headers=HEADERS,
        )

    assert_safe_response(response, 503)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": ""},
        {"query": "   "},
        {"query": 123},
        {"query": PRIVATE * 1000},
        {"query": "machine", "top_k": 0},
        {"query": "machine", "top_k": 21},
        {"query": "machine", "top_k": True},
        {"query": "machine", "document_ids": []},
        {
            "query": "machine",
            "document_ids": [PRIVATE],
        },
        {
            "query": "machine",
            "document_ids": [
                str(DOCUMENT_ID),
                str(DOCUMENT_ID),
            ],
        },
        {
            "query": "machine",
            "identity": PRIVATE,
        },
        {
            "query": "machine",
            "workspace_id": str(uuid4()),
        },
    ],
)
def test_invalid_request(client, service, payload):
    response = client.post(
        URL,
        headers=HEADERS,
        json=payload,
    )

    assert_safe_response(response, 422)

    assert response.json() == {"detail": "Invalid retrieval request."}

    service.search_authorized_with_context.assert_not_called()


def test_invalid_json(client, service):
    response = client.post(
        URL,
        headers={
            **HEADERS,
            "Content-Type": "application/json",
        },
        content='{"query": "' + PRIVATE,
    )

    assert_safe_response(response, 422)

    service.search_authorized_with_context.assert_not_called()


def test_invalid_workspace_id(client, service):
    response = client.post(
        f"/api/v1/workspaces/{PRIVATE}/retrieval/search",
        json={"query": "machine"},
        headers=HEADERS,
    )

    assert_safe_response(response, 422)

    service.search_authorized_with_context.assert_not_called()


@pytest.mark.parametrize("status", [403, 404])
def test_workspace_access_denied(client, service, status):
    service.search_authorized_with_context.side_effect = HTTPException(
        status_code=status,
        detail=PRIVATE,
    )

    response = client.post(
        URL,
        json={"query": "machine"},
        headers=HEADERS,
    )

    assert_safe_response(response, status)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (InvalidRetrievalQuery(PRIVATE), 422),
        (RetrievalUnavailableError(PRIVATE), 503),
        (RuntimeError(PRIVATE), 500),
    ],
)
def test_service_failure_and_slot_release(
    client,
    service,
    error,
    status,
):
    service.search_authorized_with_context.side_effect = error

    response = client.post(
        URL,
        json={"query": "machine"},
        headers=HEADERS,
    )

    assert_safe_response(response, status)

    service.search_authorized_with_context.side_effect = None

    retry = client.post(
        URL,
        json={"query": "machine"},
        headers=HEADERS,
    )

    assert_safe_response(retry, 200)


def test_capacity_limit(client, service):
    slots = client.app.state.retrieval_slots

    assert slots.acquire(blocking=False)

    try:
        response = client.post(
            URL,
            json={"query": "machine"},
            headers=HEADERS,
        )

        assert_safe_response(response, 503)
        assert response.headers["Retry-After"] == "1"

        service.search_authorized_with_context.assert_not_called()

    finally:
        slots.release()

    response = client.post(
        URL,
        json={"query": "machine"},
        headers=HEADERS,
    )

    assert_safe_response(response, 200)


def test_response_validation_failure(
    client,
    monkeypatch,
):
    def invalid_response(_result):
        return RetrievalRequest(query="")

    monkeypatch.setattr(
        retrieval,
        "build_retrieval_response",
        invalid_response,
    )

    response = client.post(
        URL,
        json={"query": "machine"},
        headers=HEADERS,
    )

    assert_safe_response(response, 503)


def test_openapi_security_contract(client):
    response = client.get("/openapi.json")

    assert response.status_code == 200

    path = "/api/v1/workspaces/{workspace_id}/retrieval/search"

    operation = response.json()["paths"][path]["post"]

    assert operation["requestBody"]["required"]

    assert {
        "200",
        "401",
        "403",
        "404",
        "422",
        "503",
    }.issubset(operation["responses"])

    assert operation["security"]
