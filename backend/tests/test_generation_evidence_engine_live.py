import os

import pytest
from test_generation_evidence_live import SELECT_CASES
from test_generation_prompt import make_retrieval
from test_generation_quality_live import CASES as QUALITY_CASES

from app.generation.evidence_engine import EvidenceEngine
from app.generation.llama_cpp import LlamaCppProvider
from app.generation.prompt import build_generation_prompt
from app.generation.settings import GenerationSettings
from app.schemas.generation import GenerationRequest

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_GENERATION_TESTS") != "1",
    reason="Live generation tests require explicit opt-in.",
)


@pytest.fixture(scope="module")
def engine():
    provider = LlamaCppProvider(
        port=8089,
        context_window_tokens=4096,
    )

    settings = GenerationSettings(
        _env_file=None,
        enabled=True,
    )

    return EvidenceEngine(
        provider,
        settings,
        context_window_tokens=4096,
        count_input_tokens=provider.count_input_tokens,
        safety_margin_tokens=128,
    )


def evaluate(engine, question, language, texts):
    request = GenerationRequest(
        query=question,
        answer_language=language,
    )

    retrieval = make_retrieval(*texts)

    prepared = build_generation_prompt(
        request,
        retrieval,
        extractive_only=True,
    )

    return engine.generate(
        prepared,
        request,
        authorize=lambda: None,
    )


def assert_quality(response, texts, expected):
    if expected == 0:
        assert response.status == "insufficient_evidence"
        assert response.answer is None
        assert not response.claims
        assert not response.citations
        return

    assert response.status == "answered"
    assert len(response.claims) == 1
    assert len(response.citations) == 1

    claim = response.claims[0]
    assert len(claim.evidence) == 1

    evidence = claim.evidence[0]

    assert evidence.citation_id == f"S{expected}"
    assert evidence.quote in texts[expected - 1]
    assert claim.text == evidence.quote
    assert response.citations[0].citation_id == evidence.citation_id


@pytest.mark.parametrize(
    "name,question,language,texts,expected",
    SELECT_CASES,
)
def test_production_selection(engine, name, question, language, texts, expected):
    response = evaluate(
        engine,
        question,
        language,
        texts,
    )

    assert_quality(response, texts, expected)


@pytest.mark.parametrize(
    "question,language,texts,expected",
    QUALITY_CASES,
)
def test_production_advanced_quality(engine, question, language, texts, expected):
    response = evaluate(
        engine,
        question,
        language,
        texts,
    )

    assert_quality(response, texts, expected)


def test_multi_sentence_passage(engine):
    texts = ("The dashboard has a blue theme. Documents are retained for 30 days.",)

    response = evaluate(
        engine,
        "How long are documents retained?",
        "en",
        texts,
    )

    assert_quality(response, texts, 1)

    assert response.claims[0].text == ("Documents are retained for 30 days.")


def test_conflict_inside_same_passage(engine):
    texts = ("Documents are retained for 30 days. Documents are retained for 90 days.",)

    response = evaluate(
        engine,
        "How long are documents retained?",
        "en",
        texts,
    )

    assert_quality(response, texts, 0)
