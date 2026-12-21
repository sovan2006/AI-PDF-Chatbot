"""FastAPI adapter placed alongside the existing Streamlit app."""
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from threading import BoundedSemaphore, Lock, RLock
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from config import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    COLLECTION_NAME,
    SCORE_THRESHOLD,
    UPLOAD_DIRECTORY,
    VECTORSTORE_DIRECTORY,
)
from services.filename import validate_filename

MAX_PDF = 25 * 1024 * 1024
MAX_FILES = 10

log = logging.getLogger(__name__)
log.setLevel(logging.INFO)
store_lock = RLock()
_chat_semaphore = BoundedSemaphore(max(1, int(os.getenv("DOCUMIND_MAX_CONCURRENT_CHAT", "8"))))

ENV_MODE = os.getenv("DOCUMIND_ENV", "development").strip().lower()
configured_origins = os.getenv("DOCUMIND_ORIGINS", "").strip()
DEFAULT_ORIGINS = (
    "http://localhost:8443,http://localhost:5173,"
    "http://127.0.0.1:8443,http://127.0.0.1:5173"
)
allowed_origins = [
    origin.strip()
    for origin in (configured_origins or DEFAULT_ORIGINS).split(",")
    if origin.strip() and origin.strip() != "*"
]
if ENV_MODE == "production" and (not configured_origins or not allowed_origins):
    raise RuntimeError("DOCUMIND_ORIGINS must define explicit trusted origins in production.")


class SlidingWindowLimiter:
    """Thread-safe in-memory per-IP sliding window rate limiter."""

    def __init__(self):
        self._lock = Lock()
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_s: float = 60.0) -> int | None:
        if limit <= 0:
            return None
        now = time.monotonic()
        cutoff = now - window_s
        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(dq[0] + window_s - now))
                return retry_after
            dq.append(now)
        return None

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowLimiter()


def _configured_token() -> str:
    return os.getenv("DOCUMIND_API_TOKEN", "").strip()


def _env_mode() -> str:
    return os.getenv("DOCUMIND_ENV", "development").strip().lower()


def _extract_token(authorization: str | None, x_api_key: str | None) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    if x_api_key:
        return x_api_key.strip()
    return ""


def require_access(
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> None:
    """Single-user demo access gate using constant-time token comparison.

    - In production (DOCUMIND_ENV=production), DOCUMIND_API_TOKEN is mandatory (503 if missing).
    - Whenever DOCUMIND_API_TOKEN is set, requests must supply a matching Bearer or X-API-Key token.
    - When unset outside production, anonymous local development access is permitted.
    """
    expected = _configured_token()
    if not expected:
        if _env_mode() == "production":
            raise HTTPException(503, "API access control is not configured.")
        return
    supplied = _extract_token(authorization, x_api_key)
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            401,
            "Authentication required. Provide a valid access token.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if _env_mode() == "production":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


app = FastAPI(title="DocuMind API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_methods=["GET", "HEAD", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Range", "Authorization", "X-API-Key"],
    expose_headers=["Accept-Ranges", "Content-Range", "Content-Length", "Content-Disposition", "Retry-After", "X-Request-ID"],
    allow_credentials=False,
)


@app.middleware("http")
async def security_and_rate_limit(request: Request, call_next):
    path = request.url.path
    request_id = uuid4().hex
    request.state.request_id = request_id
    started = time.monotonic()
    if request.method != "OPTIONS" and path.startswith("/api/") and path != "/api/health":
        ip = request.client.host if request.client else "unknown"
        general_limit = int(os.getenv("DOCUMIND_RATE_LIMIT_PER_MIN", "120"))
        heavy_limit = int(os.getenv("DOCUMIND_HEAVY_RATE_LIMIT_PER_MIN", "30"))
        is_heavy = path in ("/api/chat", "/api/documents/upload")
        limit = heavy_limit if is_heavy else general_limit
        bucket = f"{ip}:{'heavy' if is_heavy else 'std'}"
        retry = rate_limiter.check(bucket, limit)
        if retry is not None:
            resp = JSONResponse(
                {"detail": "Too many requests. Please slow down and try again."},
                status_code=429,
                headers={"Retry-After": str(retry), "X-Request-ID": request_id},
            )
            log.info(json.dumps({
                "request_id": request_id,
                "method": request.method,
                "path": path,
                "status_code": 429,
                "duration_ms": round((time.monotonic() - started) * 1000, 2),
            }))
            return _security_headers(resp)
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    log.info(json.dumps({
        "request_id": request_id,
        "method": request.method,
        "path": path,
        "status_code": response.status_code,
        "duration_ms": round((time.monotonic() - started) * 1000, 2),
    }))
    return _security_headers(response)


