from collections.abc import Callable
from dataclasses import dataclass

from app.generation.engine import (
    GenerationUnavailableError,
    InvalidGenerationPrompt,
    build_provider_request,
)
from app.generation.prompt import (
    PreparedPrompt,
    build_generation_prompt,
)
from app.generation.provider import ProviderRequest
from app.generation.settings import GenerationSettings
from app.schemas.generation import GenerationRequest
from app.schemas.retrieval_response import RetrievalResponse

MAX_MODEL_CONTEXT_TOKENS = 1048576
DEFAULT_SAFETY_MARGIN_TOKENS = 128
MAX_SAFETY_MARGIN_TOKENS = 4096


@dataclass(frozen=True, slots=True)
class BudgetedPrompt:
    prepared: PreparedPrompt
    input_tokens: int
    input_budget: int
    reserved_output_tokens: int
    safety_margin_tokens: int
    context_window_tokens: int


def plan_generation_prompt(
    request: GenerationRequest,
    retrieval: RetrievalResponse,
    settings: GenerationSettings,
    *,
    context_window_tokens: int,
    count_input_tokens: Callable[[ProviderRequest], int],
    safety_margin_tokens: int = DEFAULT_SAFETY_MARGIN_TOKENS,
    extractive_only: bool = False,
) -> BudgetedPrompt:
    if (
        type(context_window_tokens) is not int
        or not 256 <= context_window_tokens <= MAX_MODEL_CONTEXT_TOKENS
    ):
        raise InvalidGenerationPrompt("INVALID_MODEL_CONTEXT_WINDOW")

    if (
        type(safety_margin_tokens) is not int
        or not 0 <= safety_margin_tokens <= MAX_SAFETY_MARGIN_TOKENS
    ):
        raise InvalidGenerationPrompt("INVALID_TOKEN_SAFETY_MARGIN")

    input_budget = (
        context_window_tokens - settings.max_output_tokens - safety_margin_tokens
    )

    if input_budget <= 0:
        raise InvalidGenerationPrompt("INVALID_GENERATION_TOKEN_BUDGET")

    initial = build_generation_prompt(
        request,
        retrieval,
        extractive_only=extractive_only,
    )

    passage_count = len(initial.passages)

    for limit in range(passage_count, 0, -1):
        prepared = (
            initial
            if limit == passage_count
            else build_generation_prompt(
                request,
                retrieval,
                max_passages=limit,
                extractive_only=extractive_only,
            )
        )

        try:
            provider_request = build_provider_request(
                prepared.prompt,
                settings,
            )

        except InvalidGenerationPrompt as exc:
            if str(exc) != "GENERATION_PROMPT_TOO_LARGE":
                raise

            continue

        try:
            tokens = count_input_tokens(provider_request)

        except Exception:
            raise GenerationUnavailableError("GENERATION_TOKEN_COUNT_FAILED") from None

        if type(tokens) is not int or tokens <= 0:
            raise GenerationUnavailableError("INVALID_GENERATION_TOKEN_COUNT")

        if tokens <= input_budget:
            return BudgetedPrompt(
                prepared=prepared,
                input_tokens=tokens,
                input_budget=input_budget,
                reserved_output_tokens=(settings.max_output_tokens),
                safety_margin_tokens=safety_margin_tokens,
                context_window_tokens=context_window_tokens,
            )

    raise InvalidGenerationPrompt("GENERATION_CONTEXT_BUDGET_EXCEEDED")
