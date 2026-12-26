import os

import pytest
from test_generation_evidence_live import (
    SELECT_CASES,
    SELECT_SYSTEM,
    infer,
    verify,
)
from test_generation_quality_live import CASES as QUALITY_CASES

from app.generation.language import evidence_matches_answer_script
from app.generation.llama_cpp import LlamaCppProvider

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_GENERATION_BENCHMARKS") != "1",
    reason="Live evidence pipeline requires opt-in.",
)


@pytest.fixture(scope="module")
def live_provider():
    return LlamaCppProvider(
        port=8089,
        context_window_tokens=4096,
    )


def select_and_verify(provider, question, language, texts):
    schema = {
        "type": "object",
        "properties": {
            "selected_id": {
                "type": "integer",
                "enum": list(range(len(texts) + 1)),
            }
        },
        "required": ["selected_id"],
        "additionalProperties": False,
    }

    result = infer(
        provider,
        SELECT_SYSTEM,
        {
            "question": question,
            "answer_language": language,
            "sources": [
                {"id": index, "text": text} for index, text in enumerate(texts, start=1)
            ],
        },
        schema,
    )

    assert isinstance(result, dict)
    assert set(result) == {"selected_id"}

    selected = result["selected_id"]

    assert type(selected) is int
    assert 0 <= selected <= len(texts)

    if selected == 0:
        return 0

    if not evidence_matches_answer_script(
        texts[selected - 1],
        language,
        question=question,
    ):
        return 0

    verdict = verify(
        provider,
        question,
        language,
        texts,
        selected - 1,
    )

    assert verdict in (
        {"verdict": "accept"},
        {"verdict": "reject"},
    )

    if verdict["verdict"] != "accept":
        return 0

    return selected


@pytest.mark.parametrize(
    "question,language,texts,expected",
    [
        pytest.param(
            question,
            language,
            texts,
            expected,
            id=name,
        )
        for name, question, language, texts, expected in SELECT_CASES
    ],
)
def test_combined_selection(
    live_provider,
    question,
    language,
    texts,
    expected,
):
    actual = select_and_verify(
        live_provider,
        question,
        language,
        texts,
    )

    print("Expected:", expected, "Actual:", actual)

    assert actual == expected


@pytest.mark.parametrize(
    "question,language,texts,expected",
    QUALITY_CASES,
)
def test_combined_advanced_quality(
    live_provider,
    question,
    language,
    texts,
    expected,
):
    actual = select_and_verify(
        live_provider,
        question,
        language,
        texts,
    )

    print("Expected:", expected, "Actual:", actual)

    assert actual == expected
