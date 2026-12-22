# DocuMind AI 2.0

An intelligent document knowledge assistant powered by
Retrieval-Augmented Generation.

## Developer

Sovan Barik

## Architecture

Modular FastAPI backend with a planned PostgreSQL,
pgvector and React architecture.

## Technology Stack

- Python 3.12
- FastAPI
- Uvicorn
- Pydantic Settings
- Pytest
- Ruff
- GitHub Actions

## Local Development

    cd backend
    python3.12 -m venv .venv
    source .venv/bin/activate
    python -m pip install -e ".[dev]"
    cp .env.example .env
    python -m uvicorn app.main:app --reload

## API Documentation

http://127.0.0.1:8000/docs

## Testing

    python -m pytest -v --cov=app
    ruff check .

## Development Roadmap

- Project foundation
- PostgreSQL and pgvector integration
- Authentication and workspace isolation
- Document ingestion
- Hybrid RAG engine
- LLM integration
- React frontend
- Production deployment
