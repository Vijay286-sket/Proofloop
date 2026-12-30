"""Application configuration loaded safely from environment variables."""

import sys
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_ROOT_ENV_FILE = REPOSITORY_ROOT / ".env"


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

    jwt_secret_key: SecretStr | None = None
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=15, ge=1, le=60)

    # Trusted in-process agent execution settings (MVP; not a security sandbox)
    allowed_agent_entrypoint_prefixes: list[str] = Field(
        default_factory=lambda: ["proofloop_agents."]
    )
    default_agent_timeout_seconds: float = Field(default=10.0, gt=0.0, le=120.0)
    max_trace_payload_bytes: int = Field(default=32768, ge=1024, le=1048576)
    max_final_state_bytes: int = Field(default=262144, ge=1024, le=1048576)
    # Extra folders to import trusted agents from, relative to the repository root.
    agent_code_paths: list[str] = Field(default_factory=list)

    # Agents that run elsewhere. Listed hosts may use http and private addresses.
    allowed_remote_agent_hosts: list[str] = Field(default_factory=list)
    max_remote_agent_turns: int = Field(default=30, ge=1, le=200)

    # Optional model, through any OpenAI-compatible service. Off until all three are set.
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    embedding_model: str | None = None

    @field_validator("api_v1_prefix")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        """Ensure API prefix starts with '/' and has no trailing '/'."""
        cleaned = value.strip()
        if not cleaned.startswith("/"):
            cleaned = f"/{cleaned}"
        return cleaned.rstrip("/") or "/api/v1"

    @field_validator("database_url", "jwt_secret_key", mode="before")
    @classmethod
    def empty_secret_to_none(cls, value: object) -> object:
        """Treat blank secret strings as unconfigured (None)."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("jwt_secret_key")
    @classmethod
    def validate_jwt_secret_length(cls, value: SecretStr | None) -> SecretStr | None:
        """Reject short JWT secrets when configured."""
        if value is not None and len(value.get_secret_value().strip()) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters long.")
        return value

    def get_database_url(self) -> str | None:
        """Return the raw database URL string if configured, else None."""
        if self.database_url is None:
            return None
        raw = self.database_url.get_secret_value().strip()
        return raw or None

    def get_jwt_secret_key(self) -> str | None:
        """Return the raw JWT signing secret if configured, else None."""
        if self.jwt_secret_key is None:
            return None
        raw = self.jwt_secret_key.get_secret_value().strip()
        return raw or None


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()


def enable_agent_code_paths(settings: Settings) -> None:
    """Make agents outside the backend importable. Backend modules keep priority."""
    for path in settings.agent_code_paths:
        resolved = str((REPOSITORY_ROOT / path).resolve())
        if resolved not in sys.path:
            sys.path.append(resolved)
