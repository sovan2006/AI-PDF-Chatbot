import os
from uuid import uuid4

import pytest
from test_retrieval_context import make_hit

from app.embeddings.engine import (
    EmbeddingEngine,
    EmbeddingEngineError,
)
from app.embeddings.profile import EMBEDDING_PROFILE
from app.embeddings.settings import EmbeddingSettings
from app.retrieval.context import select_context
from app.retrieval.hybrid import HybridRetriever, HybridSearchResult
from app.retrieval.query import (
    QueryEmbedder,
    RetrievalUnavailableError,
)
from app.retrieval.settings import RetrievalSettings
from app.schemas.retrieval import RetrievalRequest

VECTOR = (1.0,) + (0.0,) * 383


class FakeTokenizer:
    def __init__(self):
        self.calls = []
        self.error = None
        self.invalid = False

    def __call__(self, text, **kwargs):
        self.calls.append((text, kwargs))

        if self.error is not None:
            raise self.error

        if self.invalid:
            return {"input_ids": [[1, 2]]}

        return {"input_ids": list(range(len(text.split())))}


def make_engine(tokenizer):
    return EmbeddingEngine(
        tokenizer=tokenizer,
        encoder=lambda texts, counts: [VECTOR] * len(texts),
    )


def make_embedder(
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


def test_token_count_configuration():
    tokenizer = FakeTokenizer()

    engine = make_engine(tokenizer)

    assert engine.count_tokens("Machine learning") == 2

    assert tokenizer.calls == [
        (
            "Machine learning",
            {
                "add_special_tokens": False,
                "truncation": False,
                "verbose": False,
            },
        )
    ]


def test_empty_token_count():
    engine = make_engine(FakeTokenizer())

    assert engine.count_tokens("") == 0


@pytest.mark.parametrize(
    "value",
    [None, "\x00", "\ud800", "a" * 4001],
)
def test_invalid_tokenizer_input(value):
    engine = make_engine(FakeTokenizer())

    with pytest.raises(ValueError, match="INVALID_CONTEXT_TEXT"):
        engine.count_tokens(value)


def test_tokenizer_failure():
    tokenizer = FakeTokenizer()
    tokenizer.error = RuntimeError("private tokenizer details")

    engine = make_engine(tokenizer)

    with pytest.raises(
        EmbeddingEngineError,
        match="^CONTEXT_TOKENIZATION_FAILED$",
    ):
        engine.count_tokens("machine")


def test_invalid_tokenizer_result():
    tokenizer = FakeTokenizer()
    tokenizer.invalid = True

    engine = make_engine(tokenizer)

    with pytest.raises(
        EmbeddingEngineError,
        match="^CONTEXT_TOKENIZATION_FAILED$",
    ):
        engine.count_tokens("machine")


def test_model_and_tokenizer_are_reused():
    engine = make_engine(FakeTokenizer())
    loads = []

    def loader(settings):
        loads.append(settings)
        return engine

    service = make_embedder(loader)

    assert service.embed("machine learning").vector == VECTOR

    assert service.count_context_tokens("Machine learning") == 2
    assert service.count_context_tokens("বাংলা ভাষা") == 2

    assert len(loads) == 1


@pytest.mark.parametrize(
    ("enabled", "embedding_enabled", "message"),
    [
        (False, True, "RETRIEVAL_DISABLED"),
        (True, False, "EMBEDDING_DISABLED"),
    ],
)
def test_disabled_context_tokenizer(
    enabled,
    embedding_enabled,
    message,
):
    def loader(_):
        pytest.fail("Disabled tokenizer must not load a model")

    service = make_embedder(
        loader,
        enabled=enabled,
        embedding_enabled=embedding_enabled,
    )

    with pytest.raises(RetrievalUnavailableError, match=message):
        service.count_context_tokens("machine")


def test_sanitizes_tokenizer_error():
    tokenizer = FakeTokenizer()
    tokenizer.error = RuntimeError("private context")

    service = make_embedder(lambda _: make_engine(tokenizer))

    with pytest.raises(
        RetrievalUnavailableError,
        match="^CONTEXT_TOKENIZATION_FAILED$",
    ):
        service.count_context_tokens("machine")


def test_hybrid_context_integration(monkeypatch):
    service = HybridRetriever(
        None,
        RetrievalSettings(
            _env_file=None,
            enabled=True,
            max_context_tokens=256,
        ),
        embedder=make_embedder(lambda _: make_engine(FakeTokenizer())),
    )

    retrieved = HybridSearchResult(
        profile_id=EMBEDDING_PROFILE.profile_id,
        dense_candidate_count=0,
        sparse_candidate_count=2,
        hits=(
            make_hit(1, "machine learning"),
            make_hit(2, "বাংলা ভাষা", page=2),
        ),
    )

    monkeypatch.setattr(
        service,
        "search",
        lambda *args: retrieved,
    )

    result = service.search_with_context(
        uuid4(),
        RetrievalRequest(query="machine"),
    )

    assert result.retrieval == retrieved
    assert result.context.total_tokens == 4
    assert result.context.token_budget == 256


def test_invalid_context_is_sanitized(monkeypatch):
    service = HybridRetriever(
        None,
        RetrievalSettings(
            _env_file=None,
            enabled=True,
        ),
    )

    retrieved = HybridSearchResult(
        profile_id=EMBEDDING_PROFILE.profile_id,
        dense_candidate_count=0,
        sparse_candidate_count=1,
        hits=(make_hit(1, "machine"),),
    )

    monkeypatch.setattr(
        service,
        "search",
        lambda *args: retrieved,
    )

    monkeypatch.setattr(
        service._embedder,
        "count_context_tokens",
        lambda _: -1,
    )

    with pytest.raises(
        RetrievalUnavailableError,
        match="^RETRIEVAL_CONTEXT_FAILED$",
    ):
        service.search_with_context(
            uuid4(),
            RetrievalRequest(query="machine"),
        )


@pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_EMBEDDING_TESTS") != "1",
    reason="Real embedding tests require explicit opt-in.",
)
def test_real_multilingual_context_budget():
    service = QueryEmbedder(
        RetrievalSettings(
            _env_file=None,
            enabled=True,
        ),
        EmbeddingSettings(
            _env_file=None,
            enabled=True,
        ),
    )

    query = service.embed("What is AI?")

    assert query.profile_id == EMBEDDING_PROFILE.profile_id

    samples = {
        "English": "Machine learning processes information.",
        "Bengali": "মেশিন লার্নিং তথ্য বিশ্লেষণ করে।",
        "Hindi": "मशीन लर्निंग जानकारी का विश्लेषण करती है।",
    }

    hits = []
    counts = []

    for index, (language, value) in enumerate(
        samples.items(),
        start=1,
    ):
        count = service.count_context_tokens(value)

        assert count > 0

        counts.append(count)

        hits.append(make_hit(index, value, page=index))

        print(f"{language} tokens: {count}")

    budget = sum(counts)

    result = select_context(
        hits,
        service.count_context_tokens,
        max_tokens=budget,
    )

    assert len(result.passages) == 3
    assert result.total_tokens == budget

    tight = select_context(
        hits,
        service.count_context_tokens,
        max_tokens=counts[0],
    )

    assert len(tight.passages) == 1
    assert tight.remaining_tokens == 0

    print("REAL MULTILINGUAL CONTEXT TOKENIZATION: PASSED")
