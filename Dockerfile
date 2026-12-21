# syntax=docker/dockerfile:1

# ---------- Stage 1: Dependency & model builder ----------
FROM python:3.11-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    VENV_PATH=/opt/venv \
    HF_HOME=/app/.cache/huggingface \
    SENTENCE_TRANSFORMERS_HOME=/app/.cache/sentence_transformers

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv "${VENV_PATH}"
ENV PATH="${VENV_PATH}/bin:${PATH}"

WORKDIR /build
COPY constraints.txt requirements.txt ./

# Upgrade packaging tools, install CPU-only PyTorch wheel to avoid CUDA bloat,
# then install minimal production FastAPI + RAG dependencies.
RUN pip install --upgrade pip "setuptools>=78.1.1" "wheel>=0.46.2" \
    && pip install --index-url https://download.pytorch.org/whl/cpu torch==2.13.0 \
    && pip install -r requirements.txt \
    && pip check

# Pre-cache embedding model into the image to eliminate cold-start HF downloads.
RUN mkdir -p "${HF_HOME}" "${SENTENCE_TRANSFORMERS_HOME}" \
    && python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

# ---------- Stage 2: Minimal non-root runtime ----------
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH="/opt/venv/bin:${PATH}" \
    HF_HOME=/app/.cache/huggingface \
    SENTENCE_TRANSFORMERS_HOME=/app/.cache/sentence_transformers \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    TOKENIZERS_PARALLELISM=false \
    DOCUMIND_UPLOAD_DIR=/app/uploads \
    DOCUMIND_VECTORSTORE_DIR=/app/vectorstore \
    DOCUMIND_ENV=production \
    PORT=8000

# Patch Debian OS packages and upgrade system wheel (fixes CVE-2026-24049 in base image).
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && /usr/local/bin/python -m pip install --upgrade pip "setuptools>=78.1.1" "wheel>=0.46.2" \
    && groupadd --system appuser \
    && useradd --system --gid appuser --home-dir /app --shell /usr/sbin/nologin appuser

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder --chown=appuser:appuser /app/.cache /app/.cache

COPY --chown=root:appuser config.py documind_api.py ./
COPY --chown=root:appuser rag ./rag
COPY --chown=root:appuser services ./services

RUN mkdir -p /app/uploads /app/vectorstore \
    && chown -R appuser:appuser /app/uploads /app/vectorstore \
    && chmod -R u=rX,g=rX,o= /app/rag /app/services \
    && chmod 0440 /app/config.py /app/documind_api.py

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.getenv('PORT', '8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=4)"

# Single worker is required for embedded ChromaDB PersistentClient write safety.
CMD ["sh", "-c", "exec uvicorn documind_api:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --timeout-graceful-shutdown 15"]
