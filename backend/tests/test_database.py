import os
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.db.models import Document, User, Workspace, WorkspaceMember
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


def _make_document(user, workspace, **overrides):
    values = {
        "workspace_id": workspace.id,
        "uploaded_by": user.id,
        "original_filename": "sample.pdf",
        "content_type": "application/pdf",
        "size_bytes": 1024,
        "sha256": "a" * 64,
        "storage_key": f"workspaces/{workspace.id}/{uuid4()}.pdf",
    }
    values.update(overrides)
    return Document(**values)


def test_document_creation(session, identity):
    user, workspace = identity
    document = _make_document(user, workspace)

    session.add(document)
    session.flush()
    session.refresh(document)

    assert document.id is not None
    assert document.workspace_id == workspace.id
    assert document.uploaded_by == user.id
    assert document.status == "pending"
    assert document.size_bytes == 1024
    assert document.created_at is not None
    assert document.updated_at is not None


def test_document_duplicate_hash_rejected(session, identity):
    user, workspace = identity

    session.add(_make_document(user, workspace))
    session.flush()

    with pytest.raises(IntegrityError) as exc:
        with session.begin_nested():
            session.add(_make_document(user, workspace))
            session.flush()

    assert exc.value.orig.diag.constraint_name == "uq_documents_workspace_sha256"


def test_document_same_hash_different_workspaces(session, identity):
    user, workspace = identity
    second_workspace = Workspace(name="Second Workspace")

    session.add(second_workspace)
    session.flush()

    first = _make_document(user, workspace)
    second = _make_document(user, second_workspace)

    session.add_all([first, second])
    session.flush()

    assert first.sha256 == second.sha256
    assert first.workspace_id != second.workspace_id
    assert first.id != second.id


def test_document_duplicate_storage_key_rejected(session, identity):
    user, workspace = identity
    first = _make_document(user, workspace)

    session.add(first)
    session.flush()

    with pytest.raises(IntegrityError) as exc:
        with session.begin_nested():
            session.add(
                _make_document(
                    user,
                    workspace,
                    sha256="b" * 64,
                    storage_key=first.storage_key,
                )
            )
            session.flush()

    assert exc.value.orig.diag.constraint_name == "uq_documents_storage_key"


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"size_bytes": 0}, "ck_documents_positive_size"),
        ({"size_bytes": -1}, "ck_documents_positive_size"),
        ({"sha256": "invalid"}, "ck_documents_valid_sha256"),
        ({"sha256": "A" * 64}, "ck_documents_valid_sha256"),
        ({"status": "unknown"}, "ck_documents_valid_status"),
        (
            {"content_type": "text/plain"},
            "ck_documents_valid_content_type",
        ),
    ],
)
def test_document_invalid_metadata_rejected(session, identity, overrides, constraint):
    user, workspace = identity

    with pytest.raises(IntegrityError) as exc:
        with session.begin_nested():
            session.add(_make_document(user, workspace, **overrides))
            session.flush()

    assert exc.value.orig.diag.constraint_name == constraint


def test_document_invalid_workspace_rejected(session, identity):
    user, workspace = identity

    with pytest.raises(IntegrityError) as exc:
        with session.begin_nested():
            session.add(
                _make_document(
                    user,
                    workspace,
                    workspace_id=uuid4(),
                )
            )
            session.flush()

    assert exc.value.orig.diag.constraint_name == "fk_documents_workspace_id_workspaces"


def test_document_invalid_uploader_rejected(session, identity):
    user, workspace = identity

    with pytest.raises(IntegrityError) as exc:
        with session.begin_nested():
            session.add(
                _make_document(
                    user,
                    workspace,
                    uploaded_by=uuid4(),
                )
            )
            session.flush()

    assert exc.value.orig.diag.constraint_name == "fk_documents_uploaded_by_users"


def test_document_protects_workspace_deletion(session, identity):
    user, workspace = identity

    session.add(_make_document(user, workspace))
    session.flush()

    with pytest.raises(IntegrityError) as exc:
        with session.begin_nested():
            session.delete(workspace)
            session.flush()

    assert exc.value.orig.diag.constraint_name == "fk_documents_workspace_id_workspaces"


def test_document_preserved_after_uploader_deletion(session, identity):
    user, workspace = identity
    document = _make_document(user, workspace)

    session.add(document)
    session.flush()

    document_id = document.id

    session.delete(user)
    session.flush()
    session.expire_all()

    result = session.get(Document, document_id)

    assert result is not None
    assert result.uploaded_by is None
    assert result.workspace_id == workspace.id


@pytest.fixture
def document_api_client(auth_db_client, tmp_path):
    from app.storage.factory import build_storage

    client, verifier = auth_db_client

    settings = client.app.state.storage_settings.model_copy(
        update={
            "storage_backend": "local",
            "storage_local_root": tmp_path / "objects",
        }
    )

    client.app.state.storage_settings = settings
    client.app.state.document_storage = build_storage(settings)

    return client, verifier


def make_test_pdf():
    from io import BytesIO

    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)

    stream = BytesIO()
    writer.write(stream)

    return stream.getvalue()


def upload_test_pdf(
    client,
    workspace_id,
    content,
    filename="sample.pdf",
    content_type="application/pdf",
    extra_headers=None,
):
    headers = {
        **AUTH_HEADERS,
        "Content-Type": content_type,
        **(extra_headers or {}),
    }

    return client.post(
        f"{WORKSPACE_URL}/{workspace_id}/documents",
        params={"filename": filename},
        headers=headers,
        content=content,
    )


def assert_no_upload_rows(client, workspace_id):
    from uuid import UUID

    from app.db.models import Document

    with client.app.state.session_factory() as session:
        result = session.scalar(
            select(Document.id).where(Document.workspace_id == UUID(workspace_id))
        )

    assert result is None


