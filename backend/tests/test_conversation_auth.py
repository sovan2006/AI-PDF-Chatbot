import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from test_conversation_schema import worker_factory as worker_factory

from app.db.models import (
    Conversation,
    User,
    Workspace,
    WorkspaceMember,
)
from app.schemas.conversation import (
    ConversationCreate,
    ConversationListQuery,
    ConversationRename,
)
from app.security.jwt import AuthenticatedIdentity
from app.services import conversations
from app.services.conversation_auth import (
    AuthenticatedConversationService,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Real PostgreSQL tests require explicit opt-in.",
)


@pytest.fixture
def auth_case(worker_factory):
    workspace_id = uuid4()
    owner_id = uuid4()
    peer_id = uuid4()
    outsider_id = uuid4()

    subject = f"conversation-auth-test-{uuid4()}"

    owner = AuthenticatedIdentity(
        issuer="https://identity.example/",
        subject=subject,
    )

    peer = AuthenticatedIdentity(
        issuer="https://other-identity.example/",
        subject=subject,
    )

    outsider = AuthenticatedIdentity(
        issuer="https://identity.example/",
        subject=f"outsider-{uuid4()}",
    )

    identities = (
        (owner_id, owner),
        (peer_id, peer),
        (outsider_id, outsider),
    )

    try:
        with worker_factory.begin() as session:
            session.add(
                Workspace(
                    id=workspace_id,
                    name=f"Conversation auth test {workspace_id}",
                )
            )

            for user_id, identity in identities:
                session.add(
                    User(
                        id=user_id,
                        auth_issuer=identity.issuer,
                        auth_subject=identity.subject,
                    )
                )

            session.flush()

            session.add_all(
                [
                    WorkspaceMember(
                        workspace_id=workspace_id,
                        user_id=owner_id,
                        role="owner",
                    ),
                    WorkspaceMember(
                        workspace_id=workspace_id,
                        user_id=peer_id,
                        role="admin",
                    ),
                ]
            )

        yield SimpleNamespace(
            service=AuthenticatedConversationService(worker_factory),
            workspace_id=workspace_id,
            owner_id=owner_id,
            peer_id=peer_id,
            owner=owner,
            peer=peer,
            outsider=outsider,
            factory=worker_factory,
        )

    finally:
        with worker_factory.begin() as session:
            session.execute(
                delete(Conversation).where(Conversation.workspace_id == workspace_id)
            )

            session.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace_id
                )
            )

            session.execute(delete(Workspace).where(Workspace.id == workspace_id))

            session.execute(
                delete(User).where(
                    User.id.in_(
                        [
                            owner_id,
                            peer_id,
                            outsider_id,
                        ]
                    )
                )
            )


def create_owned(case):
    return case.service.create(
        case.owner,
        case.workspace_id,
        ConversationCreate(),
    )


def invoke(case, identity, operation, conversation_id):
    service = case.service
    workspace_id = case.workspace_id

    if operation == "create":
        return service.create(
            identity,
            workspace_id,
            ConversationCreate(),
        )

    if operation == "list":
        return service.list(
            identity,
            workspace_id,
            ConversationListQuery(),
        )

    if operation == "get":
        return service.get(
            identity,
            workspace_id,
            conversation_id,
        )

    if operation == "rename":
        return service.rename(
            identity,
            workspace_id,
            conversation_id,
            ConversationRename(title="Updated research"),
        )

    return service.delete(
        identity,
        workspace_id,
        conversation_id,
    )


def test_authenticated_crud_lifecycle(auth_case):
    case = auth_case

    created = create_owned(case)

    with case.factory() as session:
        stored = session.get(
            Conversation,
            created.id,
        )

        assert stored.owner_user_id == case.owner_id

    listed = invoke(case, case.owner, "list", created.id)

    assert listed.items == (created,)

    fetched = invoke(case, case.owner, "get", created.id)

    assert fetched == created

    renamed = invoke(case, case.owner, "rename", created.id)

    assert renamed.title == "Updated research"

    invoke(case, case.owner, "delete", created.id)

    with pytest.raises(HTTPException) as exc:
        invoke(case, case.owner, "get", created.id)

    assert exc.value.status_code == 404


