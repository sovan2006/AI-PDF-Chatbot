FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/.cache/huggingface \
    SENTENCE_TRANSFORMERS_HOME=/app/.cache/sentence_transformers \
    DOCUMIND_UPLOAD_DIR=/app/uploads \
    DOCUMIND_VECTORSTORE_DIR=/app/vectorstore \
    DOCUMIND_ENV=production \
    PORT=8000

WORKDIR /app

# Create non-root runtime user
RUN groupadd --system appuser && useradd --system --gid appuser --home-dir /app appuser

COPY requirements.txt requirements-api.txt ./

# Install CPU-only PyTorch wheel first to avoid multi-GB CUDA dependencies,
# then install remaining project and API dependencies.
RUN pip install --upgrade pip \
    && pip install --index-url https://download.pytorch.org/whl/cpu torch==2.13.0 \
    && pip install -r requirements.txt -r requirements-api.txt

# Pre-cache embedding model during build to eliminate cold-start HF downloads
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

COPY config.py documind_api.py ./
COPY rag ./rag
COPY services ./services

RUN mkdir -p /app/uploads /app/vectorstore /app/.cache \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.getenv('PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=4)"

# Single worker is required for embedded ChromaDB PersistentClient write safety
CMD ["sh", "-c", "exec uvicorn documind_api:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --timeout-graceful-shutdown 15"]
