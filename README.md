# DocuMind AI — Intelligent PDF Knowledge Assistant

<div align="center">

  <h3>Turn static PDF documents into an interactive, searchable knowledge base.</h3>
  <p>Hybrid Retrieval-Augmented Generation · Gemini · FastAPI · React</p>

  <a href="https://documind-ai-sovan.netlify.app/"><img alt="Open DocuMind AI" src="https://img.shields.io/badge/Live_Demo-Open_DocuMind_AI-2563EB?style=for-the-badge&logo=netlify&logoColor=white"></a>
  <a href="https://github.com/sovan2006/AI-PDF-Chatbot"><img alt="GitHub repository" src="https://img.shields.io/badge/GitHub-Source_Code-181717?style=for-the-badge&logo=github"></a>

  <br>

  <img alt="Python" src="https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-REST_API-009688?style=flat-square&logo=fastapi&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black">
  <img alt="TypeScript" src="https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white">
  <img alt="Tailwind CSS" src="https://img.shields.io/badge/Tailwind_CSS-v4-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white">
  <img alt="ChromaDB" src="https://img.shields.io/badge/ChromaDB-Vector_Store-FF6B35?style=flat-square">
  <img alt="Gemini" src="https://img.shields.io/badge/Gemini-LLM-4285F4?style=flat-square&logo=googlegemini&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white">

  <p><a href="#overview">Overview</a> · <a href="#key-features">Features</a> · <a href="#system-architecture">Architecture</a> · <a href="#getting-started">Setup</a> · <a href="#api-reference">API</a> · <a href="#deployment">Deployment</a></p>

</div>

---

## Live Demo

