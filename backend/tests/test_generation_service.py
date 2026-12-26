import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError
from test_generation_engine import FakeProvider

from app.generation import service
from app.generation.engine import (
    GenerationEngine,
    GenerationUnavailableError,
    InvalidGenerationOutput,
    InvalidGenerationPrompt,
)
from app.generation.runtime import (
    GenerationRuntime,
    GenerationRuntimeSettings,
)
from app.generation.service import (
    RAGService,
    reauthorize_workspace,
)
from app.generation.settings import GenerationSettings
from app.retrieval.context import (
    ContextPassage,
    ContextSelection,
)
from app.retrieval.hybrid import (
    ContextSearchResult,
    HybridRetriever,
    HybridSearchResult,
)
from app.retrieval.query import RetrievalUnavailableError
from app.schemas.generation import GenerationRequest
from app.schemas.retrieval import RetrievalRequest
from app.security.jwt import AuthenticatedIdentity
from app.security.permissions import WorkspacePermission

WORKSPACE_ID = uuid4()

IDENTITY = AuthenticatedIdentity(
    issuer="https://identity.example/",
    subject="generation-test-user",
)


def make_result(*texts):
    passages = tuple(
        ContextPassage(
            document_id=uuid4(),
            original_filename="test.pdf",
            chunk_index=index,
            page_number=index,
            start_char=0,
            end_char=len(text),
            text=text,
            text_source="native",
            normalization_status="usable",
            token_count=5,
            rrf_score=0.01,
            dense_rank=index,
            sparse_rank=None,
        )
        for index, text in enumerate(
            texts,
            start=1,
        )
    )

    return ContextSearchResult(
        retrieval=HybridSearchResult(
            profile_id="a" * 64,
            dense_candidate_count=len(passages),
            sparse_candidate_count=0,
            hits=(),
        ),
        context=ContextSelection(
            passages=passages,
            total_tokens=5 * len(passages),
            token_budget=2048,
        ),
    )


@pytest.fixture
def retriever():
    mock = MagicMock(spec=HybridRetriever)

    mock.factory = MagicMock()

    mock.search_authorized_with_context.return_value = make_result(
        "Machine learning uses data."
    )

    return mock


@pytest.fixture
def provider():
    return FakeProvider()


@pytest.fixture
def settings():
    return GenerationSettings(
        _env_file=None,
        enabled=True,
    )


@pytest.fixture
def request_body():
    return GenerationRequest(
        query="Explain machine learning",
        top_k=3,
        document_ids=(uuid4(),),
    )


@pytest.fixture
def authorization(monkeypatch):
    mock = MagicMock()

    monkeypatch.setattr(
        service,
        "reauthorize_workspace",
        mock,
    )

    return mock


@pytest.fixture
def rag(retriever, provider, settings):
    return RAGService(
        retriever,
        GenerationEngine(provider, settings),
        context_window_tokens=8192,
        count_input_tokens=lambda request: 600,
    )


def test_complete_rag_pipeline(
    rag,
    request_body,
    retriever,
    provider,
    authorization,
):
    response = rag.answer_authorized(
        IDENTITY,
        WORKSPACE_ID,
        request_body,
    )

    assert response.status == "answered"

    assert response.answer == ("Machine learning uses data. [S1]")

    retriever.search_authorized_with_context.assert_called_once_with(
        IDENTITY,
        WORKSPACE_ID,
        RetrievalRequest(
            query=request_body.query,
            top_k=request_body.top_k,
            document_ids=request_body.document_ids,
        ),
    )

    assert len(provider.calls) == 1
    assert authorization.call_count == 3

    assert "EXTRACTIVE MODE" in provider.calls[0].prompt.system


def test_disabled_generation(
    retriever,
    provider,
    request_body,
    authorization,
):
    rag = RAGService(
        retriever,
        GenerationEngine(
            provider,
            GenerationSettings(
                _env_file=None,
                enabled=False,
            ),
        ),
        context_window_tokens=8192,
        count_input_tokens=lambda request: 600,
    )

    with pytest.raises(
        GenerationUnavailableError,
        match="GENERATION_DISABLED",
    ):
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )

    retriever.search_authorized_with_context.assert_not_called()
    assert provider.calls == []


@pytest.mark.parametrize(
    ("identity", "workspace", "code"),
    [
        (None, WORKSPACE_ID, "INVALID_AUTHENTICATED_IDENTITY"),
        (IDENTITY, None, "INVALID_WORKSPACE_ID"),
    ],
)
def test_invalid_identity_or_workspace(
    rag,
    request_body,
    identity,
    workspace,
    code,
):
    with pytest.raises(
        InvalidGenerationPrompt,
        match=code,
    ):
        rag.answer_authorized(
            identity,
            workspace,
            request_body,
        )


