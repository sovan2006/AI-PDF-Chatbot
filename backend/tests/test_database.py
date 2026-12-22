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


@pytest.fixture
def auth_db_client(engine):
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import sessionmaker

    from app.core.config import Settings
    from app.main import create_app
    from app.security.jwt import AuthenticatedIdentity, JWTVerifier

    verifier = MagicMock(spec=JWTVerifier)

    verifier.verify.return_value = AuthenticatedIdentity(
        issuer="https://integration.example/",
        subject=str(uuid4()),
    )

    application = create_app(
        Settings(environment="testing", _env_file=None),
        database_engine=MagicMock(spec=Engine),
        auth_verifier=verifier,
    )

    with engine.connect() as connection:
        transaction = connection.begin()

        try:
            with TestClient(application) as client:
                application.state.session_factory = sessionmaker(
                    bind=connection,
                    autoflush=False,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                )

                yield client, verifier
        finally:
            transaction.rollback()


def test_user_bootstrap_idempotent(auth_db_client):
    client, _ = auth_db_client
    headers = {"Authorization": "Bearer test-token"}

    response = client.get(
        "/api/v1/auth/me",
        headers=headers,
    )

    assert response.status_code == 404

    first = client.post(
        "/api/v1/auth/bootstrap",
        headers=headers,
    )

    second = client.post(
        "/api/v1/auth/bootstrap",
        headers=headers,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]

    profile = client.get(
        "/api/v1/auth/me",
        headers=headers,
    )

    assert profile.status_code == 200
    assert profile.json() == first.json()
    assert profile.json()["email"] is None
    assert profile.headers["Cache-Control"] == "no-store"


