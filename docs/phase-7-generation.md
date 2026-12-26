# Phase 7 — Secure Evidence-Grounded Generation

## Overview

DocuMind AI v2 implements local, evidence-grounded question
answering over authorized PDF documents.

## Architecture

PDF ingestion
    -> extraction and normalization
    -> chunking
    -> MiniLM embeddings
    -> PostgreSQL / pgvector
    -> hybrid retrieval
    -> evidence selection
    -> multilingual script validation
    -> evidence verification
    -> exact quotation validation
    -> final workspace authorization
    -> cited answer or abstention

## Models and runtime

- Embeddings: sentence-transformers/all-MiniLM-L6-v2
- Embedding dimensions: 384
- Generation: Qwen3-4B-Instruct-2507
- Quantization: Q4_K_M GGUF
- Runtime: llama.cpp
- Model context window: 4096 tokens
- Local inference endpoint: http://127.0.0.1:8089
- Concurrent generation capacity: 1
- Validation hardware: Apple M1, 8 GB RAM

## API

POST /api/v1/workspaces/{workspace_id}/generation/answer

Requires an authenticated identity and authorized workspace access.

Example request:

    {
        "query": "What improves document retrieval?",
        "answer_language": "en",
        "top_k": 5
    }

Responses contain structured claims, exact evidence quotations,
source citations and a generated answer.

Requests without sufficient verified evidence abstain.

## Security controls

- Workspace-scoped retrieval and document filtering.
- Membership revalidation before provider operations.
- Final authorization before returning a generated response.
- Bounded input, output and request duration.
- Structured model-output validation.
- Exact source quotation checks.
- Local-only llama.cpp provider.
- No free-form generation fallback in the API runtime.
- Generation disabled by default.

## Configuration

Generation and retrieval must be explicitly enabled in the
local development environment.

Keep all real credentials in ignored environment files.

Relevant generation settings include:

- DOCUMIND_GENERATION_ENABLED
- DOCUMIND_GENERATION_LLAMA_PORT
- DOCUMIND_GENERATION_CONTEXT_WINDOW_TOKENS
- DOCUMIND_GENERATION_SAFETY_MARGIN_TOKENS
- DOCUMIND_GENERATION_REQUEST_TIMEOUT_SECONDS

Use backend/.env.example for configuration guidance.

## Validation results

Validated on 26 December 2026.

| Metric | Result |
|---|---:|
| Backend regression tests passed | 1749 |
| Regression tests skipped | 134 |
| Backend statement coverage | 95.02% |
| Live production-path tests passed | 37 |
| Generation API statement coverage | 100% |
| Database migration consistency | Passed |
| Formatting and linting | Passed |
| Dependency consistency | Passed |

Latest measured PDF RAG response latency: 3.82 seconds.

Latest measured complete PDF pipeline test latency:
11.15 seconds.

These are local smoke-test observations, not production
latency guarantees.

## Testing

Production-path live tests require explicit opt-in through
DOCUMIND_RUN_GENERATION_TESTS=1.

Standalone experimental model benchmarks use the separate
DOCUMIND_RUN_GENERATION_BENCHMARKS=1 flag.

Earlier experimental baselines exposed direct-generation
and standalone evidence-verification quality failures.
Their original assertions are preserved.

## Known limitations

- Answers are currently extractive and evidence constrained.
- Script validation does not guarantee language correctness.
- Model-based verification cannot guarantee factual accuracy
  or resistance to every prompt injection.
- Oversized evidence contexts may be rejected.
- Live browser upload and complete Auth0 browser-to-answer
  integration require additional testing.
- Large-scale performance and public deployment have not
  been certified.

## Release status

Phase 7 backend validation passed for local development.
Public production release requires further deployment,
security and load validation.
