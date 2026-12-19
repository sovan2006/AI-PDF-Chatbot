# 🧠 DocuMind AI — AI Knowledge Assistant (RAG)

> **An intelligent PDF chatbot powered by Retrieval-Augmented Generation (RAG), Hybrid Search (Dense + BM25 + RRF), FastAPI, and a React/Vite workspace (`frontend/`).** Upload PDF documents, build a persistent ChromaDB knowledge base, inspect cited pages in the built-in PDF reader, and ask grounded questions via Gemini. The original Streamlit interface (`app.py`) remains available alongside the API adapter.

## DocuMind AI Full-Stack Setup (FastAPI + React)

### Project Layout

```
AI-PDF-Chatbot/
├── documind_api.py         # FastAPI REST adapter over DocumentService & RAGService
├── requirements-api.txt    # FastAPI, uvicorn, python-multipart dependencies
├── requirements.txt        # Upstream RAG, ChromaDB, embeddings, Gemini & Streamlit dependencies
├── app.py                  # Original Streamlit UI (preserved)
├── config.py               # Upload/vectorstore paths and RAG defaults
├── services/               # DocumentService, RAGService, LLMManager (Gemini)
├── rag/                    # Hybrid retriever (Dense + BM25 + RRF), loader, cleaner, splitter, context builder
├── tests/
│   └── test_documind_api.py # FastAPI contract tests (service doubles, no Gemini calls)
├── frontend/               # React 19 + Vite 8 + Tailwind CSS v4 + pdfjs-dist workspace
│   ├── src/
│   ├── public/
│   ├── vite.config.ts      # Proxies /api to DOCUMIND_DEV_PROXY (default http://127.0.0.1:8000)
│   └── .env.example
├── Dockerfile              # Container image for hosting the FastAPI backend
├── netlify.toml            # Netlify static frontend build & SPA fallback config
└── .env.example
```

### Run Locally

1. **Backend (Python 3.11)** from the repository root:

   ```sh
   python3.11 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt -r requirements-api.txt
   ```

   Create `.env` in the repository root (see `.env.example`) with `GOOGLE_API_KEY` — keep it out of `frontend/` and never commit it. Start a single FastAPI worker (embedded ChromaDB supports one writer at a time; do not index via Streamlit and FastAPI concurrently):

   ```sh
   python -m uvicorn documind_api:app --host 127.0.0.1 --port 8000 --workers 1
   ```

2. **Frontend (Node.js 22+)** in `frontend/`:

   ```sh
   cd frontend
   npm install
   npm run dev
   ```

   Vite proxies `/api` to `http://127.0.0.1:8000`. If the backend runs on another port, set `DOCUMIND_DEV_PROXY=http://127.0.0.1:<port>`.

### API Endpoints

- `GET /api/health` — liveness check (`{"status": "online"}`)
- `GET /api/documents` — list indexed PDFs with page/chunk counts and availability
- `GET /api/knowledge-base/stats` — document count, chunk count, embedding model
- `GET|HEAD /api/documents/{id}/file` — inline PDF streaming with byte-range support (`?download=true` for attachment download)
- `POST /api/documents/upload` — multipart upload (up to 10 PDFs, 25 MiB each) with duplicate & validation reporting
- `POST /api/chat` — grounded RAG answer (`question`, `top_k`, optional `document_id`) with source citations

### Verification Commands

```sh
# Backend contract tests (no Gemini API calls or model downloads)
python -m unittest tests/test_documind_api.py

# Frontend typecheck & production build
cd frontend && npm run typecheck && npm run build
```

### Deployment (Netlify Frontend + Hosted FastAPI Backend)

- **Frontend (Netlify):** `netlify.toml` builds `frontend/` into `frontend/dist` with SPA fallback redirects. Netlify hosts the static React frontend only; set `VITE_API_BASE_URL` in Netlify environment variables to your hosted FastAPI backend URL (or uncomment the `/api/*` proxy redirect in `netlify.toml` for same-origin proxying).
- **Backend (Docker):** Build and run `Dockerfile` on a host with persistent volumes mounted at `/app/uploads` and `/app/vectorstore`, passing `GOOGLE_API_KEY` and `DOCUMIND_ORIGINS` (comma-separated exact frontend origins, e.g. `https://your-site.netlify.app`). Keep `--workers 1` for the embedded ChromaDB store. CORS exposes `Accept-Ranges`, `Content-Range`, `Content-Length`, and `Content-Disposition` for cross-origin PDF viewing and downloads.

> **Security note (private single-user deployment only):** `documind_api.py` does not add user accounts or tenant isolation. Protect both the frontend and API (including PDF downloads and `/docs`) behind authentication or a VPN before exposing sensitive documents. Upstream RAG logging prints questions to stdout; review logging before handling confidential data.