@app.exception_handler(Exception)
async def unexpected_error(_request, error):
    request_id = getattr(_request.state, "request_id", "unknown")
    log.error(json.dumps({
        "event": "request_failed",
        "request_id": request_id,
        "error_type": type(error).__name__,
    }))
    return _security_headers(
        JSONResponse(
            {"detail": "The document service could not complete this request."},
            status_code=500,
            headers={"X-Request-ID": request_id},
        )
    )


def document_id(source):
    return hashlib.sha256(source.encode()).hexdigest()


class Services:
    @cached_property
    def documents(self):
        from services.document_service import DocumentService
        return DocumentService(
            upload_directory=UPLOAD_DIRECTORY,
            vectorstore_directory=VECTORSTORE_DIRECTORY,
            collection_name=COLLECTION_NAME,
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP,
        )

    @cached_property
    def rag(self):
        from services.rag_service import RAGService
        service = RAGService(self.documents.vector_store, self.documents.embedding_manager)
        builder = service.context_builder

        class CitationAdapter:
            def build_context(self, chunks):
                result = builder.build_context(chunks)
                by_rank = {
                    chunk.get("rank", index + 1): chunk
                    for index, chunk in enumerate(chunks)
                }
                for citation in result["sources"]:
                    chunk = by_rank.get(citation["rank"]) or {}
                    source = (chunk.get("metadata") or {}).get("source")
                    citation["document_id"] = document_id(source) if source else None
                    if chunk.get("similarity_score") is None:
                        citation.pop("similarity_score", None)
                    for key in ("page", "chunk_index"):
                        if not isinstance(citation[key], int):
                            citation[key] = None
                return result

        service.rag_generator.context_builder = CitationAdapter()
        return service


services = Services()


def indexed():
    records = services.documents.vector_store.collection.get(include=["metadatas"])
    groups = {}
    for metadata in records["metadatas"] or []:
        source = (metadata or {}).get("source")
        if not source:
            continue
        key = document_id(source)
        row = groups.setdefault(
            key,
            {
                "id": key,
                "filename": Path(source).name,
                "source": source,
                "chunks": 0,
                "pages": metadata.get("total_pages"),
                "hash": metadata.get("file_hash"),
            },
        )
        row["chunks"] += 1
    return groups


def original(row):
    root = services.documents.upload_directory.resolve()
    path = root / Path(row["source"]).name
    if path.is_symlink():
        return None
    resolved = path.resolve()
    if resolved.parent != root or not resolved.is_file():
        return None
    if row["hash"]:
        with resolved.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != row["hash"]:
                return None
    elif Path(row["source"]).resolve() != resolved:
        return None
    return resolved


@app.get("/api/health")
def health():
    return {"status": "online"}


def _check_vectorstore_readable() -> bool:
    """Verify ChromaDB SQLite is readable without cold-loading SentenceTransformers."""
    if "documents" in services.__dict__:
        try:
            _ = services.documents.vector_store.get_collection_count()
            return True
        except Exception:
            return False
    sqlite_path = Path(VECTORSTORE_DIRECTORY) / "chroma.sqlite3"
    if not sqlite_path.exists():
        return Path(VECTORSTORE_DIRECTORY).is_dir() and os.access(VECTORSTORE_DIRECTORY, os.W_OK)
    try:
        conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True, timeout=2.0)
        try:
            conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        finally:
            conn.close()
        return True
    except sqlite3.Error:
        return False


