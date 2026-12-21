import os

# ============================================================
# BASE DIRECTORY
# ============================================================

BASE_DIRECTORY = os.path.dirname(os.path.abspath(__file__))

# ============================================================
# STORAGE DIRECTORIES (ENV-OVERRIDABLE)
# ============================================================

UPLOAD_DIRECTORY = os.getenv(
    "DOCUMIND_UPLOAD_DIR",
    os.path.join(BASE_DIRECTORY, "uploads"),
)

VECTORSTORE_DIRECTORY = os.getenv(
    "DOCUMIND_VECTORSTORE_DIR",
    os.path.join(BASE_DIRECTORY, "vectorstore"),
)

# ============================================================
# DOCUMENT CHUNKING CONFIGURATION (SINGLE SOURCE OF TRUTH)
# ============================================================

CHUNK_SIZE = int(os.getenv("DOCUMIND_CHUNK_SIZE", "1000"))
CHUNK_OVERLAP = int(os.getenv("DOCUMIND_CHUNK_OVERLAP", "200"))

# ============================================================
# EMBEDDING CONFIGURATION
# ============================================================

EMBEDDING_MODEL_NAME = os.getenv("DOCUMIND_EMBEDDING_MODEL", "all-MiniLM-L6-v2")

# ============================================================
# VECTOR STORE CONFIGURATION
# ============================================================

COLLECTION_NAME = os.getenv("DOCUMIND_COLLECTION_NAME", "pdf_documents")

# ============================================================
# RETRIEVAL CONFIGURATION (DEDUPLICATED)
# ============================================================

TOP_K = 5
HYBRID_CANDIDATE_K = 20
DENSE_WEIGHT = 0.7
BM25_WEIGHT = 0.3
RRF_K = 60
# Default preserved at 0.35 for API contract compatibility; empirical sweep
# recommends DOCUMIND_SCORE_THRESHOLD=0.25 (95.45% held-out Doc/Page R@5).
SCORE_THRESHOLD = float(os.getenv("DOCUMIND_SCORE_THRESHOLD", "0.35"))

# ============================================================
# CREATE REQUIRED DIRECTORIES
# ============================================================

os.makedirs(UPLOAD_DIRECTORY, exist_ok=True)
os.makedirs(VECTORSTORE_DIRECTORY, exist_ok=True)
