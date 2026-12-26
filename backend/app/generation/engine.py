import json

from app.generation.provider import (
    GenerationPrompt,
    GenerationProvider,
    ProviderRequest,
)
from app.generation.settings import GenerationSettings
from app.schemas.generation import GeneratedDraft


class GenerationUnavailableError(RuntimeError):
    pass


class InvalidGenerationPrompt(ValueError):
    pass


class InvalidGenerationOutput(GenerationUnavailableError):
    pass


def _unique_object(pairs):
    result = {}

    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_JSON_KEY")

        result[key] = value

    return result


def _reject_constant(value):
    raise ValueError("INVALID_JSON_CONSTANT")


def _parse_draft(
    raw: str,
    max_bytes: int,
) -> GeneratedDraft:
    if not isinstance(raw, str):
        raise InvalidGenerationOutput("INVALID_GENERATION_OUTPUT")

    if len(raw) > max_bytes:
        raise InvalidGenerationOutput("GENERATION_OUTPUT_TOO_LARGE")

    try:
        size = len(raw.encode("utf-8"))
    except UnicodeEncodeError:
        raise InvalidGenerationOutput("INVALID_GENERATION_ENCODING") from None

    if size > max_bytes:
        raise InvalidGenerationOutput("GENERATION_OUTPUT_TOO_LARGE")

    try:
        payload = json.loads(
            raw,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )

        return GeneratedDraft.model_validate(payload)

    except (ValueError, RecursionError):
        raise InvalidGenerationOutput("INVALID_GENERATION_OUTPUT") from None


def _validate_prompt(
    prompt: GenerationPrompt,
    max_bytes: int,
) -> None:
    if not isinstance(prompt, GenerationPrompt):
        raise InvalidGenerationPrompt("INVALID_GENERATION_PROMPT")

    parts = (prompt.system, prompt.user)

    if any(not isinstance(part, str) or not part.strip() for part in parts):
        raise InvalidGenerationPrompt("INVALID_GENERATION_PROMPT")

    if sum(len(part) for part in parts) > max_bytes:
        raise InvalidGenerationPrompt("GENERATION_PROMPT_TOO_LARGE")

    try:
        size = sum(len(part.encode("utf-8")) for part in parts)
    except UnicodeEncodeError:
        raise InvalidGenerationPrompt("INVALID_GENERATION_PROMPT_ENCODING") from None

    if size > max_bytes:
        raise InvalidGenerationPrompt("GENERATION_PROMPT_TOO_LARGE")


def build_provider_request(
    prompt: GenerationPrompt,
    settings: GenerationSettings,
) -> ProviderRequest:
    _validate_prompt(
        prompt,
        settings.max_prompt_bytes,
    )

    return ProviderRequest(
        prompt=prompt,
        output_schema=GeneratedDraft.model_json_schema(),
        max_output_tokens=settings.max_output_tokens,
        timeout_seconds=settings.timeout_seconds,
        max_response_bytes=settings.max_response_bytes,
    )


class GenerationEngine:
    def __init__(
        self,
        provider: GenerationProvider,
        settings: GenerationSettings | None = None,
    ):
        self._provider = provider
        self.settings = settings or GenerationSettings()

    def generate(
        self,
        prompt: GenerationPrompt,
    ) -> GeneratedDraft:
        if not self.settings.enabled:
            raise GenerationUnavailableError("GENERATION_DISABLED")

        request = build_provider_request(prompt, self.settings)

        try:
            raw = self._provider.generate(request)

        except TimeoutError:
            raise GenerationUnavailableError("GENERATION_TIMEOUT") from None

        except Exception:
            raise GenerationUnavailableError(
                "GENERATION_PROVIDER_UNAVAILABLE"
            ) from None

        return _parse_draft(
            raw,
            self.settings.max_response_bytes,
        )
