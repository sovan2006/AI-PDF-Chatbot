import pytest
from pydantic import ValidationError
from test_embedding_engine import fake_encoder, make_engine

from app.embeddings.engine import EmbeddingEngineError
from app.embeddings.settings import EmbeddingSettings


def test_dynamic_batch_token_budget():
    calls = []

    def encoder(texts, counts):
        calls.append(counts)
        return fake_encoder(texts, counts)

    engine = make_engine(
        encoder=encoder,
        batch_size=16,
        max_batch_tokens=512,
    )

    results = engine.embed_chunk("x" * 1400)

    assert len(results) > 1

    assert len(calls) > 1

    assert all(max(counts) * len(counts) <= 512 for counts in calls)


def test_segment_limit_before_inference():
    calls = []

    def encoder(texts, counts):
        calls.append(texts)
        return fake_encoder(texts, counts)

    engine = make_engine(
        encoder=encoder,
        max_segments_per_chunk=1,
    )

    with pytest.raises(
        EmbeddingEngineError,
        match="EMBEDDING_SEGMENT_LIMIT_EXCEEDED",
    ):
        engine.embed_chunk("x" * 1400)

    assert not calls


@pytest.mark.parametrize(
    "values",
    [
        {"max_batch_tokens": 511},
        {"max_batch_tokens": 8193},
        {"max_segments_per_chunk": 0},
        {"max_segments_per_chunk": 513},
    ],
)
def test_invalid_resource_configuration(values):
    with pytest.raises(ValueError):
        make_engine(**values)

    with pytest.raises(ValidationError):
        EmbeddingSettings(
            _env_file=None,
            **values,
        )


def test_inference_error_sanitized():
    def failing_encoder(texts, counts):
        raise RuntimeError("Internal private inference error")

    engine = make_engine(encoder=failing_encoder)

    with pytest.raises(
        EmbeddingEngineError,
        match="^EMBEDDING_INFERENCE_FAILED$",
    ):
        engine.embed_query("Test query")


def test_known_error_preserved():
    def failing_encoder(texts, counts):
        raise EmbeddingEngineError("EMBEDDING_TOKEN_COUNT_MISMATCH")

    engine = make_engine(encoder=failing_encoder)

    with pytest.raises(
        EmbeddingEngineError,
        match="EMBEDDING_TOKEN_COUNT_MISMATCH",
    ):
        engine.embed_query("Test query")
