import json
from uuid import uuid4

import pytest

from app.generation import budget
from app.generation.budget import plan_generation_prompt
from app.generation.engine import (
    GenerationUnavailableError,
    InvalidGenerationPrompt,
)
from app.generation.settings import GenerationSettings
from app.schemas.generation import GenerationRequest
from app.schemas.retrieval_response import (
    RetrievalResponse,
    RetrievedPassage,
    SourceCitation,
)


def make_retrieval(*texts):
    passages = tuple(
        RetrievedPassage(
            citation=SourceCitation(
                citation_id=f"S{index}",
                document_id=uuid4(),
                original_filename="test.pdf",
                page_number=index,
                chunk_index=index,
                start_char=0,
                end_char=len(text),
                text_source="native",
                normalization_status="usable",
            ),
            text=text,
            token_count=5,
            rrf_score=0.01,
            dense_rank=index,
        )
        for index, text in enumerate(texts, start=1)
    )

    return RetrievalResponse(
        profile_id="a" * 64,
        dense_candidate_count=len(passages),
        sparse_candidate_count=0,
        passages=passages,
        total_tokens=5 * len(passages),
        token_budget=2048,
    )


@pytest.fixture
def request_body():
    return GenerationRequest(query="Explain AI")


@pytest.fixture
def retrieval():
    return make_retrieval(
        "Artificial intelligence uses algorithms.",
        "Machine learning uses data.",
        "Neural networks learn representations.",
    )


@pytest.fixture
def settings():
    return GenerationSettings(
        _env_file=None,
        enabled=True,
    )


def test_complete_context(
    request_body,
    retrieval,
    settings,
):
    result = plan_generation_prompt(
        request_body,
        retrieval,
        settings,
        context_window_tokens=8192,
        count_input_tokens=lambda request: 2000,
    )

    assert result.input_tokens == 2000
    assert result.input_budget == 7040
    assert result.reserved_output_tokens == 1024
    assert result.safety_margin_tokens == 128
    assert result.context_window_tokens == 8192
    assert result.prepared.passages == retrieval.passages


def test_provider_request_counting(
    request_body,
    retrieval,
    settings,
):
    def count(request):
        assert request.prompt.system
        assert request.prompt.user
        assert "properties" in request.output_schema
        assert request.max_output_tokens == 1024
        return 500

    result = plan_generation_prompt(
        request_body,
        retrieval,
        settings,
        context_window_tokens=2048,
        count_input_tokens=count,
    )

    assert result.input_tokens == 500


def test_exact_budget(
    request_body,
    retrieval,
    settings,
):
    result = plan_generation_prompt(
        request_body,
        retrieval,
        settings,
        context_window_tokens=2048,
        count_input_tokens=lambda request: 896,
    )

    assert result.input_tokens == result.input_budget


def test_longest_ranked_prefix(
    request_body,
    retrieval,
    settings,
):
    attempts = []

    def count(request):
        payload = json.loads(request.prompt.user)
        count = len(payload["sources"])

        attempts.append(count)

        return count * 400

    result = plan_generation_prompt(
        request_body,
        retrieval,
        settings,
        context_window_tokens=2048,
        count_input_tokens=count,
    )

    assert attempts == [3, 2]
    assert result.input_tokens == 800
    assert result.prepared.passages == retrieval.passages[:2]


def test_prompt_byte_budget(request_body):
    retrieval = make_retrieval(
        "Small relevant passage.",
        "x" * 3500,
    )

    settings = GenerationSettings(
        _env_file=None,
        enabled=True,
        max_prompt_bytes=3000,
    )

    result = plan_generation_prompt(
        request_body,
        retrieval,
        settings,
        context_window_tokens=8192,
        count_input_tokens=lambda request: 500,
    )

    assert len(result.prepared.passages) == 1


def test_no_passages_fit_token_budget(
    request_body,
    retrieval,
    settings,
):
    with pytest.raises(
        InvalidGenerationPrompt,
        match="GENERATION_CONTEXT_BUDGET_EXCEEDED",
    ):
        plan_generation_prompt(
            request_body,
            retrieval,
            settings,
            context_window_tokens=2048,
            count_input_tokens=lambda request: 900,
        )


