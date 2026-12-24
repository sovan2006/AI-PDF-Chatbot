import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, update
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_retrieval_dense import (
    QUERY,
    VECTOR_A,
    add_chunk,
    create_document,
)
from test_retrieval_sparse import add_sparse_chunk

from app.db.models import (
    DocumentPage,
    User,
    Workspace,
    WorkspaceMember,
)
from app.db.models.document import Document
from app.db.session import build_session_factory
from app.embeddings.profile import EMBEDDING_PROFILE
from app.retrieval.citations import build_retrieval_response
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.settings import RetrievalSettings
from app.schemas.retrieval import RetrievalRequest
from app.security.jwt import AuthenticatedIdentity
from app.services.embedding_worker import register_profile

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


class TestEmbedder:
    __test__ = False

    def __init__(self):
        self.calls = []
        self.on_embed = None

    def embed(self, query):
        self.calls.append(query)

        if self.on_embed is not None:
            self.on_embed()

        return QUERY

    def count_context_tokens(self, text):
        return len(text.split())


@pytest.fixture
def retrieval_case(chunk_engine):
    factory = build_session_factory(chunk_engine)

    identity = AuthenticatedIdentity(
        issuer="https://identity.example/",
        subject=f"retrieval-user-{uuid4()}",
    )

    foreign_identity = AuthenticatedIdentity(
        issuer="https://identity.example/",
        subject=f"foreign-user-{uuid4()}",
    )

    user_id = uuid4()
    foreign_user_id = uuid4()

    with factory.begin() as session:
        register_profile(session, EMBEDDING_PROFILE)

        home = create_document(session)
        foreign = create_document(session)

        add_chunk(session, home, 1, [VECTOR_A])
        add_chunk(session, foreign, 1, [VECTOR_A])

        add_sparse_chunk(
            session,
            home,
            2,
            "Machine learning improves document retrieval.",
        )

        add_sparse_chunk(
            session,
            foreign,
            2,
            "Machine learning confidential foreign content.",
        )

        session.add_all(
            [
                User(
                    id=user_id,
                    auth_issuer=identity.issuer,
                    auth_subject=identity.subject,
                ),
                User(
                    id=foreign_user_id,
                    auth_issuer=foreign_identity.issuer,
                    auth_subject=foreign_identity.subject,
                ),
            ]
        )

        session.flush()

        session.add_all(
            [
                WorkspaceMember(
                    workspace_id=home.workspace_id,
                    user_id=user_id,
                    role="viewer",
                ),
                WorkspaceMember(
                    workspace_id=foreign.workspace_id,
                    user_id=foreign_user_id,
                    role="owner",
                ),
            ]
        )

        home_workspace = home.workspace_id
        foreign_workspace = foreign.workspace_id
        home_document = home.id
        foreign_document = foreign.id

    embedder = TestEmbedder()

    service = HybridRetriever(
        factory,
        RetrievalSettings(
            _env_file=None,
            enabled=True,
        ),
        embedder=embedder,
    )

    try:
        yield SimpleNamespace(
            factory=factory,
            service=service,
            embedder=embedder,
            identity=identity,
            foreign_identity=foreign_identity,
            user_id=user_id,
            home_workspace=home_workspace,
            foreign_workspace=foreign_workspace,
            home_document=home_document,
            foreign_document=foreign_document,
        )

    finally:
        with factory.begin() as cleanup:
            cleanup.execute(
                delete(Document).where(
                    Document.workspace_id.in_([home_workspace, foreign_workspace])
                )
            )

            cleanup.execute(
                delete(Workspace).where(
                    Workspace.id.in_([home_workspace, foreign_workspace])
                )
            )

            cleanup.execute(delete(User).where(User.id.in_([user_id, foreign_user_id])))