def test_invalid_request(rag):
    with pytest.raises(
        InvalidGenerationPrompt,
        match="INVALID_GENERATION_REQUEST",
    ):
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            None,
        )


def test_cross_workspace_denied(
    rag,
    request_body,
    retriever,
    provider,
    authorization,
):
    retriever.search_authorized_with_context.side_effect = HTTPException(
        status_code=403
    )

    with pytest.raises(HTTPException) as exc:
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )

    assert exc.value.status_code == 403
    assert provider.calls == []
    authorization.assert_not_called()


def test_empty_evidence_short_circuit(
    rag,
    request_body,
    retriever,
    provider,
    authorization,
):
    retriever.search_authorized_with_context.return_value = make_result()

    response = rag.answer_authorized(
        IDENTITY,
        WORKSPACE_ID,
        request_body,
    )

    assert response.status == "insufficient_evidence"
    assert response.answer is None

    assert provider.calls == []
    authorization.assert_not_called()


def test_invalid_retrieval_result(
    rag,
    request_body,
    retriever,
    provider,
):
    retriever.search_authorized_with_context.return_value = None

    with pytest.raises(
        GenerationUnavailableError,
        match="GENERATION_RETRIEVAL_INVALID",
    ):
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )

    assert provider.calls == []


def test_retrieval_unavailable(
    rag,
    request_body,
    retriever,
    provider,
):
    retriever.search_authorized_with_context.side_effect = RetrievalUnavailableError(
        "RETRIEVAL_DATABASE_UNAVAILABLE"
    )

    with pytest.raises(RetrievalUnavailableError):
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )

    assert provider.calls == []


def test_revocation_before_inference(
    rag,
    request_body,
    provider,
    authorization,
):
    authorization.side_effect = HTTPException(status_code=403)

    with pytest.raises(HTTPException) as exc:
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )

    assert exc.value.status_code == 403
    assert provider.calls == []


def test_revocation_after_inference(
    rag,
    request_body,
    provider,
    authorization,
):
    authorization.side_effect = [
        None,
        None,
        HTTPException(status_code=403),
    ]

    with pytest.raises(HTTPException) as exc:
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )

    assert exc.value.status_code == 403
    assert len(provider.calls) == 1


def test_model_abstention(
    rag,
    request_body,
    provider,
    authorization,
):
    provider.output = '{"status":"insufficient_evidence","claims":[]}'

    response = rag.answer_authorized(
        IDENTITY,
        WORKSPACE_ID,
        request_body,
    )

    assert response.answer is None
    assert authorization.call_count == 3


def test_unsupported_claim_abstention(
    rag,
    request_body,
    provider,
    authorization,
):
    payload = json.loads(provider.output)

    payload["claims"][0]["text"] = "Machine learning guarantees perfect accuracy."

    provider.output = json.dumps(payload)

    response = rag.answer_authorized(
        IDENTITY,
        WORKSPACE_ID,
        request_body,
    )

    assert response.status == "insufficient_evidence"
    assert response.answer is None

    assert authorization.call_count == 3


def test_fabricated_citation_rejected(
    rag,
    request_body,
    provider,
    authorization,
):
    payload = json.loads(provider.output)

    payload["claims"][0]["evidence"][0]["citation_id"] = "S20"

    provider.output = json.dumps(payload)

    with pytest.raises(
        InvalidGenerationOutput,
        match="UNKNOWN_GENERATION_CITATION",
    ):
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )


def test_semantic_verifier_integration(
    retriever,
    provider,
    request_body,
    settings,
    authorization,
):
    payload = json.loads(provider.output)

    payload["claims"][0]["text"] = "Data is used in machine learning."

    provider.output = json.dumps(payload)

    rag = RAGService(
        retriever,
        GenerationEngine(provider, settings),
        context_window_tokens=8192,
        count_input_tokens=lambda request: 600,
        verifier=lambda claim, sources: "supported",
    )

    response = rag.answer_authorized(
        IDENTITY,
        WORKSPACE_ID,
        request_body,
    )

    assert response.answer == ("Data is used in machine learning. [S1]")

    assert "EXTRACTIVE MODE" not in provider.calls[0].prompt.system


def test_provider_failure(
    rag,
    request_body,
    provider,
    authorization,
):
    provider.output = TimeoutError("private model timeout")

    with pytest.raises(
        GenerationUnavailableError,
        match="^GENERATION_TIMEOUT$",
    ):
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )


