from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class GenerationPrompt:
    system: str
    user: str


@dataclass(frozen=True, slots=True)
class ProviderRequest:
    prompt: GenerationPrompt
    output_schema: dict[str, object]
    max_output_tokens: int
    timeout_seconds: float
    max_response_bytes: int


class GenerationProvider(Protocol):
    def generate(self, request: ProviderRequest) -> str:
        """
        Return a complete JSON response.

        Implementations must enforce request deadlines,
        output-token limits, and transport response limits.
        """
        ...
