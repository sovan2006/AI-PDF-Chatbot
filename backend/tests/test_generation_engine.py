import json

import pytest
from pydantic import ValidationError

from app.generation.engine import (
    GenerationEngine,
    GenerationUnavailableError,
    InvalidGenerationOutput,
    InvalidGenerationPrompt,
)
from app.generation.provider import GenerationPrompt
from app.generation.settings import GenerationSettings

VALID_OUTPUT = json.dumps(
    {
        "status": "answered",
        "claims": [
            {
                "text": "Machine learning uses data.",
                "evidence": [
                    {
                        "citation_id": "S1",
                        "quote": "Machine learning uses data.",
                    }
                ],
            }
        ],
    }
)


class FakeProvider:
    def __init__(self, output=VALID_OUTPUT):
        self.output = output
        self.calls = []

    def generate(self, request):
        self.calls.append(request)

        if isinstance(self.output, Exception):
            raise self.output

        return self.output


@pytest.fixture
def settings():
    return GenerationSettings(
        _env_file=None,
        enabled=True,
    )


@pytest.fixture
def prompt():
    return GenerationPrompt(
        system="Answer only from supplied evidence.",
        user="Explain machine learning.",
    )


def test_generation_disabled_by_default():
    assert not GenerationSettings(_env_file=None).enabled


def test_disabled_engine(prompt):
    provider = FakeProvider()

    engine = GenerationEngine(
        provider,
        GenerationSettings(
            _env_file=None,
            enabled=False,
        ),
    )

    with pytest.raises(
        GenerationUnavailableError,
        match="^GENERATION_DISABLED$",
    ):
        engine.generate(prompt)

    assert provider.calls == []


def test_successful_generation(settings, prompt):
    provider = FakeProvider()
    engine = GenerationEngine(provider, settings)

    result = engine.generate(prompt)

    assert result.status == "answered"
    assert result.claims[0].text == ("Machine learning uses data.")

    assert len(provider.calls) == 1

    request = provider.calls[0]

    assert request.prompt == prompt
    assert request.max_output_tokens == 1024
    assert request.timeout_seconds == 60
    assert request.max_response_bytes == 65536
    assert request.output_schema["additionalProperties"] is False
    assert "citations" not in request.output_schema["properties"]


def test_abstention(settings, prompt):
    provider = FakeProvider('{"status":"insufficient_evidence","claims":[]}')

    result = GenerationEngine(provider, settings).generate(prompt)

    assert result.status == "insufficient_evidence"
    assert result.claims == ()


@pytest.mark.parametrize(
    "output",
    [
        "",
        "not json",
        "```json\n{}\n```",
        "{}",
        "[]",
        "null",
        None,
        b"{}",
        '{"status":"answered","claims":[]}',
        '{"status":"invalid","claims":[]}',
        '{"status":"answered","status":"insufficient_evidence","claims":[]}',
        '{"status":"insufficient_evidence","claims":[],"extra":true}',
        '{"status":"insufficient_evidence","claims":NaN}',
        "[" * 2000 + "]" * 2000,
    ],
)
def test_invalid_output(settings, prompt, output):
    with pytest.raises(
        InvalidGenerationOutput,
        match="^INVALID_GENERATION_OUTPUT$",
    ):
        GenerationEngine(
            FakeProvider(output),
            settings,
        ).generate(prompt)


def test_invalid_output_encoding(settings, prompt):
    with pytest.raises(
        InvalidGenerationOutput,
        match="^INVALID_GENERATION_ENCODING$",
    ):
        GenerationEngine(
            FakeProvider("\ud800"),
            settings,
        ).generate(prompt)


@pytest.mark.parametrize(
    "output",
    ["x" * 1025, "é" * 513],
)
def test_output_byte_limit(prompt, output):
    settings = GenerationSettings(
        _env_file=None,
        enabled=True,
        max_response_bytes=1024,
    )

    with pytest.raises(
        InvalidGenerationOutput,
        match="^GENERATION_OUTPUT_TOO_LARGE$",
    ):
        GenerationEngine(
            FakeProvider(output),
            settings,
        ).generate(prompt)


@pytest.mark.parametrize(
    "prompt",
    [
        None,
        GenerationPrompt("", "question"),
        GenerationPrompt("system", "   "),
        GenerationPrompt("system", None),
    ],
)
def test_invalid_prompt(settings, prompt):
    provider = FakeProvider()

    with pytest.raises(
        InvalidGenerationPrompt,
        match="^INVALID_GENERATION_PROMPT$",
    ):
        GenerationEngine(
            provider,
            settings,
        ).generate(prompt)

    assert provider.calls == []


def test_invalid_prompt_encoding(settings):
    provider = FakeProvider()

    with pytest.raises(
        InvalidGenerationPrompt,
        match="^INVALID_GENERATION_PROMPT_ENCODING$",
    ):
        GenerationEngine(
            provider,
            settings,
        ).generate(GenerationPrompt("system", "\ud800"))

    assert provider.calls == []


@pytest.mark.parametrize(
    "content",
    ["x" * 1024, "é" * 512],
)
def test_prompt_byte_limit(content):
    settings = GenerationSettings(
        _env_file=None,
        enabled=True,
        max_prompt_bytes=1024,
    )

    provider = FakeProvider()

    with pytest.raises(
        InvalidGenerationPrompt,
        match="^GENERATION_PROMPT_TOO_LARGE$",
    ):
        GenerationEngine(
            provider,
            settings,
        ).generate(GenerationPrompt("system", content))

    assert provider.calls == []


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (
            TimeoutError("private timeout details"),
            "GENERATION_TIMEOUT",
        ),
        (
            RuntimeError("private provider error"),
            "GENERATION_PROVIDER_UNAVAILABLE",
        ),
    ],
)
def test_provider_error_sanitization(
    settings,
    prompt,
    error,
    code,
):
    with pytest.raises(
        GenerationUnavailableError,
        match=f"^{code}$",
    ):
        GenerationEngine(
            FakeProvider(error),
            settings,
        ).generate(prompt)


@pytest.mark.parametrize(
    "config",
    [
        {"max_output_tokens": 0},
        {"max_output_tokens": 4097},
        {"timeout_seconds": 0},
        {"timeout_seconds": 121},
        {"timeout_seconds": float("nan")},
        {"max_prompt_bytes": 1},
        {"max_response_bytes": 1},
    ],
)
def test_invalid_generation_settings(config):
    with pytest.raises(ValidationError):
        GenerationSettings(
            _env_file=None,
            **config,
        )


def test_multilingual_generation(settings, prompt):
    output = json.dumps(
        {
            "status": "answered",
            "claims": [
                {
                    "text": "মেশিন লার্নিং ডেটা ব্যবহার করে।",
                    "evidence": [
                        {
                            "citation_id": "S1",
                            "quote": "Machine learning uses data.",
                        }
                    ],
                }
            ],
        },
        ensure_ascii=False,
    )

    result = GenerationEngine(
        FakeProvider(output),
        settings,
    ).generate(prompt)

    assert result.claims[0].text == ("মেশিন লার্নিং ডেটা ব্যবহার করে।")
