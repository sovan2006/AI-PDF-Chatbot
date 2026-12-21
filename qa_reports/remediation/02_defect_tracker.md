# Updated Defect Tracker (BUG-001 – BUG-033)

### BUG-001 [P0] — No hosted FastAPI backend deployed or connected to Netlify frontend
- **Status:** **MITIGATED / CONFIG READY (PENDING DEPLOY APPROVAL)**
- **Files:** `netlify.toml:10-14; frontend/src/api.ts:7-16`
- **Resolution:** Docker Compose, hardened Dockerfile, DEPLOYMENT.md, /api/ready, frontend status-aware errors prepared. Live Netlify/VPS deploy NOT executed pending owner approval.
- **Regression Test:** `test_reg_netlify_toml_api_proxy_commented_out`

### BUG-002 [P0] — Zero authentication, authorization, or per-user isolation on all API endpoints
- **Status:** **FIXED (SINGLE-USER DEMO MODEL)**
- **Files:** `documind_api.py:115-224`
- **Resolution:** Owner selected single-user demo token gate. Constant-time DOCUMIND_API_TOKEN (Bearer/X-API-Key), fail-closed 503 in production, frontend sessionStorage unlock modal + authenticated PDF blob download.
- **Regression Test:** `test_idor_no_auth_on_all_api_endpoints`

### BUG-003 [P1] — EmbeddingManager crashes on sentence-transformers < 5 (get_embedding_dimension)
- **Status:** **FIXED**
- **Files:** `rag/embedding_manager.py:43`
- **Resolution:** EmbeddingManager supports both get_embedding_dimension() (ST 5.x) and get_sentence_embedding_dimension() (ST 3.x/4.x); verified on offline ST 3.4.1.
- **Regression Test:** `test_reg_embedding_manager_calls_get_embedding_dimension`

### BUG-004 [P1] — Default CORS DOCUMIND_ORIGINS excludes live Netlify production origin
- **Status:** **FIXED**
- **Files:** `documind_api.py:20-28`
- **Resolution:** Explicit DOCUMIND_ORIGINS required in production, wildcard '*' stripped, allow_credentials=False (no cookies used), preflight tested.
- **Regression Test:** `test_production_netlify_origin_blocked_by_default_cors`

### BUG-005 [P1] — DocumentService saves PDF before duplicate check and overwrites existing same-name files
- **Status:** **FIXED**
- **Files:** `services/document_service.py:183-202`
- **Resolution:** DocumentService validates in-memory, checks SHA-256 duplicate & filename collision BEFORE disk write, stages temp file, promotes via atomic os.replace, rolls back vectors+temp file on failure.
- **Regression Test:** `test_document_service_save_before_duplicate_overwrites_file`

### BUG-006 [P1] — score_threshold=0.35 ignored by RAGGenerator during hybrid retrieval
- **Status:** **FIXED**
- **Files:** `rag/rag_generator.py:148-154`
- **Resolution:** RAGGenerator forwards score_threshold; HybridRetriever applies dense cosine threshold + lexical/exact-ID gating. Abstention jumped 0/15 -> 8/15 at t=0.35 (trade-off documented).
- **Regression Test:** `test_score_threshold_is_not_forwarded_to_retriever`

### BUG-007 [P1] — BM25 tokenizer drops all non-ASCII/accented/CJK words completely
- **Status:** **FIXED**
- **Files:** `rag/bm25_retriever.py:36`
- **Resolution:** Unicode-aware multilingual tokenizer (accented Latin w/ NFKD folding, Bengali, Hindi, CJK/Japanese bigrams). BM25 multilingual Page Hit@5 doubled (28.57% -> 57.14%); Hybrid @t=0 Doc R@5 96.00% -> 98.67%.
- **Regression Test:** `test_tokenizer_behavior`

### BUG-008 [P1] — URL-encoded control characters bypass upload filename validation
- **Status:** **FIXED**
- **Files:** `documind_api.py:165`
- **Resolution:** Iterative unquote() detects %0A/%00/%250A encoded control chars, rejects Windows reserved names (CON/NUL/COM1), path traversal, >200 chars.
- **Regression Test:** `test_filename_boundaries`

