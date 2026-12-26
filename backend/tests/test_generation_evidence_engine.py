import json
from unittest.mock import MagicMock

import pytest
from test_generation_prompt import make_retrieval

from app.generation.engine import (
    GenerationUnavailableError,
    InvalidGenerationOutput,
    InvalidGenerationPrompt,
)
from app.generation.evidence_engine import (
    EvidenceEngine,
    parse_decision,
    prepare_candidates,
)
from app.generation.prompt import build_generation_prompt
from app.generation.settings import GenerationSettings
from app.schemas.generation import GenerationRequest


class FakeEvidenceProvider:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    def generate(self, request):
        self.calls.append(request)

        result = self.outputs.pop(0)

        if isinstance(result, Exception):
            raise result

        return result


def make_context(*texts, language="en"):
    request = GenerationRequest(
        query="What improves document retrieval?",
        answer_language=language,
    )

    prepared = build_generation_prompt(
        request,
        make_retrieval(*texts),
        extractive_only=True,
    )

    return request, prepared


def make_engine(
    *outputs,
    enabled=True,
    counter=None,
):
    provider = FakeEvidenceProvider(*outputs)

    engine = EvidenceEngine(
        provider,
        GenerationSettings(
            _env_file=None,
            enabled=enabled,
            max_output_tokens=512,
        ),
        context_window_tokens=4096,
        count_input_tokens=(counter if counter is not None else lambda request: 100),
    )

    return engine, provider


def test_exact_evidence_and_citation():
    request, prepared = make_context(
        "Document storage is available. Machine learning improves document retrieval."
    )

    engine, provider = make_engine(
        '{"selected_id":2}',
        '{"verdict":"accept"}',
    )

    authorize = MagicMock()

    response = engine.generate(
        prepared,
        request,
        authorize=authorize,
    )

    assert response.status == "answered"
    assert len(response.claims) == 1
    assert len(response.citations) == 1

    assert response.claims[0].text == ("Machine learning improves document retrieval.")

    assert response.claims[0].evidence[0].citation_id == "S1"

    assert response.citations[0].citation_id == "S1"

    assert len(provider.calls) == 2
    assert authorize.call_count == 4

    payload = json.loads(provider.calls[1].prompt.user)

    assert payload["proposed_evidence"] == (
        "Machine learning improves document retrieval."
    )

    assert payload["all_sources"] == [prepared.passages[0].text]


@pytest.mark.parametrize(
    "outputs,language,calls",
    [
        (['{"selected_id":0}'], "en", 1),
        (['{"selected_id":1}'], "bn", 1),
        (
            [
                '{"selected_id":1}',
                '{"verdict":"reject"}',
            ],
            "en",
            2,
        ),
    ],
)
def test_abstention(outputs, language, calls):
    request, prepared = make_context(
        "Machine learning improves document retrieval.",
        language=language,
    )

    engine, provider = make_engine(*outputs)

    response = engine.generate(
        prepared,
        request,
        authorize=lambda: None,
    )

    assert response.status == "insufficient_evidence"
    assert response.answer is None
    assert not response.claims
    assert not response.citations
    assert len(provider.calls) == calls


@pytest.mark.parametrize(
    "selection",
    [
        '{"selected_id":true}',
        '{"selected_id":-1}',
        '{"selected_id":10}',
        '{"selected_id":1,"extra":1}',
        '{"selected_id":0,"selected_id":1}',
        '{"selected_id":NaN}',
        '{"selected_id":"1"}',
        "invalid json",
        "[]",
    ],
)
def test_invalid_selection(selection):
    request, prepared = make_context("Machine learning improves document retrieval.")

    engine, _ = make_engine(selection)

    with pytest.raises(InvalidGenerationOutput):
        engine.generate(
            prepared,
            request,
            authorize=lambda: None,
        )


