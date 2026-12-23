import math
import os
import time

import pytest
from sqlalchemy import delete, func, select
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import document as document
from test_document_chunk_schema import make_chunk
from test_document_chunk_schema import session as session

from app.db.models import (
    Document,
    DocumentChunkEmbedding,
    EmbeddingJob,
    Workspace,
)
from app.db.session import build_session_factory
from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.runtime import load_embedding_engine
from app.embeddings.settings import EmbeddingSettings
from app.services.embedding_queue import enqueue_job
from app.services.embedding_worker import (
    register_profile,
    run_one,
)

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1"
    or os.getenv("DOCUMIND_RUN_EMBEDDING_TESTS") != "1",
    reason="Live model and database tests require explicit opt-in.",
)


def test_real_embedding_worker(
    session,
    document,
    chunk_engine,
):
    factory = build_session_factory(chunk_engine)

    started = time.perf_counter()

    settings = EmbeddingSettings(
        enabled=True,
        device="cpu",
        cpu_threads=4,
        batch_size=4,
    )

    engine = load_embedding_engine(settings)

    model_load_seconds = time.perf_counter() - started

    assert engine.profile == EMBEDDING_PROFILE

    document_id = document.id
    workspace_id = document.workspace_id

    chunk = make_chunk(document_id)
    session.add(chunk)
    session.flush()

    profile_id = register_profile(
        session,
        engine.profile,
    )

    job_id = enqueue_job(
        session,
        document_id,
        chunk.chunk_index,
        profile_id,
    )

    session.commit()

    try:
        started = time.perf_counter()

        result = run_one(
            factory,
            engine,
            workspace_id=workspace_id,
            lease_seconds=120,
        )

        elapsed = time.perf_counter() - started

        assert result.status == "succeeded"
        assert result.job_id == job_id
        assert result.segment_count >= 1

        query_vector = engine.embed_query("DocuMind AI")

        assert len(query_vector) == 384

        with factory() as verification:
            job = verification.get(
                EmbeddingJob,
                job_id,
            )

            assert job.status == "succeeded"
            assert job.attempts == 1
            assert job.lease_token is None
            assert job.lease_expires_at is None
            assert job.finished_at is not None

            rows = verification.execute(
                select(
                    DocumentChunkEmbedding.segment_index,
                    func.public.vector_dims(DocumentChunkEmbedding.embedding),
                    func.public.vector_norm(DocumentChunkEmbedding.embedding),
                    DocumentChunkEmbedding.embedding.cosine_distance(
                        list(query_vector)
                    ),
                )
                .where(
                    DocumentChunkEmbedding.document_id == document_id,
                    DocumentChunkEmbedding.profile_id == profile_id,
                )
                .order_by(DocumentChunkEmbedding.segment_index)
            ).all()

            assert len(rows) == result.segment_count

            for index, dimensions, norm, distance in rows:
                assert index >= 1
                assert dimensions == 384
                assert 0.999 <= norm <= 1.001
                assert math.isfinite(distance)
                assert -0.001 <= distance <= 2.001

            print(f"\nModel load: {model_load_seconds:.3f}s")
            print(f"Worker execution: {elapsed:.3f}s")
            print(f"Profile ID: {profile_id}")
            print(f"Stored segments: {len(rows)}")
            print("Vector dimensions: 384")
            print("Vector normalization: PASSED")
            print("PostgreSQL cosine distance: PASSED")
            print("Job completion: PASSED")
            print("REAL MODEL TO PGVECTOR: PASSED")

    finally:
        session.rollback()

        with factory.begin() as cleanup:
            cleanup.execute(
                delete(Document).where(
                    Document.id == document_id,
                    Document.workspace_id == workspace_id,
                )
            )

            cleanup.execute(delete(Workspace).where(Workspace.id == workspace_id))