### BUG-009 [P1] — Unescaped PDF filename XSS vector in Streamlit UI
- **Status:** **FIXED**
- **Files:** `app.py:180-195`
- **Resolution:** Removed unsafe_allow_html=True from app.py; replaced with native st.container(border=True) + st.text() and html.escape on error messages.
- **Regression Test:** `test_streamlit_unsafe_html_filename_xss_detected`

### BUG-010 [P1] — Indirect prompt injection instructions pass verbatim into LLM prompt
- **Status:** **MITIGATED (DEFENSE-IN-DEPTH)**
- **Files:** `rag/prompt_template.py:1-82`
- **Resolution:** XML <untrusted_document_context> data fence w/ closing-tag escaping, separate Gemini system_instruction, citation & secret-pattern output sanitizer. Live Garak/Promptfoo remains BLOCKED.
- **Regression Test:** `test_indirect_prompt_injection_data_present_in_context`

### BUG-011 [P1] — Global RLock serializes unrelated API calls during slow LLM/indexing I/O
- **Status:** **FIXED**
- **Files:** `documind_api.py:18,125,134,142,167,209`
- **Resolution:** store_lock released BEFORE slow external LLM calls; BoundedSemaphore(8) bounds chat concurrency. GET /api/documents no longer blocked by slow chat.
- **Regression Test:** `test_global_lock_serializes_documents_during_slow_chat`

### BUG-012 [P1] — Dark-mode code blocks have 1.01:1 unreadable contrast (WCAG 2.2 AA failure)
- **Status:** **FIXED**
- **Files:** `frontend/src/Conversation.tsx:8,91`
- **Resolution:** Removed light-only github.css & bg-slate-100; added accessible theme-aware CSS vars. Dark code block contrast 1.01:1 -> 15.19:1 (all 16 light/dark pairs PASS WCAG 2.2 AA).
- **Regression Test:** `test_reg_frontend_dark_mode_code_block_contrast`

### BUG-013 [P2] — Configuration drift: config.py CHUNK_SIZE=1000/200 ignored by API & Streamlit
- **Status:** **FIXED**
- **Files:** `config.py:31-33; services/document_service.py:35-36; documind_api.py:51-54; app.py:86-89`
- **Resolution:** Single source of truth in config.py (env-overridable); DocumentService, documind_api.py, app.py, index_documents.py all aligned to 1000/200 & COLLECTION_NAME.
- **Regression Test:** `test_config_vs_document_service_defaults_drift`

### BUG-014 [P2] — index_documents.py omits file_hash metadata breaking API dedup & file serving
- **Status:** **FIXED**
- **Files:** `index_documents.py:1-163; documind_api.py:102-112`
- **Resolution:** index_documents.py attaches SHA-256 file_hash & total_pages metadata; cross-host api.original() verified.
- **Regression Test:** `test_cli_index_documents_missing_file_hash_breaks_api_file_access`

### BUG-015 [P2] — User questions (potential PII) logged in plaintext to stdout
- **Status:** **FIXED**
- **Files:** `services/rag_service.py:213`
- **Resolution:** Replaced plaintext print('RAG QUESTION:', ...) with structured logging emitting only 8-char SHA-256 hash, length, top_k, threshold, latency.
- **Regression Test:** `test_rag_service_logs_plaintext_question_to_stdout`

### BUG-016 [P2] — /api/health falsely reports online without checking dependencies or API key
- **Status:** **FIXED**
- **Files:** `documind_api.py:115-117`
- **Resolution:** Added GET /api/ready checking GOOGLE_API_KEY presence (boolean only), writable uploads/ & vectorstore/, and auth readiness (503 degraded when unconfigured).
- **Regression Test:** `test_health_reports_online_even_without_gemini_key`

