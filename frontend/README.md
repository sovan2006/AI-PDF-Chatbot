# DocuMind AI · Frontend

[Open DocuMind AI](https://documind-ai.sovan2006.workers.dev/) · [Workspace settings](https://documind-ai.sovan2006.workers.dev/app/settings) · [Full project setup](../README.md#local-development-setup)

The React and TypeScript app puts the answer, cited passage and PDF reader in one workspace. Vite serves the app locally. In connected mode, FastAPI handles document processing, retrieval and inference.

## Run the demo

From the repository root, use Node.js 22 and pnpm 10.

```bash
cd frontend
pnpm install --frozen-lockfile
VITE_DOCUMIND_MODE=demo pnpm dev
```

Open the URL printed by Vite. At `/`, ask **What is the difference between supervised and unsupervised learning?** Select the citations and compare the excerpts on pages 4 and 7. Try an unrelated question to see how the workspace handles missing evidence.

The demo uses synthetic sample documents. PDFs you add stay in the browser for preview and are never indexed. Reloading resets the demo documents and conversation edits.

## Connect to FastAPI

1. Follow the [backend setup](../README.md#local-development-setup). From `frontend/`, copy [`.env.example`](.env.example) to `.env.local` on first setup.
2. Set `VITE_DOCUMIND_MODE=connected` and `VITE_API_BASE_URL=http://127.0.0.1:8001`. Use the API origin without an extra `/api/v1` suffix.
3. Fill in `VITE_AUTH0_DOMAIN`, `VITE_AUTH0_CLIENT_ID` and `VITE_AUTH0_AUDIENCE` using the SPA registration and API audience. All `VITE_*` values are public. Keep secrets and tokens out of these files.
4. Register the exact browser origin in Auth0 and FastAPI. Restart Vite with `pnpm dev --host 127.0.0.1`.

| Setting | Local value |
| --- | --- |
| Auth0 Allowed Callback URLs | `http://127.0.0.1:5173/auth/callback` |
| Auth0 Allowed Web Origins and Allowed Logout URLs | `http://127.0.0.1:5173` |
| FastAPI CORS origin | `http://127.0.0.1:5173` |

If you use `localhost` or another port, change every matching entry. For the hosted app, use `https://documind-ai.sovan2006.workers.dev` and append `/auth/callback` for the callback URL.

## Check the connection

[App.tsx](src/App.tsx) handles routing, Auth0 and the session check. After sign-in, the app requests `GET /api/v1/auth/session`. The [connected workspace](src/ConnectedWorkspaceShell.tsx) loads workspace data, documents and conversation history. The Auth0 SDK keeps access tokens in memory.

| Route | What to check |
| --- | --- |
| `/product` | Public product overview |
| `/app/documents` | Documents in the selected workspace |
| `/app/conversations` | History and previous answers |
| `/app/settings` | Light, dark and system themes |

If you see **Demo Researcher**, check the mode and Auth0 values before testing live data. A production build without Auth0 configuration does not automatically enter demo mode.

## Verify and build

Run these commands from `frontend/`.

```bash
pnpm verify
pnpm exec playwright install chromium
pnpm test:e2e
```

`pnpm verify` runs type checking, Vitest and the production build. Playwright starts its own demo instance. Check the connected sign-in flow separately.

For static hosting, build with `pnpm build` from `frontend/` and serve `dist/`. Set the connected mode, public Auth0 values and HTTPS API origin **before building**. Configure an SPA fallback to `index.html` so refreshing a workspace link works. The repository includes [a redirects file](public/_redirects) for hosts that support it.