def test_upload_persists_pdf(document_api_client):
    from hashlib import sha256
    from uuid import UUID

    from app.db.models import Document

    client, _ = document_api_client

    user = bootstrap_test_user(client)
    workspace = create_test_workspace(client, "PDF Persistence")
    pdf = make_test_pdf()

    response = upload_test_pdf(
        client,
        workspace["id"],
        pdf,
    )

    assert response.status_code == 201, response.text

    data = response.json()

    assert data["status"] == "stored"
    assert data["workspace_id"] == workspace["id"]
    assert data["uploaded_by"] == user["id"]
    assert data["original_filename"] == "sample.pdf"
    assert data["content_type"] == "application/pdf"
    assert data["size_bytes"] == len(pdf)
    assert data["sha256"] == sha256(pdf).hexdigest()
    assert "storage_key" not in data
    assert response.headers["cache-control"] == "no-store"

    with client.app.state.session_factory() as session:
        document = session.get(Document, UUID(data["id"]))

        assert document is not None
        assert document.status == "stored"

        key = document.storage_key

    storage = client.app.state.document_storage

    with storage.open(key) as stored:
        assert stored.read(len(pdf) + 1) == pdf


def test_upload_duplicate_and_workspace_isolation(document_api_client):
    client, _ = document_api_client

    bootstrap_test_user(client)

    workspace_a = create_test_workspace(client, "PDF Workspace A")
    workspace_b = create_test_workspace(client, "PDF Workspace B")

    pdf = make_test_pdf()

    first = upload_test_pdf(client, workspace_a["id"], pdf)

    duplicate = upload_test_pdf(
        client,
        workspace_a["id"],
        pdf,
        filename="renamed.pdf",
    )

    other_workspace = upload_test_pdf(
        client,
        workspace_b["id"],
        pdf,
    )

    assert first.status_code == 201
    assert duplicate.status_code == 409
    assert other_workspace.status_code == 201

    assert first.json()["id"] != other_workspace.json()["id"]
    assert first.json()["sha256"] == other_workspace.json()["sha256"]


@pytest.mark.parametrize(
    ("role", "expected_status"),
    [
        ("owner", 201),
        ("admin", 201),
        ("member", 201),
        ("viewer", 403),
        ("outsider", 404),
    ],
)
def test_upload_workspace_permissions(
    document_api_client,
    role,
    expected_status,
):
    from dataclasses import replace
    from uuid import UUID

    client, verifier = document_api_client

    owner_identity = verifier.verify.return_value

    bootstrap_test_user(client)
    workspace = create_test_workspace(client, "Upload Permissions")

    if role != "owner":
        verifier.verify.return_value = replace(
            owner_identity,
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

    response = upload_test_pdf(
        client,
        workspace["id"],
        make_test_pdf(),
    )

    assert response.status_code == expected_status, response.text

    if expected_status != 201:
        assert_no_upload_rows(client, workspace["id"])


def test_upload_requires_authentication(document_api_client):
    client, _ = document_api_client

    response = client.post(
        f"{WORKSPACE_URL}/{uuid4()}/documents",
        params={"filename": "sample.pdf"},
        headers={"Content-Type": "application/pdf"},
        content=make_test_pdf(),
    )

    assert response.status_code == 401


@pytest.mark.parametrize(
    ("filename", "mime", "payload_type", "headers", "expected"),
    [
        ("sample.pdf", "text/plain", "valid", {}, 415),
        ("../sample.pdf", "application/pdf", "valid", {}, 422),
        ("sample.pdf", "application/pdf", "invalid", {}, 422),
        ("sample.pdf", "application/pdf", "empty", {}, 422),
        (
            "sample.pdf",
            "application/pdf",
            "valid",
            {"Content-Encoding": "gzip"},
            415,
        ),
        (
            "sample.pdf",
            "application/pdf",
            "valid",
            {"Content-Length": "invalid"},
            400,
        ),
    ],
)
def test_upload_rejects_invalid_inputs(
    document_api_client,
    filename,
    mime,
    payload_type,
    headers,
    expected,
):
    client, _ = document_api_client

    bootstrap_test_user(client)
    workspace = create_test_workspace(client, "Invalid Upload")

    payload = {
        "valid": make_test_pdf(),
        "invalid": b"Not a PDF file",
        "empty": b"",
    }[payload_type]

    response = upload_test_pdf(
        client,
        workspace["id"],
        payload,
        filename=filename,
        content_type=mime,
        extra_headers=headers,
    )

    assert response.status_code == expected, response.text

    assert_no_upload_rows(client, workspace["id"])


def test_upload_rejects_oversized_pdf(document_api_client):
    client, _ = document_api_client

    bootstrap_test_user(client)
    workspace = create_test_workspace(client, "Size Limit")

    pdf = make_test_pdf()

    settings = client.app.state.storage_settings

    client.app.state.storage_settings = settings.model_copy(
        update={"storage_max_bytes": len(pdf) - 1}
    )

    response = upload_test_pdf(
        client,
        workspace["id"],
        pdf,
    )

    assert response.status_code == 413

    assert_no_upload_rows(client, workspace["id"])


@pytest.mark.parametrize("object_written", [False, True])
def test_upload_storage_failure(
    document_api_client,
    object_written,
):
    from unittest.mock import MagicMock
    from uuid import UUID

    from app.db.models import Document
    from app.storage.base import DocumentStorage, StorageError

    client, _ = document_api_client

    bootstrap_test_user(client)
    workspace = create_test_workspace(client, "Storage Failure")

    original_storage = client.app.state.document_storage

    failing_storage = MagicMock(spec=DocumentStorage)

    def fail_put(key, source, *, size_bytes):
        if object_written:
            original_storage.put(
                key,
                source,
                size_bytes=size_bytes,
            )

        raise StorageError("Simulated storage failure")

    failing_storage.put.side_effect = fail_put

    client.app.state.document_storage = failing_storage

    pdf = make_test_pdf()

    response = upload_test_pdf(
        client,
        workspace["id"],
        pdf,
    )

    assert response.status_code == 503
    assert "Simulated storage failure" not in response.text

    with client.app.state.session_factory() as session:
        document = session.scalars(
            select(Document).where(Document.workspace_id == UUID(workspace["id"]))
        ).one()

        assert document.status == "pending"

        storage_key = document.storage_key

    if object_written:
        with original_storage.open(storage_key) as stored:
            assert stored.read(len(pdf) + 1) == pdf

    retry = upload_test_pdf(
        client,
        workspace["id"],
        pdf,
    )

    assert retry.status_code == 409

    assert failing_storage.put.call_count == 1


def test_upload_rechecks_membership(
    document_api_client,
    monkeypatch,
):
    from contextlib import asynccontextmanager
    from dataclasses import replace
    from uuid import UUID

    from sqlalchemy import delete
    from starlette.concurrency import run_in_threadpool

    from app.api.v1 import documents as document_api

    client, verifier = document_api_client

    owner_identity = verifier.verify.return_value

    bootstrap_test_user(client)

    workspace = create_test_workspace(
        client,
        "Membership Revocation",
    )

    verifier.verify.return_value = replace(
        owner_identity,
        subject=str(uuid4()),
    )

    member = bootstrap_test_user(client)

    factory = client.app.state.session_factory

    with factory.begin() as session:
        session.add(
            WorkspaceMember(
                workspace_id=UUID(workspace["id"]),
                user_id=UUID(member["id"]),
                role="member",
            )
        )

    original_prepare = document_api.prepare_pdf
    revoked = False

    def revoke_membership():
        with factory.begin() as session:
            result = session.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == UUID(workspace["id"]),
                    WorkspaceMember.user_id == UUID(member["id"]),
                )
            )

            assert result.rowcount == 1

    @asynccontextmanager
    async def prepare_and_revoke(*args, **kwargs):
        nonlocal revoked

        async with original_prepare(*args, **kwargs) as prepared:
            await run_in_threadpool(revoke_membership)
            revoked = True
            yield prepared

    monkeypatch.setattr(
        document_api,
        "prepare_pdf",
        prepare_and_revoke,
    )

    response = upload_test_pdf(
        client,
        workspace["id"],
        make_test_pdf(),
    )

    assert revoked is True
    assert response.status_code == 404

    assert_no_upload_rows(client, workspace["id"])


