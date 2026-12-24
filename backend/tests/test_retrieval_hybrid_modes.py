import os

import pytest
from pydantic import ValidationError
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import session as session
from test_retrieval_dense import QUERY, create_document
from test_retrieval_hybrid import dataset as dataset

from app.retrieval.hybrid import search_candidates
from app.retrieval.settings import RetrievalSettings
from app.schemas.retrieval import RetrievalRequest


def test_default_sparse_mode(monkeypatch):
    monkeypatch.delenv(
        "DOCUMIND_RETRIEVAL_SPARSE_MATCH_MODE",
        raising=False,
    )

    settings = RetrievalSettings(_env_file=None)

    assert settings.sparse_match_mode == "strict"


def test_sparse_mode_environment(monkeypatch):
    monkeypatch.setenv(
        "DOCUMIND_RETRIEVAL_SPARSE_MATCH_MODE",
        "filtered_or",
    )

    settings = RetrievalSettings(_env_file=None)

    assert settings.sparse_match_mode == "filtered_or"


def test_invalid_sparse_mode():
    with pytest.raises(ValidationError):
        RetrievalSettings(
            _env_file=None,
            sparse_match_mode="invalid",
        )


requires_db = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


@requires_db
@pytest.mark.parametrize(
    ("mode", "expected_sparse"),
    [
        ("strict", 0),
        ("filtered_or", 3),
    ],
)
def test_hybrid_sparse_modes(
    session,
    dataset,
    mode,
    expected_sparse,
):
    settings = RetrievalSettings(
        _env_file=None,
        enabled=True,
        sparse_match_mode=mode,
    )

    result = search_candidates(
        session,
        dataset.workspace_id,
        RetrievalRequest(
            query="machine gardening",
            top_k=5,
        ),
        QUERY,
        settings,
    )

    assert result.dense_candidate_count == 2
    assert result.sparse_candidate_count == expected_sparse

    assert all(hit.document_id == dataset.id for hit in result.hits)


@requires_db
def test_filtered_mode_dense_fallback(session, dataset):
    settings = RetrievalSettings(
        _env_file=None,
        enabled=True,
        sparse_match_mode="filtered_or",
    )

    result = search_candidates(
        session,
        dataset.workspace_id,
        RetrievalRequest(query="how is the"),
        QUERY,
        settings,
    )

    assert result.dense_candidate_count == 2
    assert result.sparse_candidate_count == 0
    assert result.hits

    assert all(hit.sparse_rank is None for hit in result.hits)


@requires_db
def test_filtered_mode_foreign_document(session, dataset):
    foreign = create_document(session)

    settings = RetrievalSettings(
        _env_file=None,
        enabled=True,
        sparse_match_mode="filtered_or",
    )

    result = search_candidates(
        session,
        dataset.workspace_id,
        RetrievalRequest(
            query="machine",
            document_ids=(foreign.id,),
        ),
        QUERY,
        settings,
    )

    assert result.hits == ()
    assert result.dense_candidate_count == 0
    assert result.sparse_candidate_count == 0