### BUG-017 [P2] — VectorStoreManager crashes on empty metadata and lacks upsert batching
- **Status:** **FIXED**
- **Files:** `rag/vector_store.py:218-226`
- **Resolution:** VectorStoreManager rejects empty metadata with clear ValueError and batches collection.upsert() by client.get_max_batch_size().
- **Regression Test:** `test_validation_errors`

### BUG-018 [P2] — get_document_options basename collision & unmigrated L2 collection metric
- **Status:** **FIXED**
- **Files:** `rag/vector_store.py:46-52,446-469`
- **Resolution:** get_document_options() disambiguates colliding basenames with short hash suffix; init logs warning if existing collection hnsw:space != 'cosine'.
- **Regression Test:** `test_document_options_filename_collision`

### BUG-019 [P2] — ContextBuilder defaults missing similarity to 0.0 and breaks early on oversized chunk
- **Status:** **FIXED**
- **Files:** `rag/context_builder.py:112-115,176`
- **Resolution:** ContextBuilder leaves missing similarity_score as None (no fake 0.0) and uses continue instead of break on oversized chunks.
- **Regression Test:** `test_bm25_only_hit_defaults_similarity_to_zero`

### BUG-020 [P2] — Uncalibrated 0.7/0.3 RRF lets dense noise drown out exact BM25 identifier hits
- **Status:** **FIXED**
- **Files:** `rag/hybrid_retriever.py:21-22,360-420`
- **Resolution:** Exact-identifier detection & boost in HybridRetriever ensures DOC120-P095 ranks inside top 5 on 120-page homogeneous PDF.
- **Regression Test:** `test_large_120_page_pdf_indexes_and_retrieves`

### BUG-021 [P2] — Frontend forces credentials: 'include' and hides HTTP status codes in errors
- **Status:** **FIXED**
- **Files:** `frontend/src/api.ts:10,15; frontend/src/Reader.tsx:49`
- **Resolution:** Removed credentials:'include' / withCredentials:true; api.ts surfaces HTTP status codes & detects non-JSON SPA fallback responses.
- **Regression Test:** `test_reg_frontend_api_uses_credentials_include_and_hides_status`

### BUG-022 [P2] — Upload view ignores API offline state and App.refresh wipes state on partial error
- **Status:** **FIXED**
- **Files:** `frontend/src/App.tsx:80-85,215; frontend/src/Library.tsx:26-65`
- **Resolution:** App.tsx passes state={status} to Upload (shows alert & disables Process PDFs offline) and uses Promise.allSettled so partial failure keeps docs.
- **Regression Test:** `test_reg_frontend_upload_does_not_receive_api_state`

### BUG-023 [P2] — No rate limiting, no delete endpoint, and embedded PDF /JS preserved verbatim
- **Status:** **FIXED**
- **Files:** `documind_api.py:139-224`
- **Resolution:** Added per-IP sliding-window rate limiter (429 + Retry-After), DELETE /api/documents/{key}, PDF /JavaScript warning + optional DOCUMIND_BLOCK_PDF_JS=true.
- **Regression Test:** `test_javascript_embedded_pdf_indexes_as_text_only`

### BUG-024 [P2] — Missing HTTP security headers on API responses
- **Status:** **FIXED**
- **Files:** `documind_api.py:29-37`
- **Resolution:** Added security headers middleware: X-Content-Type-Options: nosniff, X-Frame-Options: DENY, Referrer-Policy: no-referrer, Permissions-Policy, prod HSTS.
- **Regression Test:** `test_missing_security_headers`

### BUG-025 [P2] — BM25 index rebuilt from scratch via full ChromaDB fetch on every query
- **Status:** **FIXED**
- **Files:** `rag/bm25_retriever.py:45-115,202`
- **Resolution:** BM25Retriever caches tokenized index keyed by (vector_store.version, document_filter) with write/delete invalidation. 1,000-chunk P50 dropped 33.08ms -> 1.45ms (22.8x).
- **Regression Test:** `test_api_concurrency_bm25_scaling_and_memory`