def test_no_passages_fit_byte_budget(
    request_body,
    retrieval,
):
    settings = GenerationSettings(
        _env_file=None,
        enabled=True,
        max_prompt_bytes=1024,
    )

    def count(request):
        pytest.fail("Counter must not be called")

    with pytest.raises(
        InvalidGenerationPrompt,
        match="GENERATION_CONTEXT_BUDGET_EXCEEDED",
    ):
        plan_generation_prompt(
            request_body,
            retrieval,
            settings,
            context_window_tokens=8192,
            count_input_tokens=count,
        )


@pytest.mark.parametrize(
    "window",
    [True, 0, 255, 1048577, 100.5],
)
def test_invalid_model_window(
    request_body,
    retrieval,
    settings,
    window,
):
    with pytest.raises(
        InvalidGenerationPrompt,
        match="INVALID_MODEL_CONTEXT_WINDOW",
    ):
        plan_generation_prompt(
            request_body,
            retrieval,
            settings,
            context_window_tokens=window,
            count_input_tokens=lambda request: 500,
        )


@pytest.mark.parametrize(
    "margin",
    [True, -1, 4097, 1.5],
)
def test_invalid_margin(
    request_body,
    retrieval,
    settings,
    margin,
):
    with pytest.raises(
        InvalidGenerationPrompt,
        match="INVALID_TOKEN_SAFETY_MARGIN",
    ):
        plan_generation_prompt(
            request_body,
            retrieval,
            settings,
            context_window_tokens=8192,
            count_input_tokens=lambda request: 500,
            safety_margin_tokens=margin,
        )


def test_invalid_budget(
    request_body,
    retrieval,
    settings,
):
    with pytest.raises(
        InvalidGenerationPrompt,
        match="INVALID_GENERATION_TOKEN_BUDGET",
    ):
        plan_generation_prompt(
            request_body,
            retrieval,
            settings,
            context_window_tokens=1024,
            count_input_tokens=lambda request: 500,
        )


@pytest.mark.parametrize(
    "value",
    [True, 0, -1, 1.5, None, "100"],
)
def test_invalid_token_count(
    request_body,
    retrieval,
    settings,
    value,
):
    with pytest.raises(
        GenerationUnavailableError,
        match="INVALID_GENERATION_TOKEN_COUNT",
    ):
        plan_generation_prompt(
            request_body,
            retrieval,
            settings,
            context_window_tokens=8192,
            count_input_tokens=lambda request: value,
        )


def test_counter_error_sanitized(
    request_body,
    retrieval,
    settings,
):
    def fail(request):
        raise RuntimeError("private tokenizer details")

    with pytest.raises(
        GenerationUnavailableError,
        match="^GENERATION_TOKEN_COUNT_FAILED$",
    ):
        plan_generation_prompt(
            request_body,
            retrieval,
            settings,
            context_window_tokens=8192,
            count_input_tokens=fail,
        )


def test_unexpected_prompt_error_propagates(
    request_body,
    retrieval,
    settings,
    monkeypatch,
):
    def fail(*args, **kwargs):
        raise InvalidGenerationPrompt("INVALID_GENERATION_PROMPT")

    monkeypatch.setattr(
        budget,
        "build_provider_request",
        fail,
    )

    with pytest.raises(
        InvalidGenerationPrompt,
        match="^INVALID_GENERATION_PROMPT$",
    ):
        plan_generation_prompt(
            request_body,
            retrieval,
            settings,
            context_window_tokens=8192,
            count_input_tokens=lambda request: 500,
        )


def test_empty_evidence(
    request_body,
    settings,
):
    with pytest.raises(
        InvalidGenerationPrompt,
        match="GENERATION_EVIDENCE_EMPTY",
    ):
        plan_generation_prompt(
            request_body,
            make_retrieval(),
            settings,
            context_window_tokens=8192,
            count_input_tokens=lambda request: 500,
        )