@pytest.mark.parametrize(
    "verdict",
    [
        '{"verdict":"maybe"}',
        '{"verdict":true}',
        '{"verdict":"accept","extra":1}',
        "{}",
    ],
)
def test_invalid_verdict(verdict):
    request, prepared = make_context("Machine learning improves document retrieval.")

    engine, _ = make_engine(
        '{"selected_id":1}',
        verdict,
    )

    with pytest.raises(InvalidGenerationOutput):
        engine.generate(
            prepared,
            request,
            authorize=lambda: None,
        )


def test_candidate_limit():
    _, prepared = make_context(" ".join(f"Sentence {i}." for i in range(65)))

    with pytest.raises(
        GenerationUnavailableError,
        match="GENERATION_EVIDENCE_CANDIDATE_LIMIT",
    ):
        prepare_candidates(prepared)


def test_no_valid_candidates():
    request, prepared = make_context("[S1]")

    engine, provider = make_engine()

    response = engine.generate(
        prepared,
        request,
        authorize=lambda: None,
    )

    assert response.status == "insufficient_evidence"
    assert provider.calls == []


@pytest.mark.parametrize(
    "raw,limit",
    [
        (None, 1024),
        ("x" * 100, 10),
        ("é" * 8, 10),
        ("\ud800", 1024),
        ("[]", 1024),
    ],
)
def test_invalid_decision(raw, limit):
    with pytest.raises(InvalidGenerationOutput):
        parse_decision(raw, limit)


def test_disabled():
    request, prepared = make_context("Machine learning improves document retrieval.")

    engine, provider = make_engine(enabled=False)

    with pytest.raises(
        GenerationUnavailableError,
        match="GENERATION_DISABLED",
    ):
        engine.generate(
            prepared,
            request,
            authorize=lambda: None,
        )

    assert not provider.calls


def test_invalid_request():
    _, prepared = make_context("A factual sentence.")

    engine, _ = make_engine()

    with pytest.raises(InvalidGenerationPrompt):
        engine.generate(
            prepared,
            None,
            authorize=lambda: None,
        )


@pytest.mark.parametrize("tokens", [0, True, 5000])
def test_token_budget(tokens):
    request, prepared = make_context("A factual sentence.")

    engine, provider = make_engine(
        counter=lambda request: tokens,
    )

    with pytest.raises(GenerationUnavailableError):
        engine.generate(
            prepared,
            request,
            authorize=lambda: None,
        )

    assert not provider.calls


def test_token_counter_failure():
    request, prepared = make_context("A factual sentence.")

    counter = MagicMock(side_effect=RuntimeError("private details"))

    engine, _ = make_engine(counter=counter)

    with pytest.raises(
        GenerationUnavailableError,
        match="^GENERATION_TOKEN_COUNT_FAILED$",
    ):
        engine.generate(
            prepared,
            request,
            authorize=lambda: None,
        )


@pytest.mark.parametrize(
    "error,code",
    [
        (TimeoutError(), "GENERATION_TIMEOUT"),
        (RuntimeError(), "GENERATION_PROVIDER_UNAVAILABLE"),
    ],
)
def test_provider_failure(error, code):
    request, prepared = make_context("A factual sentence.")

    engine, _ = make_engine(error)

    with pytest.raises(
        GenerationUnavailableError,
        match=f"^{code}$",
    ):
        engine.generate(
            prepared,
            request,
            authorize=lambda: None,
        )


def test_authorization_revoked_before_verification():
    request, prepared = make_context("Machine learning improves document retrieval.")

    engine, provider = make_engine(
        '{"selected_id":1}',
        '{"verdict":"accept"}',
    )

    authorize = MagicMock(
        side_effect=[
            None,
            None,
            PermissionError("Access revoked"),
        ]
    )

    with pytest.raises(PermissionError):
        engine.generate(
            prepared,
            request,
            authorize=authorize,
        )

    assert len(provider.calls) == 1


def test_invalid_context_window():
    with pytest.raises(
        InvalidGenerationPrompt,
        match="INVALID_EVIDENCE_TOKEN_BUDGET",
    ):
        EvidenceEngine(
            FakeEvidenceProvider(),
            GenerationSettings(_env_file=None),
            context_window_tokens=0,
            count_input_tokens=lambda request: 100,
        )
