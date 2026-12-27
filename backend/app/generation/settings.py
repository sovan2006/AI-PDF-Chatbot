from pydantic import Field
from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
)

from app.core.config import BACKEND_DIR


class GenerationSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DOCUMIND_GENERATION_",
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    enabled: bool = False

    multi_evidence: bool = False

    max_output_tokens: int = Field(
        default=1024,
        ge=64,
        le=4096,
    )

    max_prompt_bytes: int = Field(
        default=131072,
        ge=1024,
        le=262144,
    )

    max_response_bytes: int = Field(
        default=65536,
        ge=1024,
        le=131072,
    )

    timeout_seconds: float = Field(
        default=60,
        ge=1,
        le=120,
        allow_inf_nan=False,
    )
