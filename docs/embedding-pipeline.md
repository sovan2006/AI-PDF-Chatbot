# DocuMind AI — Embedding Pipeline

## Architecture

PDF ingestion
-> Text extraction and OCR
-> Text normalization
-> Document chunking
-> Embedding job scheduling
-> PostgreSQL persistent queue
-> Embedding inference
-> pgvector persistence

## Embedding model

- Model: intfloat/multilingual-e5-small
- Revision: 614241f622f53c4eeff9890bdc4f31cfecc418b3
- Dimensions: 384
- Maximum model input: 512 tokens
- Normalized vectors
- Cosine distance
- Versioned embedding profiles
- Offline inference using cached model files

## Reliability

- Idempotent job scheduling
- Workspace-scoped processing
- Persistent job state
- Bounded retries and backoff
- Expired lease recovery
- Concurrent worker protection
- Lease heartbeat
- Stale worker protection
- Graceful SIGINT and SIGTERM handling

## Worker operation

The embedding worker is disabled by default.
Enable it using DOCUMIND_EMBEDDING_ENABLED=1.

Run from the backend directory:

    DOCUMIND_EMBEDDING_ENABLED=1 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    ./.venv/bin/python -m app.maintenance.embedding_worker \
      --workspace-id WORKSPACE_UUID

Use --watch for continuous processing.

Use --all-workspaces only when intentionally processing
all eligible workspaces.

## Verification

- Full regression: 1023 passed
- Overall code coverage: 93.32%
- Required coverage: 85%
- Real offline model inference: passed
- Real PostgreSQL vector persistence: passed
- Concurrent processing: passed
- Graceful shutdown: passed
- Database migration: e51b8c7d9a20

## Next phase

Hybrid retrieval, ranking, contextual retrieval,
citation generation and RAG integration.
