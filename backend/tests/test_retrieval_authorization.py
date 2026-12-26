from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.retrieval import hybrid
from app.retrieval.hybrid import HybridRetriever, HybridSearchResult
from app.retrieval.query import RetrievalUnavailableError
from app.retrieval.settings import RetrievalSettings
from app.schemas.retrieval import RetrievalRequest
from app.security.jwt import AuthenticatedIdentity
from app.security.permissions import WorkspacePermission


@pytest.fixture
def setup(monkeypatch):
    identity = AuthenticatedIdentity(
        issuer="https://identity.example/",
        subject="retrieval-user",
    )

    user = SimpleNamespace(id=uuid4())
    workspace_id = uuid4()

    first = MagicMock()
    second = MagicMock()

    events = []

    @contextmanager
    def transaction(session, label):
        events.append(f"open:{label}")
        try:
            yield session
        finally:
            events.append(f"close:{label}")

    factory = MagicMock()
    factory.begin.side_effect = [
        transaction(first, "preflight"),
        transaction(second, "snapshot"),
    ]

    embedder = MagicMock()

    def embed(query):
        events.append("embed")
        assert query == "machine learning"
        return object()

    embedder.embed.side_effect = embed

    def find_user(session, supplied_identity):
        assert supplied_identity is identity
        events.append("find_user")
        return user

    def authorize(session, user_id, supplied_workspace, permission):
        assert user_id == user.id
        assert supplied_workspace == workspace_id
        assert permission == WorkspacePermission.READ_DOCUMENTS
        events.append("authorize")

    lookup = MagicMock(side_effect=find_user)
    access = MagicMock(side_effect=authorize)

    result = HybridSearchResult(
        profile_id="a" * 64,
        dense_candidate_count=0,
        sparse_candidate_count=0,
        hits=(),
    )

    def candidates(session, *args):
        assert session is second
        events.append("search")
        return result

    search = MagicMock(side_effect=candidates)

    monkeypatch.setattr(hybrid, "find_user", lookup)
    monkeypatch.setattr(hybrid, "check_workspace_access", access)
    monkeypatch.setattr(hybrid, "search_candidates", search)

    service = HybridRetriever(
        factory,
        RetrievalSettings(_env_file=None, enabled=True),
        embedder=embedder,
    )

    return SimpleNamespace(
        service=service,
        identity=identity,
        workspace_id=workspace_id,
        user=user,
        request=RetrievalRequest(query="machine learning"),
        factory=factory,
        embedder=embedder,
        lookup=lookup,
        access=access,
        search=search,
        first=first,
        second=second,
        events=events,
        result=result,
    )


def run_search(setup):
    return setup.service.search_authorized(
        setup.identity,
        setup.workspace_id,
        setup.request,
    )


def test_authorization_and_transaction_order(setup):
    result = run_search(setup)

    assert result is setup.result

    assert setup.events == [
        "open:preflight",
        "find_user",
        "authorize",
        "close:preflight",
        "embed",
        "open:snapshot",
        "find_user",
        "authorize",
        "search",
        "close:snapshot",
    ]

    assert setup.lookup.call_count == 2
    assert setup.access.call_count == 2
    assert setup.embedder.embed.call_count == 1


def test_read_only_transactions(setup):
    run_search(setup)

    first_commands = [str(call.args[0]) for call in setup.first.execute.call_args_list]

    second_commands = [
        str(call.args[0]) for call in setup.second.execute.call_args_list
    ]

    assert first_commands == [
        "SET TRANSACTION READ ONLY",
        "SET LOCAL statement_timeout = '5s'",
    ]

    assert second_commands == [
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
        "SET LOCAL statement_timeout = '5s'",
    ]


def test_unprovisioned_user(setup):
    setup.lookup.side_effect = None
    setup.lookup.return_value = None

    with pytest.raises(HTTPException) as error:
        run_search(setup)

    assert error.value.status_code == 404

    setup.embedder.embed.assert_not_called()
    setup.search.assert_not_called()


@pytest.mark.parametrize("status_code", [403, 404])
def test_unauthorized_user_no_inference(setup, status_code):
    setup.access.side_effect = HTTPException(
        status_code=status_code,
        detail="Access denied.",
    )

    with pytest.raises(HTTPException) as error:
        run_search(setup)

    assert error.value.status_code == status_code

    setup.embedder.embed.assert_not_called()
    setup.search.assert_not_called()


def test_membership_revoked_during_inference(setup):
    setup.access.side_effect = [
        None,
        HTTPException(status_code=404, detail="Workspace not found."),
    ]

    with pytest.raises(HTTPException) as error:
        run_search(setup)

    assert error.value.status_code == 404
    assert setup.access.call_count == 2

    setup.embedder.embed.assert_called_once()
    setup.search.assert_not_called()


def test_user_removed_during_inference(setup):
    setup.lookup.side_effect = [
        setup.user,
        None,
    ]

    with pytest.raises(HTTPException) as error:
        run_search(setup)

    assert error.value.status_code == 404

    setup.embedder.embed.assert_called_once()
    setup.search.assert_not_called()


def test_preflight_database_error_sanitized(setup):
    setup.factory.begin.side_effect = SQLAlchemyError("private database information")

    with pytest.raises(
        RetrievalUnavailableError,
        match="^RETRIEVAL_DATABASE_UNAVAILABLE$",
    ):
        run_search(setup)

    setup.embedder.embed.assert_not_called()


def test_snapshot_database_error_sanitized(setup):
    setup.second.execute.side_effect = SQLAlchemyError("private database information")

    with pytest.raises(
        RetrievalUnavailableError,
        match="^RETRIEVAL_DATABASE_UNAVAILABLE$",
    ):
        run_search(setup)

    setup.embedder.embed.assert_called_once()
    setup.search.assert_not_called()


def test_invalid_identity_rejected(setup):
    with pytest.raises(
        ValueError,
        match="INVALID_AUTHENTICATED_IDENTITY",
    ):
        setup.service.search_authorized(
            None,
            setup.workspace_id,
            setup.request,
        )

    setup.factory.begin.assert_not_called()
    setup.embedder.embed.assert_not_called()


def test_disabled_service(setup):
    setup.service.settings.enabled = False

    with pytest.raises(
        RetrievalUnavailableError,
        match="RETRIEVAL_DISABLED",
    ):
        run_search(setup)

    setup.factory.begin.assert_not_called()
    setup.embedder.embed.assert_not_called()


def test_authorized_context_search(setup):
    response = setup.service.search_authorized_with_context(
        setup.identity,
        setup.workspace_id,
        setup.request,
    )

    assert response.retrieval is setup.result
    assert response.context.passages == ()
    assert response.context.total_tokens == 0
    assert setup.access.call_count == 2
