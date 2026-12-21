import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types

log = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"

load_dotenv(dotenv_path=ENV_FILE)

_NON_RETRYABLE_TOKENS = (
    "401",
    "403",
    "api_key_invalid",
    "invalid api key",
    "permission_denied",
    "unauthenticated",
    "not found",
)
_RETRYABLE_TOKENS = (
    "429",
    "503",
    "504",
    "timeout",
    "deadline",
    "temporarily",
    "unavailable",
    "rate limit",
    "resource_exhausted",
    "connection",
)


def _classify_error(error: Exception) -> str:
    msg = str(error).lower()
    if any(t in msg for t in ("api_key_invalid", "invalid api key", "401", "unauthenticated", "permission_denied", "403")):
        return "invalid_api_key"
    if any(t in msg for t in ("resource_exhausted", "quota", "429", "rate limit")):
        return "quota_exhausted"
    if isinstance(error, TimeoutError) or "timeout" in msg or "deadline" in msg:
        return "timeout"
    if any(t in msg for t in ("503", "504", "unavailable", "temporarily")):
        return "model_unavailable"
    return type(error).__name__


def _is_retryable(error: Exception) -> bool:
    msg = str(error).lower()
    if any(tok in msg for tok in _NON_RETRYABLE_TOKENS):
        return False
    if isinstance(error, (TimeoutError, ConnectionError)):
        return True
    return any(tok in msg for tok in _RETRYABLE_TOKENS)


def _env_float(name: str, default: float | None = None) -> float | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


class LLMManager:
    """Thread-safe Gemini client wrapper with timeout, jittered retry, and token/cost telemetry."""

    def __init__(
        self,
        model_name: str | None = None,
        timeout_s: float | None = None,
        max_retries: int | None = None,
    ):
        self.api_key = (os.getenv("GOOGLE_API_KEY") or "").strip()
        if not self.api_key:
            raise ValueError(
                "GOOGLE_API_KEY is missing. Add GOOGLE_API_KEY to your .env file."
            )

        self.model_name = (model_name or os.getenv("DOCUMIND_LLM_MODEL", "gemini-3.1-flash-lite")).strip()
        cfg_timeout = timeout_s if timeout_s is not None else (_env_float("DOCUMIND_LLM_TIMEOUT_S", 30.0) or 30.0)
        cfg_retries = max_retries if max_retries is not None else int(os.getenv("DOCUMIND_LLM_MAX_RETRIES", "2"))
        self.timeout_s = max(1.0, float(cfg_timeout))
        self.max_retries = max(0, int(cfg_retries))

        self._usage_local = threading.local()
        self._usage_lock = threading.Lock()
        self._total_usage: dict[str, int] = {"requests": 0, "prompt_tokens": 0, "output_tokens": 0, "total_tokens": 0}

        http_opts = types.HttpOptions(timeout=int(self.timeout_s * 1000)) if hasattr(types, "HttpOptions") else None
        try:
            self.client = genai.Client(api_key=self.api_key, http_options=http_opts) if http_opts else genai.Client(api_key=self.api_key)
        except TypeError:
            self.client = genai.Client(api_key=self.api_key)

        log.info("Initialized LLM Model: %s (timeout=%.1fs, retries=%d)", self.model_name, self.timeout_s, self.max_retries)

    @property
    def last_usage(self) -> dict[str, int]:
        return dict(getattr(self._usage_local, "last", {}))

    @last_usage.setter
    def last_usage(self, value: dict[str, int]) -> None:
        self._usage_local.last = dict(value)

    def get_usage_summary(self) -> dict[str, int | float | None]:
        """Return cumulative token usage and optional env-configured estimated USD cost."""
        with self._usage_lock:
            totals = dict(self._total_usage)
        in_rate = _env_float("DOCUMIND_INPUT_COST_PER_1M")
        out_rate = _env_float("DOCUMIND_OUTPUT_COST_PER_1M")
        est_cost = None
        if in_rate is not None and out_rate is not None:
            est_cost = round(
                (totals["prompt_tokens"] / 1_000_000.0) * in_rate
                + (totals["output_tokens"] / 1_000_000.0) * out_rate,
                6,
            )
        return {**totals, "estimated_cost_usd": est_cost}

    def _record_usage(self, response) -> None:
        usage = getattr(response, "usage_metadata", None)
        if not usage:
            self.last_usage = {}
            return
        entry = {
            "prompt_tokens": int(getattr(usage, "prompt_token_count", 0) or 0),
            "output_tokens": int(getattr(usage, "candidates_token_count", 0) or 0),
            "total_tokens": int(getattr(usage, "total_token_count", 0) or 0),
        }
        self.last_usage = entry
        with self._usage_lock:
            self._total_usage["requests"] += 1
            for k in ("prompt_tokens", "output_tokens", "total_tokens"):
                self._total_usage[k] += entry[k]
        log.info(
            "LLM usage model=%s prompt=%d output=%d total=%d",
            self.model_name,
            entry["prompt_tokens"],
            entry["output_tokens"],
            entry["total_tokens"],
        )

    def _call_once(self, kwargs: dict) -> tuple[str | None, Exception | None]:
        try:
            response = self.client.models.generate_content(**kwargs)
        except Exception as error:
            return None, error
        self._record_usage(response)
        try:
            text = getattr(response, "text", None)
        except ValueError:
            log.warning("Gemini blocked response candidate (safety_blocked)")
            return "The model declined to answer this request due to safety policies.", None
        if not text or not str(text).strip():
            return "The model returned an empty response.", None
        return str(text).strip(), None

    def generate_response(self, prompt: str, system_instruction: str | None = None) -> str:
        config = None
        if system_instruction and hasattr(types, "GenerateContentConfig"):
            config = types.GenerateContentConfig(system_instruction=system_instruction)

        kwargs: dict[str, Any] = {"model": self.model_name, "contents": prompt}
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
                _classify_error(error),
                attempt + 1,
                self.max_retries,
                delay,
            )
            time.sleep(delay)

        category = _classify_error(last_error) if last_error is not None else "unknown"
        raise RuntimeError(f"Gemini generation failed ({category}).") from last_error