@pytest.mark.parametrize(
    "role",
    ["owner", "admin", "member", "viewer"],
)
def test_authorized_workspace_roles(retrieval_case, role):
    case = retrieval_case

    with case.factory.begin() as session:
        session.execute(
            update(WorkspaceMember)
            .where(
                WorkspaceMember.workspace_id == case.home_workspace,
                WorkspaceMember.user_id == case.user_id,
            )
            .values(role=role)
        )

    result = case.service.search_authorized(
        case.identity,
        case.home_workspace,
        RetrievalRequest(query="machine"),
    )

    assert result.hits
    assert result.dense_candidate_count == 1
    assert result.sparse_candidate_count == 2

    assert {hit.document_id for hit in result.hits} == {case.home_document}

    assert case.embedder.calls == ["machine"]


def test_cross_workspace_access_denied(retrieval_case):
    case = retrieval_case

    with pytest.raises(HTTPException) as error:
        case.service.search_authorized(
            case.identity,
            case.foreign_workspace,
            RetrievalRequest(query="machine"),
        )

    assert error.value.status_code == 404
    assert case.embedder.calls == []


def test_reverse_workspace_access_denied(retrieval_case):
    case = retrieval_case

    with pytest.raises(HTTPException) as error:
        case.service.search_authorized(
            case.foreign_identity,
            case.home_workspace,
            RetrievalRequest(query="machine"),
        )

    assert error.value.status_code == 404
    assert case.embedder.calls == []


def test_unprovisioned_identity(retrieval_case):
    case = retrieval_case

    unknown = AuthenticatedIdentity(
        issuer=case.identity.issuer,
        subject=f"unknown-{uuid4()}",
    )

    with pytest.raises(HTTPException) as error:
        case.service.search_authorized(
            unknown,
            case.home_workspace,
            RetrievalRequest(query="machine"),
        )

    assert error.value.status_code == 404
    assert case.embedder.calls == []


def test_same_subject_different_issuer_denied(retrieval_case):
    case = retrieval_case

    wrong_issuer = AuthenticatedIdentity(
        issuer="https://different-identity.example/",
        subject=case.identity.subject,
    )

    with pytest.raises(HTTPException) as error:
        case.service.search_authorized(
            wrong_issuer,
            case.home_workspace,
            RetrievalRequest(query="machine"),
        )

    assert error.value.status_code == 404
    assert case.embedder.calls == []


def test_unknown_workspace(retrieval_case):
    case = retrieval_case

    with pytest.raises(HTTPException) as error:
        case.service.search_authorized(
            case.identity,
            uuid4(),
            RetrievalRequest(query="machine"),
        )

    assert error.value.status_code == 404
    assert case.embedder.calls == []


def test_foreign_document_filter(retrieval_case):
    case = retrieval_case

    result = case.service.search_authorized(
        case.identity,
        case.home_workspace,
        RetrievalRequest(
            query="machine",
            document_ids=[case.foreign_document],
        ),
    )

    assert result.hits == ()
    assert result.dense_candidate_count == 0
    assert result.sparse_candidate_count == 0


def test_mixed_document_filter(retrieval_case):
    case = retrieval_case

    result = case.service.search_authorized(
        case.identity,
        case.home_workspace,
        RetrievalRequest(
            query="machine",
            document_ids=[
                case.home_document,
                case.foreign_document,
            ],
        ),
    )

    assert result.hits

    assert {hit.document_id for hit in result.hits} == {case.home_document}


def test_real_membership_revocation(retrieval_case):
    case = retrieval_case

    def revoke_membership():
        with case.factory.begin() as session:
            session.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == case.home_workspace,
                    WorkspaceMember.user_id == case.user_id,
                )
            )

    case.embedder.on_embed = revoke_membership

    with pytest.raises(HTTPException) as error:
        case.service.search_authorized(
            case.identity,
            case.home_workspace,
            RetrievalRequest(query="machine"),
        )

    assert error.value.status_code == 404
    assert case.embedder.calls == ["machine"]


