from contextlib import suppress
from pathlib import Path


def _safe_round_score(value) -> float | None:
    if value is None:
        return None
    with suppress(TypeError, ValueError):
        return round(float(value), 4)
    return None


class ContextBuilder:
    """Builds bounded LLM context and normalized source metadata from retrieved chunks."""

    def __init__(self, max_context_length: int = 6000):
        if max_context_length <= 0:
            raise ValueError("max_context_length must be greater than 0.")
        self.max_context_length = max_context_length

    def _format_source(self, document: dict, fallback_rank: int) -> tuple[str, dict] | None:
        content = document.get("document", "")
        if not isinstance(content, str):
            return None
        content = content.strip()
        if not content:
            return None

        metadata = document.get("metadata", {}) or {}
        rank = document.get("rank", fallback_rank)
        source_name = Path(metadata.get("source", "Unknown")).name
        page = metadata.get("page")
        page_number = page + 1 if isinstance(page, int) else "Unknown"
        chunk_index = metadata.get("chunk_index", "Unknown")

        block = (
            f"[SOURCE {rank}]\n"
            f"File: {source_name}\n"
            f"Page: {page_number}\n"
            f"Chunk: {chunk_index}\n\n"
            f"{content}\n"
        )
        source_data = {
            "rank": rank,
            "file": source_name,
            "page": page_number,
            "chunk_index": chunk_index,
        }
        # Preserve None when a dense score was not computed (e.g., BM25-only hit).
        for key in ("similarity_score", "hybrid_score", "bm25_score"):
            rounded = _safe_round_score(document.get(key))
            if rounded is not None:
                source_data[key] = rounded
        return block, source_data

    def build_context(self, retrieved_documents):
        if retrieved_documents is None:
            raise ValueError("Retrieved documents cannot be None.")
        if not retrieved_documents:
            return {"context": "", "sources": []}

        context_blocks: list[str] = []
        sources: list[dict] = []
        current_length = 0

        for document in retrieved_documents:
            formatted = self._format_source(document, len(context_blocks) + 1)
            if formatted is None:
                continue
            block, source_data = formatted
            if current_length + len(block) > self.max_context_length:
                # Skip oversized chunk rather than dropping smaller subsequent chunks
                continue
            context_blocks.append(block)
            current_length += len(block)
            sources.append(source_data)

        context = "\n---\n\n".join(context_blocks)
        print("Context Sources:", len(context_blocks))
        print("Context Length:", len(context))
        return {"context": context, "sources": sources}