def seed_discovery_document(
    client,
    workspace_id,
    filename,
    *,
    status="stored",
    size_bytes=100,
    order=0,
):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256
    from uuid import UUID

    from app.db.models import Document
    from app.storage.base import document_storage_key

    document_id = uuid4()
    workspace_uuid = UUID(workspace_id)

    created_at = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=order)

    with client.app.state.session_factory.begin() as session:
        session.add(
            Document(
                id=document_id,
                workspace_id=workspace_uuid,
                original_filename=filename,
                content_type="application/pdf",
                size_bytes=size_bytes,
                sha256=sha256(document_id.bytes).hexdigest(),
                storage_key=document_storage_key(
                    workspace_uuid,
                    document_id,
                ),
                status=status,
                created_at=created_at,
            )
        )

    return str(document_id)


def document_list_url(workspace_id):
    return f"{WORKSPACE_URL}/{workspace_id}/documents"


def test_discovery_uploaded_metadata(document_api_client):
    client, _ = document_api_client

    bootstrap_test_user(client)

    workspace = create_test_workspace(client, "Document Discovery")

    uploaded = upload_test_pdf(
        client,
        workspace["id"],
        make_test_pdf(),
    )

    assert uploaded.status_code == 201

    expected = uploaded.json()
    url = document_list_url(workspace["id"])

    listing = client.get(url, headers=AUTH_HEADERS)

    assert listing.status_code == 200
    assert listing.json()["items"] == [expected]
    assert listing.json()["has_more"] is False
    assert listing.headers["cache-control"] == "no-store"

    metadata = client.get(
        f"{url}/{expected['id']}",
        headers=AUTH_HEADERS,
    )

    assert metadata.status_code == 200
    assert metadata.json() == expected
    assert "storage_key" not in metadata.json()


