import os
import time
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from test_ingestion_worker_integration import create_document as create_document
from test_ingestion_worker_integration import make_native_pdf
from test_ingestion_worker_integration import storage as storage
from test_ingestion_worker_integration import worker_factory as worker_factory

from app.core.config import Settings
from app.db.models import (
    DocumentChunk,
    DocumentChunkEmbedding,
    DocumentPage,
    User,
    WorkspaceMember,
)
from app.db.models.conversation_turn_source import ConversationTurnSource
from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.runtime import load_embedding_engine
from app.embeddings.settings import EmbeddingSettings
from app.generation.runtime import (
    GenerationRuntime,
    GenerationRuntimeSettings,
)
from app.generation.settings import GenerationSettings
from app.main import create_app
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.query import QueryEmbedder
from app.retrieval.settings import RetrievalSettings
from app.security.jwt import AuthenticatedIdentity
from app.services.embedding_queue import enqueue_job
from app.services.embedding_worker import register_profile, run_one
from app.workers.ingestion import run_once

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1"
    or os.getenv("DOCUMIND_RUN_EMBEDDING_TESTS") != "1"
    or os.getenv("DOCUMIND_RUN_GENERATION_TESTS") != "1",
    reason="Full live pipeline requires explicit opt-in.",
)


def test_real_pdf_to_conversation_http(
    worker_factory,
    storage,
    create_document,
):
    started = time.perf_counter()

    expected = "Machine learning improves document retrieval."

    pdf = make_native_pdf(
        "The dashboard uses a blue theme.",
        expected,
    )

    record = create_document(pdf)

    print("\nPDF storage: PASSED")

    ingestion = run_once(
        worker_factory,
        storage,
        workspace_id=record.workspace_id,
        lease_seconds=600,
    )

    assert ingestion.status == "succeeded", ingestion
    assert ingestion.document_id == record.document_id

    with worker_factory() as session:
        pages = session.scalars(
            select(DocumentPage)
            .where(DocumentPage.document_id == record.document_id)
            .order_by(DocumentPage.page_number)
        ).all()

        assert len(pages) == 2
        assert expected in pages[1].normalized_text

        chunks = session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == record.document_id)
            .order_by(DocumentChunk.chunk_index)
        ).all()

        assert chunks
        assert any(expected in chunk.text for chunk in chunks)

        chunk_indices = tuple(chunk.chunk_index for chunk in chunks)

    print("PDF extraction: PASSED")
    print("Page normalization: PASSED")
    print(f"Persisted chunks: {len(chunk_indices)}")

    embedding_settings = EmbeddingSettings(
        _env_file=None,
        enabled=True,
        device="cpu",
        cpu_threads=2,
        batch_size=1,
    )

    engine = load_embedding_engine(embedding_settings)

    assert engine.profile == EMBEDDING_PROFILE

    with worker_factory.begin() as session:
        profile_id = register_profile(
            session,
            engine.profile,
        )

        for index in chunk_indices:
            enqueue_job(
                session,
                record.document_id,
                index,
                profile_id,
            )

    for _ in chunk_indices:
        result = run_one(
            worker_factory,
            engine,
            workspace_id=record.workspace_id,
            lease_seconds=120,
        )

        assert result.status == "succeeded", result

    with worker_factory() as session:
        embeddings = session.scalars(
            select(DocumentChunkEmbedding).where(
                DocumentChunkEmbedding.document_id == record.document_id,
                DocumentChunkEmbedding.profile_id == profile_id,
            )
        ).all()

        assert len(embeddings) >= len(chunk_indices)

        for embedding in embeddings:
            assert len(embedding.embedding) == 384

    print("Real embedding generation: PASSED")
    print("Vector dimensions: 384")
    print("PGVector persistence: PASSED")

    identity = AuthenticatedIdentity(
        issuer="https://identity.example/",
        subject=f"pdf-e2e-{uuid4()}",
    )

    user_id = uuid4()

    try:
        with worker_factory.begin() as session:
            session.add(
                User(
                    id=user_id,
                    auth_issuer=identity.issuer,
                    auth_subject=identity.subject,
                )
            )

            session.flush()

            session.add(
                WorkspaceMember(
                    workspace_id=record.workspace_id,
                    user_id=user_id,
                    role="owner",
                )
            )

        retrieval_settings = RetrievalSettings(
            _env_file=None,
            enabled=True,
        )

        query_embedder = QueryEmbedder(
            settings=retrieval_settings,
            embedding_settings=embedding_settings,
            loader=lambda _: engine,
        )

        retriever = HybridRetriever(
            worker_factory,
            retrieval_settings,
            embedder=query_embedder,
        )

        runtime = GenerationRuntime(
            retriever,
            GenerationSettings(
                _env_file=None,
                enabled=True,
            ),
            GenerationRuntimeSettings(
                _env_file=None,
                llama_port=8089,
                context_window_tokens=4096,
                request_timeout_seconds=120,
            ),
        )

        verifier = MagicMock()
        verifier.verify.return_value = identity

        application = create_app(
            Settings(
                environment="testing",
                _env_file=None,
            ),
            database_engine=MagicMock(spec=Engine),
            auth_verifier=verifier,
        )

        headers = {"Authorization": "Bearer live-test-token"}

        base = f"/api/v1/workspaces/{record.workspace_id}/conversations"

        with TestClient(
            application,
            raise_server_exceptions=False,
        ) as client:
            application.state.session_factory = worker_factory
            application.state.generation_runtime = runtime

            unauthorized = client.get(base)
            assert unauthorized.status_code == 401

            print("Authentication requirement: PASSED")

            created = client.post(
                base,
                headers=headers,
                json={"title": "Live PDF conversation"},
            )

            assert created.status_code == 201, created.text
            assert created.headers["Cache-Control"] == "no-store"

            conversation = f"{base}/{created.json()['id']}"
            turns = f"{conversation}/turns"

            print("Conversation creation API: PASSED")

            body = {
                "client_request_id": str(uuid4()),
                "query": "What improves document retrieval?",
                "answer_language": "en",
                "top_k": 2,
                "document_ids": [str(record.document_id)],
            }

            with patch.object(
                runtime,
                "answer_authorized",
                wraps=runtime.answer_authorized,
            ) as inference:
                query_started = time.perf_counter()

                answered = client.post(
                    turns,
                    headers=headers,
                    json=body,
                )

                answer_seconds = time.perf_counter() - query_started

                assert answered.status_code == 200, answered.text
                assert answered.headers["Cache-Control"] == "no-store"
                assert answered.headers["X-Request-ID"]

                first = answered.json()

                assert first["status"] == "answered", first
                assert first["sequence_number"] == 1

                response = first["response"]

                assert len(response["claims"]) == 1
                assert response["claims"][0]["text"] == expected
                assert len(response["citations"]) == 1

                citation = response["citations"][0]

                assert citation["document_id"] == str(record.document_id)
                assert citation["page_number"] == 2
                assert citation["original_filename"] == ("integration-test.pdf")

                evidence = response["claims"][0]["evidence"][0]

                assert evidence["citation_id"] == citation["citation_id"]
                assert evidence["quote"] == expected

                with worker_factory() as session:
                    registry = session.scalars(
                        select(ConversationTurnSource).where(
                            ConversationTurnSource.turn_id == UUID(first["id"])
                        )
                    ).all()

                    assert len(registry) == 1
                    assert registry[0].document_id == record.document_id
                    assert registry[0].workspace_id == record.workspace_id
                    assert registry[0].citation_id == citation["citation_id"]
                    assert registry[0].page_number == 2
                    assert registry[0].start_char == citation["start_char"]
                    assert registry[0].end_char == citation["end_char"]

                    page = session.scalar(
                        select(DocumentPage).where(
                            DocumentPage.document_id == record.document_id,
                            DocumentPage.page_number == 2,
                        )
                    )

                    assert page is not None

                    span = page.normalized_text[
                        citation["start_char"] : citation["end_char"]
                    ]

                    assert expected in span

                print("Real HTTP grounded answer: PASSED")
                print("Persisted citation registry: PASSED")
                print("Exact PDF evidence: PASSED")

                replay = client.post(
                    turns,
                    headers=headers,
                    json=body,
                )

                assert replay.status_code == 200
                assert replay.json() == first
                assert inference.call_count == 1

                print("Replay without duplicate inference: PASSED")

                unsupported = client.post(
                    turns,
                    headers=headers,
                    json={
                        **body,
                        "client_request_id": str(uuid4()),
                        "query": ("What is the warranty period for a dishwasher?"),
                    },
                )

                assert unsupported.status_code == 200, unsupported.text

                second = unsupported.json()

                assert second["status"] == "insufficient_evidence"
                assert second["sequence_number"] == 2
                assert second["response"]["answer"] is None
                assert not second["response"]["claims"]
                assert not second["response"]["citations"]
                assert inference.call_count == 2

                print("Persisted abstention: PASSED")

            read = client.get(
                f"{turns}/{first['id']}",
                headers=headers,
            )

            assert read.status_code == 200
            assert read.json() == first

            history = client.get(
                turns,
                headers=headers,
            )

            assert history.status_code == 200
            assert history.json()["items"] == [second, first]

            print("Conversation history retrieval: PASSED")

            renamed = client.patch(
                conversation,
                headers=headers,
                json={"title": "Verified live HTTP conversation"},
            )

            assert renamed.status_code == 200
            assert renamed.json()["title"] == ("Verified live HTTP conversation")

            removed = client.delete(
                conversation,
                headers=headers,
            )

            assert removed.status_code == 204
            assert removed.content == b""

            missing = client.get(
                conversation,
                headers=headers,
            )

            assert missing.status_code == 404
            assert missing.headers["Cache-Control"] == "no-store"

            print("Conversation rename and deletion: PASSED")

        print(f"HTTP RAG latency: {answer_seconds:.2f}s")
        print(f"Full pipeline latency: {time.perf_counter() - started:.2f}s")

        print("REAL PDF-TO-CONVERSATION HTTP PIPELINE: PASSED")

    finally:
        with worker_factory.begin() as cleanup:
            cleanup.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == record.workspace_id,
                    WorkspaceMember.user_id == user_id,
                )
            )

            cleanup.execute(delete(User).where(User.id == user_id))
