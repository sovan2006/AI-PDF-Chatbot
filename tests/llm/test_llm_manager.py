"""Unit and contract tests for LLMManager (deterministic mocked Gemini client)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from services.llm_manager import LLMManager


pytestmark = pytest.mark.llm


class TestLLMManager:
    def test_missing_api_key_raises(self, monkeypatch):
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        with pytest.raises(ValueError, match="GOOGLE_API_KEY is missing"):
            LLMManager()

    def test_init_and_generate_success_with_usage_telemetry(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_API_KEY", "fake-qa-key-not-real")
        usage = SimpleNamespace(prompt_token_count=120, candidates_token_count=30, total_token_count=150)
        fake_client = SimpleNamespace(
            models=SimpleNamespace(generate_content=Mock(return_value=SimpleNamespace(text="  Answer [Source 1].  ", usage_metadata=usage)))
        )
        with patch("services.llm_manager.genai.Client", return_value=fake_client) as ctor:
            mgr = LLMManager(timeout_s=15.0, max_retries=2)
            assert mgr.model_name == "gemini-3.1-flash-lite"
            assert ctor.call_args.kwargs["api_key"] == "fake-qa-key-not-real"
            out = mgr.generate_response("Prompt text", system_instruction="Be grounded.")
            assert out == "Answer [Source 1]."
            assert mgr.last_usage == {"prompt_tokens": 120, "output_tokens": 30, "total_tokens": 150}

    def test_empty_model_response_fallback(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_API_KEY", "fake-qa-key-not-real")
        fake_client = SimpleNamespace(
            models=SimpleNamespace(generate_content=Mock(return_value=SimpleNamespace(text="")))
        )
        with patch("services.llm_manager.genai.Client", return_value=fake_client):
            mgr = LLMManager()
            assert mgr.generate_response("Prompt") == "The model returned an empty response."

    def test_provider_timeout_retries_then_wraps_error(self, monkeypatch):
        # BUG-027 fixed: retries transient errors with bounded backoff before failing cleanly
        monkeypatch.setenv("GOOGLE_API_KEY", "fake-qa-key-not-real")
        gen_mock = Mock(side_effect=TimeoutError("upstream deadline exceeded"))
        fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=gen_mock))
        with patch("services.llm_manager.genai.Client", return_value=fake_client), \
             patch("services.llm_manager.time.sleep") as sleep_mock:
            mgr = LLMManager(max_retries=2)
            with pytest.raises(RuntimeError, match="Gemini generation failed"):
                mgr.generate_response("Prompt")
            assert gen_mock.call_count == 3
            assert sleep_mock.call_count == 2

    def test_non_retryable_error_fails_immediately(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_API_KEY", "fake-qa-key-not-real")
        gen_mock = Mock(side_effect=ValueError("invalid request payload"))
        fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=gen_mock))
        with patch("services.llm_manager.genai.Client", return_value=fake_client):
            mgr = LLMManager(max_retries=2)
            with pytest.raises(RuntimeError, match="Gemini generation failed"):
                mgr.generate_response("Prompt")
            assert gen_mock.call_count == 1

    @pytest.mark.live
    def test_live_gemini_generation_skipped_without_approval(self):
        pytest.skip("NOT RUN: Live Gemini API calls require approved GOOGLE_API_KEY and budget.")