def test_discovery_empty_workspace(document_api_client):
    client, _ = document_api_client

    bootstrap_test_user(client)
    workspace = create_test_workspace(client, "Empty Library")

    response = client.get(
        document_list_url(workspace["id"]),
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["has_more"] is False


def test_discovery_filters_and_sorting(document_api_client):
    client, _ = document_api_client

    bootstrap_test_user(client)
    workspace = create_test_workspace(client, "Document Filters")

    workspace_id = workspace["id"]
    url = document_list_url(workspace_id)

    a = seed_discovery_document(
        client,
        workspace_id,
        "Alpha.pdf",
        status="stored",
        size_bytes=100,
        order=1,
    )

    b = seed_discovery_document(
        client,
        workspace_id,
        "beta.pdf",
        status="pending",
        size_bytes=500,
        order=2,
    )

    c = seed_discovery_document(
        client,
        workspace_id,
        "gamma.pdf",
        status="failed",
        size_bytes=200,
        order=3,
    )

    d = seed_discovery_document(
        client,
        workspace_id,
        "Delta.pdf",
        status="deleting",
        size_bytes=300,
        order=4,
    )

    orders = {
        "newest": [d, c, b, a],
        "oldest": [a, b, c, d],
        "name_asc": [a, b, d, c],
        "size_desc": [b, d, c, a],
    }

    for sort, expected in orders.items():
        response = client.get(
            url,
            params={"sort": sort},
            headers=AUTH_HEADERS,
        )

        assert response.status_code == 200

        ids = [item["id"] for item in response.json()["items"]]

        assert ids == expected

    statuses = {
        "stored": a,
        "pending": b,
        "failed": c,
        "deleting": d,
    }

    for status, expected_id in statuses.items():
        response = client.get(
            url,
            params={"status": status},
            headers=AUTH_HEADERS,
        )

        assert response.status_code == 200

        items = response.json()["items"]

        assert len(items) == 1
        assert items[0]["id"] == expected_id


def test_discovery_literal_search(document_api_client):
    client, _ = document_api_client

    bootstrap_test_user(client)
    workspace = create_test_workspace(client, "Filename Search")

    workspace_id = workspace["id"]
    url = document_list_url(workspace_id)

    expected = seed_discovery_document(client, workspace_id, "Alpha_Notes.pdf")

    seed_discovery_document(client, workspace_id, "AlphaXNotes.pdf")

    response = client.get(
        url,
        params={"search": "ALPHA_"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [expected]

    response = client.get(
        url,
        params={"search": "%"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.json()["items"] == []


def test_discovery_pagination(document_api_client):
    client, _ = document_api_client

    bootstrap_test_user(client)
    workspace = create_test_workspace(client, "Document Pagination")

    workspace_id = workspace["id"]
    url = document_list_url(workspace_id)

    ids = [
        seed_discovery_document(
            client,
            workspace_id,
            f"document-{number}.pdf",
        )
        for number in range(5)
    ]

    expected = sorted(ids, reverse=True)
    collected = []

    for offset in (0, 2, 4):
        response = client.get(
            url,
            params={"limit": 2, "offset": offset},
            headers=AUTH_HEADERS,
        )

        assert response.status_code == 200

        data = response.json()

        assert data["limit"] == 2
        assert data["offset"] == offset
        assert data["has_more"] == (offset < 4)

        collected.extend(item["id"] for item in data["items"])

    assert collected == expected
    assert len(set(collected)) == 5


def test_discovery_workspace_isolation(document_api_client):
    client, _ = document_api_client

    bootstrap_test_user(client)

    first = create_test_workspace(client, "Discovery A")
    second = create_test_workspace(client, "Discovery B")

    first_id = seed_discovery_document(client, first["id"], "private-a.pdf")

    second_id = seed_discovery_document(client, second["id"], "private-b.pdf")

    response = client.get(
        document_list_url(first["id"]),
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [first_id]

    response = client.get(
        f"{document_list_url(first['id'])}/{second_id}",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    ("role", "expected_status"),
    [
        ("owner", 200),
        ("admin", 200),
        ("member", 200),
        ("viewer", 200),
        ("outsider", 404),
    ],
)
def test_discovery_role_permissions(
    document_api_client,
    role,
    expected_status,
):
    from dataclasses import replace
    from uuid import UUID

    client, verifier = document_api_client

    owner_identity = verifier.verify.return_value

    bootstrap_test_user(client)

    workspace = create_test_workspace(client, "Read Permissions")

    document_id = seed_discovery_document(
        client,
        workspace["id"],
        "shared.pdf",
    )

    if role != "owner":
        verifier.verify.return_value = replace(
            owner_identity,
            subject=str(uuid4()),
        )

        user = bootstrap_test_user(client)

        if role != "outsider":
            with client.app.state.session_factory.begin() as session:
                session.add(
                    WorkspaceMember(
                        workspace_id=UUID(workspace["id"]),
                        user_id=UUID(user["id"]),
                        role=role,
                    )
                )

    url = document_list_url(workspace["id"])

    listing = client.get(url, headers=AUTH_HEADERS)

    metadata = client.get(
        f"{url}/{document_id}",
        headers=AUTH_HEADERS,
    )

    assert listing.status_code == expected_status
    assert metadata.status_code == expected_status


def test_discovery_requires_authentication(document_api_client):
    client, _ = document_api_client

    url = document_list_url(str(uuid4()))

    assert client.get(url).status_code == 401
    assert client.get(f"{url}/{uuid4()}").status_code == 401


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 10001},
        {"status": "invalid"},
        {"sort": "invalid"},
        {"search": "   "},
        {"search": "x" * 151},
        {"search": "\x00"},
    ],
)
def test_discovery_invalid_parameters(
    document_api_client,
    params,
):
    client, _ = document_api_client

    bootstrap_test_user(client)

    workspace = create_test_workspace(client, "Invalid Query")

    response = client.get(
        document_list_url(workspace["id"]),
        params=params,
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422


def create_download_target(
    client,
    filename="sample.pdf",
):
    bootstrap_test_user(client)

    workspace = create_test_workspace(
        client,
        "PDF Download",
    )

    pdf = make_test_pdf()

    response = upload_test_pdf(
        client,
        workspace["id"],
        pdf,
        filename=filename,
    )

    assert response.status_code == 201

    return workspace["id"], response.json()["id"], pdf


def document_download_url(workspace_id, document_id):
    return f"{document_list_url(workspace_id)}/{document_id}/download"


def test_download_success(document_api_client):
    client, _ = document_api_client

    workspace_id, document_id, pdf = create_download_target(client)

    response = client.get(
        document_download_url(workspace_id, document_id),
        headers={
            **AUTH_HEADERS,
            "Range": "bytes=0-9",
        },
    )

    assert response.status_code == 200
    assert response.content == pdf
    assert response.headers["content-type"] == "application/pdf"
    assert int(response.headers["content-length"]) == len(pdf)

    assert response.headers["content-disposition"].startswith(
        'attachment; filename="sample.pdf"'
    )

    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["accept-ranges"] == "none"


def test_download_unicode_filename(document_api_client):
    client, _ = document_api_client

    workspace_id, document_id, pdf = create_download_target(
        client,
        filename="Résumé.pdf",
    )

    response = client.get(
        document_download_url(workspace_id, document_id),
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.content == pdf

    assert (
        "filename*=UTF-8''R%C3%A9sum%C3%A9.pdf"
        in response.headers["content-disposition"]
    )


@pytest.mark.parametrize(
    ("role", "expected_status"),
    [
        ("owner", 200),
        ("admin", 200),
        ("member", 200),
        ("viewer", 200),
        ("outsider", 404),
    ],
)
def test_download_workspace_permissions(
    document_api_client,
    role,
    expected_status,
):
    from dataclasses import replace
    from uuid import UUID

    client, verifier = document_api_client

    owner_identity = verifier.verify.return_value

    workspace_id, document_id, pdf = create_download_target(client)

    if role != "owner":
        verifier.verify.return_value = replace(
            owner_identity,
            subject=str(uuid4()),
        )

        user = bootstrap_test_user(client)

        if role != "outsider":
            with client.app.state.session_factory.begin() as session:
                session.add(
                    WorkspaceMember(
                        workspace_id=UUID(workspace_id),
                        user_id=UUID(user["id"]),
                        role=role,
                    )
                )

    response = client.get(
        document_download_url(workspace_id, document_id),
        headers=AUTH_HEADERS,
    )

    assert response.status_code == expected_status

    if expected_status == 200:
        assert response.content == pdf
    else:
        assert response.content != pdf


def test_download_requires_authentication(document_api_client):
    client, _ = document_api_client

    response = client.get(document_download_url(str(uuid4()), str(uuid4())))

    assert response.status_code == 401


def test_download_cross_workspace_isolation(document_api_client):
    client, _ = document_api_client

    workspace_id, document_id, _ = create_download_target(client)

    other_workspace = create_test_workspace(
        client,
        "Other Download Workspace",
    )

    response = client.get(
        document_download_url(
            other_workspace["id"],
            document_id,
        ),
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 404

    response = client.get(
        document_download_url(
            workspace_id,
            str(uuid4()),
        ),
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    "status",
    ["pending", "failed", "deleting"],
)
def test_download_unavailable_status(
    document_api_client,
    status,
):
    client, _ = document_api_client

    bootstrap_test_user(client)

    workspace = create_test_workspace(
        client,
        "Unavailable Downloads",
    )

    document_id = seed_discovery_document(
        client,
        workspace["id"],
        "unavailable.pdf",
        status=status,
    )

    response = client.get(
        document_download_url(
            workspace["id"],
            document_id,
        ),
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 409


@pytest.mark.parametrize(
    "corruption",
    ["missing", "truncated", "oversized", "tampered"],
)
def test_download_integrity_failure(
    document_api_client,
    corruption,
):
    from threading import BoundedSemaphore
    from uuid import UUID

    from app.storage.base import document_storage_key

    client, _ = document_api_client

    workspace_id, document_id, pdf = create_download_target(client)

    storage = client.app.state.document_storage

    key = document_storage_key(
        UUID(workspace_id),
        UUID(document_id),
    )

    storage.delete(key)

    replacements = {
        "truncated": pdf[:-1],
        "oversized": pdf + b"x",
        "tampered": b"X" + pdf[1:],
    }

    if corruption != "missing":
        from io import BytesIO

        replacement = replacements[corruption]

        storage.put(
            key,
            BytesIO(replacement),
            size_bytes=len(replacement),
        )

    slots = BoundedSemaphore(1)
    client.app.state.download_slots = slots

    response = client.get(
        document_download_url(workspace_id, document_id),
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 503
    assert response.content != pdf

    assert slots.acquire(blocking=False)
    slots.release()


def test_download_storage_failure(document_api_client):
    from unittest.mock import MagicMock

    from app.storage.base import DocumentStorage, StorageError

    client, _ = document_api_client

    workspace_id, document_id, _ = create_download_target(client)

    failing_storage = MagicMock(spec=DocumentStorage)

    failing_storage.open.side_effect = StorageError(
        "Simulated internal storage failure."
    )

    client.app.state.document_storage = failing_storage

    response = client.get(
        document_download_url(workspace_id, document_id),
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 503
    assert "Simulated internal storage failure" not in response.text


def test_download_concurrency_limit(document_api_client):
    from threading import BoundedSemaphore

    client, _ = document_api_client

    workspace_id, document_id, pdf = create_download_target(client)

    slots = BoundedSemaphore(1)

    client.app.state.download_slots = slots

    assert slots.acquire(blocking=False)

    try:
        response = client.get(
            document_download_url(workspace_id, document_id),
            headers=AUTH_HEADERS,
        )

        assert response.status_code == 429

    finally:
        slots.release()

    response = client.get(
        document_download_url(workspace_id, document_id),
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.content == pdf

    assert slots.acquire(blocking=False)
    slots.release()


def test_document_delete_success(document_api_client):
    from uuid import UUID

    from app.storage.base import (
        StorageNotFound,
        document_storage_key,
    )

    client, _ = document_api_client

    workspace_id, document_id, _ = create_download_target(client)

    url = f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}"

    storage = client.app.state.document_storage

    key = document_storage_key(
        UUID(str(workspace_id)),
        UUID(str(document_id)),
    )

    response = client.delete(
        url,
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 204
    assert response.content == b""
    assert response.headers["cache-control"] == "no-store"

    assert (
        client.get(
            url,
            headers=AUTH_HEADERS,
        ).status_code
        == 404
    )

    with pytest.raises(StorageNotFound):
        with storage.open(key):
            pass

    assert (
        client.delete(
            url,
            headers=AUTH_HEADERS,
        ).status_code
        == 404
    )


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("owner", 204),
        ("admin", 204),
        ("member", 403),
        ("viewer", 403),
        ("outsider", 404),
    ],
)
def test_document_delete_permissions(
    document_api_client,
    role,
    expected,
):
    from uuid import UUID

    from app.security.jwt import AuthenticatedIdentity

    client, verifier = document_api_client

    owner_identity = verifier.verify.return_value

    workspace_id, document_id, _ = create_download_target(client)

    url = f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}"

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
                        workspace_id=UUID(str(workspace_id)),
                        user_id=UUID(other_user["id"]),
                        role=role,
                    )
                )

    response = client.delete(
        url,
        headers=AUTH_HEADERS,
    )

    assert response.status_code == expected

    verifier.verify.return_value = owner_identity

    metadata = client.get(
        url,
        headers=AUTH_HEADERS,
    )

    assert metadata.status_code == (404 if expected == 204 else 200)


def test_document_delete_requires_authentication(
    document_api_client,
):
    client, _ = document_api_client

    workspace_id, document_id, _ = create_download_target(client)

    url = f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}"

    assert client.delete(url).status_code == 401

    assert (
        client.get(
            url,
            headers=AUTH_HEADERS,
        ).status_code
        == 200
    )


def test_document_delete_cross_workspace(
    document_api_client,
):
    client, _ = document_api_client

    workspace_id, document_id, _ = create_download_target(client)

    other_workspace = create_test_workspace(
        client,
        "Other Workspace",
    )

    wrong_url = f"{WORKSPACE_URL}/{other_workspace['id']}/documents/{document_id}"

    assert (
        client.delete(
            wrong_url,
            headers=AUTH_HEADERS,
        ).status_code
        == 404
    )

    correct_url = f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}"

    assert (
        client.get(
            correct_url,
            headers=AUTH_HEADERS,
        ).status_code
        == 200
    )


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("pending", 409),
        ("failed", 204),
        ("deleting", 204),
    ],
)
def test_document_delete_states(
    document_api_client,
    status,
    expected,
):
    from uuid import UUID

    from app.db.models import Document

    client, _ = document_api_client

    workspace_id, document_id, _ = create_download_target(client)

    factory = client.app.state.session_factory

    with factory.begin() as session:
        document = session.get(
            Document,
            UUID(str(document_id)),
        )
        assert document is not None

        document.status = status

    url = f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}"

    response = client.delete(
        url,
        headers=AUTH_HEADERS,
    )

    assert response.status_code == expected

    metadata = client.get(
        url,
        headers=AUTH_HEADERS,
    )

    assert metadata.status_code == (404 if expected == 204 else 200)