@app.get("/api/ready")
def ready():
    """Readiness check verifying API key presence, storage writability, and vectorstore readability."""
    has_key = bool(os.getenv("GOOGLE_API_KEY", "").strip())
    uploads_ok = Path(UPLOAD_DIRECTORY).is_dir() and os.access(UPLOAD_DIRECTORY, os.W_OK)
    vector_writable = Path(VECTORSTORE_DIRECTORY).is_dir() and os.access(VECTORSTORE_DIRECTORY, os.W_OK)
    vector_readable = _check_vectorstore_readable() if vector_writable else False
    vector_ok = vector_writable and vector_readable
    auth_ok = bool(_configured_token()) or _env_mode() != "production"
    all_ready = has_key and uploads_ok and vector_ok and auth_ok
    payload = {
        "status": "ready" if all_ready else "degraded",
        "checks": {
            "llm_key_configured": has_key,
            "uploads_writable": uploads_ok,
            "vectorstore_writable": vector_writable,
            "vectorstore_readable": vector_readable,
            "auth_configured": auth_ok,
        },
    }
    return JSONResponse(payload, status_code=200 if all_ready else 503)


@app.get("/api/auth/verify", dependencies=[Depends(require_access)])
def verify_auth():
    return {"authenticated": True, "auth_enabled": bool(_configured_token())}


@app.get("/api/documents", dependencies=[Depends(require_access)])
def documents():
    with store_lock:
        result = []
        for row in indexed().values():
            path = original(row)
            result.append(
                {
                    **{k: row[k] for k in ("id", "filename", "pages", "chunks")},
                    "file_available": path is not None,
                    "bytes": path.stat().st_size if path else None,
                }
            )
        return sorted(result, key=lambda row: row["filename"].casefold())


@app.get("/api/knowledge-base/stats", dependencies=[Depends(require_access)])
def stats():
    with store_lock:
        service = services.documents
        return {
            "documents": len(indexed()),
            "chunks": service.vector_store.collection.count(),
            "embedding_model": service.embedding_manager.model_name,
        }


def _serve_pdf(key: str, download: bool):
    with store_lock:
        row = indexed().get(key)
        path = original(row) if row else None
        if not path:
            raise HTTPException(404, "The original PDF is unavailable.")
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=path.name,
            content_disposition_type="attachment" if download else "inline",
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )


@app.get("/api/documents/{key}/file", dependencies=[Depends(require_access)], operation_id="get_document_file")
def pdf_file(key: str, download: bool = False):
    return _serve_pdf(key, download)


@app.head("/api/documents/{key}/file", dependencies=[Depends(require_access)], include_in_schema=False)
def pdf_file_head(key: str, download: bool = False):
    return _serve_pdf(key, download)


@app.delete("/api/documents/{key}", dependencies=[Depends(require_access)])
def delete_document(key: str):
    """Remove a document's indexed vectors and original PDF file from storage."""
    with store_lock:
        row = indexed().get(key)
        if not row:
            raise HTTPException(404, "The selected document is not indexed.")
        path = original(row)
        removed_chunks = services.documents.vector_store.delete_by_source(row["source"])
        if path is not None:
            path.unlink(missing_ok=True)
        _invalidate_bm25_cache()
        return {"deleted": key, "filename": row["filename"], "chunks_removed": removed_chunks}


@dataclass
class UploadedPDF:
    name: str
    data: bytes

    def getvalue(self):
        return self.data


def _has_pdf_javascript(data: bytes) -> bool:
    return bool(re.search(rb"/(?:JavaScript|JS)\b", data))


def _invalidate_bm25_cache() -> None:
    if "rag" in services.__dict__:
        bm25 = getattr(services.rag, "bm25_retriever", None)
        if bm25 is not None and hasattr(bm25, "invalidate_cache"):
            bm25.invalidate_cache()


def _validate_pdf_bytes(data: bytes) -> str | None:
    if not data or len(data) > MAX_PDF or b"%PDF-" not in data[:1024]:
        return "The file must be a readable PDF under 25 MiB."
    return None


