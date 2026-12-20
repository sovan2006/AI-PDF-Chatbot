# Test Coverage Report

**Method:** Python stdlib sys.settrace + threading.settrace + AST statement lines (branch coverage not measured — coverage.py unavailable offline)

- **Overall Line Coverage (incl. `app.py` & `evaluation/`):** **806/1141 (70.64%)**
- **Backend Line Coverage (excl. `app.py` & `evaluation/`):** **793/933 (84.99%)**
- **Branch Coverage:** Not measured (`coverage.py` unavailable offline)

| File | Covered / Stmts | Line % |
|---|---:|---:|
| `app.py` | 13 / 136 | 9.56% |
| `config.py` | 18 / 18 | 100.0% |
| `documind_api.py` | 124 / 149 | 83.22% |
| `evaluation/evaluation_dataset.py` | 0 / 1 | 0.0% |
| `evaluation/retrieval_evaluator.py` | 0 / 28 | 0.0% |
| `evaluation/retriever_comparison.py` | 0 / 43 | 0.0% |
| `index_documents.py` | 55 / 63 | 87.3% |
| `rag/bm25_retriever.py` | 62 / 67 | 92.54% |
| `rag/context_builder.py` | 53 / 57 | 92.98% |
| `rag/document_loader.py` | 24 / 28 | 85.71% |
| `rag/embedding_manager.py` | 6 / 48 | 12.5% |
| `rag/hybrid_retriever.py` | 73 / 89 | 82.02% |
| `rag/prompt_template.py` | 16 / 16 | 100.0% |
| `rag/rag_generator.py` | 32 / 44 | 72.73% |
| `rag/retriever.py` | 54 / 65 | 83.08% |
| `rag/text_cleaner.py` | 22 / 22 | 100.0% |
| `rag/text_splitter.py` | 21 / 21 | 100.0% |
| `rag/vector_store.py` | 98 / 103 | 95.15% |
| `services/document_service.py` | 63 / 68 | 92.65% |
| `services/llm_manager.py` | 22 / 22 | 100.0% |
| `services/rag_service.py` | 50 / 53 | 94.34% |