def test_document_delete_storage_failure(
    document_api_client,
    monkeypatch,
):
    from app.storage.base import StorageError

    client, _ = document_api_client

    workspace_id, document_id, _ = create_download_target(client)

    url = f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}"

    storage = client.app.state.document_storage

    def unavailable(self, key):
        raise StorageError("Simulated storage failure")

    with monkeypatch.context() as patch:
        patch.setattr(
            type(storage),
            "delete",
            unavailable,
        )

        response = client.delete(
            url,
            headers=AUTH_HEADERS,
        )

        assert response.status_code == 503
        assert "Simulated storage failure" not in response.text

    metadata = client.get(
        url,
        headers=AUTH_HEADERS,
    )

    assert metadata.status_code == 200
    assert metadata.json()["status"] == "deleting"

    assert (
        client.get(
            f"{url}/download",
            headers=AUTH_HEADERS,
        ).status_code
        == 409
    )

    assert (
        client.delete(
            url,
            headers=AUTH_HEADERS,
        ).status_code
        == 204
    )

    assert (
        client.get(
            url,
            headers=AUTH_HEADERS,
        ).status_code
        == 404
    )


def test_document_delete_missing_storage_object(
    document_api_client,
):
    from uuid import UUID

    from app.storage.base import document_storage_key

    client, _ = document_api_client

    workspace_id, document_id, _ = create_download_target(client)

    storage = client.app.state.document_storage

    storage.delete(
        document_storage_key(
            UUID(str(workspace_id)),
            UUID(str(document_id)),
        )
    )

    url = f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}"

    assert (
        client.delete(
            url,
            headers=AUTH_HEADERS,
        ).status_code
        == 204
    )


