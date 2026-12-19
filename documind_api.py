"""FastAPI adapter placed alongside the existing Streamlit app."""
import hashlib
import logging
import os
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from threading import RLock

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

MAX_PDF = 25 * 1024 * 1024
MAX_FILES = 10
log = logging.getLogger(__name__)
lock = RLock()
default_origins = (
    "http://localhost:8443,http://localhost:5173,"
    "http://127.0.0.1:8443,http://127.0.0.1:5173"
)
allowed_origins = [
    origin.strip()
    for origin in os.getenv("DOCUMIND_ORIGINS", default_origins).split(",")
    if origin.strip()
]
app = FastAPI(title="DocuMind API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_methods=["GET", "HEAD", "POST"],
    allow_headers=["Content-Type", "Range"],
    expose_headers=["Accept-Ranges", "Content-Range", "Content-Length", "Content-Disposition"],
    allow_credentials=True,
)


@app.exception_handler(Exception)
async def unexpected_error(_request, error):
    log.error("DocuMind operation failed (%s)", type(error).__name__)
    return JSONResponse({"detail": "The document service could not complete this request."}, status_code=500)


def document_id(source):
    return hashlib.sha256(source.encode()).hexdigest()


class Services:
    @cached_property
    def documents(self):
        from config import UPLOAD_DIRECTORY, VECTORSTORE_DIRECTORY
        from services.document_service import DocumentService
        return DocumentService(upload_directory=UPLOAD_DIRECTORY, vectorstore_directory=VECTORSTORE_DIRECTORY)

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
        row = groups.setdefault(key, {
            "id": key, "filename": Path(source).name, "source": source, "chunks": 0,
            "pages": metadata.get("total_pages"), "hash": metadata.get("file_hash"),
        })
        row["chunks"] += 1
    return groups


def original(row):
    root = services.documents.upload_directory.resolve()
    path = root / Path(row["source"]).name
    if path.is_symlink() or not path.is_file():
        return None
    if row["hash"]:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != row["hash"]:
                return None
    elif Path(row["source"]).resolve() != path:
        return None
    return path


@app.get("/api/health")
def health():
    return {"status": "online"}


@app.get("/api/documents")
def documents():
    with lock:
        result = []
        for row in indexed().values():
            path = original(row)
            result.append({**{k: row[k] for k in ("id", "filename", "pages", "chunks")},
                           "file_available": path is not None, "bytes": path.stat().st_size if path else None})
        return sorted(result, key=lambda row: row["filename"].casefold())


@app.get("/api/knowledge-base/stats")
def stats():
    with lock:
        service = services.documents
        return {"documents": len(indexed()), "chunks": service.vector_store.collection.count(),
                "embedding_model": service.embedding_manager.model_name}


@app.api_route("/api/documents/{key}/file", methods=["GET", "HEAD"])
def pdf_file(key: str, download: bool = False):
    with lock:
        row = indexed().get(key)
        path = original(row) if row else None
        if not path:
            raise HTTPException(404, "The original PDF is unavailable.")
        return FileResponse(path, media_type="application/pdf", filename=path.name,
                            content_disposition_type="attachment" if download else "inline",
                            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@dataclass
class UploadedPDF:
    name: str
    data: bytes

    def getvalue(self):
        return self.data


def process_pdf(name, data):
    result = {"filename": name}
    if not name.lower().endswith(".pdf") or len(name) > 200 or any(ord(c) < 32 for c in name):
        return {**result, "status": "failed", "message": "Choose a PDF with a valid filename."}
    if not data or len(data) > MAX_PDF or b"%PDF-" not in data[:1024]:
        return {**result, "status": "failed", "message": "The file must be a readable PDF under 25 MiB."}
    with lock:
        service = services.documents
        digest = hashlib.sha256(data).hexdigest()
        if service._is_file_indexed(digest):
            return {**result, "status": "duplicate", "message": "This PDF is already indexed."}
        path = service.upload_directory / name
        if path.exists() or path.is_symlink() or any(row["filename"] == name for row in indexed().values()):
            return {**result, "status": "failed", "message": "This filename is already in use. Rename your PDF and try again."}
        try:
            info = service.process_uploaded_file(UploadedPDF(name, data))
            return {k: info[k] for k in ("status", "filename", "pages", "chunks", "embeddings", "message") if k in info}
        except Exception as error:
            if not service._is_file_indexed(digest):
                path.unlink(missing_ok=True)
            log.warning("PDF indexing failed (%s)", type(error).__name__)
            message = "Indexing failed. Check that the PDF has readable text and is not password-protected."
            return {**result, "status": "failed", "message": message}


@app.post("/api/documents/upload")
async def upload(files: list[UploadFile] = File(...)):
    if not 1 <= len(files) <= MAX_FILES:
        raise HTTPException(422, "Select between 1 and 10 PDF files.")
    results = []
    for file in files:
        name = Path((file.filename or "").replace("\\", "/")).name
        try:
            results.append(await run_in_threadpool(process_pdf, name, await file.read(MAX_PDF + 1)))
        finally:
            await file.close()
    return {"results": results}


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=8000)
    top_k: int = Field(default=5, ge=1, le=20)
    document_id: str | None = Field(default=None, max_length=64)


@app.post("/api/chat")
def chat(request: ChatRequest):
    if not request.question.strip():
        raise HTTPException(422, "Enter a question first.")
    with lock:
        rows = indexed()
        if not rows:
            raise HTTPException(409, "Upload and index a PDF before asking a question.")
        row = rows.get(request.document_id) if request.document_id else None
        if request.document_id and not row:
            raise HTTPException(404, "The selected document is no longer indexed.")
        try:
            return services.rag.ask_question(question=request.question, top_k=request.top_k,
                                             score_threshold=0.35, source_filter=row["source"] if row else None)
        except Exception as error:
            log.warning("Answer generation failed (%s)", type(error).__name__)
            raise HTTPException(503, "Answer generation is unavailable. Check the Gemini configuration and try again.") from None
