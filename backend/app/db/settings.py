from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.config import BACKEND_DIR


class DatabaseSettings(BaseSettings):
    database_url: SecretStr

    migration_database_url: SecretStr | None = None

    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout: int = 30
    pool_recycle: int = 1800

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_prefix="DOCUMIND_",
        env_file_encoding="utf-8",
        extra="ignore",
    )
