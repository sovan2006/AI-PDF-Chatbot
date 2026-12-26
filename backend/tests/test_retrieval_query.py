from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest

from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.settings import EmbeddingSettings
from app.retrieval.query import (
    InvalidRetrievalQuery,
    QueryEmbedder,
    RetrievalUnavailableError,
)
from app.retrieval.settings import RetrievalSettings

VECTOR = (1.0,) + (0.0,) * 383


class FakeEngine:
    def __init__(self, profile=EMBEDDING_PROFILE):
        self.profile = profile
        self.calls = []
        self.error = None

    def embed_query(self, query):
        self.calls.append(query)

        if self.error is not None:
            raise self.error

        return VECTOR


def make_service(
    loader,
    *,
    enabled=True,
    embedding_enabled=True,
):
    return QueryEmbedder(
        RetrievalSettings(
            _env_file=None,
            enabled=enabled,
        ),
        EmbeddingSettings(
            _env_file=None,
            enabled=embedding_enabled,
        ),
        loader=loader,
    )


def test_lazy_model_loading_and_reuse():
    engine = FakeEngine()
    loads = []

    def loader(settings):
        loads.append(settings)
        return engine

    service = make_service(loader)

    assert loads == []

    first = service.embed("  What is AI? ")
    second = service.embed("Machine learning")

    assert len(loads) == 1
    assert first.profile_id == EMBEDDING_PROFILE.profile_id
    assert first.vector == VECTOR
    assert second.vector == VECTOR

    assert engine.calls == [
        "What is AI?",
        "Machine learning",
    ]


@pytest.mark.parametrize(
    "query",
    [
        "What is artificial intelligence?",
        "কৃত্রিম বুদ্ধিমত্তা কী?",
        "कृत्रिम बुद्धिमत्ता क्या है?",
    ],
)
def test_multilingual_queries(query):
    engine = FakeEngine()

    service = make_service(lambda _: engine)

    result = service.embed(query)

    assert len(result.vector) == 384
    assert engine.calls == [query]


@pytest.mark.parametrize(
    ("enabled", "embedding_enabled", "error"),
    [
        (False, True, "RETRIEVAL_DISABLED"),
        (True, False, "EMBEDDING_DISABLED"),
    ],
)
def test_disabled_service(enabled, embedding_enabled, error):
    def loader(_):
        pytest.fail("Disabled service must not load model")

    service = make_service(
        loader,
        enabled=enabled,
        embedding_enabled=embedding_enabled,
    )

    with pytest.raises(RetrievalUnavailableError, match=error):
        service.embed("AI")


@pytest.mark.parametrize(
    "query",
    ["", " ", "\x00", "a" * 4001],
)
def test_invalid_query_does_not_load_model(query):
    def loader(_):
        pytest.fail("Invalid query must not load model")

    service = make_service(loader)

    with pytest.raises(InvalidRetrievalQuery):
        service.embed(query)


def test_model_failure_is_sanitized_and_can_retry():
    engine = FakeEngine()
    attempts = []

    def loader(_):
        attempts.append(True)

        if len(attempts) == 1:
            raise RuntimeError("private model path")

        return engine

    service = make_service(loader)

    with pytest.raises(
        RetrievalUnavailableError,
        match="^QUERY_EMBEDDING_MODEL_UNAVAILABLE$",
    ):
        service.embed("AI")

    assert service.embed("AI").vector == VECTOR
    assert len(attempts) == 2


def test_profile_mismatch():
    profile = replace(
        EMBEDDING_PROFILE,
        pipeline_version=999,
    )

    service = make_service(lambda _: FakeEngine(profile))

    with pytest.raises(
        RetrievalUnavailableError,
        match="QUERY_EMBEDDING_PROFILE_MISMATCH",
    ):
        service.embed("AI")


@pytest.mark.parametrize(
    "code",
    [
        "INVALID_EMBEDDING_QUERY",
        "QUERY_TOKEN_LIMIT_EXCEEDED",
    ],
)
def test_embedding_query_validation(code):
    engine = FakeEngine()
    engine.error = ValueError(code)

    service = make_service(lambda _: engine)

    with pytest.raises(InvalidRetrievalQuery, match=code):
        service.embed("AI")


@pytest.mark.parametrize(
    "error",
    [
        ValueError("private inference input"),
        RuntimeError("private runtime failure"),
    ],
)
def test_inference_failure_is_sanitized(error):
    engine = FakeEngine()
    engine.error = error

    service = make_service(lambda _: engine)

    with pytest.raises(
        RetrievalUnavailableError,
        match="^QUERY_EMBEDDING_FAILED$",
    ):
        service.embed("AI")


def test_concurrent_initialization_loads_once():
    engine = FakeEngine()
    loads = []
    barrier = Barrier(8)

    def loader(_):
        loads.append(True)
        return engine

    service = make_service(loader)

    def run(index):
        barrier.wait(timeout=5)
        return service.embed(f"Query {index}")

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(run, range(8)))

    assert len(loads) == 1
    assert len(engine.calls) == 8
    assert all(result.vector == VECTOR for result in results)
