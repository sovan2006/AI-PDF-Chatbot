# Phase 3 — Secure Document Management

## Overview

DocuMind AI implements a workspace-scoped document management
foundation using FastAPI, PostgreSQL and pluggable object storage.

## Architecture

Client
  -> FastAPI API
  -> Auth0 JWT validation
  -> Workspace RBAC
  -> Document services
  -> PostgreSQL metadata
  -> Local or S3 storage adapter

## Document Lifecycle

- pending: Upload reservation committed.
- stored: Validated document successfully persisted.
- failed: Document cannot be restored or requires review.
- deleting: Deletion intent committed; storage removal may
  require retry.

## API Endpoints

- POST /api/v1/workspaces/{workspace_id}/documents
- GET /api/v1/workspaces/{workspace_id}/documents
- GET /api/v1/workspaces/{workspace_id}/documents/{document_id}
- GET /api/v1/workspaces/{workspace_id}/documents/{document_id}/download
- DELETE /api/v1/workspaces/{workspace_id}/documents/{document_id}

The upload endpoint accepts a raw PDF request body with a
filename query parameter.

## Security Controls

- Auth0 access token validation
- Workspace membership and RBAC
- Cross-workspace document isolation
- Generated canonical object keys
- MIME type and filename validation
- File-size and PDF page limits
- SHA-256 content verification
- Per-workspace duplicate detection
- Bounded upload and download concurrency
- Recoverable deletion workflow
- Private storage
- Sanitized API errors and request IDs

## Authorization Matrix

| Action | Owner | Admin | Member | Viewer |
|---|---|---|---|---|
| List | Yes | Yes | Yes | Yes |
| Download | Yes | Yes | Yes | Yes |
| Upload | Yes | Yes | Yes | No |
| Delete | Yes | Yes | No | No |

## Maintenance

Run read-only reconciliation:

    python -m app.maintenance.reconcile --min-age-minutes 60

Apply mode is restricted to local storage in development or
testing. All API and ingestion processes must be stopped before
running apply mode.

## Testing

    DOCUMIND_RUN_DB_TESTS=1 python -m pytest \
      -q --cov=app --cov-fail-under=85 --tb=no

## Current Limitations

- Real cloud S3 integration remains unverified.
- No automatic malware scanning or full parser sandbox.
- No distributed maintenance lock or background job scheduler.
- Versioned S3 object removal requires further implementation.
- PDF extraction, OCR, embeddings and RAG are not implemented.
- Document mutation and download APIs are currently gated to
  development and testing.

This milestone establishes a tested local development
foundation, not a production deployment.
