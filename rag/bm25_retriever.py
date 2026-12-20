import re
import threading
import unicodedata

import numpy as np
from rank_bm25 import BM25Okapi

# Unicode-aware segments:
# - CJK / Japanese Hiragana, Katakana, Kanji
# - Indic scripts including combining vowel marks (Devanagari/Hindi, Bengali)
# - General Unicode word tokens (Latin w/ diacritics, Cyrillic, Greek, Arabic, digits, underscore)
_CJK_RUN_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]+")
_WORD_RE = re.compile(r"(?:[\w\u0900-\u097f\u0980-\u09ff]+)", re.UNICODE)

# Lightweight English stopword set for query-side informativeness / noise control
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does",
        "for", "from", "had", "has", "have", "how", "in", "is", "it", "its",
        "of", "on", "or", "that", "the", "their", "them", "there", "these",
        "this", "to", "was", "were", "what", "when", "where", "which", "who",
        "whom", "why", "will", "with", "would", "could", "should", "can", "me",
        "my", "tell", "list", "give", "show", "about", "into", "over", "after",
    }
)


def _fold_ascii(token: str) -> str:
    """Fold Latin diacritics to ASCII equivalents (e.g., résumé -> resume, ß -> ss)."""
    replaced = token.replace("ß", "ss").replace("ø", "o").replace("ł", "l")
    decomposed = unicodedata.normalize("NFKD", replaced)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def tokenize_multilingual(text: str) -> list[str]:
    """Unicode-aware tokenizer covering accented Latin, Hindi, Bengali, and CJK/Japanese."""
    if not isinstance(text, str):
        return []
    normalized = unicodedata.normalize("NFKC", text).lower()
    tokens: list[str] = []

    # CJK / Japanese: emit character bigrams (and unigram for single-char runs)
    for match in _CJK_RUN_RE.finditer(normalized):
        run = match.group(0)
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))

    # Strip CJK runs before extracting space/script words
    remainder = _CJK_RUN_RE.sub(" ", normalized)
    for raw in _WORD_RE.findall(remainder):
        if not raw or raw == "_":
            continue
        tokens.append(raw)
        folded = _fold_ascii(raw)
        if folded and folded != raw and folded.isascii():
            tokens.append(folded)
    return tokens


def extract_query_terms(query: str) -> tuple[list[str], list[str]]:
    """Return `(all_tokens, informative_non_stopword_tokens)`."""
    tokens = tokenize_multilingual(query)
    informative = [t for t in tokens if t not in _STOPWORDS]
    return tokens, informative


class BM25Retriever:
    """Cached multilingual BM25 keyword retriever backed by ChromaDB."""

    def __init__(self, vector_store):
        if vector_store is None:
            raise ValueError("Vector store cannot be None.")
        self.vector_store = vector_store
        self._cache_lock = threading.Lock()
        self._cache: dict[str | None, tuple[int, int, list[str], list[str], list[dict], list[list[str]], BM25Okapi | None]] = {}
        print("BM25 Retriever Initialized.")

    @staticmethod
    def _tokenize(text):
        return tokenize_multilingual(text)

    def invalidate_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()

    def _load_documents(self, document_filter=None):
        collection_count = self.vector_store.get_collection_count()
        if collection_count == 0:
            return {"ids": [], "documents": [], "metadatas": []}

        get_arguments = {"include": ["documents", "metadatas"]}
        if document_filter:
            get_arguments["where"] = {"source": document_filter}

        try:
            results = self.vector_store.collection.get(**get_arguments)
        except Exception as error:
            raise RuntimeError(f"Failed to load documents for BM25 retrieval: {error}") from error

        return {
            "ids": results.get("ids") or [],
            "documents": results.get("documents") or [],
            "metadatas": results.get("metadatas") or [],
        }

    def _get_index(self, document_filter=None):
        version = getattr(self.vector_store, "version", -1)
        count = self.vector_store.get_collection_count()
        if count == 0:
            return [], [], [], [], None

        with self._cache_lock:
            cached = self._cache.get(document_filter)
            if cached and cached[0] == version and cached[1] == count:
                return cached[2], cached[3], cached[4], cached[5], cached[6]

        stored = self._load_documents(document_filter=document_filter)
        ids = stored["ids"]
        documents = stored["documents"]
        metadatas = stored["metadatas"]
        tokenized = [self._tokenize(doc) for doc in documents]
        bm25 = BM25Okapi(tokenized) if documents and any(tokenized) else None

        with self._cache_lock:
            self._cache[document_filter] = (version, count, ids, documents, metadatas, tokenized, bm25)
        return ids, documents, metadatas, tokenized, bm25

    def _score_corpus(self, bm25, tokenized_corpus, query_tokens):
        scores = np.array(bm25.get_scores(query_tokens), dtype=np.float64)
        if np.any(scores > 0):
            return scores

        # Single-chunk or high-DF fallback where BM25Okapi IDF collapses <= 0
        q_set = set(query_tokens)
        fallback = np.zeros(len(tokenized_corpus), dtype=np.float64)
        for idx, doc_tokens in enumerate(tokenized_corpus):
            if not doc_tokens:
                continue
            overlap = sum(1 for t in doc_tokens if t in q_set)
            if overlap > 0:
                fallback[idx] = overlap / len(doc_tokens)
        return fallback

    def retrieve(self, query, top_k=5, document_filter=None):
        if not isinstance(query, str):
            raise TypeError("Query must be a string.")
        query = query.strip()
        if not query:
            raise ValueError("Query cannot be empty.")
        if top_k <= 0:
            raise ValueError("top_k must be greater than 0.")

        ids, documents, metadatas, tokenized_corpus, bm25 = self._get_index(document_filter)
        if not documents or bm25 is None:
            return []

        all_tokens, informative = extract_query_terms(query)
        query_tokens = informative if informative else all_tokens
        if not query_tokens:
            return []

        scores = self._score_corpus(bm25, tokenized_corpus, query_tokens)
        ranked_indices = np.argsort(scores)[::-1]

        retrieved_documents = []
        for index in ranked_indices:
            score = float(scores[index])
            if score <= 0:
                continue
            retrieved_documents.append(
                {
                    "id": ids[index],
                    "document": documents[index],
                    "metadata": metadatas[index] or {},
                    "bm25_score": score,
                    "rank": len(retrieved_documents) + 1,
                }
            )
            if len(retrieved_documents) >= top_k:
                break
        return retrieved_documents