---

# Legacy Streamlit Overview (Upstream)

> **An intelligent PDF chatbot powered by Retrieval-Augmented Generation (RAG), Hybrid Search, and Large Language Models.** Upload PDF documents, build a semantic knowledge base, and chat with your documents using natural language.

<p align="center">

![Python](https://img.shields.io/badge/Python-3.11+-blue?style=for-the-badge&logo=python)
![Streamlit](https://img.shields.io/badge/Streamlit-Web_App-FF4B4B?style=for-the-badge&logo=streamlit)
![LangChain](https://img.shields.io/badge/LangChain-RAG-green?style=for-the-badge)
![FAISS](https://img.shields.io/badge/FAISS-Vector_DB-orange?style=for-the-badge)
![ChromaDB](https://img.shields.io/badge/ChromaDB-Database-purple?style=for-the-badge)
![Sentence Transformers](https://img.shields.io/badge/SentenceTransformers-Embeddings-red?style=for-the-badge)
![License](https://img.shields.io/badge/License-MIT-success?style=for-the-badge)

</p>

---

# 🚀 Live Demo

### 🌐 Web App

> **https://ai-pdf-chatbot-umrwim3hxtxnezsrnzdeae.streamlit.app/**

---

# 📸 Screenshots

## Home Page
<img width="1440" height="781" alt="Screenshot 2026-07-16 at 9 03 59 AM" src="https://github.com/user-attachments/assets/4a4626dc-ddee-4f08-a34e-0be680deb584" />



## Chat Interface

<img width="1440" height="765" alt="Screenshot 2026-07-16 at 9 04 27 AM" src="https://github.com/user-attachments/assets/f70ab5f6-fde0-423e-a0dc-4fe6abadc530" />



---

# 📖 Overview

AI Knowledge Assistant is a production-ready Retrieval-Augmented Generation (RAG) application that allows users to upload PDF documents and ask natural language questions.

Instead of relying only on the LLM's internal knowledge, the system retrieves relevant document chunks using Hybrid Search and feeds them into the LLM to generate accurate, grounded answers.

The application combines:

- Dense Semantic Search
- BM25 Keyword Search
- Reciprocal Rank Fusion (RRF)
- Context-aware Prompt Engineering
- Source Attribution
- PDF Knowledge Base

This significantly reduces hallucinations while improving answer quality.

---

# ✨ Features

## 📄 PDF Knowledge Base

- Upload one or multiple PDFs
- Automatic document parsing
- Metadata extraction
- Persistent vector storage

---

## ✂️ Smart Text Chunking

- Recursive Character Text Splitter
- Configurable chunk size
- Configurable overlap
- Preserves context

---

## 🧠 Semantic Embeddings

Generate high-quality vector embeddings using Sentence Transformers.

Supports:

- BAAI
- HuggingFace
- MiniLM
- MPNet
- BGE Models

---

## 🔍 Hybrid Retrieval

Instead of relying only on vector similarity, this project combines:

✔ Dense Retrieval

✔ BM25 Retrieval

✔ Reciprocal Rank Fusion (RRF)

This dramatically improves retrieval accuracy.

---

## 🤖 LLM Powered Answers

Uses Large Language Models to answer questions using retrieved context.

Responses include:

- Grounded answers
- Source citations
- Context-aware explanations
- Reduced hallucinations

---

## 📚 Source Attribution

Every answer includes document references.

Example:

```
Transformer replaces RNNs using self-attention.
(Source 2)

Residual connections improve optimization.
(Source 5)
```

---

## 💾 Persistent Knowledge Base

Documents are stored locally inside:

```
vectorstore/
```

No need to re-index after restarting.

---

# 🏗️ System Architecture

```
                  Upload PDF
                       │
                       ▼
             PDF Text Extraction
                       │
                       ▼
                Text Cleaning
                       │
                       ▼
          Recursive Chunk Splitting
                       │
                       ▼
            Generate Embeddings
                       │
                       ▼
         Store in ChromaDB / FAISS
                       │
──────────────────────────────────────────────

               User Question
                       │
                       ▼
          Generate Query Embedding
                       │
                       ▼
        Hybrid Retrieval (Dense + BM25)
                       │
                       ▼
          Reciprocal Rank Fusion
                       │
                       ▼
            Top Relevant Chunks
                       │
                       ▼
            Prompt Construction
                       │
                       ▼
                   LLM
                       │
                       ▼
      Grounded Answer + Sources
```

---

# 🛠️ Tech Stack

## Frontend

- Streamlit

---

## Backend

- Python

---

## AI Framework

- LangChain

---

## Embedding Models

- Sentence Transformers
- HuggingFace Embeddings

---

## Vector Database

- ChromaDB
- FAISS

---

## Search Algorithms

- Dense Search
- BM25
- Hybrid Retrieval
- Reciprocal Rank Fusion

---

## PDF Processing

- PyPDF
- LangChain Document Loaders

---

## LLM

Supports:

- Groq
- OpenAI
- Gemini
- Ollama
- HuggingFace

---

# 📂 Project Structure

```
AI-Knowledge-Assistant/
│
├── app.py
├── config.py
├── requirements.txt
├── README.md
├── .env
│
├── uploads/
│
├── vectorstore/
│
├── data/
│
├── models/
│
├── utils/
│   ├── loader.py
│   ├── chunking.py
│   ├── embeddings.py
│   ├── retriever.py
│   ├── vectorstore.py
│   ├── prompt.py
│   └── llm.py
│
├── assets/
│   ├── home.png
│   └── chat.png
│
└── notebooks/
```

---

# ⚙️ Installation

## Clone Repository

```bash
git clone https://github.com/yourusername/AI-Knowledge-Assistant.git

cd AI-Knowledge-Assistant
```

---

## Create Virtual Environment

Mac/Linux

```bash
python3 -m venv venv

source venv/bin/activate
```

Windows

```bash
python -m venv venv

venv\Scripts\activate
```

---

## Install Dependencies

```bash
pip install -r requirements.txt
```

---

## Configure Environment Variables

Create

```
.env
```

```
GROQ_API_KEY=YOUR_API_KEY

OPENAI_API_KEY=YOUR_API_KEY

GOOGLE_API_KEY=YOUR_API_KEY
```

---

## Run Application

```bash
streamlit run app.py
```

---

# 💡 How It Works

## Step 1

Upload PDF

↓

## Step 2

Extract Text

↓

## Step 3

Clean Text

↓

## Step 4

Split into Chunks

↓

## Step 5

Generate Embeddings

↓

## Step 6

Store in Vector Database

↓

## Step 7

Ask Question

↓

## Step 8

Convert Query into Embedding

↓

## Step 9

Hybrid Retrieval

↓

## Step 10

Top-K Context Retrieved

↓

## Step 11

LLM Generates Answer

↓

## Step 12

Display Answer with Sources

---

# 📊 Performance

| Metric | Value |
|----------|-------|
| Chunking Strategy | Recursive |
| Search Method | Hybrid |
| Retrieval | Dense + BM25 |
| Fusion | RRF |
| Vector Database | ChromaDB |
| Embedding Model | Sentence Transformers |
| UI | Streamlit |
| Source Citation | ✅ |
| Persistent Storage | ✅ |

---

# 🎯 Future Improvements

- Multi-document chat
- Chat history
- OCR support
- Image understanding
- Table extraction
- Voice input
- Speech output
- Agentic RAG
- Re-ranking models
- Graph RAG
- Knowledge Graph
- User authentication
- Cloud deployment
- Docker support
- Kubernetes deployment

---

# 💻 Example Questions

```
What is Transformer?

Explain Attention Mechanism.

Summarize Chapter 4.

Who proposed this research?

What are the main contributions?

Explain the methodology.

Generate interview questions from this PDF.

Summarize the entire paper.

List important formulas.

Compare Encoder and Decoder.
```

---

# 📈 Why This Project?

This project demonstrates real-world AI engineering skills including:

- Retrieval-Augmented Generation (RAG)
- Hybrid Search
- Vector Databases
- Embeddings
- Prompt Engineering
- LLM Integration
- LangChain
- Streamlit
- Information Retrieval
- NLP
- Semantic Search

It is an excellent portfolio project for:

- AI Engineer
- Machine Learning Engineer
- NLP Engineer
- Generative AI Engineer
- LLM Engineer

---

# 🤝 Contributing

Contributions are welcome!

1. Fork the repository

2. Create a feature branch

```bash
git checkout -b feature-name
```

3. Commit changes

```bash
git commit -m "Added new feature"
```

4. Push changes

```bash
git push origin feature-name
```

5. Open a Pull Request

---

# 📜 License

This project is licensed under the MIT License.

---

# 👨‍💻 Author

## **Sovan Barik**

**AI & Machine Learning Engineer**

- 🧠 Artificial Intelligence
- 🤖 Machine Learning
- 📚 NLP
- 🔍 Retrieval-Augmented Generation (RAG)
- ⚡ LangChain
- 🚀 Generative AI

---

## ⭐ If you found this project useful, don't forget to Star the repository!
