# Source-Code Change Summary (`git diff --stat main`)

```text
.env.example                                |  27 +-
 Dockerfile                                  |  35 +-
 app.py                                      | 688 ++++------------------------
 config.py                                   |  66 +--
 documind_api.py                             | 433 ++++++++++++++---
 evaluation/evaluation_dataset.py            |   2 +-
 evaluation/retrieval_evaluator.py           |  12 +-
 evaluation/retriever_comparison.py          |   2 +-
 frontend/.env.example                       |   5 +-
 frontend/src/App.tsx                        |  95 +++-
 frontend/src/Conversation.tsx               |  28 +-
 frontend/src/Library.tsx                    |  51 ++-
 frontend/src/Reader.tsx                     |  15 +-
 frontend/src/api.ts                         |  74 ++-
 frontend/src/index.css                      |  21 +-
 frontend/src/ui.tsx                         |   6 +-
 frontend/vite.config.ts                     |  14 +
 index_documents.py                          | 142 ++----
 qa_reports/coverage_report.json             | 676 ++++++++++++---------------
 qa_reports/junit_results.xml                |   2 +-
 rag/bm25_retriever.py                       | 379 ++++++---------
 rag/context_builder.py                      | 368 +++------------
 rag/document_loader.py                      |   2 +-
 rag/embedding_manager.py                    | 170 ++-----
 rag/hybrid_retriever.py                     | 615 +++++--------------------
 rag/prompt_template.py                      | 105 ++---
 rag/rag_generator.py                        | 302 +++---------
 rag/retriever.py                            | 413 +++--------------
 rag/text_cleaner.py                         |  63 +--
 rag/text_splitter.py                        |  74 +--
 rag/vector_store.py                         | 589 ++++++------------------
 requirements-api.txt                        |   3 +
 services/document_service.py                | 374 ++++++---------
 services/llm_manager.py                     | 117 +++--
 services/rag_service.py                     | 279 +++--------
 tests/api/test_api_comprehensive.py         |  60 ++-
 tests/conftest.py                           |   4 +-
 tests/database/test_vector_store.py         |  48 +-
 tests/functional/test_pdf_corpus.py         |  17 +-
 tests/integration/test_streamlit_and_cli.py |  14 +-
 tests/llm/test_llm_manager.py               |  32 +-
 tests/performance/test_perf_baseline.py     |   8 +-
 tests/security/test_security_suite.py       |  62 ++-
 tests/smoke/test_smoke_and_regression.py    | 198 +++++---
 tests/unit/test_retrievers_and_rag.py       |  33 +-
 tests/unit/test_text_and_splitting.py       |  32 +-
 46 files changed, 2433 insertions(+), 4322 deletions(-)
```
