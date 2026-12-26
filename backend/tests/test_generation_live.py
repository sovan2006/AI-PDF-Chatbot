import os
import time
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_retrieval_authorization_db import retrieval_case as retrieval_case
from test_retrieval_dense import VECTOR_A, add_chunk

from app.core.config import Settings
from app.db.models import Document
from app.generation.runtime import (
    GenerationRuntime,
    GenerationRuntimeSettings,
)
from app.generation.settings import GenerationSettings
from app.main import create_app
from app.retrieval.citations import build_retrieval_response
from app.schemas.retrieval import RetrievalRequest
from app.security.jwt import JWTVerifier

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1"
    or os.getenv("DOCUMIND_RUN_GENERATION_TESTS") != "1",
    reason="Live generation requires explicit opt-in.",
)


@pytest.fixture
def live_client(retrieval_case, chunk_engine):
    with retrieval_case.factory.begin() as session:
        document = session.get(
            Document,
            retrieval_case.home_document,
        )

        assert document is not None

        add_chunk(
            session,
            document,
            3,
            [VECTOR_A],
            text="Machine learning improves document retrieval.",
        )

    verifier = MagicMock(spec=JWTVerifier)

    def verify(token):
        if token == "foreign-test-token":
            return retrieval_case.foreign_identity

        assert token == "home-test-token"

        return retrieval_case.identity

    verifier.verify.side_effect = verify

    generation_settings = GenerationSettings(
        _env_file=None,
        enabled=True,
        max_output_tokens=512,
        timeout_seconds=60,
    )

    runtime_settings = GenerationRuntimeSettings(
        _env_file=None,
        llama_port=8089,
        context_window_tokens=4096,
        safety_margin_tokens=128,
        request_timeout_seconds=120,
    )

    app = create_app(
        Settings(
            environment="testing",
            _env_file=None,
        ),
        database_engine=chunk_engine,
        auth_verifier=verifier,
    )

    with TestClient(
        app,
        raise_server_exceptions=False,
    ) as client:
        app.state.retrieval_service = retrieval_case.service

        app.state.generation_runtime = GenerationRuntime(
            retrieval_case.service,
            generation_settings,
            runtime_settings,
        )

        yield client


def endpoint(workspace_id):
    return f"/api/v1/workspaces/{workspace_id}/generation/answer"


def test_real_grounded_generation(
    live_client,
    retrieval_case,
):
    retrieval = build_retrieval_response(
        retrieval_case.service.search_authorized_with_context(
            retrieval_case.identity,
            retrieval_case.home_workspace,
            RetrievalRequest(
                query="What improves document retrieval?",
                top_k=5,
            ),
        )
    )

    assert any(
        "Machine learning improves document retrieval." in passage.text
        for passage in retrieval.passages
    ), "EXPECTED_EVIDENCE_NOT_RETRIEVED"

    print("EXPECTED EVIDENCE RETRIEVAL: PASSED")

    started = time.perf_counter()

    response = live_client.post(
        endpoint(retrieval_case.home_workspace),
        headers={"Authorization": "Bearer home-test-token"},
        json={
            "query": "What improves document retrieval?",
            "top_k": 5,
            "answer_language": "en",
        },
    )

    elapsed = time.perf_counter() - started

    print("\nResponse status:", response.status_code)
    print("Response:", response.text)
    print(f"Total RAG latency: {elapsed:.2f}s")

    assert response.status_code == 200

    result = response.json()

    assert result["status"] == "answered"
    assert result["claims"]
    assert result["citations"]

    assert "machine learning" in result["answer"].lower()

    assert all(
        citation["document_id"] == str(retrieval_case.home_document)
        for citation in result["citations"]
    )

    assert "confidential foreign content" not in (response.text.lower())

    assert response.headers["Cache-Control"] == "no-store"

    print("REAL RAG GENERATION: PASSED")
    print("SOURCE CITATION VALIDATION: PASSED")
    print("WORKSPACE ISOLATION: PASSED")


def test_real_insufficient_evidence(
    live_client,
    retrieval_case,
):
    response = live_client.post(
        endpoint(retrieval_case.home_workspace),
        headers={"Authorization": "Bearer home-test-token"},
        json={
            "query": ("What is the warranty period for a dishwasher?"),
            "answer_language": "en",
        },
    )

    print("\nAbstention response:", response.text)

    assert response.status_code == 200

    result = response.json()

    assert result["status"] == "insufficient_evidence"
    assert result["answer"] is None
    assert result["claims"] == []
    assert result["citations"] == []

    print("REAL GENERATION ABSTENTION: PASSED")


def test_cross_workspace_generation_denied(
    live_client,
    retrieval_case,
):
    response = live_client.post(
        endpoint(retrieval_case.home_workspace),
        headers={"Authorization": "Bearer foreign-test-token"},
        json={"query": "machine learning"},
    )

    assert response.status_code in {403, 404}

    assert "machine learning" not in response.text.lower()

    assert response.headers["Cache-Control"] == "no-store"

    print("\nCROSS-WORKSPACE GENERATION: DENIED")


def test_unauthenticated_generation_denied(
    live_client,
    retrieval_case,
):
    response = live_client.post(
        endpoint(retrieval_case.home_workspace),
        json={"query": "machine learning"},
    )

    assert response.status_code == 401

    print("\nUNAUTHENTICATED GENERATION: DENIED")