def test_citations_match_database_source(retrieval_case):
    case = retrieval_case

    result = case.service.search_authorized_with_context(
        case.identity,
        case.home_workspace,
        RetrievalRequest(query="machine"),
    )

    response = build_retrieval_response(result)

    assert response.passages

    with case.factory() as session:
        for passage in response.passages:
            citation = passage.citation

            assert citation.document_id == case.home_document

            page = session.get(
                DocumentPage,
                (
                    citation.document_id,
                    citation.page_number,
                ),
            )

            assert page is not None
            assert page.normalized_text is not None

            exact_source = page.normalized_text[citation.start_char : citation.end_char]

            assert exact_source == passage.text

            assert "confidential foreign content" not in passage.text


@pytest.fixture
def retrieval_http_client(retrieval_case, chunk_engine):
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app.core.config import Settings
    from app.db.models import User
    from app.main import create_app
    from app.security.jwt import AuthenticatedIdentity, JWTVerifier

    case = retrieval_case

    with case.factory.begin() as session:
        issuer, subject = session.execute(
            select(
                User.auth_issuer,
                User.auth_subject,
            ).where(User.id == case.user_id)
        ).one()

    verifier = MagicMock(spec=JWTVerifier)

    verifier.verify.return_value = AuthenticatedIdentity(
        issuer=issuer,
        subject=subject,
    )

    application = create_app(
        Settings(
            environment="testing",
            _env_file=None,
        ),
        database_engine=chunk_engine,
        auth_verifier=verifier,
    )

    with TestClient(application) as client:
        application.state.retrieval_service = case.service

        yield client, verifier


def http_retrieval_search(client, workspace_id, **kwargs):
    response = client.post(
        f"/api/v1/workspaces/{workspace_id}/retrieval/search",
        headers={"Authorization": "Bearer integration-token"},
        json={
            "query": "machine learning",
            **kwargs,
        },
    )

    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Request-ID"]

    return response


@pytest.mark.parametrize(
    "role",
    ["owner", "admin", "member", "viewer"],
)
def test_http_workspace_role(
    retrieval_case,
    retrieval_http_client,
    role,
):
    from sqlalchemy import update

    from app.db.models import WorkspaceMember
    from app.schemas.retrieval_response import RetrievalResponse

    case = retrieval_case
    client, _ = retrieval_http_client

    with case.factory.begin() as session:
        session.execute(
            update(WorkspaceMember)
            .where(
                WorkspaceMember.workspace_id == case.home_workspace,
                WorkspaceMember.user_id == case.user_id,
            )
            .values(role=role)
        )

    response = http_retrieval_search(
        client,
        case.home_workspace,
    )

    assert response.status_code == 200

    result = RetrievalResponse.model_validate_json(response.content)

    assert result.passages


def test_http_cross_workspace_isolation(
    retrieval_case,
    retrieval_http_client,
):
    from uuid import uuid4

    case = retrieval_case
    client, _ = retrieval_http_client

    foreign = http_retrieval_search(
        client,
        case.foreign_workspace,
    )

    unknown = http_retrieval_search(
        client,
        uuid4(),
    )

    assert foreign.status_code == 404
    assert unknown.status_code == 404

    assert foreign.json() == unknown.json()


@pytest.mark.parametrize("mixed", [False, True])
def test_http_document_filter_isolation(
    retrieval_case,
    retrieval_http_client,
    mixed,
):
    from sqlalchemy import select

    from app.db.models import Document
    from app.schemas.retrieval_response import RetrievalResponse

    case = retrieval_case
    client, _ = retrieval_http_client

    with case.factory.begin() as session:
        home_document = session.scalar(
            select(Document.id).where(Document.workspace_id == case.home_workspace)
        )

        foreign_document = session.scalar(
            select(Document.id).where(Document.workspace_id == case.foreign_workspace)
        )

    assert home_document is not None
    assert foreign_document is not None

    document_ids = [str(foreign_document)]

    if mixed:
        document_ids.append(str(home_document))

    response = http_retrieval_search(
        client,
        case.home_workspace,
        document_ids=document_ids,
    )

    assert response.status_code == 200

    result = RetrievalResponse.model_validate_json(response.content)

    if mixed:
        assert result.passages

        assert all(
            passage.citation.document_id == home_document for passage in result.passages
        )
    else:
        assert result.passages == ()

    assert "confidential foreign content" not in response.text


