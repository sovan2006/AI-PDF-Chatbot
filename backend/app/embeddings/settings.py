from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
)

from app.core.config import BACKEND_DIR


class EmbeddingSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DOCUMIND_EMBEDDING_",
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    enabled: bool = False

    device: Literal["cpu"] = "cpu"

    batch_size: int = Field(
        default=4,
        ge=1,
        le=16,
    )

    cpu_threads: int = Field(
        default=4,
        ge=1,
        le=8,
    )

    cache_dir: Path = Field(
        default_factory=lambda: Path.home() / ".cache" / "documind" / "huggingface"
    )

    max_batch_tokens: int = Field(
        default=2048,
        ge=512,
        le=8192,
    )

    max_segments_per_chunk: int = Field(
        default=128,
        ge=1,
        le=512,
    )