def test_reauthorization_database_access(
    monkeypatch,
):
    factory = MagicMock()

    session = factory.begin.return_value.__enter__.return_value

    user = SimpleNamespace(id=uuid4())

    find = MagicMock(return_value=user)
    check = MagicMock()

    monkeypatch.setattr(service, "find_user", find)

    monkeypatch.setattr(
        service,
        "check_workspace_access",
        check,
    )

    reauthorize_workspace(
        factory,
        IDENTITY,
        WORKSPACE_ID,
    )

    find.assert_called_once_with(
        session,
        IDENTITY,
    )

    check.assert_called_once_with(
        session,
        user.id,
        WORKSPACE_ID,
        WorkspacePermission.READ_DOCUMENTS,
    )

    assert session.execute.call_count == 2


def test_reauthorization_missing_user(
    monkeypatch,
):
    factory = MagicMock()

    monkeypatch.setattr(
        service,
        "find_user",
        MagicMock(return_value=None),
    )

    with pytest.raises(HTTPException) as exc:
        reauthorize_workspace(
            factory,
            IDENTITY,
            WORKSPACE_ID,
        )

    assert exc.value.status_code == 404


def test_reauthorization_database_failure():
    factory = MagicMock()

    factory.begin.side_effect = SQLAlchemyError("private database connection error")

    with pytest.raises(
        GenerationUnavailableError,
        match="^GENERATION_AUTHORIZATION_UNAVAILABLE$",
    ):
        reauthorize_workspace(
            factory,
            IDENTITY,
            WORKSPACE_ID,
        )


def test_revocation_before_token_count(
    retriever,
    provider,
    settings,
    request_body,
    authorization,
):
    counter = MagicMock(return_value=600)

    authorization.side_effect = HTTPException(status_code=403)

    rag = RAGService(
        retriever,
        GenerationEngine(provider, settings),
        context_window_tokens=8192,
        count_input_tokens=counter,
    )

    with pytest.raises(HTTPException) as exc:
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )

    assert exc.value.status_code == 403
    counter.assert_not_called()
    assert provider.calls == []


def test_revocation_after_token_count(
    retriever,
    provider,
    settings,
    request_body,
    authorization,
):
    counter = MagicMock(return_value=600)

    authorization.side_effect = [
        None,
        HTTPException(status_code=403),
    ]

    rag = RAGService(
        retriever,
        GenerationEngine(provider, settings),
        context_window_tokens=8192,
        count_input_tokens=counter,
    )

    with pytest.raises(HTTPException) as exc:
        rag.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )

    assert exc.value.status_code == 403
    counter.assert_called_once()
    assert provider.calls == []


@pytest.mark.parametrize(
    "outputs,expected_status,expected_calls,expected_auth",
    [
        (
            ['{"selected_id":1}', '{"verdict":"accept"}'],
            "answered",
            2,
            5,
        ),
        (
            ['{"selected_id":0}'],
            "insufficient_evidence",
            1,
            3,
        ),
        (
            ['{"selected_id":1}', '{"verdict":"reject"}'],
            "insufficient_evidence",
            2,
            5,
        ),
    ],
)
def test_evidence_runtime_pipeline(
    retriever,
    settings,
    request_body,
    authorization,
    outputs,
    expected_status,
    expected_calls,
    expected_auth,
):
    provider = MagicMock()
    provider.count_input_tokens.return_value = 100
    provider.generate.side_effect = outputs

    runtime = GenerationRuntime(
        retriever,
        settings,
        GenerationRuntimeSettings(_env_file=None),
        provider=provider,
    )

    response = runtime.answer_authorized(
        IDENTITY,
        WORKSPACE_ID,
        request_body,
    )

    assert response.status == expected_status
    assert provider.generate.call_count == expected_calls
    assert provider.count_input_tokens.call_count == expected_calls
    assert authorization.call_count == expected_auth

    if expected_status == "answered":
        assert response.answer == "Machine learning uses data. [S1]"
    else:
        assert response.answer is None
        assert not response.claims


@pytest.mark.parametrize(
    "revocation_index,expected_calls",
    [
        (0, 0),
        (1, 0),
        (2, 1),
        (3, 1),
        (4, 2),
    ],
)
def test_evidence_runtime_membership_revocation(
    retriever,
    settings,
    request_body,
    authorization,
    revocation_index,
    expected_calls,
):
    provider = MagicMock()
    provider.count_input_tokens.return_value = 100
    provider.generate.side_effect = [
        '{"selected_id":1}',
        '{"verdict":"accept"}',
    ]

    authorization.side_effect = [
        *([None] * revocation_index),
        HTTPException(status_code=403),
    ]

    runtime = GenerationRuntime(
        retriever,
        settings,
        GenerationRuntimeSettings(_env_file=None),
        provider=provider,
    )

    with pytest.raises(HTTPException) as exc:
        runtime.answer_authorized(
            IDENTITY,
            WORKSPACE_ID,
            request_body,
        )

    assert exc.value.status_code == 403
    assert provider.generate.call_count == expected_calls
