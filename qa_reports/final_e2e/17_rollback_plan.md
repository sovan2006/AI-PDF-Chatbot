# Rollback Plan

1. **Git / Code Rollback:**
   - Original baseline branch `main` (`c4fb52f`) and prior remediation branch `fix/comprehensive-qa-remediation` (`cea9944`) remain untouched.
   - To revert locally: `git checkout fix/comprehensive-qa-remediation` or `git checkout main`.
2. **Docker Backend Rollback:**
   - Tag every release image with commit SHA (`documind-api:<sha>`).
   - Roll back via `docker compose stop && docker compose up -d --no-build` pointing to the previous verified image tag.
3. **Persistent Data Backup / Restore:**
   - Stop writer container before snapshotting `documind-uploads` and `documind-vectorstore` together so PDF files and ChromaDB stay consistent.
   - CLI re-indexing (`index_documents.py`) now builds into a staging directory and swaps atomically with automatic rollback on failure.
4. **Netlify Frontend Rollback:**
   - Restore the previous working deploy permalink from Netlify Deploys tab and verify `VITE_API_BASE_URL` matches the rolled-back backend origin.
