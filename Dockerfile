FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt requirements-api.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt -r requirements-api.txt

COPY config.py documind_api.py app.py index_documents.py ./
COPY rag ./rag
COPY services ./services

RUN mkdir -p /app/uploads /app/vectorstore

EXPOSE 8000
CMD ["sh", "-c", "uvicorn documind_api:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
