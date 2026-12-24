import hashlib
import os
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import session as session

from app.db.models import (
    Document,
    DocumentChunk,
    DocumentChunkEmbedding,
    DocumentPage,
    Workspace,
)
from app.db.models.ingestion_job import IngestionJob
from app.embeddings.profile import EMBEDDING_PROFILE
from app.retrieval.dense import dense_search
from app.retrieval.query import QueryEmbedding
from app.services.embedding_worker import register_profile
from app.storage.base import document_storage_key

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)

PROFILE = EMBEDDING_PROFILE.profile_id

VECTOR_A = (1.0, 0.0) + (0.0,) * 382
VECTOR_B = (0.0, 1.0) + (0.0,) * 382
VECTOR_C = (-1.0, 0.0) + (0.0,) * 382

QUERY = QueryEmbedding(PROFILE, VECTOR_A)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture
def profile_id(session):
    return register_profile(session, EMBEDDING_PROFILE)


def create_document(
    session,
    workspace_id=None,
    *,
    status="stored",
    ingestion_status="succeeded",
):
    if workspace_id is None:
        workspace = Workspace(
            id=uuid4(),
            name="Dense Retrieval Test",
        )
        session.add(workspace)
        session.flush()
        workspace_id = workspace.id

    document_id = uuid4()

    document = Document(
        id=document_id,
        workspace_id=workspace_id,
        original_filename="retrieval-test.pdf",
        content_type="application/pdf",
        size_bytes=1024,
        sha256=digest(str(document_id)),
        storage_key=document_storage_key(
            workspace_id,
            document_id,
        ),
        status=status,
    )

    session.add(document)
    session.flush()

    session.add(
        IngestionJob(
            document_id=document.id,
            status=ingestion_status,
            attempts=1 if ingestion_status == "succeeded" else 0,
            finished_at=(
                datetime.now(UTC) if ingestion_status == "succeeded" else None
            ),
        )
    )
    session.flush()

    return document