### BUG-026 [P2] — Dockerfile lacks HEALTHCHECK, non-root USER, model pre-cache, and CPU-only torch
- **Status:** **FIXED (BUILD UNVERIFIED — NO DOCKER CLI)**
- **Files:** `Dockerfile:1-19; requirements.txt; requirements-api.txt`
- **Resolution:** Dockerfile updated: non-root appuser, CPU-only PyTorch wheel, pre-cached all-MiniLM-L6-v2, HEALTHCHECK, graceful shutdown, docker-compose.yml.
- **Regression Test:** `test_reg_dockerfile_lacks_healthcheck_and_nonroot_user`

### BUG-027 [P2] — LLMManager lacks timeout, retry/backoff, and token budgeting
- **Status:** **FIXED**
- **Files:** `services/llm_manager.py:34-54`
- **Resolution:** LLMManager adds explicit timeout, bounded exponential backoff + jitter (secrets.randbelow) on transient 429/503/timeout errors, and usage_metadata token telemetry.
- **Regression Test:** `test_provider_timeout_and_rate_limit_wrapped_without_retry`

### BUG-028 [P2] — Large initial frontend JS bundle (965 KB raw / 292 KB gzip)
- **Status:** **FIXED**
- **Files:** `frontend/package.json; dist/assets/index-VtMqQl62.js`
- **Resolution:** vite.config.ts manualChunks split main entry chunk 965 kB -> 95.37 kB raw (299 kB -> 29.80 kB gzip, -90.1%).
- **Regression Test:** `N/A (build metric)`

### BUG-029 [P3] — Missing tests/__init__.py breaks README unittest command on hosts with global tests pkg
- **Status:** **FIXED**
- **Files:** `tests/; README.md:326`
- **Resolution:** Added tests/__init__.py; README's python -m unittest -v tests/test_documind_api.py passes (4/4 in 0.036s).
- **Regression Test:** `test_reg_tests_dir_missing_init_py`

### BUG-030 [P3] — FastAPI duplicate OpenAPI Operation ID warning on /api/documents/{key}/file
- **Status:** **FIXED**
- **Files:** `documind_api.py:139`
- **Resolution:** Split GET/HEAD routes on /api/documents/{key}/file with explicit operation_id; zero Duplicate Operation ID warnings.
- **Regression Test:** `test_openapi_discovers_all_expected_routes`

### BUG-031 [P3] — Code quality & lifecycle warnings (55 Ruff findings, duplicate config constants, Python 3.11 EOL, sunset langchain-community)
- **Status:** **FIXED (LIFECYCLE DEPS TRACKED)**
- **Files:** `config.py:52-85; .python-version; requirements.txt`
- **Resolution:** 0 non-E501 Ruff findings (down from 35 / 55 total), config.py deduplicated. langchain-community sunset & Python 3.11 EOL remain tracked upgrade items.
- **Regression Test:** `test_reg_python_version_and_requirements_split`

### BUG-032 [P3] — Minor UI/A11y/Text issues (2.05:1 amber dot, page blur bug, cross-line punctuation, no multi-turn memory, duplicate theme toggle, missing LICENSE)
- **Status:** **PARTIAL (OWNER DECLINED LICENSE/MULTI-TURN)**
- **Files:** `App.tsx; Reader.tsx:100; ui.tsx:87-90; rag/text_cleaner.py:26; README.md`
- **Resolution:** Fixed: light-mode warn dot 2.05:1->4.80:1, Reader empty-input blur bug, duplicate desktop theme toggle, target=_blank rel=noreferrer, text_cleaner cross-line punctuation. Declined by owner: MIT LICENSE file & multi-turn chat memory.
- **Regression Test:** `test_newline_before_punctuation_collapses_cross_line`

### BUG-033 [P3] — No frontend unit, component, or E2E test suite and silent localStorage quota swallow
- **Status:** **PARTIAL**
- **Files:** `frontend/package.json; frontend/src/App.tsx:26`
- **Resolution:** Added localStorage quota warning notice in App.tsx. Frontend Vitest/RTL/Playwright tests remain blocked/not added (no offline test runner packages).
- **Regression Test:** `N/A`
