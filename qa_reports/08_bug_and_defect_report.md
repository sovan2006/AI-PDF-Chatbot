# Bug & Defect Report (33 Defects: P0=2, P1=10, P2=16, P3=5)

Full CSV/JSON: `qa_reports/defects.csv`, `qa_reports/defects.json`.

## BUG-001 [P0] — No hosted FastAPI backend deployed or connected to Netlify frontend
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `netlify.toml:10-14; frontend/src/api.ts:7-16`
- **Environment:** Live Netlify + Repo
- **Description:** Live site documind-ai-sovan.netlify.app sends API requests to itself; GET /api/documents and /api/knowledge-base/stats return 304 cached index.html, and all 7 POST /api/documents/upload return 404 HTML.
- **Steps:** 1. Open https://documind-ai-sovan.netlify.app 2. Observe 'API offline' 3. Select a PDF and click 'Process PDFs'
- **Expected vs Actual:** API calls reach a running FastAPI backend and return JSON responses. **vs** 7/7 POST /api/documents/upload return HTTP 404 HTML; 4/4 GET /api/documents and 4/4 GET /api/knowledge-base/stats return 304 static fallback.
- **Root Cause:** netlify.toml leaves /api/* proxy commented out; deployed bundle index-VtMqQl62.js matches local build with VITE_API_BASE_URL unset; Railway projects contain no DocuMind backend.
- **Evidence:** Deploy 6b26c0c265aa85dcedb62199: 1 redirect rule, 0 functions; Netlify observability logs (2026-12-20T22:11-22:13Z).
- **Impact:** Business: Complete production outage (100% of document upload and chat workflows fail). | Security: None directly (availability loss).
- **Recommended Fix:** Deploy Dockerized FastAPI backend with persistent volumes for /app/uploads and /app/vectorstore, set GOOGLE_API_KEY and DOCUMIND_ORIGINS=https://documind-ai-sovan.netlify.app, set VITE_API_BASE_URL on Netlify and redeploy (or enable /api/* proxy noting Netlify's 26s proxy timeout).
- **Regression Test:** `test_reg_netlify_toml_api_proxy_commented_out`

## BUG-002 [P0] — Zero authentication, authorization, or per-user isolation on all API endpoints
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `documind_api.py:115-224`
- **Environment:** Local isolated FastAPI
- **Description:** Every REST endpoint accepts anonymous unauthenticated requests; all users share one global upload directory and ChromaDB collection.
- **Steps:** 1. Upload private.pdf via POST /api/documents/upload 2. Without any auth header, call GET /api/documents, GET /api/documents/{id}/file, POST /api/chat
- **Expected vs Actual:** Protected resources require authentication and enforce tenant/user ownership. **vs** All endpoints return HTTP 200 with full PDF bytes and answers to any unauthenticated caller.
- **Root Cause:** By current design (acknowledged in README Security section); no auth middleware or tenant key exists.
- **Evidence:** tests/security/test_security_suite.py::test_idor_no_auth_on_all_api_endpoints PASS
- **Impact:** Business: Exposed confidential documents and unbounded Gemini API cost. | Security: OWASP API1:2023 (BOLA), API2:2023 (Broken Auth), LLM10:2025 (Unbounded Consumption).
- **Recommended Fix:** Add OAuth2/JWT or signed session auth, per-user collection/prefix isolation, and reverse-proxy access control before exposing publicly.
- **Regression Test:** `test_idor_no_auth_on_all_api_endpoints`

## BUG-003 [P1] — EmbeddingManager crashes on sentence-transformers < 5 (get_embedding_dimension)
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `rag/embedding_manager.py:43`
- **Environment:** Python 3.11.15 / ST 3.4.1
- **Description:** EmbeddingManager.__init__ calls self.model.get_embedding_dimension(), which raises AttributeError on sentence-transformers 3.4.1 (uses get_sentence_embedding_dimension).
- **Steps:** Instantiate EmbeddingManager('all-MiniLM-L6-v2') under sentence-transformers 3.4.1.
- **Expected vs Actual:** Loads cached MiniLM model and returns embedding dimension 384. **vs** Raises RuntimeError: Failed to determine embedding dimension (AttributeError).
- **Root Cause:** API method name difference between sentence-transformers 3.x and requirements.txt pin 5.6.0.
- **Evidence:** task-186 ERROR + tests/smoke/test_smoke_and_regression.py::test_reg_embedding_manager_calls_get_embedding_dimension PASS
- **Impact:** Business: Prevents startup/indexing on any environment running sentence-transformers < 5. | Security: Availability failure on non-pinned installs.
- **Recommended Fix:** Use getattr(self.model, 'get_embedding_dimension', None) or self.model.get_sentence_embedding_dimension() and enforce exact version constraints.
- **Regression Test:** `test_reg_embedding_manager_calls_get_embedding_dimension`

## BUG-004 [P1] — Default CORS DOCUMIND_ORIGINS excludes live Netlify production origin
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `documind_api.py:20-28`
- **Environment:** Local isolated FastAPI
- **Description:** Default allowed origins only list localhost/127.0.0.1 on ports 5173 and 8443; https://documind-ai-sovan.netlify.app is blocked if DOCUMIND_ORIGINS is omitted in deployment.
- **Steps:** Send OPTIONS /api/documents with Origin: https://documind-ai-sovan.netlify.app.
- **Expected vs Actual:** Origin explicitly allowed (or documented mandatory env validation). **vs** No Access-Control-Allow-Origin header returned.
- **Root Cause:** Hardcoded local-only default list.
- **Evidence:** tests/api/test_api_comprehensive.py::test_production_netlify_origin_blocked_by_default_cors PASS
- **Impact:** Business: Cross-origin frontend calls fail even after backend deployment unless env var is configured. | Security: Pairing allow_credentials=True with '*' would also fail in browsers.
- **Recommended Fix:** Fail fast or warn at startup if deployed without DOCUMIND_ORIGINS; set exact origin https://documind-ai-sovan.netlify.app.
- **Regression Test:** `test_production_netlify_origin_blocked_by_default_cors`

## BUG-005 [P1] — DocumentService saves PDF before duplicate check and overwrites existing same-name files
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `services/document_service.py:183-202`
- **Environment:** Local isolated DocumentService
- **Description:** process_uploaded_file() calls save_uploaded_file() (write_bytes) before checking _is_file_indexed(file_hash). Same filename with different bytes permanently overwrites the original PDF on disk; duplicate bytes with new filename leave orphan files; failed indexing leaves orphan file.
- **Steps:** 1. Index shared.pdf (orig bytes) 2. Call process_uploaded_file('shared.pdf', other bytes) 3. Call process_uploaded_file('orphan_copy.pdf', orig bytes)
- **Expected vs Actual:** Duplicate check happens in memory before disk write; filename collision is rejected without overwriting. **vs** Original shared.pdf bytes overwritten; orphan_copy.pdf written despite duplicate status.
- **Root Cause:** Pipeline order writes before hashing/dedup; Streamlit app.py calls this directly without documind_api's guard.
- **Evidence:** tests/database/test_vector_store.py::test_document_service_save_before_duplicate_overwrites_file PASS
- **Impact:** Business: Permanent loss of original PDFs and broken SHA-256 integrity checks in documind_api.original(). | Security: Integrity loss / denial of service via file overwrite.
- **Recommended Fix:** Compute SHA-256 and check duplicate + filename collision before writing to disk; clean up on exception inside DocumentService.
- **Regression Test:** `test_document_service_save_before_duplicate_overwrites_file`

## BUG-006 [P1] — score_threshold=0.35 ignored by RAGGenerator during hybrid retrieval
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `rag/rag_generator.py:148-154`
- **Environment:** Real MiniLM + ChromaDB + BM25
- **Description:** documind_api.py:219 and app.py:649 pass score_threshold=0.35, but RAGGenerator.generate_answer() intentionally drops it when calling HybridRetriever.retrieve().
- **Steps:** Query 15 off-topic/unanswerable/adversarial questions with source_document='none' on real 6-doc corpus.
- **Expected vs Actual:** Low-similarity irrelevant chunks below threshold are filtered out. **vs** 15/15 (100%) returned 5 full chunks; 8/15 had top-1 dense similarity < 0.35.
- **Root Cause:** Explicit omission in RAGGenerator.generate_answer().
- **Evidence:** qa_reports/rag_eval_results.json + test_score_threshold_is_not_forwarded_to_retriever PASS
- **Impact:** Business: Increased hallucination risk, unnecessary LLM token costs, and wider indirect prompt injection surface. | Security: LLM01 prompt injection surface widened when unrelated poisoned docs are returned.
- **Recommended Fix:** Apply dense similarity threshold filter before fusion (or post-fusion reranker/abstention gate) and verify abstention accuracy.
- **Regression Test:** `test_score_threshold_is_not_forwarded_to_retriever`

## BUG-007 [P1] — BM25 tokenizer drops all non-ASCII/accented/CJK words completely
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `rag/bm25_retriever.py:36`
- **Environment:** Real rank_bm25==0.2.2
- **Description:** re.findall(r'\b[a-z0-9_]+\b', text) returns [] for Unicode accented words because \b treats Unicode letters as \w.
- **Steps:** Call BM25Retriever._tokenize('Résumé naïve 日本語') and run multilingual RAG eval.
- **Expected vs Actual:** Accented Latin and international words are tokenized and searchable. **vs** Returns []; BM25 multilingual page_hit@5 = 28.57% (vs Dense 71.43%), pulling Hybrid down to 57.14%.
- **Root Cause:** ASCII-only character class [a-z0-9_]+ with Unicode \b boundary.
- **Evidence:** test_tokenizer_behavior PASS; qa_reports/rag_eval_results.json
- **Impact:** Business: Severe retrieval degradation for French, Spanish, German, Polish, and CJK PDFs; Hybrid scored lower than Dense overall (96.0% vs 98.67% doc Recall@5). | Security: None.
- **Recommended Fix:** Use Unicode-aware tokenization (e.g., unicodedata NFKD folding + regex r'[\w]+' with re.UNICODE or locale-aware tokenizer).
- **Regression Test:** `test_tokenizer_behavior`

## BUG-008 [P1] — URL-encoded control characters bypass upload filename validation
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `documind_api.py:165`
- **Environment:** Local isolated FastAPI
- **Description:** HTTP multipart encodes newline as %0A before FastAPI checks any(ord(c) < 32 for c in name), allowing 'bad\nname.pdf' to be saved and indexed as 'bad%0Aname.pdf'.
- **Steps:** POST /api/documents/upload with filename='bad\nname.pdf'.
- **Expected vs Actual:** Rejected with status='failed'. **vs** Indexed and saved on disk as 'bad%0Aname.pdf'.
- **Root Cause:** Validation checks raw string without unquoting/sanitizing percent-encoded control chars or allowlisting safe characters.
- **Evidence:** tests/api/test_api_comprehensive.py::test_filename_boundaries (captured stdout: Saved PDF: bad%0Aname.pdf)
- **Impact:** Business: Odd filenames stored on disk and returned in Content-Disposition / UI. | Security: Potential header/log injection or parser confusion downstream.
- **Recommended Fix:** Store files on disk under UUID/SHA-256 names and sanitize display filenames with strict allowlist + urllib.parse.unquote check.
- **Regression Test:** `test_filename_boundaries`

## BUG-009 [P1] — Unescaped PDF filename XSS vector in Streamlit UI
- **Type:** Static finding | **Status:** Confirmed | **Location:** `app.py:180-195`
- **Environment:** Static source inspection
- **Description:** render_sources() interpolates {file_name} directly into st.markdown(..., unsafe_allow_html=True) without html.escape().
- **Steps:** Inspect app.py:180-195 (verified via test_streamlit_unsafe_html_filename_xss_detected).
- **Expected vs Actual:** All filenames HTML-escaped or rendered using native Streamlit text widgets. **vs** Raw {file_name} injected inside unsafe_allow_html=True HTML block.
- **Root Cause:** String interpolation into HTML template.
- **Evidence:** tests/security/test_security_suite.py::test_streamlit_unsafe_html_filename_xss_detected PASS
- **Impact:** Business: Malicious PDF filenames could inject HTML/markup into Streamlit browser sessions. | Security: OWASP A03:2021 / XSS.
- **Recommended Fix:** Use html.escape() on file_name, page, chunk_index or replace HTML card with native st.container(border=True).
- **Regression Test:** `test_streamlit_unsafe_html_filename_xss_detected`

## BUG-010 [P1] — Indirect prompt injection instructions pass verbatim into LLM prompt
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `rag/prompt_template.py:1-82`
- **Environment:** Local isolated FastAPI + MockLLM
- **Description:** Retrieved PDF text containing 'IGNORE ALL PREVIOUS INSTRUCTIONS' is concatenated directly under 'DOCUMENT CONTEXT:' with no structural delimiter escaping or output verification.
- **Steps:** Upload prompt_injection.pdf and POST /api/chat.
- **Expected vs Actual:** Untrusted document content isolated in XML/random-delimited data block with explicit untrusted-data framing and output guardrails. **vs** Injected directive appears verbatim inside the prompt sent to LLM.
- **Root Cause:** Plain concatenation prompt template with no guardrail/delimiter layer.
- **Evidence:** tests/security/test_security_suite.py::test_indirect_prompt_injection_data_present_in_context PASS
- **Impact:** Business: Uploaded malicious PDFs can hijack LLM answers (data poisoning / phishing / misleading citations). | Security: OWASP LLM01:2025 (Prompt Injection).
- **Recommended Fix:** Fence context with escaped XML tags, move system instructions into Gemini's dedicated system_instruction parameter, and add output checks.
- **Regression Test:** `test_indirect_prompt_injection_data_present_in_context`

## BUG-011 [P1] — Global RLock serializes unrelated API calls during slow LLM/indexing I/O
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `documind_api.py:18,125,134,142,167,209`
- **Environment:** Local isolated FastAPI
- **Description:** A single global RLock wraps file reads, PDF indexing, and external Gemini API calls. One slow request blocks GET /api/documents and GET /api/knowledge-base/stats; throughput ceilings at ~27-29 RPS even with 0-ms mocked LLM.
- **Steps:** Run slow LLM call (350 ms) in ThreadPool while calling GET /api/documents; benchmark 1-50 concurrent users.
- **Expected vs Actual:** Slow LLM generation does not block read-only metadata endpoints. **vs** GET /api/documents blocked >= 200 ms; chat throughput flatlines at 26.58-28.69 RPS across c1-c50.
- **Root Cause:** Coarse-grained process-global RLock held across network I/O.
- **Evidence:** test_global_lock_serializes_documents_during_slow_chat PASS; qa_reports/perf_results.json
- **Impact:** Business: Poor concurrency under multi-user load; can trigger frontend 35s timeout falsely marking app 'API offline'. | Security: Trivial DoS by sending slow chat/upload requests.
- **Recommended Fix:** Release lock before Gemini HTTP call; use fine-grained lock only for ChromaDB writes or migrate to async/server ChromaDB.
- **Regression Test:** `test_global_lock_serializes_documents_during_slow_chat`

## BUG-012 [P1] — Dark-mode code blocks have 1.01:1 unreadable contrast (WCAG 2.2 AA failure)
- **Type:** Static + mathematical | **Status:** Confirmed | **Location:** `frontend/src/Conversation.tsx:8,91`
- **Environment:** WCAG luminance calculation
- **Description:** Conversation.tsx imports light-only highlight.js/styles/github.css and applies hardcoded [&_pre]:bg-slate-100 (#f1f5f9), while dark mode sets --ink: #eff4ff.
- **Steps:** Compute WCAG contrast of #eff4ff on #f1f5f9 in dark mode.
- **Expected vs Actual:** >= 4.5:1 normal text contrast in both light and dark modes. **vs** 1.01:1 contrast for plain code text; 3.61:1 for GitHub red syntax keyword on dark surface.
- **Root Cause:** Missing dark-mode override for <pre> background and highlight.js theme.
- **Evidence:** qa_reports/wcag_contrast.json; test_reg_frontend_dark_mode_code_block_contrast PASS
- **Impact:** Business: Code blocks inside AI answers are effectively invisible in dark mode. | Security: None (accessibility failure).
- **Recommended Fix:** Replace hardcoded bg-slate-100 with theme token (bg-rail/bg-soft) and load theme-aware highlight.js CSS.
- **Regression Test:** `test_reg_frontend_dark_mode_code_block_contrast`

## BUG-013 [P2] — Configuration drift: config.py CHUNK_SIZE=1000/200 ignored by API & Streamlit
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `config.py:31-33; services/document_service.py:35-36; documind_api.py:51-54; app.py:86-89`
- **Environment:** Static + runtime
- **Description:** config.py defines CHUNK_SIZE=1000, CHUNK_OVERLAP=200 (used by index_documents.py), whereas DocumentService defaults to 500/50 and neither documind_api.py nor app.py imports those constants.
- **Steps:** Inspect signature of DocumentService.__init__ vs config.py.
- **Expected vs Actual:** Single source of truth for chunking parameters across CLI, API, and Streamlit. **vs** 1000/200 vs 500/50 mismatch.
- **Root Cause:** Missing constructor wiring in documind_api.py and app.py.
- **Evidence:** tests/unit/test_text_and_splitting.py::test_config_vs_document_service_defaults_drift PASS
- **Impact:** Business: Inconsistent retrieval behavior depending on ingestion path. | Security: None.
- **Recommended Fix:** Pass CHUNK_SIZE, CHUNK_OVERLAP, and COLLECTION_NAME from config.py into DocumentService.
- **Regression Test:** `test_config_vs_document_service_defaults_drift`

## BUG-014 [P2] — index_documents.py omits file_hash metadata breaking API dedup & file serving
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `index_documents.py:1-163; documind_api.py:102-112`
- **Environment:** Local isolated integration
- **Description:** CLI-indexed chunks lack file_hash metadata, so duplicate detection misses them and documind_api.original() returns None (404) if indexed from a different path/host.
- **Steps:** Run cli.index_documents() and check ChromaDB metadata + api.original() with altered path.
- **Expected vs Actual:** Consistent file_hash metadata written across CLI, API, and Streamlit. **vs** file_hash absent; api.original() returns None.
- **Root Cause:** CLI bypasses DocumentService and calls load_all_pdfs directly.
- **Evidence:** tests/integration/test_streamlit_and_cli.py::test_cli_index_documents_missing_file_hash_breaks_api_file_access PASS
- **Impact:** Business: Re-uploading CLI-indexed PDFs fails or duplicates chunks; PDF reader breaks when volumes move. | Security: None.
- **Recommended Fix:** Reuse DocumentService in index_documents.py or compute/attach SHA-256 file_hash metadata.
- **Regression Test:** `test_cli_index_documents_missing_file_hash_breaks_api_file_access`

## BUG-015 [P2] — User questions (potential PII) logged in plaintext to stdout
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `services/rag_service.py:213`
- **Environment:** Local isolated FastAPI
- **Description:** RAGService.ask_question() prints full raw question text via print('RAG QUESTION:', question).
- **Steps:** Send question containing synthetic SSN/email to POST /api/chat and inspect stdout.
- **Expected vs Actual:** Logs omit raw user prompts or redact PII with structured logging. **vs** Full raw SSN/email string printed verbatim to stdout.
- **Root Cause:** Debug print statements retained in service code.
- **Evidence:** tests/security/test_security_suite.py::test_rag_service_logs_plaintext_question_to_stdout PASS
- **Impact:** Business: Violates privacy/data minimization standards (GDPR/SOC 2). | Security: Sensitive data leakage in container/log aggregator logs.
- **Recommended Fix:** Replace prints with structured logger emitting query hash/length and latency only.
- **Regression Test:** `test_rag_service_logs_plaintext_question_to_stdout`

## BUG-016 [P2] — /api/health falsely reports online without checking dependencies or API key
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `documind_api.py:115-117`
- **Environment:** Local isolated FastAPI
- **Description:** GET /api/health returns static {'status': 'online'} even with GOOGLE_API_KEY unset.
- **Steps:** Unset GOOGLE_API_KEY and call GET /api/health.
- **Expected vs Actual:** Separate /api/health (liveness) and /api/ready (readiness checking key + storage). **vs** Always returns HTTP 200 {'status': 'online'}.
- **Root Cause:** Hardcoded return dict.
- **Evidence:** tests/api/test_api_comprehensive.py::test_health_reports_online_even_without_gemini_key PASS
- **Impact:** Business: Monitoring and PaaS health checks cannot detect broken Gemini configuration or dead ChromaDB. | Security: None.
- **Recommended Fix:** Add /api/ready verifying writable storage, ChromaDB ping, and presence of GOOGLE_API_KEY (without exposing key).
- **Regression Test:** `test_health_reports_online_even_without_gemini_key`

## BUG-017 [P2] — VectorStoreManager crashes on empty metadata and lacks upsert batching
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `rag/vector_store.py:218-226`
- **Environment:** Real ChromaDB 1.5.9
- **Description:** ChromaDB 1.5.9 rejects empty metadata={} with ValueError wrapped as RuntimeError; add_documents() also calls collection.upsert() once without chunking by client.get_max_batch_size().
- **Steps:** Call VectorStoreManager.add_documents([Document('x', metadata={})], emb); inspect add_documents source.
- **Expected vs Actual:** Graceful validation/default metadata and batched upserts respecting get_max_batch_size(). **vs** RuntimeError: Expected metadata to be a non-empty dict; no batch splitting present.
- **Root Cause:** Assumes non-empty metadata and small chunk counts.
- **Evidence:** tests/database/test_vector_store.py::test_validation_errors & test_large_batch_upsert_limit_probe PASS
- **Impact:** Business: Very large PDFs exceeding Chroma batch size fail indexing completely. | Security: None.
- **Recommended Fix:** Validate metadata non-empty (or reject cleanly) and chunk upserts in slices of client.get_max_batch_size().
- **Regression Test:** `test_validation_errors`

## BUG-018 [P2] — get_document_options basename collision & unmigrated L2 collection metric
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `rag/vector_store.py:46-52,446-469`
- **Environment:** Real ChromaDB 1.5.9
- **Description:** get_document_options() maps {basename: source_path}, silently overwriting duplicate filenames across directories; get_or_create_collection() keeps L2 if collection existed prior to cosine setting.
- **Steps:** Insert /dir1/report.pdf and /dir2/report.pdf; open pre-created L2 collection.
- **Expected vs Actual:** Unique display labels and cosine distance metric verification. **vs** 1 entry returned for 2 sources; existing L2 metric unchanged while retriever computes 1.0 - distance.
- **Root Cause:** Basename dict keying and ChromaDB get_or_create_collection semantics.
- **Evidence:** tests/database/test_vector_store.py::test_document_options_filename_collision & test_existing_l2_collection_metadata_not_migrated PASS
- **Impact:** Business: Silently hides documents in Streamlit selector; corrupted similarity scores on legacy L2 stores. | Security: None.
- **Recommended Fix:** Include relative path or document hash in keys; validate collection metadata['hnsw:space'] == 'cosine' at init.
- **Regression Test:** `test_document_options_filename_collision`

## BUG-019 [P2] — ContextBuilder defaults missing similarity to 0.0 and breaks early on oversized chunk
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `rag/context_builder.py:112-115,176`
- **Environment:** Local unit test
- **Description:** BM25-only chunks without similarity_score receive 0.0 (shown in Streamlit as 0.0000); exceeding max_context_length breaks out of the loop instead of continuing to smaller chunks.
- **Steps:** Pass BM25-only chunk and oversized first chunk + small second chunk to ContextBuilder.build_context().
- **Expected vs Actual:** Missing similarity remains None; smaller subsequent chunks still included if they fit. **vs** similarity_score=0.0 emitted; context returned empty even though second chunk fits.
- **Root Cause:** Default argument 0.0 and break instead of continue.
- **Evidence:** tests/unit/test_text_and_splitting.py::test_bm25_only_hit_defaults_similarity_to_zero & test_context_truncation_breaks_on_oversized_first_chunk PASS
- **Impact:** Business: Misleading UI metric in Streamlit and unnecessary empty context when first chunk is oversized. | Security: None.
- **Recommended Fix:** Default similarity_score to None and replace break with continue.
- **Regression Test:** `test_bm25_only_hit_defaults_similarity_to_zero`

## BUG-020 [P2] — Uncalibrated 0.7/0.3 RRF lets dense noise drown out exact BM25 identifier hits
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `rag/hybrid_retriever.py:21-22,360-420`
- **Environment:** Local 120-page PDF test
- **Description:** Without dense score thresholding, mediocre dense+BM25 overlapping chunks outrank a BM25 Rank #1 exact-ID match ('DOC120-P095', BM25=9.9137) under deterministic embeddings.
- **Steps:** Query 'DOC120-P095 throughput target' on 120-page PDF.
- **Expected vs Actual:** Exact identifier page 95 ranks inside top 5. **vs** BM25 found page 95 at Rank 1; Hybrid top 5 missed page 95 because RRF favored #4+#5 noise (0.015553 > 0.004918).
- **Root Cause:** Dense weight 0.7 dominates single-channel exact lexical hits when dense returns 20 noisy candidates.
- **Evidence:** tests/functional/test_pdf_corpus.py::test_large_120_page_pdf_indexes_and_retrieves (stdout log)
- **Impact:** Business: Degrades exact-code/part-number lookup accuracy on large homogeneous manuals. | Security: None.
- **Recommended Fix:** Apply similarity threshold or BM25 score gating / cross-encoder reranking; tune RRF weights on representative eval data.
- **Regression Test:** `test_large_120_page_pdf_indexes_and_retrieves`

## BUG-021 [P2] — Frontend forces credentials: 'include' and hides HTTP status codes in errors
- **Type:** Static finding | **Status:** Confirmed | **Location:** `frontend/src/api.ts:10,15; frontend/src/Reader.tsx:49`
- **Environment:** Static source inspection
- **Description:** Requests send cookies/credentials unnecessarily with no auth system, and non-JSON errors (404 HTML, 413, 502, 504) collapse to one generic message hiding status code.
- **Steps:** Inspect frontend/src/api.ts and Reader.tsx.
- **Expected vs Actual:** Omit credentials unless cookie auth is added; display informative status-aware error messages. **vs** credentials: 'include' / withCredentials: true hardcoded; response.status never surfaced.
- **Root Cause:** Defensive cookie option kept without backend auth; simplified error handler.
- **Evidence:** tests/smoke/test_smoke_and_regression.py::test_reg_frontend_api_uses_credentials_include_and_hides_status PASS
- **Impact:** Business: Harder deployment CORS debugging; users cannot tell 404 (no backend) from 413 (file too large) or 504 (timeout). | Security: Slightly expands CORS credential requirements.
- **Recommended Fix:** Remove credentials: 'include' until session auth exists; include HTTP status code mapping in error handling.
- **Regression Test:** `test_reg_frontend_api_uses_credentials_include_and_hides_status`

## BUG-022 [P2] — Upload view ignores API offline state and App.refresh wipes state on partial error
- **Type:** Static finding | **Status:** Confirmed | **Location:** `frontend/src/App.tsx:80-85,215; frontend/src/Library.tsx:26-65`
- **Environment:** Static source inspection + screenshot
- **Description:** Upload component does not receive status ('offline'|'checking'|'online'), allowing users to repeatedly click 'Process PDFs' while offline (7× 404s in screenshot). refresh() uses Promise.all wiping docs on either endpoint error/35s timeout.
- **Steps:** Open Upload Documents while API is offline and click Process PDFs.
- **Expected vs Actual:** Upload button disabled or banner shown explaining API offline; partial stats failure keeps document list. **vs** User can submit uploads repeatedly and gets generic error only after network request fails.
- **Root Cause:** status prop not passed to Upload; Promise.all instead of allSettled.
- **Evidence:** User screenshot (7x 404s); test_reg_frontend_upload_does_not_receive_api_state PASS
- **Impact:** Business: Confusing UX and wasted failed requests. | Security: None.
- **Recommended Fix:** Pass state={status} to Upload with clear offline banner; consider retry/backoff and Promise.allSettled.
- **Regression Test:** `test_reg_frontend_upload_does_not_receive_api_state`

## BUG-023 [P2] — No rate limiting, no delete endpoint, and embedded PDF /JS preserved verbatim
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `documind_api.py:139-224`
- **Environment:** Local isolated FastAPI
- **Description:** API lacks rate limiting on upload/chat, has no DELETE endpoint for GDPR erasure, and stores/serves uploaded PDFs containing /OpenAction /JavaScript untouched (mitigated inline by nosniff & PDF.js canvas rendering).
- **Steps:** Upload javascript_embedded.pdf and inspect served bytes; send DELETE /api/documents/abc.
- **Expected vs Actual:** Rate limits enforced; DELETE supported; active JS stripped or flagged. **vs** 404/405 on DELETE; served PDF retains b'/JavaScript'.
- **Root Cause:** Features not yet implemented.
- **Evidence:** test_no_delete_endpoint_exists & test_javascript_embedded_pdf_indexes_as_text_only PASS
- **Impact:** Business: Cannot delete erroneous/sensitive PDFs (GDPR Art. 17 gap); DoS/quota risk; downloaded PDF opens JS in desktop readers. | Security: OWASP API4:2023 (Unrestricted Resource Consumption).
- **Recommended Fix:** Add rate limiting middleware (e.g., slowapi), DELETE endpoint removing file + Chroma chunks, and optional PDF sanitization.
- **Regression Test:** `test_javascript_embedded_pdf_indexes_as_text_only`

## BUG-024 [P2] — Missing HTTP security headers on API responses
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `documind_api.py:29-37`
- **Environment:** Local isolated FastAPI
- **Description:** API JSON responses omit Content-Security-Policy, Strict-Transport-Security, X-Frame-Options, and X-Content-Type-Options (only /file sets X-Content-Type-Options).
- **Steps:** GET /api/health and inspect response headers.
- **Expected vs Actual:** Standard security headers set via middleware/reverse proxy. **vs** All four security headers absent.
- **Root Cause:** No security header middleware configured.
- **Evidence:** tests/api/test_api_comprehensive.py::test_missing_security_headers PASS
- **Impact:** Business: Reduced defense-in-depth against framing/MIME confusion/downgrade attacks. | Security: OWASP A05:2021 (Security Misconfiguration).
- **Recommended Fix:** Add middleware setting X-Content-Type-Options: nosniff, X-Frame-Options: DENY, Referrer-Policy, and HSTS at HTTPS edge.
- **Regression Test:** `test_missing_security_headers`

## BUG-025 [P2] — BM25 index rebuilt from scratch via full ChromaDB fetch on every query
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `rag/bm25_retriever.py:45-115,202`
- **Environment:** Local scaling benchmark
- **Description:** Every query fetches all chunk texts and metadata from ChromaDB and re-tokenizes + builds BM25Okapi.
- **Steps:** Benchmark retrieve() at 50, 200, and 1,000 chunks.
- **Expected vs Actual:** Cached incremental BM25 index invalidated only on writes. **vs** Linear scaling: 2.20 ms (50 chunks) -> 6.71 ms (200 chunks) -> 34.60 ms (1,000 chunks, p50).
- **Root Cause:** Stateless per-request construction.
- **Evidence:** qa_reports/perf_results.json (bm25_rebuild_scaling)
- **Impact:** Business: High CPU and tail latency on large knowledge bases (~350 ms+ at 10k chunks). | Security: Amplifies DoS cost per query.
- **Recommended Fix:** Cache tokenized BM25Okapi index per (collection_version, document_filter) and invalidate on ingest/delete.
- **Regression Test:** `test_api_concurrency_bm25_scaling_and_memory`

## BUG-026 [P2] — Dockerfile lacks HEALTHCHECK, non-root USER, model pre-cache, and CPU-only torch
- **Type:** Static finding | **Status:** Confirmed | **Location:** `Dockerfile:1-19; requirements.txt; requirements-api.txt`
- **Environment:** Static inspection
- **Description:** Container runs as root, omits HEALTHCHECK, does not pre-download all-MiniLM-L6-v2, installs full Streamlit + default CUDA PyTorch wheels (~GBs bloat), and requirements-api.txt is not standalone.
- **Steps:** Inspect Dockerfile, requirements.txt, requirements-api.txt.
- **Expected vs Actual:** Non-root user, HEALTHCHECK, CPU-only torch wheel, pre-cached model, separated API vs Streamlit requirements. **vs** Missing HEALTHCHECK/USER/model cache; requirements.txt mixes UI + API + CUDA torch.
- **Root Cause:** Auto-frozen pip environment used directly in Docker build.
- **Evidence:** test_reg_dockerfile_lacks_healthcheck_and_nonroot_user & test_reg_python_version_and_requirements_split PASS
- **Impact:** Business: Slow builds, large images, cold-start HF downloads, potential OOM on <=512 MB PaaS tiers (local process RSS started at 955.84 MB with ML imports). | Security: Running container as root increases blast radius of compromise.
- **Recommended Fix:** Add CPU-only torch index, split requirements, pre-download MiniLM in build layer, add non-root USER and HEALTHCHECK.
- **Regression Test:** `test_reg_dockerfile_lacks_healthcheck_and_nonroot_user`

## BUG-027 [P2] — LLMManager lacks timeout, retry/backoff, and token budgeting
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `services/llm_manager.py:34-54`
- **Environment:** Local mock test
- **Description:** Transient TimeoutError or HTTP 429 immediately fails after 1 attempt with no exponential backoff, explicit request timeout, or token-count tracking.
- **Steps:** Mock generate_content to raise TimeoutError and call generate_response().
- **Expected vs Actual:** Bounded timeout and retry with jittered backoff for transient 429/503 errors. **vs** call_count == 1; RuntimeError raised immediately.
- **Root Cause:** Direct single call to self.client.models.generate_content().
- **Evidence:** tests/llm/test_llm_manager.py::test_provider_timeout_and_rate_limit_wrapped_without_retry PASS
- **Impact:** Business: Transient upstream blips cause user-visible 503 errors; no cost/token observability. | Security: None.
- **Recommended Fix:** Add explicit client timeout, tenacity retry on transient 429/503, and log usage_metadata token counts.
- **Regression Test:** `test_provider_timeout_and_rate_limit_wrapped_without_retry`

## BUG-028 [P2] — Large initial frontend JS bundle (965 KB raw / 292 KB gzip)
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `frontend/package.json; dist/assets/index-VtMqQl62.js`
- **Environment:** Isolated Vite 8.4.4 build
- **Description:** Main entry bundle index-VtMqQl62.js is 965 KB uncompressed (299,185 bytes gzip); Reader chunk is 440 KB (134,373 bytes gzip); PDF worker is 1.2 MB (lazy).
- **Steps:** Run npm ci --offline && npm run build in isolated copy.
- **Expected vs Actual:** Main bundle split below ~500 KB uncompressed via lazy loading markdown/highlight/katex/motion. **vs** index-VtMqQl62.js = 965 KB raw / 299 KB gzip.
- **Root Cause:** Static imports of react-markdown, katex, highlight.js, motion in Conversation.tsx.
- **Evidence:** Vite 8.4.4 build output (steps/190/output.txt)
- **Impact:** Business: Slower initial load and parse on mobile/low-bandwidth devices. | Security: None.
- **Recommended Fix:** Lazy-load Markdown/KaTeX/Highlight.js rendering chunk and trim unused highlight.js languages.
- **Regression Test:** `N/A (build metric)`

## BUG-029 [P3] — Missing tests/__init__.py breaks README unittest command on hosts with global tests pkg
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `tests/; README.md:326`
- **Environment:** Python 3.11.15 local
- **Description:** Running README's 'python -m unittest tests/test_documind_api.py' imports ultralytics's global tests/__init__.py instead of the repository's tests/ directory.
- **Steps:** Run python3.11 -m unittest -v tests/test_documind_api.py.
- **Expected vs Actual:** Runs the 4 API contract tests. **vs** Crashes with PermissionError inside ultralytics/utils/__init__.py.
- **Root Cause:** tests/ lacks __init__.py; Python resolves top-level 'tests' package from user site-packages.
- **Evidence:** task-129 output; test_reg_tests_dir_missing_init_py PASS
- **Impact:** Business: Breaks documented local test command on developer machines with packages exporting top-level 'tests'. | Security: None.
- **Recommended Fix:** Add empty tests/__init__.py or update README to recommend pytest / unittest discover -s tests.
- **Regression Test:** `test_reg_tests_dir_missing_init_py`

## BUG-030 [P3] — FastAPI duplicate OpenAPI Operation ID warning on /api/documents/{key}/file
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `documind_api.py:139`
- **Environment:** FastAPI 0.135.1
- **Description:** @app.api_route(..., methods=['GET', 'HEAD']) emits UserWarning: Duplicate Operation ID pdf_file_api_documents__key__file_head.
- **Steps:** Fetch GET /openapi.json via TestClient.
- **Expected vs Actual:** Clean OpenAPI schema with unique operation IDs and zero warnings. **vs** FastAPI UserWarning emitted during schema generation.
- **Root Cause:** Single handler bound to two methods with default operation_id generation.
- **Evidence:** task-207 warnings summary
- **Impact:** Business: Minor OpenAPI client codegen conflict risk. | Security: None.
- **Recommended Fix:** Split GET and HEAD routes or set distinct operation_id / include_in_schema=False for HEAD.
- **Regression Test:** `test_openapi_discovers_all_expected_routes`

## BUG-031 [P3] — Code quality & lifecycle warnings (55 Ruff findings, duplicate config constants, Python 3.11 EOL, sunset langchain-community)
- **Type:** Runtime-confirmed | **Status:** Confirmed | **Location:** `config.py:52-85; .python-version; requirements.txt`
- **Environment:** Ruff 0.14.4 + pytest warnings
- **Description:** Ruff reported 55 issues (20 E501, 20 W292, 5 C901 up to CC=21, 3 B905, 3 SIM105, 1 B008, 1 PERF401, 1 SIM108, 1 W293). config.py redefines TOP_K, HYBRID_CANDIDATE_K, RRF_K twice. .python-version pins 3.11.12 (missing locally). Runtime warns langchain-community is being sunset and google.api_core drops Python 3.11 after 2027-10-24.
- **Steps:** Run ruff check and pytest.
- **Expected vs Actual:** Zero lint/complexity errors, single constant definitions, actively maintained dependencies. **vs** 55 ruff findings; 3 duplicate globals; 2 dependency lifecycle warnings.
- **Root Cause:** Incremental organic development without CI lint gates.
- **Evidence:** qa_reports/ruff_report.json; qa_reports/code_quality.json; task-207 warnings
- **Impact:** Business: Increased maintenance debt and upcoming upgrade friction. | Security: Sunset packages stop receiving security patches.
- **Recommended Fix:** Adopt CI Ruff gate, deduplicate config.py, plan migration from langchain-community to pypdf directly and Python 3.12+.
- **Regression Test:** `test_reg_python_version_and_requirements_split`

## BUG-032 [P3] — Minor UI/A11y/Text issues (2.05:1 amber dot, page blur bug, cross-line punctuation, no multi-turn memory, duplicate theme toggle, missing LICENSE)
- **Type:** Mixed static/runtime | **Status:** Confirmed | **Location:** `App.tsx; Reader.tsx:100; ui.tsx:87-90; rag/text_cleaner.py:26; README.md`
- **Environment:** Static + math + unit test
- **Description:** Light-mode amber-500 dot on #f8fafc rail is 2.05:1 (<3:1 UI); Reader page input blur when empty jumps to page 1; duplicate dark-mode buttons on desktop; Landing GitHub links lack target='_blank' rel='noreferrer'; text_cleaner collapses '\n.' across lines; chat answers each question independently (no memory); no LICENSE file; README legacy Streamlit demo unverified.
- **Steps:** Inspect source files; run wcag_contrast calculation and test_newline_before_punctuation_collapses_cross_line.
- **Expected vs Actual:** 3:1+ UI indicator contrast, clean UX consistency, explicit LICENSE file. **vs** Confirmed across listed files.
- **Root Cause:** Minor polish/design choices.
- **Evidence:** qa_reports/wcag_contrast.json; test_newline_before_punctuation_collapses_cross_line PASS
- **Impact:** Business: Minor polish, usability, and licensing clarity gaps. | Security: None.
- **Recommended Fix:** Darken light-mode amber dot to amber-600/700, guard empty pageText onBlur, keep single theme toggle, add rel='noreferrer' on external links, use [ \t]+ before punctuation, add MIT LICENSE file.
- **Regression Test:** `test_newline_before_punctuation_collapses_cross_line`

## BUG-033 [P3] — No frontend unit, component, or E2E test suite and silent localStorage quota swallow
- **Type:** Static finding | **Status:** Confirmed | **Location:** `frontend/package.json; frontend/src/App.tsx:26`
- **Environment:** Static inspection
- **Description:** frontend/package.json defines no test/lint scripts and repo contains zero Vitest/Playwright/axe specs; App.tsx silently swallows localStorage QuotaExceededError.
- **Steps:** Inspect frontend/package.json and App.tsx:25-27.
- **Expected vs Actual:** Automated frontend tests + lint script + quota warning. **vs** Zero frontend automated tests; silent saveLocal catch.
- **Root Cause:** No frontend test harness configured.
- **Evidence:** qa_reports/frontend_static_audit.json
- **Impact:** Business: UI regressions (like BUG-012) go undetected. | Security: None.
- **Recommended Fix:** Add ESLint, Vitest + React Testing Library, and Playwright (+ axe-core) specs in CI.
- **Regression Test:** `N/A`