def test_same_subject_different_issuer_isolation(auth_case):
    case = auth_case

    owner_conversation = create_owned(case)

    peer_conversation = case.service.create(
        case.peer,
        case.workspace_id,
        ConversationCreate(title="Peer notes"),
    )

    assert case.owner.subject == case.peer.subject
    assert case.owner.issuer != case.peer.issuer

    owner_page = invoke(case, case.owner, "list", owner_conversation.id)

    peer_page = invoke(case, case.peer, "list", peer_conversation.id)

    assert owner_page.items == (owner_conversation,)
    assert peer_page.items == (peer_conversation,)

    with case.factory() as session:
        stored = session.get(
            Conversation,
            peer_conversation.id,
        )

        assert stored.owner_user_id == case.peer_id


@pytest.mark.parametrize(
    "identity_type",
    ["unknown_subject", "unknown_issuer"],
)
def test_unprovisioned_identity(
    auth_case,
    identity_type,
):
    case = auth_case

    identity = AuthenticatedIdentity(
        issuer=(
            case.owner.issuer
            if identity_type == "unknown_subject"
            else "https://unprovisioned.example/"
        ),
        subject=(
            str(uuid4()) if identity_type == "unknown_subject" else case.owner.subject
        ),
    )

    with pytest.raises(HTTPException) as exc:
        invoke(case, identity, "create", uuid4())

    assert exc.value.status_code == 404

    assert exc.value.detail == "User profile has not been provisioned."


@pytest.mark.parametrize(
    "identity",
    [None, uuid4(), "untrusted-user-id"],
)
def test_invalid_identity(auth_case, identity):
    with pytest.raises(HTTPException) as exc:
        invoke(
            auth_case,
            identity,
            "list",
            uuid4(),
        )

    assert exc.value.status_code == 401
    assert exc.value.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "operation",
    ["get", "rename", "delete"],
)
def test_peer_admin_cannot_access_private_conversation(
    auth_case,
    operation,
):
    case = auth_case
    created = create_owned(case)

    with pytest.raises(HTTPException) as exc:
        invoke(
            case,
            case.peer,
            operation,
            created.id,
        )

    assert exc.value.status_code == 404

    stored = invoke(case, case.owner, "get", created.id)

    assert stored == created


@pytest.mark.parametrize(
    "operation",
    ["create", "list", "get"],
)
def test_registered_nonmember_denied(
    auth_case,
    operation,
):
    created = create_owned(auth_case)

    with pytest.raises(HTTPException) as exc:
        invoke(
            auth_case,
            auth_case.outsider,
            operation,
            created.id,
        )

    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    "operation",
    ["create", "list", "get", "rename", "delete"],
)
def test_revoked_membership_denied(
    auth_case,
    operation,
):
    case = auth_case
    created = create_owned(case)

    with case.factory.begin() as session:
        session.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.workspace_id == case.workspace_id,
                WorkspaceMember.user_id == case.owner_id,
            )
        )

    with pytest.raises(HTTPException) as exc:
        invoke(
            case,
            case.owner,
            operation,
            created.id,
        )

    assert exc.value.status_code == 404


def test_database_failure_sanitized():
    class FailingFactory:
        def begin(self):
            raise SQLAlchemyError("Private database connection details")

    service = AuthenticatedConversationService(FailingFactory())

    identity = AuthenticatedIdentity(
        issuer="https://identity.example/",
        subject="test-user",
    )

    with pytest.raises(HTTPException) as exc:
        service.list(
            identity,
            uuid4(),
            ConversationListQuery(),
        )

    assert exc.value.status_code == 503

    assert exc.value.detail == "Conversation service unavailable."

    assert "Private database" not in str(exc.value)


def test_failed_creation_rolls_back(
    auth_case,
    monkeypatch,
):
    case = auth_case

    original_create = conversations.create_conversation

    def failing_create(*args, **kwargs):
        original_create(*args, **kwargs)

        raise SQLAlchemyError("Private transaction failure")

    monkeypatch.setattr(
        conversations,
        "create_conversation",
        failing_create,
    )

    with pytest.raises(HTTPException) as exc:
        create_owned(case)

    assert exc.value.status_code == 503

    with case.factory() as session:
        assert (
            session.scalar(
                select(Conversation.id).where(
                    Conversation.workspace_id == case.workspace_id
                )
            )
            is None
        )
