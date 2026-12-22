import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def application():
    settings = Settings(
        environment="testing",
        cors_origins=["http://localhost:5173"],
        _env_file=None,
    )
    return create_app(settings)


@pytest.fixture
def client(application):
    with TestClient(application) as test_client:
        yield test_client


def test_root(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["status"] == "online"


def test_health(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_readiness(client):
    response = client.get("/api/v1/ready")
    assert response.status_code == 200
    assert response.json()["checks"]["application"] is True


def test_swagger(client):
    assert client.get("/docs").status_code == 200


def test_unknown_endpoint(client):
    assert client.get("/invalid-endpoint").status_code == 404


def test_request_id(client):
    response = client.get("/api/v1/health")
    assert response.headers.get("X-Request-ID")


def test_error_redaction(application):
    @application.get("/test-error")
    def test_error():
        raise RuntimeError("Internal sensitive information")

    with TestClient(application) as client:
        response = client.get("/test-error")

    assert response.status_code == 500
    assert "Internal sensitive information" not in response.text
    assert response.json()["error"]["code"] == "INTERNAL_SERVER_ERROR"


def test_cors(client):
    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ("http://localhost:5173")


def test_production_docs_disabled():
    application = create_app(
        Settings(
            environment="production",
            _env_file=None,
        )
    )

    with TestClient(application) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404
