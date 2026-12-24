# Phase 6 - Secure Hybrid Retrieval

## Architecture

- Multilingual query embeddings
- PostgreSQL pgvector dense retrieval
- PostgreSQL full-text sparse retrieval
- Reciprocal Rank Fusion (RRF)
- Token-budgeted context construction
- Source-grounded citations
- Workspace-level authorization

## API

POST /api/v1/workspaces/{workspace_id}/retrieval/search

## Security and Resource Limits

- Auth0 authentication
- Workspace membership validation
- Cross-workspace isolation
- Maximum request body: 64 KiB
- Request body timeout: 10 seconds
- Database statement timeout: 5 seconds
- Retrieval concurrency limit: 1 per process
- Cache-Control: no-store
- Sanitized error responses
- Retrieval disabled by default

## Synthetic Quality Benchmark

- Queries: 18
- Hybrid hit rate: 100%
- Recall: 98.15%
- MRR: 1.00
- nDCG: 97.63%
- Mean search latency: 4.24 ms

Search latency excludes query embedding time.

Strict sparse matching remains the default.
Filtered OR matching is available as an alternative.

## Database Migration

Revision: a64c0e19b72d

## Limitations

Synthetic benchmark results are not production guarantees.
Production load testing and deployment validation remain pending.
Answer generation is planned for Phase 7.
