import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_document_chunk_schema import session as session
from test_retrieval_dense import (
    PROFILE,
    QUERY,
    VECTOR_A,
    VECTOR_B,
    add_chunk,
    create_document,
)
from test_retrieval_sparse import add_sparse_chunk

from app.db.session import build_session_factory
from app.embeddings.profile import EMBEDDING_PROFILE
from app.retrieval import hybrid
from app.retrieval.hybrid import HybridRetriever, search_candidates
from app.retrieval.query import (
    InvalidRetrievalQuery,
    RetrievalUnavailableError,
)
from app.retrieval.settings import RetrievalSettings
from app.schemas.retrieval import RetrievalRequest
from app.services.embedding_worker import register_profile

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1",
    reason="Database integration tests require explicit opt-in.",
)


class FakeEmbedder:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def embed(self, query):
        self.calls.append(query)

        if self.error is not None:
            raise self.error

        return QUERY


@pytest.fixture
def settings():
    return RetrievalSettings(
        _env_file=None,
        enabled=True,
    )


@pytest.fixture
def dataset(session):
    register_profile(session, EMBEDDING_PROFILE)

    document = create_document(session)

    add_chunk(session, document, 1, [VECTOR_A])
    add_chunk(session, document, 2, [VECTOR_B])

    add_sparse_chunk(
        session,
        document,
        3,
        "Machine learning machine learning machine learning.",
    )

    return document


def test_hybrid_search(session, dataset, settings):
    result = search_candidates(
        session,
        dataset.workspace_id,
        RetrievalRequest(query="machine"),
        QUERY,
        settings,
    )

    assert result.profile_id == PROFILE
    assert result.dense_candidate_count == 2
    assert result.sparse_candidate_count == 3
    assert len(result.hits) == 3

    assert {hit.chunk_index for hit in result.hits} == {1, 2, 3}

    assert result.hits[0].dense_rank is not None
    assert result.hits[0].sparse_rank is not None


def test_sparse_only_candidate(session, dataset, settings):
    result = search_candidates(
        session,
        dataset.workspace_id,
        RetrievalRequest(query="machine"),
        QUERY,
        settings,
    )

    hit = next(hit for hit in result.hits if hit.chunk_index == 3)

    assert hit.dense is None
    assert hit.sparse is not None
    assert hit.sparse_rank is not None


def test_dense_only_fallback(session, dataset, settings):
    result = search_candidates(
        session,
        dataset.workspace_id,
        RetrievalRequest(query="nonexistentword"),
        QUERY,
        settings,
    )

    assert result.dense_candidate_count == 2
    assert result.sparse_candidate_count == 0

    assert all(hit.sparse_rank is None for hit in result.hits)


def test_workspace_isolation(session, dataset, settings):
    foreign = create_document(session)

    add_chunk(session, foreign, 1, [VECTOR_A])

    result = search_candidates(
        session,
        dataset.workspace_id,
        RetrievalRequest(query="machine"),
        QUERY,
        settings,
    )

    assert all(hit.document_id == dataset.id for hit in result.hits)


def test_document_filter_and_top_k(session, dataset, settings):
    second = create_document(
        session,
        dataset.workspace_id,
    )

    add_chunk(session, second, 1, [VECTOR_A])
    add_chunk(session, second, 2, [VECTOR_B])

    result = search_candidates(
        session,
        dataset.workspace_id,
        RetrievalRequest(
            query="machine",
            top_k=1,
            document_ids=[second.id],
        ),
        QUERY,
        settings,
    )

    assert len(result.hits) == 1
    assert result.hits[0].document_id == second.id


def test_foreign_document_filter(session, dataset, settings):
    foreign = create_document(session)

    add_chunk(session, foreign, 1, [VECTOR_A])

    result = search_candidates(
        session,
        dataset.workspace_id,
        RetrievalRequest(
            query="machine",
            document_ids=[foreign.id],
        ),
        QUERY,
        settings,
    )

    assert result.hits == ()
    assert result.dense_candidate_count == 0
    assert result.sparse_candidate_count == 0


def test_default_top_k(session, dataset, settings):
    settings.default_top_k = 1

    result = search_candidates(
        session,
        dataset.workspace_id,
        RetrievalRequest(query="machine"),
        QUERY,
        settings,
    )

    assert len(result.hits) == 1


