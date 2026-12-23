import math
import os
import subprocess
import sys

import pytest
from test_embedding_segmentation import (
    SMALL_PROFILE,
    CharacterTokenizer,
)

from app.embeddings.engine import (
    EmbeddingEngine,
    EmbeddingEngineError,
)
from app.embeddings.runtime import load_embedding_engine
from app.embeddings.settings import EmbeddingSettings

UNIT_VECTOR = [1.0] + [0.0] * 383


def fake_encoder(texts, counts):
    assert len(texts) == len(counts)

    return [UNIT_VECTOR.copy() for _ in texts]


def make_engine(**overrides):
    values = {
        "tokenizer": CharacterTokenizer(),
        "encoder": fake_encoder,
        "batch_size": 2,
    }

    values.update(overrides)

    return EmbeddingEngine(**values)


def test_query_embedding():
    engine = make_engine()

    vector = engine.embed_query("What is artificial intelligence?")

    assert len(vector) == 384
    assert math.hypot(*vector) == pytest.approx(1.0)


def test_chunk_embedding():
    engine = make_engine()

    result = engine.embed_chunk("DocuMind AI বাংলা हिंदी")

    assert len(result) == 1
    assert len(result[0].vector) == 384


def test_bounded_batches_and_order():
    calls = []

    def encoder(texts, counts):
        calls.append((texts, counts))
        return fake_encoder(texts, counts)

    engine = make_engine(
        encoder=encoder,
        profile=SMALL_PROFILE,
    )

    rows = engine.embed_chunk("abcdefghijklmnopqrstuvwxyz" * 4)

    assert len(calls) > 1

    assert all(len(texts) <= 2 for texts, _ in calls)

    flattened = [value for texts, _ in calls for value in texts]

    assert flattened == [
        SMALL_PROFILE.passage_prefix + row.segment.text for row in rows
    ]


@pytest.mark.parametrize(
    "query",
    [
        "",
        "   ",
        "a" * 4001,
        chr(0),
        chr(0xD800),
        None,
    ],
)
def test_invalid_query(query):
    with pytest.raises(
        ValueError,
        match="INVALID_EMBEDDING_QUERY",
    ):
        make_engine().embed_query(query)


def test_query_token_limit():
    with pytest.raises(
        ValueError,
        match="QUERY_TOKEN_LIMIT_EXCEEDED",
    ):
        make_engine().embed_query("x" * 1000)


@pytest.mark.parametrize("batch_size", [0, 17, True])
def test_invalid_batch_size(batch_size):
    with pytest.raises(
        ValueError,
        match="INVALID_EMBEDDING_BATCH_SIZE",
    ):
        make_engine(batch_size=batch_size)


@pytest.mark.parametrize(
    ("vector", "error"),
    [
        ([0.0] * 383, "INVALID_EMBEDDING_DIMENSIONS"),
        (["x"] * 384, "INVALID_EMBEDDING_VALUES"),
        (
            [float("nan")] + [0.0] * 383,
            "NON_FINITE_EMBEDDING",
        ),
        (
            [float("inf")] + [0.0] * 383,
            "NON_FINITE_EMBEDDING",
        ),
        ([0.0] * 384, "INVALID_EMBEDDING_NORM"),
        (
            [2.0] + [0.0] * 383,
            "INVALID_EMBEDDING_NORM",
        ),
    ],
)
def test_invalid_vector_rejected(vector, error):
    engine = make_engine(encoder=lambda texts, counts: [vector])

    with pytest.raises(
        EmbeddingEngineError,
        match=error,
    ):
        engine.embed_query("Test")


def test_invalid_batch_result():
    engine = make_engine(encoder=lambda texts, counts: [])

    with pytest.raises(
        EmbeddingEngineError,
        match="INVALID_EMBEDDING_BATCH_RESULT",
    ):
        engine.embed_query("Test")


def test_disabled_runtime():
    settings = EmbeddingSettings(
        enabled=False,
        _env_file=None,
    )

    with pytest.raises(
        EmbeddingEngineError,
        match="EMBEDDING_DISABLED",
    ):
        load_embedding_engine(settings)


def test_runtime_import_is_lightweight():
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "import app.embeddings.runtime; "
                "assert 'torch' not in sys.modules; "
                "assert 'transformers' not in sys.modules"
            ),
        ],
        check=True,
        capture_output=True,
    )


@pytest.fixture(scope="module")
def real_engine():
    return load_embedding_engine(
        EmbeddingSettings(
            enabled=True,
            batch_size=2,
        )
    )


@pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_EMBEDDING_TESTS") != "1",
    reason="Real model tests require explicit opt-in.",
)
def test_real_multilingual_retrieval(real_engine):
    query = real_engine.embed_query("What is artificial intelligence?")

    passages = [
        "Artificial intelligence enables machines to learn.",
        "কৃত্রিম বুদ্ধিমত্তা যন্ত্রকে শিখতে সক্ষম করে।",
        "कृत्रिम बुद्धिमत्ता मशीनों को सीखने में सक्षम बनाती है।",
        "A mango is a tropical fruit.",
    ]

    scores = []

    for passage in passages:
        result = real_engine.embed_chunk(passage)

        assert len(result) == 1

        vector = result[0].vector

        assert len(vector) == 384

        scores.append(
            math.fsum(
                left * right
                for left, right in zip(
                    query,
                    vector,
                    strict=True,
                )
            )
        )

    assert all(score > scores[-1] for score in scores[:-1])


@pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_EMBEDDING_TESTS") != "1",
    reason="Real model tests require explicit opt-in.",
)
def test_real_long_document_batching(real_engine):
    source = ("কৃত্রিম বুদ্ধিমত্তা নথি বিশ্লেষণ করতে সাহায্য করে। ") * 70

    results = real_engine.embed_chunk(source[:4000])

    assert len(results) > 1

    for row in results:
        assert len(row.vector) == 384
        assert row.segment.token_count <= 448
        assert math.hypot(*row.vector) == pytest.approx(1.0, abs=1e-5)
