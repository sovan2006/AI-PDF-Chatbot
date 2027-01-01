from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.main import create_app
from app.security.jwt import JWTVerifier


@pytest.fixture
def database_engine():
    engine = MagicMock(spec=Engine)

    connection = engine.connect.return_value.__enter__.return_value
    connection.execute.return_value.scalar_one.return_value = 1

    return engine


@pytest.fixture
def application(database_engine):
    settings = Settings(
        environment="testing",
        cors_origins=["http://localhost:5173"],
        _env_file=None,
    )
    return create_app(settings, database_engine=database_engine)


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
    assert response.json()["checks"] == {
        "application": True,
        "database": True,
    }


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


def test_production_docs_disabled(database_engine):
    application = create_app(
        Settings(
            environment="production",
            _env_file=None,
        ),
        database_engine=database_engine,
        auth_verifier=MagicMock(spec=JWTVerifier),
    )

    with TestClient(application) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_database_unavailable(client, database_engine):
    database_engine.connect.side_effect = OperationalError(
        "SELECT 1",
        {},
        Exception("private database information"),
    )

    response = client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {
            "application": True,
            "database": False,
        },
    }

    assert "private database information" not in response.text

    health_response = client.get("/api/v1/health")
    assert health_response.status_code == 200


def test_database_pool_disposed_on_shutdown(
    application,
    database_engine,
):
    with TestClient(application):
        database_engine.dispose.assert_not_called()

    database_engine.dispose.assert_called_once()


def test_readiness_details_sanitized_and_optional_services(client):
    response = client.get("/api/v1/ready/details")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == {
        "status": "ready",
        "application_ready": True,
        "components": {
            "database": "ready",
            "authentication": "disabled",
            "storage": "unavailable",
            "embeddings": "disabled",
            "retrieval": "disabled",
            "generation": "disabled",
        },
    }


def test_readiness_details_database_down(client, database_engine):
    database_engine.connect.side_effect = OperationalError(
        "SELECT 1",
        {},
        Exception("private database secret"),
    )

    response = client.get("/api/v1/ready/details")

    assert response.status_code == 503
    assert "private database secret" not in response.text
    assert response.json()["application_ready"] is False
    assert response.json()["components"]["database"] == "unavailable"


def test_readiness_details_disabled_in_production(database_engine):
    application = create_app(
        Settings(
            environment="production",
            _env_file=None,
        ),
        database_engine=database_engine,
        auth_verifier=MagicMock(spec=JWTVerifier),
    )

    with TestClient(application) as client:
        assert client.get("/api/v1/ready/details").status_code == 404


def test_settings_env_file_is_absolute_and_cwd_independent():
    from app.core.config import BACKEND_DIR
    from app.embeddings.settings import EmbeddingSettings
    from app.generation.runtime import GenerationRuntimeSettings
    from app.generation.settings import GenerationSettings
    from app.retrieval.settings import RetrievalSettings

    expected = BACKEND_DIR / ".env"

    for cls in (
        EmbeddingSettings,
        RetrievalSettings,
        GenerationSettings,
        GenerationRuntimeSettings,
    ):
        assert cls.model_config["env_file"] == expected


def test_security_headers_and_no_store_on_api_responses(client):
    for path, expected_status in (
        ("/api/v1/health", 200),
        ("/api/v1/workspaces", 401),
        ("/api/v1/nonexistent", 404),
    ):
        response = client.get(path)
        assert response.status_code == expected_status
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["Referrer-Policy"] == "no-referrer"
        assert response.headers["Permissions-Policy"] == (
            "camera=(), microphone=(), geolocation=()"
        )
        assert response.headers["Cache-Control"] == "no-store"

    method_not_allowed = client.delete("/api/v1/health")
    assert method_not_allowed.status_code == 405
    assert method_not_allowed.headers["Cache-Control"] == "no-store"


def test_production_refuses_local_storage_by_default(database_engine):
    application = create_app(
        Settings(environment="production", _env_file=None),
        database_engine=database_engine,
        auth_verifier=MagicMock(spec=JWTVerifier),
    )

    with TestClient(application) as client:
        assert application.state.document_storage is None
        assert client.get("/docs").status_code == 404
        assert client.get("/ready/details").status_code == 404


def test_production_enables_s3_storage_when_configured(monkeypatch, database_engine):
    import app.main as main_module
    from app.storage.settings import StorageSettings

    fake_storage = MagicMock()
    monkeypatch.setattr(
        main_module,
        "StorageSettings",
        lambda: StorageSettings(
            _env_file=None,
            storage_backend="s3",
            storage_s3_bucket="private-test-bucket",
        ),
    )
    monkeypatch.setattr(main_module, "build_storage", lambda _settings: fake_storage)

    application = create_app(
        Settings(environment="production", _env_file=None),
        database_engine=database_engine,
        auth_verifier=MagicMock(spec=JWTVerifier),
    )

    with TestClient(application):
        assert application.state.document_storage is fake_storage


def test_production_allows_explicit_local_storage_opt_in(monkeypatch, database_engine):
    import app.main as main_module
    from app.storage.settings import StorageSettings

    fake_storage = MagicMock()
    monkeypatch.setattr(
        main_module,
        "StorageSettings",
        lambda: StorageSettings(
            _env_file=None,
            storage_backend="local",
            storage_allow_local_in_production=True,
        ),
    )
    monkeypatch.setattr(main_module, "build_storage", lambda _settings: fake_storage)

    application = create_app(
        Settings(environment="production", _env_file=None),
        database_engine=database_engine,
        auth_verifier=MagicMock(spec=JWTVerifier),
    )

    with TestClient(application) as client:
        assert application.state.document_storage is fake_storage
        assert client.get("/docs").status_code == 404
        assert client.get("/api/v1/ready/details").status_code == 404


def test_require_document_storage_blocks_unopted_local_in_production():
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api.v1.documents import _require_document_storage
    from app.storage.settings import StorageSettings

    req = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=Settings(environment="production", _env_file=None),
                storage_settings=StorageSettings(_env_file=None),
                document_storage=object(),
            )
        )
    )

    with pytest.raises(HTTPException) as exc:
        _require_document_storage(req)
    assert exc.value.status_code == 503
