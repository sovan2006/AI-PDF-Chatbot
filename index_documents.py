import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from config import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    COLLECTION_NAME,
    UPLOAD_DIRECTORY,
    VECTORSTORE_DIRECTORY,
)
from rag.document_loader import load_all_pdfs
from rag.embedding_manager import EmbeddingManager
from rag.text_cleaner import clean_documents
from rag.text_splitter import split_documents
from rag.vector_store import VectorStoreManager


def _sha256_file(path: str) -> str:
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _attach_file_metadata(documents):
    hashes: dict[str, str] = {}
    page_counts: dict[str, int] = {}
    for doc in documents:
        src = doc.metadata.get("source")
        if not src:
            continue
        page_counts[src] = page_counts.get(src, 0) + 1
        if src not in hashes and os.path.isfile(src):
            hashes[src] = _sha256_file(src)
    for doc in documents:
        src = doc.metadata.get("source")
        if src in hashes:
            doc.metadata["file_hash"] = hashes[src]
        if src in page_counts:
            doc.metadata["total_pages"] = page_counts[src]


def _swap_vectorstore(target: Path, chunks, embeddings) -> int:
    """Build ChromaDB in a sibling staging dir and swap atomically with rollback."""
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}_staging_", dir=str(target.parent)))
    backup = target.parent / f".{target.name}_backup_{os.getpid()}"
    try:
        vector_store = VectorStoreManager(persist_directory=str(staging), collection_name=COLLECTION_NAME)
        vector_store.add_documents(documents=chunks, embeddings=embeddings)
        indexed_count = vector_store.collection.count()
        del vector_store

        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        moved_old = False
        try:
            if target.exists():
                os.replace(target, backup)
                moved_old = True
            os.replace(staging, target)
        except Exception:
            if moved_old and backup.exists() and not target.exists():
                os.replace(backup, target)
            raise
        if moved_old and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        return indexed_count
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def index_documents():
    print("=" * 80)
    print("DOCUMENT INDEXING PIPELINE")
    print("=" * 80)
    print(f"\nUpload Directory: {UPLOAD_DIRECTORY}")
    print(f"Vector Store Directory: {VECTORSTORE_DIRECTORY}")

    if not os.path.exists(UPLOAD_DIRECTORY):
        raise FileNotFoundError(f"Upload directory does not exist: {UPLOAD_DIRECTORY}")

    pdf_files = [f for f in sorted(os.listdir(UPLOAD_DIRECTORY)) if f.lower().endswith(".pdf")]
    print(f"\nPDF Files Found: {len(pdf_files)}")
    if not pdf_files:
        print("\nNo PDF files found.")
        return

    documents = load_all_pdfs(UPLOAD_DIRECTORY)
    if not documents:
        print("\nNo PDF pages were loaded.")
        return

    _attach_file_metadata(documents)
    cleaned_documents = clean_documents(documents)
    if not cleaned_documents:
        print("\nNo documents remained after cleaning.")
        return

    chunks = split_documents(cleaned_documents, chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
    if not chunks:
        print("\nNo chunks were generated.")
        return

    embedding_manager = EmbeddingManager()
    embeddings = embedding_manager.generate_embeddings([d.page_content for d in chunks])
    indexed_count = _swap_vectorstore(Path(VECTORSTORE_DIRECTORY).resolve(), chunks, embeddings)
    print(f"\nIndexed {len(pdf_files)} PDF(s), {indexed_count} chunks.")


if __name__ == "__main__":
    index_documents()
