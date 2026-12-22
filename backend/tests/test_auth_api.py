from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.core.config import Settings
from app.main import create_app
from app.security.exceptions import (
    IdentityProviderUnavailable,
    InsufficientScope,
    InvalidAccessToken,
)
from app.security.jwt import AuthenticatedIdentity, JWTVerifier

URL = "/api/v1/auth/session"


@pytest.fixture
def verifier():
    mock = MagicMock(spec=JWTVerifier)

    mock.verify.return_value = AuthenticatedIdentity(
        issuer="https://identity.example/",
        subject="test-user",
    )

    return mock


@pytest.fixture
def client(verifier):
    application = create_app(
        Settings(environment="testing", _env_file=None),
        database_engine=MagicMock(spec=Engine),
        auth_verifier=verifier,
    )

    with TestClient(application) as test_client:
        yield test_client


def test_missing_token(client):
    response = client.get(URL)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_authenticated_session(client):
    response = client.get(
        URL,
        headers={"Authorization": "Bearer test-token"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "authenticated"
    assert response.json()["subject"] == "test-user"


def test_invalid_token(client, verifier):
    verifier.verify.side_effect = InvalidAccessToken()

    response = client.get(
        URL,
        headers={"Authorization": "Bearer invalid-token"},
    )

    assert response.status_code == 401


def test_insufficient_scope(client, verifier):
    verifier.verify.side_effect = InsufficientScope()

    response = client.get(
        URL,
        headers={"Authorization": "Bearer limited-token"},
    )

    assert response.status_code == 403


def test_provider_unavailable(client, verifier):
    verifier.verify.side_effect = IdentityProviderUnavailable()

    response = client.get(
        URL,
        headers={"Authorization": "Bearer test-token"},
    )

    assert response.status_code == 503


def test_unconfigured_authentication():
    application = create_app(
        Settings(environment="testing", _env_file=None),
        database_engine=MagicMock(spec=Engine),
    )

    with TestClient(application) as client:
        response = client.get(
            URL,
            headers={"Authorization": "Bearer test-token"},
        )

    assert response.status_code == 503


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("POST", "/api/v1/auth/bootstrap"),
        ("GET", "/api/v1/auth/me"),
    ],
)
def test_profile_requires_authentication(client, method, url):
    response = client.request(method, url)

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("POST", "/api/v1/workspaces"),
        ("GET", "/api/v1/workspaces"),
        (
            "GET",
            "/api/v1/workspaces/00000000-0000-0000-0000-000000000001",
        ),
    ],
)
def test_workspace_requires_authentication(client, method, url):
    kwargs = {"json": {"name": "Test"}} if method == "POST" else {}

    response = client.request(method, url, **kwargs)

    assert response.status_code == 401


def test_workspace_rename_requires_authentication(client):
    response = client.patch(
        "/api/v1/workspaces/00000000-0000-0000-0000-000000000001",
        json={"name": "Unauthorized"},
    )

    assert response.status_code == 401


def test_membership_endpoints_require_authentication(client):
    workspace_id = "00000000-0000-0000-0000-000000000001"
    member_id = "00000000-0000-0000-0000-000000000002"

    url = f"/api/v1/workspaces/{workspace_id}/members"

    response = client.get(url)
    assert response.status_code == 401

    response = client.put(
        f"{url}/{member_id}",
        json={"role": "member"},
    )
    assert response.status_code == 401

    response = client.delete(f"{url}/{member_id}")
    assert response.status_code == 401