| Application | Link |
|---|---|
| **DocuMind AI — React workspace** | **[Open live website](https://documind-ai-sovan.netlify.app/)** |
| Original Streamlit interface | [Open legacy demo](https://ai-pdf-chatbot-umrwim3hxtxnezsrnzdeae.streamlit.app/) |
| Source code | [GitHub repository](https://github.com/sovan2006/AI-PDF-Chatbot) |

> The Netlify site hosts the frontend. Document indexing, retrieval and AI answers require a reachable FastAPI backend with a configured Gemini API key. Use only non-sensitive sample PDFs in shared deployments.

## Overview

**DocuMind AI** is a full-stack AI document assistant built around Retrieval-Augmented Generation (RAG). Rather than asking a language model to answer from its training knowledge alone, DocuMind retrieves relevant passages from an indexed PDF collection and uses them as evidence when generating responses.

The application combines natural-language question answering, persistent document indexing, hybrid search and a source inspection workspace. It is designed for students, researchers and developers who need to explore technical papers, notes, reports and reference documents efficiently.

## Key Features

| Feature | Implementation |
|---|---|
| **PDF knowledge base** | Batch PDF upload, file validation, SHA-256 duplicate detection and persistent indexing |
| **Intelligent document processing** | Page-level extraction, text cleaning and recursive character chunking |
| **Semantic search** | Sentence Transformer embeddings and dense ChromaDB retrieval |
| **Keyword search** | BM25 for lexical matches, including names and technical terms |
| **Hybrid RAG** | Weighted Reciprocal Rank Fusion (RRF) combines dense and BM25 rankings |
| **AI question answering** | Gemini generates answers from retrieved document context |
| **Evidence and citations** | Inspect document references and open cited pages in the integrated PDF reader |
| **Document-scoped retrieval** | Search the entire knowledge base or filter to a selected PDF |
| **Chat workspace** | Local conversation history, search, Markdown export, configurable Top-K and theme preferences |
| **Knowledge base visibility** | Document/chunk counts, embedding model and backend connection status |
| **Deployment tooling** | Netlify frontend configuration and Dockerized FastAPI backend |

## System Architecture

```mermaid
flowchart TD
    U["User"] --> UI["React / TypeScript Workspace"]
    UI --> API["FastAPI REST API"]

    API -->|Upload PDF| DS["DocumentService"]
    DS --> P["PyPDF extraction + cleaning"]
    P --> C["Recursive chunking"]
    C --> E["Sentence Transformer embeddings"]
    E --> DB[("Persistent ChromaDB")]
    DS --> F[("Original PDF uploads")]

    API -->|Question + scope| RS["RAGService"]
    RS --> D["Dense semantic retrieval"]
    RS --> B["BM25 keyword retrieval"]
    DB --> D
    DB --> B
    D --> R["Weighted Reciprocal Rank Fusion"]
    B --> R
    R --> CT["Top-K chunks + context builder"]
    CT --> L["Gemini LLM"]
    L --> A["Answer + retrieved source references"]
    A --> API
    API -->|Answer and citations| UI
    F -->|PDF range requests via API| UI
```

### Retrieval Pipeline

1. Upload and validate the PDF; detect previously indexed files using a file hash.
2. Extract and clean page text, then split it into overlapping chunks.
3. Generate embeddings and store chunks, vectors and source metadata in ChromaDB.
4. Retrieve candidate chunks using both semantic similarity and BM25 keyword matching.
5. Fuse the rankings with weighted RRF and construct a bounded context.
6. Send the question and retrieved context to Gemini.
7. Display the generated answer alongside source references for inspection.

Source attribution supports verification, but generated answers can still be incorrect. Read the cited passages before relying on an answer.

### RAG Configuration

| Parameter | Repository default |
|---|---|
| Embedding model | `all-MiniLM-L6-v2` |
| Shared chunk size / overlap | 1,000 / 200 characters (`config.py`, env-overridable) |
| Default Top-K | 5 |
| API Top-K range | 1–20 |
| Dense / BM25 fusion weights | 0.7 / 0.3 |
| RRF constant | 60 |
| Relevance score threshold | `0.35` default (`DOCUMIND_SCORE_THRESHOLD`; `0.25` recommended from sweep) |
| Vector collection | `pdf_documents` |
| LLM | `gemini-3.1-flash-lite` (`DOCUMIND_LLM_MODEL`) |

Weighted RRF scores each candidate using its ranks in the two retrieval lists. For a chunk present in both lists:

```text
score = 0.7 / (60 + dense_rank) + 0.3 / (60 + bm25_rank)
```

A missing rank contributes nothing from that retrieval channel. This is a ranking strategy, not a measured answer-accuracy score.

## Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | React 19, TypeScript, Vite 8, Tailwind CSS v4, Motion, Lucide |
| Document viewer and rich responses | PDF.js, React Markdown, KaTeX, Highlight.js |
| Backend | Python, FastAPI, Uvicorn, Pydantic |
| RAG and document processing | LangChain, PyPDF, recursive text splitting |
| Embeddings and retrieval | Sentence Transformers, ChromaDB, rank-bm25, weighted RRF |
| Generation | Google GenAI SDK and Gemini |
| Legacy UI | Streamlit |
| Hosting and packaging | Netlify, Docker |

## Project Structure

```text
AI-PDF-Chatbot/
├── frontend/
│   ├── src/                       # React workspace, chat, library, reader
│   ├── public/                    # Static assets
│   ├── package.json
│   ├── vite.config.ts
│   └── .env.example
├── services/
│   ├── document_service.py        # Document processing and indexing
│   ├── rag_service.py             # Retrieval and generation orchestration
│   └── llm_manager.py             # Gemini integration
├── rag/
│   ├── text_cleaner.py
│   ├── text_splitter.py
│   ├── embedding_manager.py
│   ├── vector_store.py
│   ├── retriever.py               # Dense retrieval
│   ├── bm25_retriever.py
│   ├── hybrid_retriever.py        # Weighted RRF
│   ├── context_builder.py
│   ├── prompt_template.py
│   └── rag_generator.py
├── tests/
│   └── test_documind_api.py
├── app.py                         # Original Streamlit interface
├── documind_api.py                # FastAPI REST adapter
├── index_documents.py
├── config.py
├── constraints.txt                # Transitive Python security floors
├── requirements.txt               # Minimal production FastAPI + RAG deps
├── requirements-api.txt           # Backwards-compatible alias -> requirements.txt
├── requirements-ui.txt            # Optional legacy Streamlit UI deps
├── requirements-dev.txt           # Dev, test, lint, and audit tools
├── Dockerfile                     # Multi-stage non-root production image
├── .dockerignore
├── .gitleaksignore                # Two scoped false-positive fingerprints
├── netlify.toml
├── .env.example
└── README.md
```

The backend creates `uploads/` and `vectorstore/` for runtime storage. The original Streamlit implementation is retained and shares the underlying RAG services.

## Getting Started

### Prerequisites

- Python 3.11
- Node.js 22 (a current 22.x release)
- npm
- Gemini API key

### 1. Clone the repository

```bash
git clone https://github.com/sovan2006/AI-PDF-Chatbot.git
cd AI-PDF-Chatbot
```

### 2. Set up the backend

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
# Optional legacy Streamlit UI:
# python -m pip install -r requirements-ui.txt
# Optional dev/test/security tools:
# python -m pip install -r requirements-dev.txt
cp .env.example .env
```

On Windows, use `py -3.11 -m venv .venv`, activate with `.venv\Scripts\activate` in Command Prompt, and copy `.env.example` to `.env`.

Set the Gemini key in the root `.env` file:

```dotenv
GOOGLE_API_KEY=your_gemini_api_key_here
DOCUMIND_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
```

Never commit actual keys or place them in the frontend environment. The API reads CORS origins from the process environment at startup; export `DOCUMIND_ORIGINS` in the shell or set it through your hosting platform when overriding the local defaults. The embedding model may download on first use.

Start the API:

```bash
python -m uvicorn documind_api:app --host 127.0.0.1 --port 8000 --workers 1
```

- Swagger API documentation: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- Health endpoint: [http://127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health)

### 3. Start the frontend

In a separate terminal:

```bash
cd frontend
npm install
npm run dev
```

Open [http://localhost:5173](http://localhost:5173). Vite proxies `/api` to the local FastAPI service on port 8000. If the backend uses a different address, set `DOCUMIND_DEV_PROXY` in your shell before starting Vite.

### 4. Optional: original Streamlit app

From the repository root, with the Python environment active:

```bash
streamlit run app.py
```

Use one writer for the embedded ChromaDB database. Avoid indexing documents via Streamlit and FastAPI simultaneously.

## API Reference

All application endpoints use the `/api` prefix.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | Backend liveness probe |
| GET | `/api/ready` | Readiness check (API key presence, writable storage, readable ChromaDB SQLite, prod auth) |
| GET | `/api/auth/verify` | Verify supplied `Authorization: Bearer` or `X-API-Key` token |
| GET | `/api/documents` | Indexed PDF metadata and availability |
| GET | `/api/knowledge-base/stats` | Document count, chunk count and embedding model |
| POST | `/api/documents/upload` | Multipart PDF upload and indexing (max 10 files, 25 MiB each) |
| GET / HEAD | `/api/documents/{id}/file` | Inline PDF viewing, byte ranges and optional download |
| DELETE | `/api/documents/{id}` | Remove indexed vectors and original PDF file |
| POST | `/api/chat` | Generate a single-turn answer using retrieved evidence |

The upload endpoint accepts up to 10 PDFs per request, with a maximum of 25 MiB per PDF. Use `?download=true` on the file endpoint for attachment download.

### Upload a PDF

```bash
curl -X POST http://127.0.0.1:8000/api/documents/upload \
  -F "files=@research-paper.pdf"
```

### Ask a Question

```bash
curl -X POST http://127.0.0.1:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"question":"Summarize the main contributions of this paper.","top_k":5}'
```

To restrict retrieval to one PDF, include the optional `document_id` returned by `GET /api/documents`.

## Deployment

```mermaid
flowchart LR
    A["Browser"] -->|Load React app| N["Netlify static frontend"]
    A -->|HTTPS API requests| F["Hosted FastAPI Docker container"]
    F --> G["Gemini API"]
    F --> S[("Persistent uploads and ChromaDB volumes")]
```

### Frontend — Netlify

- Live application: [documind-ai-sovan.netlify.app](https://documind-ai-sovan.netlify.app/)
- Base directory: `frontend`
- Build command: `npm run build`
- Publish directory: `dist`
- Node version: 22
- Set production `VITE_API_BASE_URL` to the public HTTPS FastAPI origin only (no `/api` path); production builds fail when it is missing or invalid.
- Redeploy after changing build-time frontend environment variables. Netlify serves the SPA fallback only; API requests use direct HTTPS.

### Backend — Docker

```bash
docker build -t documind-api .
docker run --rm -p 8000:8000 \
  --env-file .env \
  -e DOCUMIND_ORIGINS=https://documind-ai-sovan.netlify.app \
  -v documind-uploads:/app/uploads \
  -v documind-vectorstore:/app/vectorstore \
  documind-api
```

For hosted use, put the API behind HTTPS, mount persistent storage, set the exact frontend origin, and retain a single worker for the embedded ChromaDB store. The API exposes the cross-origin range and content headers required for PDF viewing.

### Security and Limitations

- **Single-user demo access gate:** When `DOCUMIND_API_TOKEN` is set (mandatory in `DOCUMIND_ENV=production`, failing closed with `503`), all data endpoints require `Authorization: Bearer <token>` or `X-API-Key: <token>` validated in constant time. This is **not** multi-user authentication or per-user document isolation.
- Restrict `DOCUMIND_ORIGINS` to exact trusted origins (never `*` in production); CORS does not replace authentication.
- Keep `GOOGLE_API_KEY` and `DOCUMIND_API_TOKEN` on the server — never place secrets in `VITE_*` frontend variables. Retrieved document context is sent to Gemini when generating answers.
- `RAGService` logs only an 8-character SHA-256 hash of user questions (never plaintext prompts) plus latency/source counts.
- `RAGPromptTemplate` fences retrieved chunks in `<untrusted_document_context>` tags with separate Gemini `system_instruction` and output/citation sanitization; prompt injection cannot be guaranteed 100% eliminated by prompts alone.
- Browser-local conversation history is not a secure multi-user backend history store.
- Password-protected and image-only/scanned PDFs fail cleanly with explicit user-facing messages; OCR is not enabled.

## Verification

```bash
# Backend API contract tests (README unittest suite; zero external keys/downloads)
python -m unittest -v tests/test_documind_api.py

# Full fast backend pytest suite (unit, integration, API, DB, security, smoke, regression)
pytest -m "not live and not slow and not performance"

# Real MiniLM RAG evaluation (offline cached model)
pytest -m "rag and slow" tests/rag/test_rag_evaluation.py

# Frontend unit tests (Node 22+), typecheck, and production build
cd frontend
node --test tests/api_helpers.test.mjs
npm run typecheck
VITE_API_BASE_URL=https://api-placeholder.invalid npm run build
```

See [DEPLOYMENT.md](DEPLOYMENT.md) for Docker Compose setup, memory sizing (measured ~0.94–1.35 GB RSS with ML libraries loaded), backup/restore, and rollback instructions.

## Example Use Cases

| Use case | Example question |
|---|---|
| Research paper analysis | What problem does the paper solve, and what are its main contributions? |
| Exam preparation | Explain the key concepts and summarize the important definitions. |
| Technical documentation | What steps are required to configure this system? |
| Comparison | Compare the methods discussed in the uploaded documents. |
| Interview preparation | Generate technical interview questions based on this PDF. |

## Screenshots

Open the [React workspace](https://documind-ai-sovan.netlify.app/) to explore the new interface.

<details>
<summary><strong>Original Streamlit interface — screenshots</strong></summary>

### Home Page

<img alt="Original Streamlit home page" src="https://github.com/user-attachments/assets/4a4626dc-ddee-4f08-a34e-0be680deb584" width="100%">

### Chat Interface

<img alt="Original Streamlit chatbot" src="https://github.com/user-attachments/assets/f70ab5f6-fde0-423e-a0dc-4fe6abadc530" width="100%">

</details>

## Roadmap

- [ ] User authentication and isolated document collections
- [ ] OCR and table extraction for scanned or complex PDFs
- [ ] Cross-encoder reranking and systematic retrieval evaluation
- [ ] Streaming AI responses
- [ ] Server-side conversation persistence
- [ ] Agentic RAG and advanced knowledge organization

## Contributing

Issues and pull requests are welcome. Fork the repository, create a feature branch, run the verification commands, and open a pull request with a clear explanation of your changes.

## License

The previous README identified this project as MIT-licensed; a standalone license file should be added to confirm the license terms.

## Author

**Sovan Barik** — AI & Machine Learning Engineer

Building practical AI systems across machine learning, NLP, generative AI and retrieval-augmented generation.

[![GitHub](https://img.shields.io/badge/GitHub-sovan2006-181717?style=for-the-badge&logo=github)](https://github.com/sovan2006)

<div align="center">
  <p>If DocuMind AI helped you, consider starring the repository.</p>
</div>
