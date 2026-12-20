# DocuMind AI — Repository Architecture Report

Total Python production LOC: **5110** | Total Frontend `src/` LOC: **791**

```mermaid
flowchart TD
    B["Browser"] -->|HTTPS| N["Netlify Static Frontend (documind-ai-sovan.netlify.app)"]
    N -.->|BROKEN: /api/* proxy commented out & VITE_API_BASE_URL empty| X["404 HTML / 304 index.html"]
    API["FastAPI (documind_api.py) — NOT DEPLOYED"] --> DS["DocumentService"]
    API --> RS["RAGService"]
    DS --> PDF["PyPDFLoader -> clean -> split -> MiniLM -> ChromaDB"]
    RS --> D["Dense (RAGRetriever)"]
    RS --> BM["BM25 (BM25Retriever)"]
    D --> RRF["HybridRetriever (0.7/0.3 RRF)"]
    BM --> RRF
    RRF --> CB["ContextBuilder -> RAGPromptTemplate -> LLMManager (Gemini)"]
```

## Module Inventory (LOC / Complexity)
| File | LOC | SLOC | Functions | Max CC | Notes |
|---|---:|---:|---:|---:|---|
| `app.py` | 712 | 439 | 4 | 9 (render_sources) |  |
| `config.py` | 86 | 32 | 0 | 1 () | dup: {'TOP_K': 2, 'HYBRID_CANDIDATE_K': 2, 'RRF_K': 2} |
| `documind_api.py` | 224 | 188 | 15 | 17 (process_pdf) |  |
| `evaluation/evaluation_dataset.py` | 66 | 66 | 0 | 1 () |  |
| `evaluation/retrieval_evaluator.py` | 166 | 124 | 3 | 6 (evaluate_question) |  |
| `evaluation/retriever_comparison.py` | 273 | 187 | 5 | 8 (evaluate_retriever) |  |
| `index_documents.py` | 163 | 86 | 1 | 10 (index_documents) |  |
| `rag/bm25_retriever.py` | 294 | 198 | 4 | 14 (retrieve) |  |
| `rag/context_builder.py` | 321 | 190 | 2 | 15 (build_context) |  |
| `rag/document_loader.py` | 105 | 66 | 1 | 7 (load_all_pdfs) |  |
| `rag/embedding_manager.py` | 168 | 131 | 4 | 8 (generate_embeddings) |  |
| `rag/hybrid_retriever.py` | 535 | 347 | 3 | 14 (retrieve) |  |
| `rag/prompt_template.py` | 82 | 57 | 2 | 5 (build_prompt) |  |
| `rag/rag_generator.py` | 268 | 167 | 2 | 11 (generate_answer) |  |
| `rag/retriever.py` | 389 | 236 | 2 | 21 (retrieve) |  |
| `rag/text_cleaner.py` | 74 | 46 | 2 | 4 (clean_documents) |  |
| `rag/text_splitter.py` | 78 | 62 | 1 | 7 (split_documents) |  |
| `rag/vector_store.py` | 517 | 319 | 8 | 9 (search) |  |
| `services/document_service.py` | 276 | 227 | 6 | 5 (process_uploaded_file) |  |
| `services/llm_manager.py` | 54 | 35 | 2 | 3 (generate_response) |  |
| `services/rag_service.py` | 259 | 153 | 2 | 11 (ask_question) |  |