def test_document_delete_finalization_failure(
    document_api_client,
    monkeypatch,
):
    from sqlalchemy.exc import SQLAlchemyError

    from app.services import document_deletion

    client, _ = document_api_client

    workspace_id, document_id, _ = create_download_target(client)

    url = f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}"

    def unavailable(*args, **kwargs):
        raise SQLAlchemyError("Simulated finalization failure")

    with monkeypatch.context() as patch:
        patch.setattr(
            document_deletion,
            "finalize_deletion",
            unavailable,
        )

        assert (
            client.delete(
                url,
                headers=AUTH_HEADERS,
            ).status_code
            == 503
        )

    metadata = client.get(
        url,
        headers=AUTH_HEADERS,
    )

    assert metadata.status_code == 200
    assert metadata.json()["status"] == "deleting"

    assert (
        client.delete(
            url,
            headers=AUTH_HEADERS,
        ).status_code
        == 204
    )

    assert (
        client.get(
            url,
            headers=AUTH_HEADERS,
        ).status_code
        == 404
    )


def make_reconciliation_target(
    client,
    status="pending",
    age_minutes=120,
):
    from datetime import datetime, timedelta, timezone
    from uuid import UUID

    from app.db.models import Document

    workspace_id, document_id, pdf = create_download_target(client)

    factory = client.app.state.session_factory

    with factory.begin() as session:
        document = session.get(Document, UUID(str(document_id)))

        assert document is not None

        document.status = status

        if status == "pending":
            from app.db.models.ingestion_job import IngestionJob

            job = session.scalar(
                select(IngestionJob).where(IngestionJob.document_id == document.id)
            )

            if job is not None:
                session.delete(job)

        document.updated_at = datetime.now(timezone.utc) - timedelta(
            minutes=age_minutes
        )

    return UUID(str(workspace_id)), UUID(str(document_id)), pdf


def run_reconciliation(client, workspace_id, apply=True):
    from app.services.reconciliation import reconcile_documents

    return reconcile_documents(
        client.app.state.session_factory,
        client.app.state.document_storage,
        apply=apply,
        workspace_id=workspace_id,
        older_than_minutes=60,
    )


def reconciliation_metadata(client, workspace_id, document_id):
    return client.get(
        f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}",
        headers=AUTH_HEADERS,
    )


def test_reconciliation_dry_run(document_api_client):
    client, _ = document_api_client

    workspace_id, document_id, _ = make_reconciliation_target(client)

    results = run_reconciliation(
        client,
        workspace_id,
        apply=False,
    )

    assert len(results) == 1
    assert results[0].action == "would_inspect_pending"

    metadata = reconciliation_metadata(
        client,
        workspace_id,
        document_id,
    )

    assert metadata.json()["status"] == "pending"


def test_reconciliation_pending_valid(document_api_client):
    client, _ = document_api_client

    workspace_id, document_id, pdf = make_reconciliation_target(client)

    results = run_reconciliation(client, workspace_id)

    assert len(results) == 1
    assert results[0].action == "restored"

    metadata = reconciliation_metadata(
        client,
        workspace_id,
        document_id,
    )

    assert metadata.json()["status"] == "stored"

    response = client.get(
        f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}/download",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    assert response.content == pdf


def test_reconciliation_pending_missing(document_api_client):
    from app.storage.base import document_storage_key

    client, _ = document_api_client

    workspace_id, document_id, _ = make_reconciliation_target(client)

    storage = client.app.state.document_storage

    storage.delete(document_storage_key(workspace_id, document_id))

    results = run_reconciliation(client, workspace_id)

    assert len(results) == 1
    assert results[0].action == "marked_failed"

    metadata = reconciliation_metadata(
        client,
        workspace_id,
        document_id,
    )

    assert metadata.json()["status"] == "failed"


def test_reconciliation_pending_corrupt(document_api_client):
    from io import BytesIO

    from app.storage.base import document_storage_key

    client, _ = document_api_client

    workspace_id, document_id, pdf = make_reconciliation_target(client)

    storage = client.app.state.document_storage

    key = document_storage_key(workspace_id, document_id)

    storage.delete(key)

    corrupted = b"X" * len(pdf)

    storage.put(
        key,
        BytesIO(corrupted),
        size_bytes=len(corrupted),
    )

    results = run_reconciliation(client, workspace_id)

    assert len(results) == 1
    assert results[0].action == "marked_failed"

    with storage.open(key) as source:
        assert source.read(len(corrupted)) == corrupted


def test_reconciliation_pending_storage_failure(
    document_api_client,
    monkeypatch,
):
    from app.storage.base import StorageError

    client, _ = document_api_client

    workspace_id, document_id, _ = make_reconciliation_target(client)

    storage = client.app.state.document_storage

    def unavailable(self, key):
        raise StorageError("Simulated storage failure")

    monkeypatch.setattr(
        type(storage),
        "open",
        unavailable,
    )

    results = run_reconciliation(client, workspace_id)

    assert len(results) == 1
    assert results[0].action == "deferred"

    metadata = reconciliation_metadata(
        client,
        workspace_id,
        document_id,
    )

    assert metadata.json()["status"] == "pending"