def test_independent_user_profiles(auth_db_client):
    from app.security.jwt import AuthenticatedIdentity

    client, verifier = auth_db_client
    headers = {"Authorization": "Bearer test-token"}

    first_identity = verifier.verify.return_value

    first = client.post(
        "/api/v1/auth/bootstrap",
        headers=headers,
    )

    verifier.verify.return_value = AuthenticatedIdentity(
        issuer=first_identity.issuer,
        subject=str(uuid4()),
    )

    second = client.post(
        "/api/v1/auth/bootstrap",
        headers=headers,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["id"] != second.json()["id"]

    verifier.verify.return_value = first_identity

    profile = client.get(
        "/api/v1/auth/me",
        headers=headers,
    )

    assert profile.json()["id"] == first.json()["id"]


def test_concurrent_user_provisioning(engine):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import delete

    from app.security.jwt import AuthenticatedIdentity
    from app.services.users import provision_user

    identity = AuthenticatedIdentity(
        issuer="https://concurrency-test.example/",
        subject=str(uuid4()),
    )

    factory = build_session_factory(engine)
    barrier = Barrier(2)

    def provision():
        with factory.begin() as session:
            barrier.wait(timeout=10)
            return provision_user(session, identity).id

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(provision)
            second = executor.submit(provision)

            assert first.result(timeout=30) == second.result(timeout=30)

    finally:
        with engine.begin() as connection:
            connection.execute(
                delete(User).where(
                    User.auth_issuer == identity.issuer,
                    User.auth_subject == identity.subject,
                )
            )


WORKSPACE_URL = "/api/v1/workspaces"
AUTH_HEADERS = {"Authorization": "Bearer integration-token"}


def bootstrap_test_user(client):
    response = client.post(
        "/api/v1/auth/bootstrap",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200

    return response.json()


def create_test_workspace(client, name):
    response = client.post(
        WORKSPACE_URL,
        json={"name": name},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 201

    return response.json()


def test_workspace_creation(auth_db_client):
    client, _ = auth_db_client

    bootstrap_test_user(client)

    workspace = create_test_workspace(client, "Research Lab")

    assert workspace["name"] == "Research Lab"
    assert workspace["role"] == "owner"

    response = client.get(
        f"{WORKSPACE_URL}/{workspace['id']}",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.json() == workspace


def test_cross_workspace_isolation(auth_db_client):
    from app.security.jwt import AuthenticatedIdentity

    client, verifier = auth_db_client

    first_identity = verifier.verify.return_value

    bootstrap_test_user(client)

    first_workspace = create_test_workspace(
        client,
        "Private Workspace A",
    )

    verifier.verify.return_value = AuthenticatedIdentity(
        issuer=first_identity.issuer,
        subject=str(uuid4()),
    )

    bootstrap_test_user(client)

    second_workspace = create_test_workspace(
        client,
        "Private Workspace B",
    )

    response = client.get(
        WORKSPACE_URL,
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200

    workspace_ids = {item["id"] for item in response.json()["items"]}

    assert workspace_ids == {second_workspace["id"]}

    unauthorized = client.get(
        f"{WORKSPACE_URL}/{first_workspace['id']}",
        headers=AUTH_HEADERS,
    )

    assert unauthorized.status_code == 404

    verifier.verify.return_value = first_identity

    unauthorized = client.get(
        f"{WORKSPACE_URL}/{second_workspace['id']}",
        headers=AUTH_HEADERS,
    )

    assert unauthorized.status_code == 404


def test_workspace_pagination(auth_db_client):
    client, _ = auth_db_client

    bootstrap_test_user(client)

    for number in range(3):
        create_test_workspace(
            client,
            f"Workspace {number}",
        )

    first = client.get(
        WORKSPACE_URL,
        params={"limit": 2, "offset": 0},
        headers=AUTH_HEADERS,
    ).json()

    second = client.get(
        WORKSPACE_URL,
        params={"limit": 2, "offset": 2},
        headers=AUTH_HEADERS,
    ).json()

    assert len(first["items"]) == 2
    assert first["has_more"] is True

    assert len(second["items"]) == 1
    assert second["has_more"] is False

    first_ids = {item["id"] for item in first["items"]}
    second_ids = {item["id"] for item in second["items"]}

    assert first_ids.isdisjoint(second_ids)


def test_shared_workspace_read_access(auth_db_client):
    from uuid import UUID

    from app.security.jwt import AuthenticatedIdentity

    client, verifier = auth_db_client

    owner_identity = verifier.verify.return_value

    bootstrap_test_user(client)

    workspace = create_test_workspace(
        client,
        "Shared Workspace",
    )

    verifier.verify.return_value = AuthenticatedIdentity(
        issuer=owner_identity.issuer,
        subject=str(uuid4()),
    )

    viewer = bootstrap_test_user(client)

    factory = client.app.state.session_factory

    with factory.begin() as session:
        session.add(
            WorkspaceMember(
                workspace_id=UUID(workspace["id"]),
                user_id=UUID(viewer["id"]),
                role="viewer",
            )
        )

    response = client.get(
        f"{WORKSPACE_URL}/{workspace['id']}",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["role"] == "viewer"


@pytest.mark.parametrize(
    "payload",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 151},
        {"name": "Test", "role": "owner"},
        {"name": "Invalid\x00Name"},
    ],
)
def test_invalid_workspace_payload(auth_db_client, payload):
    client, _ = auth_db_client

    bootstrap_test_user(client)

    response = client.post(
        WORKSPACE_URL,
        json=payload,
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422


def test_invalid_workspace_parameters(auth_db_client):
    client, _ = auth_db_client

    bootstrap_test_user(client)

    response = client.get(
        WORKSPACE_URL,
        params={"limit": 101},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422

    response = client.get(
        f"{WORKSPACE_URL}/invalid-uuid",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422


def test_unprovisioned_user_workspace_access(auth_db_client):
    client, _ = auth_db_client

    response = client.get(
        WORKSPACE_URL,
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 404


def test_workspace_transaction_rollback(session):
    from app.services.workspaces import create_workspace

    name = f"Rollback-Test-{uuid4()}"

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            create_workspace(
                session=session,
                user_id=uuid4(),
                name=name,
            )

    result = session.scalar(select(Workspace).where(Workspace.name == name))

    assert result is None


@pytest.mark.parametrize(
    ("role", "expected_status"),
    [
        ("owner", 200),
        ("admin", 200),
        ("member", 403),
        ("viewer", 403),
        ("outsider", 404),
    ],
)
def test_workspace_rename_permissions(
    auth_db_client,
    role,
    expected_status,
):
    from uuid import UUID

    from app.security.jwt import AuthenticatedIdentity

    client, verifier = auth_db_client

    owner_identity = verifier.verify.return_value

    bootstrap_test_user(client)

    workspace = create_test_workspace(
        client,
        "Original Workspace",
    )

    if role != "owner":
        verifier.verify.return_value = AuthenticatedIdentity(
            issuer=owner_identity.issuer,
            subject=str(uuid4()),
        )

        other_user = bootstrap_test_user(client)

        if role != "outsider":
            factory = client.app.state.session_factory

            with factory.begin() as session:
                session.add(
                    WorkspaceMember(
                        workspace_id=UUID(workspace["id"]),
                        user_id=UUID(other_user["id"]),
                        role=role,
                    )
                )

    response = client.patch(
        f"{WORKSPACE_URL}/{workspace['id']}",
        json={"name": "Renamed Workspace"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == expected_status

    verifier.verify.return_value = owner_identity

    result = client.get(
        f"{WORKSPACE_URL}/{workspace['id']}",
        headers=AUTH_HEADERS,
    )

    expected_name = (
        "Renamed Workspace" if expected_status == 200 else "Original Workspace"
    )

    assert result.status_code == 200
    assert result.json()["name"] == expected_name


def test_invalid_workspace_rename(auth_db_client):
    client, _ = auth_db_client

    bootstrap_test_user(client)
    workspace = create_test_workspace(client, "Original")

    response = client.patch(
        f"{WORKSPACE_URL}/{workspace['id']}",
        json={"name": "   "},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422


def test_membership_lifecycle(auth_db_client):
    from dataclasses import replace
    from uuid import uuid4

    client, verifier = auth_db_client

    owner_identity = verifier.verify.return_value
    owner = bootstrap_test_user(client)

    workspace = create_test_workspace(client, "Membership lifecycle")

    workspace_url = f"{WORKSPACE_URL}/{workspace['id']}"
    members_url = f"{workspace_url}/members"

    member_identity = replace(
        owner_identity,
        subject=str(uuid4()),
    )
    verifier.verify.return_value = member_identity

    member = bootstrap_test_user(client)
    member_url = f"{members_url}/{member['id']}"

    verifier.verify.return_value = owner_identity

    response = client.put(
        member_url,
        json={"role": "member"},
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 200
    assert response.json()["role"] == "member"

    response = client.get(
        members_url,
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 200
    assert len(response.json()["items"]) == 2

    response = client.put(
        member_url,
        json={"role": "admin"},
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 200
    assert response.json()["role"] == "admin"

    # Repeated PUT does not create duplicate memberships.
    response = client.put(
        member_url,
        json={"role": "admin"},
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 200

    verifier.verify.return_value = member_identity

    response = client.get(
        members_url,
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 200
    assert len(response.json()["items"]) == 2

    # An admin cannot change workspace membership.
    response = client.put(
        member_url,
        json={"role": "viewer"},
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 403

    response = client.delete(
        member_url,
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 403

    verifier.verify.return_value = owner_identity

    # The owner cannot accidentally downgrade themselves.
    response = client.put(
        f"{members_url}/{owner['id']}",
        json={"role": "viewer"},
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 409

    response = client.delete(
        f"{members_url}/{owner['id']}",
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 409

    response = client.put(
        member_url,
        json={"role": "owner"},
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 422

    # Revoking membership removes workspace access.
    response = client.delete(
        member_url,
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 204
    assert response.content == b""

    verifier.verify.return_value = member_identity

    response = client.get(
        workspace_url,
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 404


def test_membership_missing_target(auth_db_client):
    from uuid import uuid4

    client, _ = auth_db_client
    bootstrap_test_user(client)

    workspace = create_test_workspace(client, "Missing target")

    url = f"{WORKSPACE_URL}/{workspace['id']}/members/{uuid4()}"

    response = client.put(
        url,
        json={"role": "member"},
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 404

    response = client.delete(
        url,
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 404


def test_membership_cross_workspace_isolation(auth_db_client):
    from dataclasses import replace
    from uuid import uuid4

    client, verifier = auth_db_client

    original_identity = verifier.verify.return_value
    owner = bootstrap_test_user(client)

    workspace = create_test_workspace(client, "Private workspace")

    verifier.verify.return_value = replace(
        original_identity,
        subject=str(uuid4()),
    )

    bootstrap_test_user(client)

    url = f"{WORKSPACE_URL}/{workspace['id']}/members"

    response = client.get(url, headers=AUTH_HEADERS)
    assert response.status_code == 404

    response = client.put(
        f"{url}/{owner['id']}",
        json={"role": "viewer"},
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 404

    response = client.delete(
        f"{url}/{owner['id']}",
        headers=AUTH_HEADERS,
    )
    assert response.status_code == 404