def test_read_only_snapshot(
    chunk_engine,
    settings,
    monkeypatch,
):
    factory = build_session_factory(chunk_engine)

    embedder = FakeEmbedder()
    observed = []

    original_dense = hybrid.dense_search
    original_sparse = hybrid.sparse_search

    def inspect_transaction(db, channel):
        assert embedder.calls == ["machine"]

        assert db.scalar(text("SHOW transaction_isolation")) == "repeatable read"

        assert db.scalar(text("SHOW transaction_read_only")) == "on"

        assert db.scalar(text("SHOW statement_timeout")) == "5s"

        observed.append(channel)

    def dense_wrapper(db, *args, **kwargs):
        inspect_transaction(db, "dense")
        return original_dense(db, *args, **kwargs)

    def sparse_wrapper(db, *args, **kwargs):
        inspect_transaction(db, "sparse")
        return original_sparse(db, *args, **kwargs)

    monkeypatch.setattr(
        hybrid,
        "dense_search",
        dense_wrapper,
    )

    monkeypatch.setattr(
        hybrid,
        "sparse_search",
        sparse_wrapper,
    )

    service = HybridRetriever(
        factory,
        settings,
        embedder=embedder,
    )

    result = service.search(
        uuid4(),
        RetrievalRequest(query="machine"),
    )

    assert observed == ["dense", "sparse"]
    assert result.hits == ()
    assert embedder.calls == ["machine"]


def test_disabled_retrieval(chunk_engine):
    factory = build_session_factory(chunk_engine)

    settings = RetrievalSettings(
        _env_file=None,
        enabled=False,
    )

    embedder = FakeEmbedder()

    service = HybridRetriever(
        factory,
        settings,
        embedder=embedder,
    )

    with pytest.raises(
        RetrievalUnavailableError,
        match="RETRIEVAL_DISABLED",
    ):
        service.search(
            uuid4(),
            RetrievalRequest(query="machine"),
        )

    assert embedder.calls == []


def test_invalid_workspace(chunk_engine, settings):
    service = HybridRetriever(
        build_session_factory(chunk_engine),
        settings,
        embedder=FakeEmbedder(),
    )

    with pytest.raises(ValueError, match="INVALID_WORKSPACE_ID"):
        service.search(
            "invalid",
            RetrievalRequest(query="machine"),
        )


def test_invalid_request(chunk_engine, settings):
    service = HybridRetriever(
        build_session_factory(chunk_engine),
        settings,
        embedder=FakeEmbedder(),
    )

    with pytest.raises(
        ValueError,
        match="INVALID_RETRIEVAL_REQUEST",
    ):
        service.search(uuid4(), None)


def test_query_failure_propagates(chunk_engine, settings):
    service = HybridRetriever(
        build_session_factory(chunk_engine),
        settings,
        embedder=FakeEmbedder(InvalidRetrievalQuery("QUERY_TOKEN_LIMIT_EXCEEDED")),
    )

    with pytest.raises(
        InvalidRetrievalQuery,
        match="QUERY_TOKEN_LIMIT_EXCEEDED",
    ):
        service.search(
            uuid4(),
            RetrievalRequest(query="machine"),
        )


def test_database_error_is_sanitized(settings):
    embedder = FakeEmbedder()

    class FailingFactory:
        def begin(self):
            assert embedder.calls == ["machine"]
            raise SQLAlchemyError("private database details")

    service = HybridRetriever(
        FailingFactory(),
        settings,
        embedder=embedder,
    )

    with pytest.raises(
        RetrievalUnavailableError,
        match="^RETRIEVAL_DATABASE_UNAVAILABLE$",
    ):
        service.search(
            uuid4(),
            RetrievalRequest(query="machine"),
        )


def test_ranking_error_is_sanitized(
    chunk_engine,
    settings,
    monkeypatch,
):
    def fail(*args, **kwargs):
        raise ValueError("private candidate details")

    monkeypatch.setattr(
        hybrid,
        "search_candidates",
        fail,
    )

    service = HybridRetriever(
        build_session_factory(chunk_engine),
        settings,
        embedder=FakeEmbedder(),
    )

    with pytest.raises(
        RetrievalUnavailableError,
        match="^RETRIEVAL_RANKING_FAILED$",
    ):
        service.search(
            uuid4(),
            RetrievalRequest(query="machine"),
        )