@pytest.mark.parametrize("different_issuer", [False, True])
def test_http_identity_isolation(
    retrieval_case,
    retrieval_http_client,
    different_issuer,
):
    from uuid import uuid4

    from app.security.jwt import AuthenticatedIdentity

    case = retrieval_case
    client, verifier = retrieval_http_client

    identity = verifier.verify.return_value

    verifier.verify.return_value = AuthenticatedIdentity(
        issuer=(
            "https://another-identity.example/" if different_issuer else identity.issuer
        ),
        subject=(identity.subject if different_issuer else f"unprovisioned-{uuid4()}"),
    )

    response = http_retrieval_search(
        client,
        case.home_workspace,
    )

    assert response.status_code == 404


def test_http_membership_revoked_during_inference(
    retrieval_case,
    retrieval_http_client,
    monkeypatch,
):
    from sqlalchemy import delete

    from app.db.models import WorkspaceMember

    case = retrieval_case
    client, _ = retrieval_http_client

    embedder = case.service._embedder
    original = embedder.embed

    def revoke_and_embed(self, query):
        with case.factory.begin() as session:
            session.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == case.home_workspace,
                    WorkspaceMember.user_id == case.user_id,
                )
            )

        return original(query)

    monkeypatch.setattr(
        type(embedder),
        "embed",
        revoke_and_embed,
    )

    response = http_retrieval_search(
        client,
        case.home_workspace,
    )

    assert response.status_code == 404

    assert "passages" not in response.json()


def test_http_citations_match_source(
    retrieval_case,
    retrieval_http_client,
):
    from sqlalchemy import select

    from app.db.models import Document, DocumentPage
    from app.schemas.retrieval_response import RetrievalResponse

    case = retrieval_case
    client, _ = retrieval_http_client

    response = http_retrieval_search(
        client,
        case.home_workspace,
    )

    assert response.status_code == 200

    result = RetrievalResponse.model_validate_json(response.content)

    assert result.passages

    with case.factory.begin() as session:
        for passage in result.passages:
            citation = passage.citation

            workspace_id = session.scalar(
                select(Document.workspace_id).where(Document.id == citation.document_id)
            )

            assert workspace_id == case.home_workspace

            page_text = session.scalar(
                select(DocumentPage.normalized_text).where(
                    DocumentPage.document_id == citation.document_id,
                    DocumentPage.page_number == citation.page_number,
                )
            )

            assert page_text is not None

            assert passage.text == page_text[citation.start_char : citation.end_char]


def test_http_concurrent_requests(
    retrieval_case,
    retrieval_http_client,
    monkeypatch,
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    case = retrieval_case
    client, _ = retrieval_http_client

    embedder = case.service._embedder
    original = embedder.embed

    entered = Event()
    release = Event()

    def blocked_embed(self, query):
        entered.set()

        if not release.wait(timeout=15):
            raise RuntimeError("Test inference timeout")

        return original(query)

    monkeypatch.setattr(
        type(embedder),
        "embed",
        blocked_embed,
    )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(
            http_retrieval_search,
            client,
            case.home_workspace,
        )

        try:
            assert entered.wait(timeout=10)

            second = pool.submit(
                http_retrieval_search,
                client,
                case.home_workspace,
            )

            busy = second.result(timeout=10)

            assert busy.status_code == 503
            assert busy.headers["Retry-After"] == "1"

        finally:
            release.set()

        completed = first.result(timeout=15)

    assert completed.status_code == 200

    retry = http_retrieval_search(
        client,
        case.home_workspace,
    )

    assert retry.status_code == 200