def add_chunk(
    session,
    document,
    index,
    vectors,
    *,
    profile_id=PROFILE,
):
    text = "Machine learning বাংলা हिंदी retrieval"
    page_text = "Prefix " + text
    now = datetime.now(UTC)

    session.add(
        DocumentPage(
            document_id=document.id,
            page_number=index,
            raw_text=page_text,
            needs_ocr=False,
            normalized_text=page_text,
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
        chunk_index=index,
        page_number=index,
        page_chunk_index=1,
        start_char=7,
        end_char=7 + len(text),
        text=text,
        sha256=digest(text),
        text_source="native",
        normalization_status="usable",
        chunking_version=1,
    )

    session.add(chunk)
    session.flush()

    for segment_index, vector in enumerate(vectors, start=1):
        start = segment_index - 1

        session.add(
            DocumentChunkEmbedding(
                document_id=document.id,
                chunk_index=index,
                profile_id=profile_id,
                segment_index=segment_index,
                chunk_sha256=chunk.sha256,
                segment_sha256=digest(text[start:]),
                start_char=start,
                end_char=len(text),
                token_count=8,
                embedding=list(vector),
            )
        )

    session.flush()

    return chunk


@pytest.fixture
def dataset(session, profile_id):
    document = create_document(session)

    add_chunk(session, document, 1, [VECTOR_B, VECTOR_A])
    add_chunk(session, document, 2, [VECTOR_B])
    add_chunk(session, document, 3, [VECTOR_C])

    return document


def test_dense_ranking(session, dataset):
    hits = dense_search(
        session,
        dataset.workspace_id,
        QUERY,
    )

    assert [hit.chunk_index for hit in hits] == [1, 2, 3]

    assert [hit.distance for hit in hits] == pytest.approx([0.0, 1.0, 2.0])

    assert hits[0].similarity == pytest.approx(1.0)


def test_best_segment_and_citations(session, dataset):
    hits = dense_search(
        session,
        dataset.workspace_id,
        QUERY,
    )

    assert len(hits) == 3

    first = hits[0]

    assert first.segment_index == 2
    assert first.segment_start_char == 1
    assert first.chunk_start_char == 7
    assert first.page_number == 1
    assert first.document_id == dataset.id
    assert first.original_filename == "retrieval-test.pdf"
    assert first.chunk_end_char - first.chunk_start_char == len(first.text)


def test_result_limit(session, dataset):
    hits = dense_search(
        session,
        dataset.workspace_id,
        QUERY,
        limit=1,
    )

    assert len(hits) == 1
    assert hits[0].chunk_index == 1


def test_workspace_isolation(session, dataset):
    foreign = create_document(session)
    add_chunk(session, foreign, 1, [VECTOR_A])

    hits = dense_search(
        session,
        dataset.workspace_id,
        QUERY,
    )

    assert len(hits) == 3
    assert all(hit.document_id == dataset.id for hit in hits)


def test_document_filter(session, dataset):
    second = create_document(
        session,
        dataset.workspace_id,
    )

    add_chunk(session, second, 1, [VECTOR_A])

    hits = dense_search(
        session,
        dataset.workspace_id,
        QUERY,
        document_ids=(second.id,),
    )

    assert len(hits) == 1
    assert hits[0].document_id == second.id


def test_foreign_document_filter(session, dataset):
    foreign = create_document(session)
    add_chunk(session, foreign, 1, [VECTOR_A])

    assert (
        dense_search(
            session,
            dataset.workspace_id,
            QUERY,
            document_ids=(foreign.id,),
        )
        == ()
    )


@pytest.mark.parametrize(
    "status",
    ["pending", "failed", "deleting"],
)
def test_excludes_ineligible_documents(session, dataset, status):
    excluded = create_document(
        session,
        dataset.workspace_id,
        status=status,
    )

    add_chunk(session, excluded, 1, [VECTOR_A])

    hits = dense_search(
        session,
        dataset.workspace_id,
        QUERY,
    )

    assert len(hits) == 3
    assert all(hit.document_id != excluded.id for hit in hits)


def test_excludes_incomplete_ingestion(session, dataset):
    incomplete = create_document(
        session,
        dataset.workspace_id,
        ingestion_status="queued",
    )

    add_chunk(session, incomplete, 1, [VECTOR_A])

    hits = dense_search(
        session,
        dataset.workspace_id,
        QUERY,
    )

    assert all(hit.document_id != incomplete.id for hit in hits)


def test_profile_isolation(session, dataset):
    alternative = replace(
        EMBEDDING_PROFILE,
        model_id=f"test/retrieval-{uuid4().hex}",
    )

    alternative_id = register_profile(session, alternative)

    add_chunk(
        session,
        dataset,
        4,
        [VECTOR_A],
        profile_id=alternative_id,
    )

    hits = dense_search(
        session,
        dataset.workspace_id,
        QUERY,
    )

    assert [hit.chunk_index for hit in hits] == [1, 2, 3]


def test_deterministic_ties(session, dataset):
    add_chunk(session, dataset, 4, [VECTOR_A])

    first = dense_search(session, dataset.workspace_id, QUERY)
    second = dense_search(session, dataset.workspace_id, QUERY)

    assert first == second
    assert [hit.chunk_index for hit in first[:2]] == [1, 4]


def test_empty_workspace(session):
    assert dense_search(session, uuid4(), QUERY) == ()


@pytest.mark.parametrize("limit", [0, 201, True, 1.5])
def test_invalid_limit(session, limit):
    with pytest.raises(ValueError, match="INVALID_RETRIEVAL_LIMIT"):
        dense_search(session, uuid4(), QUERY, limit=limit)


def test_invalid_workspace(session):
    with pytest.raises(ValueError, match="INVALID_WORKSPACE_ID"):
        dense_search(session, "invalid", QUERY)


def test_invalid_query_type(session):
    with pytest.raises(ValueError, match="INVALID_QUERY_EMBEDDING"):
        dense_search(session, uuid4(), None)


def test_invalid_profile(session):
    query = QueryEmbedding("0" * 64, VECTOR_A)

    with pytest.raises(ValueError, match="INVALID_EMBEDDING_PROFILE"):
        dense_search(session, uuid4(), query)


@pytest.mark.parametrize(
    "vector",
    [
        (1.0,),
        (float("nan"),) + (0.0,) * 383,
        (float("inf"),) + (0.0,) * 383,
        (True,) + (0.0,) * 383,
    ],
)
def test_invalid_vector(session, vector):
    query = QueryEmbedding(PROFILE, vector)

    with pytest.raises(ValueError, match="INVALID_QUERY_VECTOR"):
        dense_search(session, uuid4(), query)


def test_invalid_vector_norm(session):
    query = QueryEmbedding(PROFILE, (0.0,) * 384)

    with pytest.raises(ValueError, match="INVALID_QUERY_VECTOR_NORM"):
        dense_search(session, uuid4(), query)


@pytest.mark.parametrize(
    "document_ids",
    [
        (),
        ("invalid",),
        tuple(uuid4() for _ in range(51)),
    ],
)
def test_invalid_document_filter(session, document_ids):
    with pytest.raises(ValueError, match="INVALID_DOCUMENT_FILTER"):
        dense_search(
            session,
            uuid4(),
            QUERY,
            document_ids=document_ids,
        )


def test_duplicate_document_filter(session):
    document_id = uuid4()

    with pytest.raises(ValueError, match="INVALID_DOCUMENT_FILTER"):
        dense_search(
            session,
            uuid4(),
            QUERY,
            document_ids=(document_id, document_id),
        )
