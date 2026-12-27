from typing import Literal

from pydantic import Field
from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
)

from app.core.config import BACKEND_DIR

MAX_QUERY_CHARACTERS = 4000
MAX_TOP_K = 20
MAX_DOCUMENT_FILTERS = 50


class RetrievalSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DOCUMIND_RETRIEVAL_",
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    enabled: bool = False

    sparse_match_mode: Literal["strict", "filtered_or"] = "strict"

    default_top_k: int = Field(
        default=5,
        ge=1,
        le=MAX_TOP_K,
    )

    dense_candidates: int = Field(
        default=50,
        ge=MAX_TOP_K,
        le=200,
    )

    sparse_candidates: int = Field(
        default=50,
        ge=MAX_TOP_K,
        le=200,
    )

    rrf_k: int = Field(
        default=60,
        ge=1,
        le=1000,
    )

    max_context_tokens: int = Field(
        default=2048,
        ge=256,
        le=8192,
    )
