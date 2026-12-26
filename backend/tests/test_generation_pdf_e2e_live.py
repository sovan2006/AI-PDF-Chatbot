import os
import time
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from test_ingestion_worker_integration import create_document as create_document
from test_ingestion_worker_integration import make_native_pdf
from test_ingestion_worker_integration import storage as storage
from test_ingestion_worker_integration import worker_factory as worker_factory

from app.db.models import (
    DocumentChunk,
    DocumentChunkEmbedding,
    DocumentPage,
    User,
    WorkspaceMember,
)
from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.runtime import load_embedding_engine
from app.embeddings.settings import EmbeddingSettings
from app.generation.runtime import (
    GenerationRuntime,
    GenerationRuntimeSettings,
)
from app.generation.settings import GenerationSettings
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.query import QueryEmbedder
from app.retrieval.settings import RetrievalSettings
from app.schemas.generation import GenerationRequest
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


def test_real_pdf_to_grounded_answer(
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

        query_started = time.perf_counter()

        response = runtime.answer_authorized(
            identity,
            record.workspace_id,
            GenerationRequest(
                query="What improves document retrieval?",
                answer_language="en",
                top_k=2,
                document_ids=(record.document_id,),
            ),
        )

        answer_seconds = time.perf_counter() - query_started

        assert response.status == "answered"
        assert len(response.claims) == 1
        assert response.claims[0].text == expected
        assert len(response.citations) == 1

        citation = response.citations[0]

        assert citation.document_id == record.document_id
        assert citation.page_number == 2
        assert citation.original_filename == "integration-test.pdf"

        evidence = response.claims[0].evidence[0]

        assert evidence.citation_id == citation.citation_id
        assert evidence.quote == expected

        with worker_factory() as session:
            source_page = session.scalar(
                select(DocumentPage).where(
                    DocumentPage.document_id == record.document_id,
                    DocumentPage.page_number == citation.page_number,
                )
            )

            assert source_page is not None

            source_span = source_page.normalized_text[
                citation.start_char : citation.end_char
            ]

            assert evidence.quote in source_span

        print("Real hybrid retrieval and generation: PASSED")
        print("Exact PDF citation validation: PASSED")
        print(f"Answer: {response.answer}")
        print(f"Page: {citation.page_number}")
        print(f"RAG latency: {answer_seconds:.2f}s")

        unsupported = runtime.answer_authorized(
            identity,
            record.workspace_id,
            GenerationRequest(
                query="What is the warranty period for a dishwasher?",
                answer_language="en",
                top_k=2,
                document_ids=(record.document_id,),
            ),
        )

        assert unsupported.status == "insufficient_evidence"
        assert unsupported.answer is None
        assert not unsupported.claims
        assert not unsupported.citations

        print("Unsupported question abstention: PASSED")
        print(f"Full pipeline latency: {time.perf_counter() - started:.2f}s")
        print("REAL PDF-TO-ANSWER PIPELINE: PASSED")

    finally:
        with worker_factory.begin() as cleanup:
            cleanup.execute(
                delete(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == record.workspace_id,
                    WorkspaceMember.user_id == user_id,
                )
            )

            cleanup.execute(delete(User).where(User.id == user_id))
