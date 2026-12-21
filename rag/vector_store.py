import hashlib
import logging
import os
import threading

import chromadb

log = logging.getLogger(__name__)


class VectorStoreManager:
    def __init__(
        self,
        persist_directory="vectorstore",
        collection_name="pdf_documents",
    ):
        self.persist_directory = os.path.abspath(persist_directory)
        self.collection_name = collection_name
        self.client = None
        self.collection = None
        self._lock = threading.RLock()
        self._version = 0
        self._initialize_store()

    @property
    def version(self) -> int:
        """Monotonic mutation version for safe read-side cache invalidation."""
        return self._version

    def _initialize_store(self):
        os.makedirs(self.persist_directory, exist_ok=True)
        try:
            self.client = chromadb.PersistentClient(path=self.persist_directory)
            self.collection = self.client.get_or_create_collection(
                name=self.collection_name,
                metadata={
                    "description": "PDF documents for AI Knowledge Assistant",
                    "hnsw:space": "cosine",
                },
            )
        except Exception as error:
            raise RuntimeError(f"Failed to initialize vector store: {error}") from error

        meta = self.collection.metadata or {}
        space = meta.get("hnsw:space")
        if space != "cosine":
            log.warning(
                "Collection '%s' uses hnsw:space=%r instead of 'cosine'; "
                "dense similarity scores (1 - distance) may be miscalibrated.",
                self.collection_name,
                space,
            )

        print("Vector Store Directory:", self.persist_directory)
        print("Initialized Collection:", self.collection_name)
        print("Documents in Collection:", self.collection.count())

    def _create_chunk_id(self, document):
        metadata = document.metadata
        source = metadata.get("source", "unknown")
        page = metadata.get("page", 0)
        chunk_index = metadata.get("chunk_index", 0)
        unique_content = f"{source}|{page}|{chunk_index}|{document.page_content}"
        return f"chunk_{hashlib.sha256(unique_content.encode('utf-8')).hexdigest()}"

    def add_documents(self, documents, embeddings):
        if documents is None:
            raise ValueError("Documents cannot be None.")
        if embeddings is None:
            raise ValueError("Embeddings cannot be None.")
        if len(documents) == 0:
            raise ValueError("Documents cannot be empty.")
        if len(documents) != len(embeddings):
            raise ValueError("Number of documents and embeddings must be equal.")

        ids: list[str] = []
        metadatas: list[dict] = []
        document_contents: list[str] = []
        embedding_list: list[list[float]] = []

        for document, embedding in zip(documents, embeddings, strict=True):
            metadata = dict(document.metadata or {})
            if not metadata:
                raise ValueError(
                    "Each document must include non-empty metadata for ChromaDB."
                )
            ids.append(self._create_chunk_id(document))
            metadatas.append(metadata)
            document_contents.append(document.page_content)
            if hasattr(embedding, "tolist"):
                embedding = embedding.tolist()
            embedding_list.append(embedding)

        with self._lock:
            max_batch = max(1, int(self.client.get_max_batch_size()))
            try:
                for start in range(0, len(ids), max_batch):
                    end = start + max_batch
                    self.collection.upsert(
                        ids=ids[start:end],
                        embeddings=embedding_list[start:end],
                        metadatas=metadatas[start:end],
                        documents=document_contents[start:end],
                    )
                self._version += 1
            except Exception as error:
                raise RuntimeError(f"Failed to store documents: {error}") from error

            total = self.collection.count()

        print(f"Stored {len(documents)} chunks.")
        print("Total Documents in Collection:", total)

    def delete_by_source(self, source: str) -> int:
        """Delete all chunks belonging to `source` and return removed chunk count."""
        if not source or not isinstance(source, str):
            raise ValueError("source must be a non-empty string.")
        with self._lock:
            existing = self.collection.get(where={"source": source}, include=[])
            ids = existing.get("ids") or []
            if not ids:
                return 0
            self.collection.delete(ids=ids)
            self._version += 1
            return len(ids)

    def search(self, query_embedding, top_k=5, source_filter=None):
        """Search ChromaDB using query embedding with optional source filter."""
        if query_embedding is None:
            raise ValueError("Query embedding cannot be None.")
        if top_k <= 0:
            raise ValueError("top_k must be greater than 0.")

        with self._lock:
            collection_count = self.collection.count()
            if collection_count == 0:
                return []

            if hasattr(query_embedding, "tolist"):
                query_embedding = query_embedding.tolist()

            query_parameters = {
                "query_embeddings": [query_embedding],
                "n_results": min(top_k, collection_count),
                "include": ["documents", "metadatas", "distances"],
            }
            if source_filter:
                query_parameters["where"] = {"source": source_filter}

            try:
                results = self.collection.query(**query_parameters)
            except Exception as error:
                raise RuntimeError(f"Vector search failed: {error}") from error

        ids = results.get("ids", [[]])[0]
        documents = results.get("documents", [[]])[0]
        metadatas = results.get("metadatas", [[]])[0]
        distances = results.get("distances", [[]])[0]

        search_results = []
        for rank, (doc_id, document, metadata, distance) in enumerate(
            zip(ids, documents, metadatas, distances, strict=True),
            start=1,
        ):
            dist_val = float(distance)
            search_results.append(
                {
                    "id": doc_id,
                    "document": document,
                    "metadata": metadata or {},
                    "distance": dist_val,
                    "similarity_score": 1.0 - dist_val,
                    "rank": rank,
                }
            )
        return search_results

    def get_document_sources(self):
        """Return unique sorted document source paths stored in ChromaDB."""
        try:
            with self._lock:
                results = self.collection.get(include=["metadatas"])
            metadatas = results.get("metadatas") or []
            return sorted(
                {m.get("source") for m in metadatas if m and m.get("source")}
            )
        except Exception as error:
            raise RuntimeError(f"Failed to retrieve document sources: {error}") from error

    def get_document_options(self):
        """Return `{display_label: source_path}` disambiguating basename collisions."""
        sources = self.get_document_sources()
        counts: dict[str, int] = {}
        for source in sources:
            name = os.path.basename(source)
            counts[name] = counts.get(name, 0) + 1

        document_options: dict[str, str] = {}
        for source in sources:
            name = os.path.basename(source)
            if counts[name] > 1:
                short_id = hashlib.sha256(source.encode("utf-8")).hexdigest()[:6]
                label = f"{name} ({short_id})"
            else:
                label = name
            document_options[label] = source
        return document_options

    def get_collection_count(self):
        with self._lock:
            return self.collection.count()
