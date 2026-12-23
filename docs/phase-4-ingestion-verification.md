# Phase 4 — Document Ingestion and Processing

## Status

Local development verification completed.

## Implemented functionality

- Persistent PostgreSQL ingestion queue
- Worker lease management and heartbeat renewal
- Retry, backoff and expired lease recovery
- PDF integrity verification
- Native PDF text extraction
- Multilingual OCR pipeline
- Unicode normalization and quality classification
- Deterministic page-aware text chunking
- Versioned chunk persistence with SHA-256 verification
- Atomic page, chunk and job finalization
- Workspace isolation
- Safe ingestion and chunk backfill commands
- Transaction rollback protection
- Database cascade deletion

## Verification results

| Metric | Result |
|---|---|
| Passing tests | 713 |
| Failed tests | 0 |
| Backend statement coverage | 92.76% |
| Targeted integration tests | 79 passed |
| Test execution time | 44.80 seconds |
| Ruff lint | Passed |
| Ruff formatting | Passed |
| Alembic consistency | Passed |
| Dependency consistency | Passed |

## Local OCR dependencies

- Poppler
- Tesseract
- English language model
- Bengali language model
- Hindi language model

## Maintenance

Preview chunk backfill:

    python -m app.maintenance.backfill_chunks --all-workspaces --limit 10

The command defaults to dry-run mode.

## Verification limitations

Local database read-only audit passed with zero stored documents.
Real PDF and OCR behavior was verified using isolated test fixtures.

Bengali and Hindi language model availability is configured,
but separate multilingual OCR accuracy benchmarking remains pending.

Production deployment and full HTTP-to-worker smoke testing
remain separate release gates.

## Next milestone

Embedding generation, vector persistence, semantic retrieval
and citation-grounded RAG.
