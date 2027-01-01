from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
)

from app.core.config import BACKEND_DIR
from app.storage.base import DEFAULT_MAX_BYTES


class StorageSettings(BaseSettings):
    storage_backend: Literal["local", "s3"] = "local"

    storage_local_root: Path = Path("uploads/objects")

    storage_allow_local_in_production: bool = False

    storage_max_bytes: int = Field(
        default=DEFAULT_MAX_BYTES,
        gt=0,
        le=100 * 1024 * 1024,
    )

    storage_s3_bucket: str | None = None

    storage_s3_region: str = "us-east-1"

    storage_s3_endpoint_url: str | None = None

    storage_s3_addressing_style: Literal["auto", "path", "virtual"] = "auto"

    @model_validator(mode="after")
    def validate_s3_configuration(self) -> Self:
        if self.storage_backend != "s3":
            return self

        bucket = self.storage_s3_bucket

        if not bucket or not bucket.strip():
            raise ValueError("S3 storage requires a bucket name.")

        if bucket != bucket.strip():
            raise ValueError("S3 bucket must not contain surrounding whitespace.")

        if self.storage_s3_endpoint_url:
            endpoint = urlsplit(self.storage_s3_endpoint_url)

            if (
                endpoint.scheme != "https"
                or not endpoint.hostname
                or endpoint.username
                or endpoint.password
                or endpoint.query
                or endpoint.fragment
            ):
                raise ValueError("S3 endpoint must be a valid HTTPS URL.")

        return self

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_prefix="DOCUMIND_",
        env_file_encoding="utf-8",
        extra="ignore",
    )
