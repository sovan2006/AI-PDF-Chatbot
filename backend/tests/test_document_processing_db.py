from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_retrieval_authorization_db import (
    retrieval_case as retrieval_case,
)
from test_retrieval_dense import (
    VECTOR_A,
    add_chunk,
    create_document,
)

from app.api.v1.documents import router


def build_client(case):
    application = FastAPI()

    application.include_router(
        router,
        prefix="/api/v1",
    )

    application.state.session_factory = case.factory

    application.state.auth_verifier = SimpleNamespace(verify=lambda _: case.identity)

    return TestClient(application)


def path(workspace, document):
    return f"/api/v1/workspaces/{workspace}/documents/{document}/processing"


HEADERS = {"Authorization": "Bearer test-token"}


def test_processing_requires_authentication(retrieval_case):
    case = retrieval_case

    with build_client(case) as client:
        response = client.get(path(case.home_workspace, case.home_document))

    assert response.status_code == 401


def test_partial_embedding_status(retrieval_case):
    case = retrieval_case

    with build_client(case) as client:
        response = client.get(
            path(case.home_workspace, case.home_document),
            headers=HEADERS,
        )

    assert response.status_code == 200

    data = response.json()

    assert data["chunk_count"] == 2
    assert data["embedded_chunks"] == 1
    assert data["status"] == "awaiting_embeddings"
    assert response.headers["Cache-Control"] == "no-store"


def test_foreign_workspace_denied(retrieval_case):
    case = retrieval_case

    with build_client(case) as client:
        response = client.get(
            path(case.foreign_workspace, case.foreign_document),
            headers=HEADERS,
        )

    assert response.status_code == 404


def test_foreign_document_denied(retrieval_case):
    case = retrieval_case

    with build_client(case) as client:
        response = client.get(
            path(case.home_workspace, case.foreign_document),
            headers=HEADERS,
        )

    assert response.status_code == 404


def test_unknown_document_denied(retrieval_case):
    case = retrieval_case

    with build_client(case) as client:
        response = client.get(
            path(case.home_workspace, uuid4()),
            headers=HEADERS,
        )

    assert response.status_code == 404


def test_indexed_document(retrieval_case):
    case = retrieval_case

    with case.factory.begin() as session:
        document = create_document(
            session,
            workspace_id=case.home_workspace,
        )

        add_chunk(session, document, 1, [VECTOR_A])
        document_id = document.id

    with build_client(case) as client:
        response = client.get(
            path(case.home_workspace, document_id),
            headers=HEADERS,
        )

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "indexed"
    assert data["chunk_count"] == 1
    assert data["embedded_chunks"] == 1


def test_gapped_segments_not_counted_as_indexed(retrieval_case):
    from datetime import UTC, datetime

    from test_retrieval_dense import digest

    from app.db.models import DocumentChunk, DocumentChunkEmbedding, DocumentPage
    from app.embeddings.profile import EMBEDDING_PROFILE

    case = retrieval_case
    text = "First part. Gap middle. Final part."

    with case.factory.begin() as session:
        document = create_document(
            session,
            workspace_id=case.home_workspace,
        )
        now = datetime.now(UTC)
        session.add(
            DocumentPage(
                document_id=document.id,
                page_number=1,
                raw_text=text,
                needs_ocr=False,
                normalized_text=text,
                normalization_status="usable",
                normalization_version=1,
                normalized_at=now,
                text_source="native",
                ocr_status="not_required",
                ocr_processed_at=now,
            )
        )
        session.flush()
        chunk = DocumentChunk(
            document_id=document.id,
            chunk_index=1,
            page_number=1,
            page_chunk_index=1,
            start_char=0,
            end_char=len(text),
            text=text,
            sha256=digest(text),
            text_source="native",
            normalization_status="usable",
            chunking_version=1,
        )
        session.add(chunk)
        session.flush()

        # Deliberately omit middle characters [10..24] so coverage is gapped.
        for seg_idx, (start, end) in enumerate(((0, 10), (24, len(text))), start=1):
            session.add(
                DocumentChunkEmbedding(
                    document_id=document.id,
                    chunk_index=1,
                    profile_id=EMBEDDING_PROFILE.profile_id,
                    segment_index=seg_idx,
                    chunk_sha256=chunk.sha256,
                    segment_sha256=digest(text[start:end]),
                    start_char=start,
                    end_char=end,
                    token_count=4,
                    embedding=list(VECTOR_A),
                )
            )
        document_id = document.id

    with build_client(case) as client:
        response = client.get(
            path(case.home_workspace, document_id),
            headers=HEADERS,
        )

    assert response.status_code == 200
    data = response.json()
    assert data["chunk_count"] == 1
    assert data["embedded_chunks"] == 0
    assert data["status"] == "awaiting_embeddings"
