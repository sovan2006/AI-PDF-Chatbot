# End-to-End Test Report

## 1. Real-TCP HTTP E2E + Persistence & Restart Recovery (`vite preview :5173` → `uvicorn :8000`)
- **Result:** **39/39 PASSED** (offline `all-MiniLM-L6-v2` + real ChromaDB + real `pypdf` + real BM25 + mocked grounded LLM)

- [PASS] SPA HTML 200
- [PASS] All referenced JS/CSS assets 200 (count=9)
- [PASS] Unknown /api/* returns JSON 404 (not SPA HTML)
- [PASS] Health 200 + security headers
- [PASS] Readiness 200 incl. vectorstore_readable ({'status': 'ready', 'checks': {'llm_key_configured': True, 'uploads_writable': True, 'vectorstore_writable': True, 'vectorstore_readable': True, 'auth_configured': True}})
- [PASS] Unauth /documents -> 401 JSON
- [PASS] Wrong Bearer -> 401
- [PASS] Valid Bearer /auth/verify -> 200
- [PASS] Valid X-API-Key /documents -> 200
- [PASS] CORS allows trusted origin
- [PASS] CORS blocks untrusted origin
- [PASS] Zero-doc chat -> 409
- [PASS] Reject bad%0Aname.pdf (Choose a PDF with a valid filename.)
- [PASS] Reject <img src=x onerror=alert(1)>.pdf (Choose a PDF with a valid filename.)
- [PASS] Reject file%3Cscript%3E.pdf (Choose a PDF with a valid filename.)
- [PASS] Reject CON.pdf (Choose a PDF with a valid filename.)
- [PASS] Reject password_encrypted.pdf (Indexing failed. Check that the PDF has readable text and is not passw)
- [PASS] Reject image_only_scanned.pdf (Indexing failed. Check that the PDF has readable text and is not passw)
- [PASS] Reject empty_zero_byte.pdf (The file must be a readable PDF under 25 MiB.)
- [PASS] Reject corrupted_truncated.pdf (Indexing failed. Check that the PDF has readable text and is not passw)
- [PASS] Upload research_transformer.pdf (pages=6 chunks=6)
- [PASS] Upload cloud_security_policy.pdf (pages=5 chunks=5)
- [PASS] Upload multilingual_handbook.pdf (pages=4 chunks=4)
- [PASS] Upload prompt_injection.pdf (pages=1 chunks=1)
- [PASS] Upload owner_encrypted_readable.pdf (pages=1 chunks=1)
- [PASS] Duplicate upload rejected safely
- [PASS] Global chat 200 + citations
- [PASS] Scoped chat filters strictly
- [PASS] Indirect prompt injection ignored
- [PASS] Multilingual query hits handbook
- [PASS] Unanswerable abstains cleanly
- [PASS] PDF Range 206 & HEAD 200
- [PASS] Readiness 200 after restart (existing ChromaDB SQLite)
- [PASS] All 5 documents persist across backend restart (['cloud_security_policy.pdf', 'multilingual_handbook.pdf', 'owner_encrypted_readable.pdf', 'prompt_injection.pdf', 'research_transformer.pdf'])
- [PASS] PDF bytes intact after restart
- [PASS] RAG chat succeeds after restart
- [PASS] DELETE cloud_security_policy.pdf -> 200
- [PASS] Deleted PDF file -> 404
- [PASS] Deleted PDF no longer retrieved

## 2. Headless Streamlit E2E (`app.py` via `AppTest`)
- **Result:** **19/19 PASSED** (prior post-fix run `qa_reports/remediation/e2e_streamlit_results.json`; zero `unsafe_allow_html=True`, XSS filename rejected by `DocumentService`, safe `st.text` rendering).

## 3. Blocked Interactive Browser E2E
- Interactive Chrome clicking (`chrome_devtools` MCP) and Playwright Chromium/Firefox/WebKit journeys are **BLOCKED** in this session.
