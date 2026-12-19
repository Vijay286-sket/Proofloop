"""Application configuration loaded safely from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Typed application settings for the ProofLoop backend."""

    model_config = SettingsConfigDict(
        env_file=(str(_ROOT_ENV_FILE), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "ProofLoop"
    app_version: str = "0.1.0"
    app_env: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    # SecretStr prevents accidental exposure in logs or repr(); None/empty means unconfigured.
    database_url: SecretStr | None = None
    db_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)

    @field_validator("api_v1_prefix")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        """Ensure API prefix starts with '/' and has no trailing '/'."""
        cleaned = value.strip()
        if not cleaned.startswith("/"):
            cleaned = f"/{cleaned}"
        return cleaned.rstrip("/") or "/api/v1"

    @field_validator("database_url", mode="before")
    @classmethod
    def empty_database_url_to_none(cls, value: object) -> object:
        """Treat blank DATABASE_URL values as unconfigured (None)."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    def get_database_url(self) -> str | None:
        """Return the raw database URL string if configured, else None."""
        if self.database_url is None:
            return None
        raw = self.database_url.get_secret_value().strip()
        return raw or None


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
