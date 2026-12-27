# DocuMind AI frontend

A Vite research workspace and product site. Copy this project into `DocuMind-AI-v2/frontend/` without changing the FastAPI backend. The frontend does not host inference or store credentials.

## Run locally

```sh
pnpm install
pnpm dev
pnpm typecheck
pnpm test
pnpm build
```

`pnpm verify` runs type checking, unit/component tests and the build. To run the browser smoke suite, install Chromium with `pnpm exec playwright install chromium`, then run `pnpm test:e2e`. Playwright starts a separate demo instance.

### Design preview

Vite dev mode without Auth0 configuration opens the local demo at `/`; the public site lives at `/product`. Sample PDFs are synthetic; the exact citation quotes appear in the sample PDF on the corresponding pages. PDF files added to the preview are opened locally and never uploaded or indexed. The sample question is about supervised and unsupervised learning. Other questions have insufficient demo evidence. Deleting a cited source demonstrates redaction. Local documents, preferences, and conversation changes reset on reload. To build a static, deliberately public **demo**, set `VITE_DOCUMIND_MODE=demo` before building. This is not fake authentication and should not be used for a live deployment.

### Connected mode

Copy `.env.example` to `.env.local`. All `VITE_*` variables are visible to the browser. Set the public Auth0 SPA domain and client ID, the API audience, and the FastAPI API origin. Do not put client secrets, API keys, or tokens in Vite environment variables. With configured Auth0, the production homepage is public and workspace routes require sign-in. Without configuration a production build does not silently fall back to demo mode.

For Vite's default local URL add `http://localhost:5173/auth/callback` to **Allowed Callback URLs** and `http://localhost:5173` to **Allowed Web Origins** and **Allowed Logout URLs** in Auth0. If using a different preview URL, add that exact origin and its `/auth/callback` URL. Add deployed origins similarly. Configure CORS in the existing FastAPI deployment for the authorized frontend origin and the required authorization/request headers. Configure `Retry-After` and `X-Request-ID` as exposed response headers if the API returns them.

The Auth0 SDK uses in-memory access tokens. The connected account gate calls `GET /api/v1/auth/session` and does not render demo workspace data or treat an unverified response structure as workspace authorization.

### Integration checklist

The backend checkout and its OpenAPI export were not present in this workspace. `src/api.ts` implements the confirmed conversation URL family, an authenticated client, validated submission payloads, and a bounded polling helper. UI bindings are intentionally not enabled for connected data. Before merge:

1. Obtain the actual FastAPI OpenAPI document and confirm auth bootstrap/session semantics, workspace roles, document metadata/ingestion/download, and all request/response codecs.
2. Confirm the create/rename fields, cursor and sequence parameter names, turn response envelope, citation fields and authorized page/download endpoint. Bind these verified codecs to the client operations.
3. Wire live query/state and authorization for workspaces, documents, members and conversations; exercise revocation, cache isolation, uncertain-network retries with the original request ID, 202 polling and redaction against real fixtures.
4. Run the accessibility, responsive and end-to-end matrix on actual connected data before relying on the frontend in production.

### Static hosting

On Netlify or Cloudflare Pages use `frontend/` as the project root, `pnpm build` as the build command, and `dist/` as the publish directory. Set the public Vite environment values at build time. `public/_redirects` supplies a SPA fallback. Use the HTTPS origin of your FastAPI deployment in production; the default loopback address is only for local development. No deployment is performed by this repo.