def test_reconciliation_deleting(document_api_client):
    from app.storage.base import (
        StorageNotFound,
        document_storage_key,
    )

    client, _ = document_api_client

    workspace_id, document_id, _ = make_reconciliation_target(
        client,
        status="deleting",
    )

    results = run_reconciliation(client, workspace_id)

    assert len(results) == 1
    assert results[0].action == "deleted"

    metadata = reconciliation_metadata(
        client,
        workspace_id,
        document_id,
    )

    assert metadata.status_code == 404

    storage = client.app.state.document_storage

    with pytest.raises(StorageNotFound):
        with storage.open(document_storage_key(workspace_id, document_id)):
            pass


def test_reconciliation_deletion_failure(
    document_api_client,
    monkeypatch,
):
    from app.storage.base import StorageError

    client, _ = document_api_client

    workspace_id, document_id, _ = make_reconciliation_target(
        client,
        status="deleting",
    )

    storage = client.app.state.document_storage

    def unavailable(self, key):
        raise StorageError("Simulated deletion failure")

    monkeypatch.setattr(
        type(storage),
        "delete",
        unavailable,
    )

    results = run_reconciliation(client, workspace_id)

    assert len(results) == 1
    assert results[0].action == "deferred"

    metadata = reconciliation_metadata(
        client,
        workspace_id,
        document_id,
    )

    assert metadata.json()["status"] == "deleting"


@pytest.mark.parametrize(
    ("status", "age_minutes"),
    [
        ("stored", 120),
        ("failed", 120),
        ("pending", 5),
        ("deleting", 5),
    ],
)
def test_reconciliation_ignores_ineligible(
    document_api_client,
    status,
    age_minutes,
):
    client, _ = document_api_client

    workspace_id, document_id, _ = make_reconciliation_target(
        client,
        status=status,
        age_minutes=age_minutes,
    )

    assert run_reconciliation(client, workspace_id) == []

    metadata = reconciliation_metadata(
        client,
        workspace_id,
        document_id,
    )

    assert metadata.json()["status"] == status


def test_reconciliation_workspace_scope(document_api_client):
    client, _ = document_api_client

    first_workspace, _, _ = make_reconciliation_target(client)

    second_workspace, second_document, _ = make_reconciliation_target(client)

    results = run_reconciliation(client, first_workspace)

    assert len(results) == 1
    assert results[0].workspace_id == first_workspace

    metadata = reconciliation_metadata(
        client,
        second_workspace,
        second_document,
    )

    assert metadata.json()["status"] == "pending"


def test_reconciliation_changed_record(document_api_client):
    from app.db.models import Document
    from app.services.reconciliation import (
        find_candidates,
        transition_candidate,
    )

    client, _ = document_api_client

    workspace_id, document_id, _ = make_reconciliation_target(client)

    factory = client.app.state.session_factory

    candidates = find_candidates(
        factory,
        older_than_minutes=60,
        limit=100,
        workspace_id=workspace_id,
    )

    assert len(candidates) == 1

    with factory.begin() as session:
        document = session.get(Document, document_id)

        assert document is not None
        document.status = "failed"

    changed = transition_candidate(
        factory,
        candidates[0],
        new_status="stored",
    )

    assert changed is False

    metadata = reconciliation_metadata(
        client,
        workspace_id,
        document_id,
    )

    assert metadata.json()["status"] == "failed"


@pytest.fixture
def ingestion_test_document(session, identity):
    from hashlib import sha256

    from app.storage.base import document_storage_key

    user, workspace = identity

    document_id = uuid4()

    document = Document(
        id=document_id,
        workspace_id=workspace.id,
        uploaded_by=user.id,
        original_filename="ingestion-test.pdf",
        content_type="application/pdf",
        size_bytes=1024,
        sha256=sha256(document_id.bytes).hexdigest(),
        storage_key=document_storage_key(
            workspace.id,
            document_id,
        ),
        status="stored",
    )

    session.add(document)
    session.flush()

    return document


def test_ingestion_job_defaults(
    session,
    ingestion_test_document,
):
    from app.db.models import IngestionJob

    job = IngestionJob(
        document_id=ingestion_test_document.id,
    )

    session.add(job)
    session.flush()

    assert job.id is not None
    assert job.status == "queued"
    assert job.attempts == 0
    assert job.max_attempts == 3
    assert job.available_at is not None
    assert job.lease_token is None
    assert job.lease_expires_at is None
    assert job.finished_at is None


def test_ingestion_job_running(
    session,
    ingestion_test_document,
):
    from datetime import datetime, timedelta, timezone

    from app.db.models import IngestionJob

    job = IngestionJob(
        document_id=ingestion_test_document.id,
        status="running",
        attempts=1,
        lease_token=uuid4(),
        lease_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )

    session.add(job)
    session.flush()

    assert job.status == "running"
    assert job.lease_token is not None


@pytest.mark.parametrize(
    ("status", "error_code"),
    [
        ("succeeded", None),
        ("failed", "EXTRACTION_FAILED"),
    ],
)
def test_ingestion_job_terminal_states(
    session,
    ingestion_test_document,
    status,
    error_code,
):
    from datetime import datetime, timezone

    from app.db.models import IngestionJob

    job = IngestionJob(
        document_id=ingestion_test_document.id,
        status=status,
        attempts=1,
        finished_at=datetime.now(timezone.utc),
        last_error_code=error_code,
    )

    session.add(job)
    session.flush()

    assert job.status == status
    assert job.finished_at is not None
    assert job.last_error_code == error_code


