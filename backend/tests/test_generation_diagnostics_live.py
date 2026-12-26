import os
import re

import pytest
from test_document_chunk_schema import chunk_engine as chunk_engine
from test_generation_live import live_client as live_client
from test_retrieval_authorization_db import retrieval_case as retrieval_case

import app.generation.service as generation_service
from app.generation.engine import GenerationEngine
from app.generation.llama_cpp import LlamaCppProvider
from app.schemas.generation import GenerationRequest

pytestmark = pytest.mark.skipif(
    os.getenv("DOCUMIND_RUN_DB_TESTS") != "1"
    or os.getenv("DOCUMIND_RUN_GENERATION_BENCHMARKS") != "1",
    reason="Live generation diagnostics require explicit opt-in.",
)


def print_error(stage, error):
    message = str(error)

    safe_code = (
        message
        if re.fullmatch(r"[A-Z][A-Z0-9_]{2,100}", message)
        else "DETAIL_REDACTED"
    )

    print(f"\n{stage}: FAILED")
    print("Exception type:", type(error).__name__)
    print("Error code:", safe_code)


@pytest.mark.parametrize(
    "query,expected",
    [
        (
            "What improves document retrieval?",
            "answered",
        ),
        (
            "What is the warranty period for a dishwasher?",
            "insufficient_evidence",
        ),
    ],
)
def test_diagnose_live_generation(
    monkeypatch,
    live_client,
    retrieval_case,
    query,
    expected,
):
    original_plan = generation_service.plan_generation_prompt
    original_count = LlamaCppProvider.count_input_tokens
    original_generate = LlamaCppProvider.generate
    original_engine = GenerationEngine.generate
    original_grounding = generation_service.verify_grounded_draft

    def trace_plan(request, retrieval, *args, **kwargs):
        print("\n===== RETRIEVED PASSAGES =====")
        print("Passage count:", len(retrieval.passages))

        for passage in retrieval.passages:
            print("Citation:", passage.citation.citation_id)
            print("Text:", passage.text)

        try:
            budget = original_plan(
                request,
                retrieval,
                *args,
                **kwargs,
            )
        except Exception as error:
            print_error("PROMPT PLANNING", error)
            raise

        print("\n===== PREPARED PROMPT =====")
        print(budget.prepared.prompt.user)

        return budget

    def trace_count(self, request):
        try:
            result = original_count(self, request)
        except Exception as error:
            print_error("TOKEN COUNTING", error)
            raise

        print("Input token count:", result)

        return result

    def trace_generate(self, request):
        try:
            raw = original_generate(self, request)
        except Exception as error:
            print_error("LLAMA PROVIDER", error)
            raise

        print("\n===== RAW MODEL OUTPUT =====")
        print(raw)

        return raw

    def trace_engine(self, prompt):
        try:
            draft = original_engine(self, prompt)
        except Exception as error:
            print_error("GENERATION ENGINE", error)
            raise

        print("\n===== VALIDATED DRAFT =====")
        print(draft.model_dump_json(indent=2))

        return draft

    def trace_grounding(*args, **kwargs):
        try:
            result = original_grounding(*args, **kwargs)
        except Exception as error:
            print_error("GROUNDING VALIDATION", error)
            raise

        print("\n===== GROUNDING VALIDATED =====")
        print(result.model_dump_json(indent=2))

        return result

    monkeypatch.setattr(
        generation_service,
        "plan_generation_prompt",
        trace_plan,
    )

    monkeypatch.setattr(
        LlamaCppProvider,
        "count_input_tokens",
        trace_count,
    )

    monkeypatch.setattr(
        LlamaCppProvider,
        "generate",
        trace_generate,
    )

    monkeypatch.setattr(
        GenerationEngine,
        "generate",
        trace_engine,
    )

    monkeypatch.setattr(
        generation_service,
        "verify_grounded_draft",
        trace_grounding,
    )

    print("\n===== QUESTION =====")
    print(query)

    service = live_client.app.state.generation_runtime

    try:
        result = service.answer_authorized(
            retrieval_case.identity,
            retrieval_case.home_workspace,
            GenerationRequest(
                query=query,
                top_k=5,
                answer_language="en",
            ),
        )

    except Exception as error:
        print_error("FINAL GENERATION RESULT", error)
        raise

    print("\n===== FINAL RESPONSE =====")
    print(result.model_dump_json(indent=2))

    assert result.status == expected
