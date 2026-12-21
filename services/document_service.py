import hashlib
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from config import CHUNK_OVERLAP, CHUNK_SIZE, COLLECTION_NAME
from rag.document_loader import load_pdf_file
from rag.embedding_manager import EmbeddingManager
from rag.text_cleaner import clean_documents
from rag.text_splitter import split_documents
from rag.vector_store import VectorStoreManager
from services.filename import validate_filename

MAX_PDF_BYTES = 25 * 1024 * 1024
log = logging.getLogger(__name__)


class DocumentService:
    """
    Handles PDF validation, deduplication, atomic persistence, and indexing.

    Safe Pipeline:
        Validate in-memory -> SHA-256 -> Duplicate & Collision check
        -> Stage temp file -> Load -> Clean -> Chunk -> Embed
        -> Upsert ChromaDB -> Atomic promote to final path (rollback on error)
    """

    def __init__(
        self,
        upload_directory: str,
        vectorstore_directory: str,
        collection_name: str = COLLECTION_NAME,
        chunk_size: int = CHUNK_SIZE,
        chunk_overlap: int = CHUNK_OVERLAP,
    ):
        self.upload_directory = Path(upload_directory).resolve()
        self.vectorstore_directory = Path(vectorstore_directory).resolve()
        self.collection_name = collection_name
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self._write_lock = threading.RLock()

        self.upload_directory.mkdir(parents=True, exist_ok=True)
        self.vectorstore_directory.mkdir(parents=True, exist_ok=True)
        self._cleanup_stale_staging()

        self.embedding_manager = EmbeddingManager()
        self.vector_store = VectorStoreManager(
            persist_directory=str(self.vectorstore_directory),
            collection_name=self.collection_name,
        )
        print("Document Service Initialized.")

    def _cleanup_stale_staging(self) -> None:
        """Remove leftover `.staging_*.pdf` files from interrupted prior runs."""
        for leftover in self.upload_directory.glob(".staging_*.pdf"):
            try:
                if leftover.is_file() or leftover.is_symlink():
                    leftover.unlink(missing_ok=True)
            except OSError as error:
                log.warning("Could not remove stale staging file (%s)", type(error).__name__)

    @staticmethod
    def _calculate_file_hash(file_bytes: bytes) -> str:
        return hashlib.sha256(file_bytes).hexdigest()

    def _is_file_indexed(self, file_hash: str) -> bool:
        result = self.vector_store.collection.get(
            where={"file_hash": file_hash},
            limit=1,
            include=[],
        )
        return bool(result and result.get("ids"))

    def _filename_in_index(self, filename: str) -> bool:
        existing = self.vector_store.collection.get(include=["metadatas"])
        for meta in existing.get("metadatas") or []:
            if not meta:
                continue
            src = meta.get("source")
            if src and Path(src).name == filename:
                return True
        return False

    def _validate_upload(self, uploaded_file: Any) -> tuple[str, bytes, str]:
        if uploaded_file is None:
            raise ValueError("Uploaded file cannot be None.")
        raw_name = getattr(uploaded_file, "name", None)
        filename = validate_filename(raw_name)
        if not filename:
            raise ValueError(
                "Invalid PDF filename. Only valid .pdf filenames without control or unsafe characters are supported."
            )
        target_parent = (self.upload_directory / filename).parent.resolve()
        if target_parent != self.upload_directory:
            raise ValueError("Invalid PDF filename path.")
        file_bytes = uploaded_file.getvalue()
        if not file_bytes:
            raise ValueError("Uploaded PDF is empty.")
        if len(file_bytes) > MAX_PDF_BYTES:
            raise ValueError("Uploaded PDF exceeds the 25 MiB limit.")
        if b"%PDF-" not in file_bytes[:1024]:
            raise ValueError("File does not appear to be a valid PDF.")
        file_hash = self._calculate_file_hash(file_bytes)
        return filename, file_bytes, file_hash

    def save_uploaded_file(self, uploaded_file: Any) -> tuple[Path, str]:
        """Validate and save a PDF safely without overwriting existing files."""
        filename, file_bytes, file_hash = self._validate_upload(uploaded_file)
        file_path = self.upload_directory / filename
        if file_path.exists() or file_path.is_symlink():
            raise FileExistsError(
                f"Filename '{filename}' already exists. Rename the PDF and try again."
            )
        file_path.write_bytes(file_bytes)
        print(f"Saved PDF: {filename}")
        return file_path, file_hash

    def load_pdf(self, file_path: Path):
        documents = load_pdf_file(str(file_path))
        print(f"Loaded PDF: {file_path.name} ({len(documents)} pages)")
        return documents

    def process_uploaded_file(self, uploaded_file: Any) -> dict:
        filename, file_bytes, file_hash = self._validate_upload(uploaded_file)
        final_path = self.upload_directory / filename

        with self._write_lock:
            # 1. Duplicate check BEFORE any disk mutation
            if self._is_file_indexed(file_hash):
                return {
                    "status": "duplicate",
                    "filename": filename,
                    "message": "This PDF is already indexed.",
                    "indexed_documents": self.vector_store.get_collection_count(),
                }

            # 2. Collision check BEFORE writing to disk (prevents silent overwrite)
            if final_path.exists() or final_path.is_symlink() or self._filename_in_index(filename):
                raise FileExistsError(
                    "This filename is already in use. Rename your PDF and try again."
                )

            # 3. Stage into a temp file inside upload_directory (same filesystem for atomic os.replace)
            temp_path: Path | None = None
            stored_in_db = False
            try:
                fd, raw_tmp = tempfile.mkstemp(prefix=".staging_", suffix=".pdf", dir=str(self.upload_directory))
                temp_path = Path(raw_tmp)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(file_bytes)
                    stream.flush()

                documents = self.load_pdf(temp_path)
                total_pages = len(documents)
                for document in documents:
                    document.metadata["source"] = str(final_path)
                    document.metadata["filename"] = filename
                    document.metadata["file_hash"] = file_hash
                    document.metadata["total_pages"] = total_pages

                cleaned_documents = clean_documents(documents)
                chunks = split_documents(
                    documents=cleaned_documents,
                    chunk_size=self.chunk_size,
                    chunk_overlap=self.chunk_overlap,
                )
                if not chunks:
                    raise ValueError("No document chunks were created.")

                embeddings = self.embedding_manager.generate_embeddings(
                    [chunk.page_content for chunk in chunks]
                )
                self.vector_store.add_documents(documents=chunks, embeddings=embeddings)
                stored_in_db = True

                # 4. Atomic promote once vectors are safely persisted
                os.replace(temp_path, final_path)
                temp_path = None

                result = {
                    "status": "indexed",
                    "filename": filename,
                    "file_hash": file_hash,
                    "pages": total_pages,
                    "cleaned_pages": len(cleaned_documents),
                    "chunks": len(chunks),
                    "embeddings": len(embeddings),
                    "indexed_documents": self.vector_store.get_collection_count(),
                }
                print("Document Processing Complete:", result)
                return result
            except Exception:
                # Roll back staged file AND any vectors written before failure
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)
                if stored_in_db:
                    try:
                        self.vector_store.delete_by_source(str(final_path))
                    except Exception as cleanup_error:
                        log.warning("Vector rollback failed (%s)", type(cleanup_error).__name__)
                raise