@pytest.mark.parametrize(
    "case",
    [
        "invalid_status",
        "negative_attempts",
        "invalid_max_attempts",
        "excessive_attempts",
        "exhausted_queued_job",
        "missing_running_lease",
        "queued_with_lease",
        "succeeded_without_timestamp",
        "failed_without_error",
        "invalid_error_code",
    ],
)
def test_ingestion_job_invalid_state_rejected(
    session,
    ingestion_test_document,
    case,
):
    from datetime import datetime, timedelta, timezone

    from app.db.models import IngestionJob

    now = datetime.now(timezone.utc)

    cases = {
        "invalid_status": {
            "status": "unknown",
        },
        "negative_attempts": {
            "attempts": -1,
        },
        "invalid_max_attempts": {
            "max_attempts": 0,
        },
        "excessive_attempts": {
            "attempts": 4,
            "max_attempts": 3,
        },
        "exhausted_queued_job": {
            "attempts": 3,
            "max_attempts": 3,
        },
        "missing_running_lease": {
            "status": "running",
            "attempts": 1,
        },
        "queued_with_lease": {
            "lease_token": uuid4(),
            "lease_expires_at": now + timedelta(minutes=5),
        },
        "succeeded_without_timestamp": {
            "status": "succeeded",
            "attempts": 1,
        },
        "failed_without_error": {
            "status": "failed",
            "attempts": 1,
            "finished_at": now,
        },
        "invalid_error_code": {
            "last_error_code": "invalid error text",
        },
    }

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            job = IngestionJob(
                document_id=ingestion_test_document.id,
                **cases[case],
            )

            session.add(job)
            session.flush()


def test_ingestion_job_duplicate_rejected(
    session,
    ingestion_test_document,
):
    from app.db.models import IngestionJob

    session.add(
        IngestionJob(
            document_id=ingestion_test_document.id,
        )
    )

    session.flush()

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(
                IngestionJob(
                    document_id=ingestion_test_document.id,
                )
            )

            session.flush()


def test_ingestion_job_foreign_key(
    session,
):
    from app.db.models import IngestionJob

    with pytest.raises(IntegrityError):
        with session.begin_nested():
            session.add(
                IngestionJob(
                    document_id=uuid4(),
                )
            )

            session.flush()


def test_ingestion_job_document_delete_cascade(
    session,
    ingestion_test_document,
):
    from app.db.models import IngestionJob

    job = IngestionJob(
        document_id=ingestion_test_document.id,
    )

    session.add(job)
    session.flush()

    job_id = job.id

    session.delete(ingestion_test_document)
    session.flush()
    session.expire_all()

    assert session.get(IngestionJob, job_id) is None


def test_upload_creates_ingestion_job(document_api_client):
    from uuid import UUID

    from app.db.models.ingestion_job import IngestionJob

    client, _ = document_api_client

    workspace_id, document_id, pdf = create_download_target(client)

    factory = client.app.state.session_factory

    with factory() as session:
        job = session.scalars(
            select(IngestionJob).where(
                IngestionJob.document_id == UUID(str(document_id))
            )
        ).one()

        assert job.status == "queued"
        assert job.attempts == 0
        assert job.max_attempts == 3

    duplicate = upload_test_pdf(
        client,
        workspace_id,
        pdf,
    )

    assert duplicate.status_code == 409

    with factory() as session:
        jobs = session.scalars(
            select(IngestionJob).where(
                IngestionJob.document_id == UUID(str(document_id))
            )
        ).all()

        assert len(jobs) == 1


def test_upload_queue_failure_rolls_back(
    document_api_client,
    monkeypatch,
):
    from datetime import timedelta
    from uuid import UUID

    from sqlalchemy.exc import SQLAlchemyError

    from app.db.models.ingestion_job import IngestionJob
    from app.services import documents
    from app.services.ingestion_queue import database_now

    client, _ = document_api_client

    bootstrap_test_user(client)

    workspace = create_test_workspace(
        client,
        "Atomic Queue Rollback",
    )

    workspace_id = UUID(workspace["id"])

    original_enqueue = documents.enqueue_job

    def fail_enqueue(session, document_id):
        original_enqueue(session, document_id)
        raise SQLAlchemyError("Simulated enqueue failure")

    with monkeypatch.context() as patch:
        patch.setattr(
            documents,
            "enqueue_job",
            fail_enqueue,
        )

        response = upload_test_pdf(
            client,
            workspace["id"],
            make_test_pdf(),
        )

    assert response.status_code == 503
    assert "Simulated enqueue failure" not in response.text

    factory = client.app.state.session_factory

    with factory.begin() as session:
        document = session.scalars(
            select(Document).where(Document.workspace_id == workspace_id)
        ).one()

        assert document.status == "pending"

        document_id = document.id

        job = session.scalar(
            select(IngestionJob).where(IngestionJob.document_id == document_id)
        )

        assert job is None

        document.updated_at = database_now(session) - timedelta(hours=2)

    results = run_reconciliation(
        client,
        workspace_id,
    )

    assert len(results) == 1
    assert results[0].action == "restored"

    with factory() as session:
        document = session.get(Document, document_id)

        assert document.status == "stored"

        job = session.scalars(
            select(IngestionJob).where(IngestionJob.document_id == document_id)
        ).one()

        assert job.status == "queued"


def test_reconciliation_queue_failure_rolls_back(
    document_api_client,
    monkeypatch,
):
    from sqlalchemy.exc import SQLAlchemyError

    from app.db.models.ingestion_job import IngestionJob
    from app.services import reconciliation

    client, _ = document_api_client

    workspace_id, document_id, _ = make_reconciliation_target(client)

    original_enqueue = reconciliation.enqueue_job

    def fail_enqueue(session, document_id):
        original_enqueue(session, document_id)
        raise SQLAlchemyError("Simulated enqueue failure")

    with monkeypatch.context() as patch:
        patch.setattr(
            reconciliation,
            "enqueue_job",
            fail_enqueue,
        )

        results = run_reconciliation(
            client,
            workspace_id,
        )

    assert len(results) == 1
    assert results[0].action == "deferred"

    factory = client.app.state.session_factory

    with factory() as session:
        document = session.get(Document, document_id)

        assert document.status == "pending"

        job = session.scalar(
            select(IngestionJob).where(IngestionJob.document_id == document_id)
        )

        assert job is None


def test_document_delete_cascades_ingestion_job(
    document_api_client,
):
    from uuid import UUID

    from app.db.models.ingestion_job import IngestionJob

    client, _ = document_api_client

    workspace_id, document_id, _ = create_download_target(client)

    factory = client.app.state.session_factory

    with factory() as session:
        job_id = session.scalars(
            select(IngestionJob.id).where(
                IngestionJob.document_id == UUID(str(document_id))
            )
        ).one()

    response = client.delete(
        f"{WORKSPACE_URL}/{workspace_id}/documents/{document_id}",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 204

    with factory() as session:
        assert session.get(IngestionJob, job_id) is None
