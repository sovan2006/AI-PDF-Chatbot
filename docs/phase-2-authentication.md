# Phase 2 - Authentication and Workspace Authorization

## Overview

DocuMind AI uses Auth0 for authentication and
FastAPI for protected API access.

PostgreSQL stores application users, workspaces,
and workspace membership information.

## Authentication Architecture

Auth0 Universal Login
        |
OAuth 2.0 Authorization Code with PKCE
        |
RS256 Access Token
        |
FastAPI JWT Verification
        |
User Provisioning
        |
Workspace Membership Authorization
        |
PostgreSQL

## Security Controls

- OAuth 2.0 Authorization Code Flow with PKCE.
- RFC 9068 JWT access tokens.
- RS256 signature verification using Auth0 JWKS.
- Issuer, audience, expiration and client validation.
- Required documind:access permission.
- ID token rejection at protected API endpoints.
- Access token lifetime configured to 900 seconds.
- Idempotent and concurrency-safe user provisioning.
- Role-based workspace authorization.
- Cross-workspace access isolation.
- Separate application and migration database roles.
- Environment secrets excluded from Git.

## Workspace Roles

| Role | Access |
|------|--------|
| Owner | Workspace administration and membership management |
| Admin | Workspace administration and membership visibility |
| Member | Authorized workspace access |
| Viewer | Read access |

## API Endpoints

| Method | Endpoint |
|--------|----------|
| GET | /api/v1/auth/session |
| POST | /api/v1/auth/bootstrap |
| GET | /api/v1/auth/me |
| POST | /api/v1/workspaces |
| GET | /api/v1/workspaces |
| GET | /api/v1/workspaces/{id} |
| PATCH | /api/v1/workspaces/{id} |
| GET | /api/v1/workspaces/{id}/members |
| PUT | /api/v1/workspaces/{id}/members/{member_id} |
| DELETE | /api/v1/workspaces/{id}/members/{member_id} |

## Local Validation Results

- Automated tests: 82 passed.
- Code coverage: 98.97%.
- Minimum coverage requirement: 85%.
- Live Auth0 authentication smoke test: Passed.
- User provisioning idempotency: Passed.
- Workspace isolation tests: Passed.
- Database credential rotation: Passed.
- Ruff linting and formatting: Passed.
- Dependency validation: Passed.
- Alembic consistency: Passed.

## Release Requirements

- GitHub CI checks must pass.
- Development identity-provider access policy must be reviewed.
- Production environment configuration requires separate validation.
- No real credentials or access tokens may be committed.

