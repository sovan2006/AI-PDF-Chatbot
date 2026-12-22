from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.config import BACKEND_DIR


class AuthSettings(BaseSettings):
    auth_issuer: str = Field(min_length=1, max_length=512)
    auth_audience: str = Field(min_length=1, max_length=512)
    auth_client_id: str = Field(min_length=1, max_length=255)
    auth_jwks_url: str = Field(min_length=1, max_length=2048)

    auth_clock_skew_seconds: int = Field(
        default=30,
        ge=0,
        le=60,
    )

    @field_validator("auth_issuer", "auth_jwks_url")
    @classmethod
    def validate_https_url(cls, value: str) -> str:
        parsed = urlsplit(value)

        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or parsed.query
        ):
            raise ValueError("A trusted HTTPS URL is required.")

        return value

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_prefix="DOCUMIND_",
        env_file_encoding="utf-8",
        extra="ignore",
    )
