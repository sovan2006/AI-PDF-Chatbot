import os
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.retrieval.settings import RetrievalSettings
from app.schemas.retrieval import RetrievalRequest, normalize_query


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    for name in list(os.environ):
        if name.startswith("DOCUMIND_RETRIEVAL_"):
            monkeypatch.delenv(name)


def test_default_settings():
    settings = RetrievalSettings(_env_file=None)

    assert settings.enabled is False
    assert settings.default_top_k == 5
    assert settings.dense_candidates == 50
    assert settings.sparse_candidates == 50
    assert settings.rrf_k == 60
    assert settings.max_context_tokens == 2048


def test_environment_override(monkeypatch):
    monkeypatch.setenv("DOCUMIND_RETRIEVAL_ENABLED", "true")
    monkeypatch.setenv("DOCUMIND_RETRIEVAL_DEFAULT_TOP_K", "10")

    settings = RetrievalSettings(_env_file=None)

    assert settings.enabled is True
    assert settings.default_top_k == 10


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("default_top_k", 0),
        ("default_top_k", 21),
        ("dense_candidates", 19),
        ("dense_candidates", 201),
        ("sparse_candidates", 19),
        ("sparse_candidates", 201),
        ("rrf_k", 0),
        ("rrf_k", 1001),
        ("max_context_tokens", 255),
        ("max_context_tokens", 8193),
    ],
)
def test_invalid_settings(field, value):
    with pytest.raises(ValidationError):
        RetrievalSettings(_env_file=None, **{field: value})


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        ("  What is AI?  ", "What is AI?"),
        ("What\tis\nAI?", "What is AI?"),
        ("  বাংলা  প্রশ্ন  ", "বাংলা প্রশ্ন"),
        ("  कृत्रिम बुद्धिमत्ता  ", "कृत्रिम बुद्धिमत्ता"),
        ("Cafe\u0301", "Café"),
        ("A\u200dB", "A\u200dB"),
    ],
)
def test_query_normalization(original, expected):
    assert normalize_query(original) == expected


@pytest.mark.parametrize(
    "query",
    [
        "",
        " ",
        "\t\n",
        "\x00",
        "hello\x1b",
        "hello\x7f",
        "\ud800",
        "a" * 4001,
        None,
        123,
        [],
    ],
)
def test_invalid_query(query):
    with pytest.raises(ValidationError):
        RetrievalRequest(query=query)


def test_max_length_query():
    request = RetrievalRequest(query="a" * 4000)

    assert len(request.query) == 4000


def test_request_defaults():
    request = RetrievalRequest(query="Machine learning")

    assert request.top_k is None
    assert request.document_ids is None


@pytest.mark.parametrize("top_k", [1, 5, 20])
def test_valid_top_k(top_k):
    request = RetrievalRequest(query="AI", top_k=top_k)

    assert request.top_k == top_k


@pytest.mark.parametrize("top_k", [0, 21, True, 1.5, "5"])
def test_invalid_top_k(top_k):
    with pytest.raises(ValidationError):
        RetrievalRequest(query="AI", top_k=top_k)


def test_document_filter():
    document_id = uuid4()

    request = RetrievalRequest(
        query="AI",
        document_ids=[str(document_id)],
    )

    assert request.document_ids == (document_id,)


def test_duplicate_document_filter():
    document_id = uuid4()

    with pytest.raises(ValidationError):
        RetrievalRequest(
            query="AI",
            document_ids=[document_id, document_id],
        )


@pytest.mark.parametrize(
    "document_ids",
    [
        [],
        ["invalid-uuid"],
        [uuid4() for _ in range(51)],
    ],
)
def test_invalid_document_filter(document_ids):
    with pytest.raises(ValidationError):
        RetrievalRequest(
            query="AI",
            document_ids=document_ids,
        )


def test_reject_workspace_override():
    with pytest.raises(ValidationError):
        RetrievalRequest(
            query="AI",
            workspace_id=uuid4(),
        )


def test_reject_unknown_field():
    with pytest.raises(ValidationError):
        RetrievalRequest(
            query="AI",
            unexpected=True,
        )


def test_normalization_expansion_limit():
    with pytest.raises(ValueError, match="QUERY_TOO_LONG"):
        normalize_query("\u0344" * 4000)
