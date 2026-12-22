import os
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.db.models import User, Workspace, WorkspaceMember
from app.db.session import build_engine, build_session_factory
from app.db.settings import DatabaseSettings

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


@pytest.fixture(scope="module")
def engine():
    settings = DatabaseSettings()
    url = make_url(settings.database_url.get_secret_value())

    assert url.host in {"127.0.0.1", "localhost"}
    assert url.database == "documind"
    assert url.username == "documind_app"

    db_engine = build_engine(settings)

    try:
        with db_engine.connect() as conn:
            assert (
                conn.execute(text("SELECT current_user")).scalar_one() == "documind_app"
            )

        yield db_engine
    finally:
        db_engine.dispose()


@pytest.fixture
def session(engine):
    factory = build_session_factory(engine)

    with factory() as db_session:
        try:
            yield db_session
        finally:
            db_session.rollback()


@pytest.fixture
def identity(session):
    user = User(
        auth_issuer="https://test.example.com",
        auth_subject=str(uuid4()),
        email="integration@example.com",
    )

    workspace = Workspace(name="Integration Test")

    session.add_all([user, workspace])
    session.flush()

    return user, workspace


def test_database_connection(session):
    result = session.execute(text("SELECT 1")).scalar_one()
    assert result == 1


def test_vector_extension(session):
    distance = session.execute(
        text("SELECT '[0,0,0]'::vector <-> '[3,4,0]'::vector")
    ).scalar_one()

    assert distance == pytest.approx(5.0)


def test_create_membership(session, identity):
    user, workspace = identity

    member = WorkspaceMember(
        user_id=user.id,
        workspace_id=workspace.id,
        role="owner",
    )

    session.add(member)
    session.flush()
    session.expire_all()

    result = session.get(
        WorkspaceMember,
        (workspace.id, user.id),
    )

    assert result is not None
    assert result.role == "owner"


def test_duplicate_identity_rejected(session, identity):
    user, _ = identity

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(
                User(
                    auth_issuer=user.auth_issuer,
                    auth_subject=user.auth_subject,
                )
            )
            session.flush()


def test_invalid_role_rejected(session, identity):
    user, workspace = identity

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(
                WorkspaceMember(
                    user_id=user.id,
                    workspace_id=workspace.id,
                    role="superadmin",
                )
            )
            session.flush()


def test_foreign_key_enforced(session, identity):
    user, _ = identity

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(
                WorkspaceMember(
                    user_id=user.id,
                    workspace_id=uuid4(),
                )
            )
            session.flush()


def test_workspace_delete_cascades(session, identity):
    user, workspace = identity

    workspace_id = workspace.id

    session.add(
        WorkspaceMember(
            user_id=user.id,
            workspace_id=workspace_id,
        )
    )
    session.flush()

    session.delete(workspace)
    session.flush()

    members = session.scalars(
        select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id)
    ).all()

    assert members == []


def test_runtime_permissions(session):
    result = session.execute(
        text(
            """
            SELECT
                rolsuper,
                rolcreatedb,
                rolcreaterole,
                has_schema_privilege(
                    current_user, 'documind', 'CREATE'
                ),
                has_schema_privilege(
                    current_user, 'documind_migrations', 'USAGE'
                )
            FROM pg_roles
            WHERE rolname = current_user
            """
        )
    ).one()

    assert tuple(result) == (
        False,
        False,
        False,
        False,
        False,
    )


def test_api_database_readiness(engine):
    from fastapi.testclient import TestClient

    from app.core.config import Settings
    from app.main import create_app

    application = create_app(
        Settings(
            environment="testing",
            _env_file=None,
        )
    )

    with TestClient(application) as client:
        response = client.get("/api/v1/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {
            "application": True,
            "database": True,
        },
    }