def _run_index(service, name: str, data: bytes, digest: str, has_js: bool) -> dict:
    path = service.upload_directory / name
    if path.exists() or path.is_symlink() or any(row["filename"] == name for row in indexed().values()):
        return {
            "filename": name,
            "status": "failed",
            "message": "This filename is already in use. Rename your PDF and try again.",
        }
    try:
        info = service.process_uploaded_file(UploadedPDF(name, data))
        out = {k: info[k] for k in ("status", "filename", "pages", "chunks", "embeddings", "message") if k in info}
        if has_js:
            out["warning"] = "Embedded PDF JavaScript detected; only extracted text is indexed."
        _invalidate_bm25_cache()
        return out
    except ValueError as error:
        if not service._is_file_indexed(digest):
            path.unlink(missing_ok=True)
        msg = str(error)
        safe_prefixes = (
            "This PDF is password-protected",
            "This PDF appears to be scanned or image-only",
            "Invalid PDF filename",
            "Uploaded PDF exceeds",
            "File does not appear to be a valid PDF",
        )
        user_msg = msg if msg.startswith(safe_prefixes) else (
            "Indexing failed. Check that the PDF has readable text and is not password-protected."
        )
        log.warning("PDF indexing rejected (%s)", type(error).__name__)
        return {"filename": name, "status": "failed", "message": user_msg}
    except Exception as error:
        if not service._is_file_indexed(digest):
            path.unlink(missing_ok=True)
        log.warning("PDF indexing failed (%s)", type(error).__name__)
        return {
            "filename": name,
            "status": "failed",
            "message": "Indexing failed. Check that the PDF has readable text and is not password-protected.",
        }


def process_pdf(raw_name: str | None, data: bytes):
    name = validate_filename(raw_name)
    if not name:
        display_name = Path((raw_name or "").replace("\\", "/")).name
        return {"filename": display_name, "status": "failed", "message": "Choose a PDF with a valid filename."}
    size_error = _validate_pdf_bytes(data)
    if size_error:
        return {"filename": name, "status": "failed", "message": size_error}
    has_js = _has_pdf_javascript(data)
    if has_js and os.getenv("DOCUMIND_BLOCK_PDF_JS", "false").lower() == "true":
        return {
            "filename": name,
            "status": "failed",
            "message": "PDFs containing embedded JavaScript are blocked by policy.",
        }

    with store_lock:
        service = services.documents
        digest = hashlib.sha256(data).hexdigest()
        if service._is_file_indexed(digest):
            return {"filename": name, "status": "duplicate", "message": "This PDF is already indexed."}
        return _run_index(service, name, data, digest, has_js)


@app.post("/api/documents/upload", dependencies=[Depends(require_access)])
async def upload(files: Annotated[list[UploadFile], File(...)]):
    if not 1 <= len(files) <= MAX_FILES:
        raise HTTPException(422, "Select between 1 and 10 PDF files.")
    results = []
    for file in files:
        try:
            results.append(await run_in_threadpool(process_pdf, file.filename, await file.read(MAX_PDF + 1)))
        finally:
            await file.close()
    return {"results": results}


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=8000)
    top_k: int = Field(default=5, ge=1, le=20)
    document_id: str | None = Field(default=None, max_length=64)


@app.post("/api/chat", dependencies=[Depends(require_access)])
def chat(payload: ChatRequest, request: Request):
    if not payload.question.strip():
        raise HTTPException(422, "Enter a question first.")

    # Hold store_lock ONLY to snapshot metadata; NEVER hold it during slow external LLM calls!
    with store_lock:
        rows = indexed()
        if not rows:
            raise HTTPException(409, "Upload and index a PDF before asking a question.")
        row = rows.get(payload.document_id) if payload.document_id else None
        if payload.document_id and not row:
            raise HTTPException(404, "The selected document is no longer indexed.")
        source_filter = row["source"] if row else None
        rag_service = services.rag

    if not _chat_semaphore.acquire(timeout=2.0):
        raise HTTPException(429, "Chat service is busy. Please try again shortly.", headers={"Retry-After": "2"})
    try:
        return rag_service.ask_question(
            question=payload.question,
            top_k=payload.top_k,
            score_threshold=SCORE_THRESHOLD,
            source_filter=source_filter,
        )
    except Exception as error:
        log.warning(json.dumps({
            "event": "answer_generation_failed",
            "request_id": request.state.request_id,
            "error_type": type(error).__name__,
        }))
        raise HTTPException(503, "Answer generation is unavailable. Check the Gemini configuration and try again.") from None
    finally:
        _chat_semaphore.release()
