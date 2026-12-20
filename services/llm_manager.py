import logging
import os
import secrets
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

log = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"

load_dotenv(dotenv_path=ENV_FILE)

_RETRYABLE_TOKENS = ("429", "503", "504", "timeout", "deadline", "temporarily", "unavailable", "rate limit", "connection")


def _is_retryable(error: Exception) -> bool:
    if isinstance(error, (TimeoutError, ConnectionError)):
        return True
    msg = str(error).lower()
    return any(tok in msg for tok in _RETRYABLE_TOKENS)


class LLMManager:
    """Gemini client wrapper with timeout, bounded jittered retry, and token telemetry."""

    def __init__(
        self,
        model_name: str | None = None,
        timeout_s: float = 30.0,
        max_retries: int = 2,
    ):
        self.api_key = os.getenv("GOOGLE_API_KEY")
        if not self.api_key:
            raise ValueError(
                "GOOGLE_API_KEY is missing. Add GOOGLE_API_KEY to your .env file."
            )

        self.model_name = model_name or os.getenv("DOCUMIND_LLM_MODEL", "gemini-3.1-flash-lite")
        self.timeout_s = max(1.0, float(timeout_s))
        self.max_retries = max(0, int(max_retries))
        self.last_usage: dict[str, int] = {}

        http_opts = None
        if hasattr(types, "HttpOptions"):
            http_opts = types.HttpOptions(timeout=int(self.timeout_s * 1000))
        try:
            self.client = genai.Client(api_key=self.api_key, http_options=http_opts) if http_opts else genai.Client(api_key=self.api_key)
        except TypeError:
            self.client = genai.Client(api_key=self.api_key)

        log.info("Initialized LLM Model: %s (timeout=%.1fs, retries=%d)", self.model_name, self.timeout_s, self.max_retries)

    def _record_usage(self, response) -> None:
        usage = getattr(response, "usage_metadata", None)
        if not usage:
            self.last_usage = {}
            return
        self.last_usage = {
            "prompt_tokens": int(getattr(usage, "prompt_token_count", 0) or 0),
            "output_tokens": int(getattr(usage, "candidates_token_count", 0) or 0),
            "total_tokens": int(getattr(usage, "total_token_count", 0) or 0),
        }
        log.info(
            "LLM usage model=%s prompt=%d output=%d total=%d",
            self.model_name,
            self.last_usage["prompt_tokens"],
            self.last_usage["output_tokens"],
            self.last_usage["total_tokens"],
        )

    def _call_once(self, kwargs: dict) -> tuple[str | None, Exception | None]:
        try:
            response = self.client.models.generate_content(**kwargs)
        except Exception as error:
            return None, error
        self._record_usage(response)
        text = getattr(response, "text", None)
        if not text or not str(text).strip():
            return "The model returned an empty response.", None
        return str(text).strip(), None

    def generate_response(self, prompt: str, system_instruction: str | None = None) -> str:
        config = None
        if system_instruction and hasattr(types, "GenerateContentConfig"):
            config = types.GenerateContentConfig(system_instruction=system_instruction)

        kwargs = {"model": self.model_name, "contents": prompt}
        if config is not None:
            kwargs["config"] = config

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            text, error = self._call_once(kwargs)
            if error is None:
                return text or "The model returned an empty response."
            last_error = error
            if attempt >= self.max_retries or not _is_retryable(error):
                break
            delay = (0.5 * (2**attempt)) + (secrets.randbelow(250) / 1000.0)
            log.warning(
                "Transient Gemini error (%s); retrying %d/%d in %.2fs",
                type(error).__name__,
                attempt + 1,
                self.max_retries,
                delay,
            )
            time.sleep(delay)

        raise RuntimeError(f"Gemini generation failed ({type(last_error).__name__}).") from last_error
