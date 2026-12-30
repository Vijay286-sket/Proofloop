"""Pydantic request and response schemas for Agent Registry and AgentVersion."""

import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.agents.contracts import AdapterType

_SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class AgentCreateRequest(BaseModel):
    """Payload to register a logical AI agent."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=2, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    domain: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        """Ensure slug is lowercase alphanumeric with hyphens."""
        cleaned = value.strip().lower()
        if not _SLUG_PATTERN.match(cleaned):
            raise ValueError("Slug must contain only lowercase letters, digits, and hyphens.")
        return cleaned

    @field_validator("name", "domain")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        """Strip whitespace and reject blank strings."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class AgentUpdateRequest(BaseModel):
    """Payload to update mutable agent metadata (slug is immutable)."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    domain: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    is_active: bool | None = None

    @field_validator("name", "domain")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        """Strip whitespace and reject blank strings when provided."""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class AgentResponse(BaseModel):
    """Logical agent response schema."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    domain: str
    description: str | None
    is_active: bool
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class AgentVersionCreateRequest(BaseModel):
    """Payload to register an immutable agent version with honest optional provenance."""

    model_config = ConfigDict(extra="forbid")

    version_label: str = Field(min_length=1, max_length=64)
    adapter_type: AdapterType
    # A Python module:name, or a URL for "http". Not used for "sdk" and "trace".
    entrypoint: str = Field(default="", max_length=255)

    model_provider: str | None = Field(default=None, max_length=64)
    model_name: str | None = Field(default=None, max_length=128)
    source_revision: str | None = Field(default=None, max_length=128)
    artifact_digest: str | None = Field(default=None, max_length=128)
    prompt_hash: str | None = Field(default=None, max_length=128)
    config_snapshot: dict[str, Any] = Field(default_factory=dict)

    @field_validator("version_label")
    @classmethod
    def strip_required(cls, value: str) -> str:
        """Strip whitespace and reject blank strings."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    @model_validator(mode="after")
    def check_entrypoint(self) -> "AgentVersionCreateRequest":
        """Require an entrypoint only where ProofLoop has to find the agent."""
        self.entrypoint = self.entrypoint.strip()
        if self.adapter_type in ("sdk", "trace"):
            self.entrypoint = self.entrypoint or self.adapter_type
        elif len(self.entrypoint) < 3:
            raise ValueError("This connection type needs an entrypoint.")
        return self

    @field_validator(
        "model_provider",
        "model_name",
        "source_revision",
        "artifact_digest",
        "prompt_hash",
    )
    @classmethod
    def empty_optional_to_none(cls, value: str | None) -> str | None:
        """Preserve absent provenance honestly as None."""
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class AgentVersionResponse(BaseModel):
    """Immutable agent version response schema."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_id: uuid.UUID
    version_label: str
    adapter_type: str
    entrypoint: str
    model_provider: str | None
    model_name: str | None
    source_revision: str | None
    artifact_digest: str | None
    prompt_hash: str | None
    config_snapshot: dict[str, Any]
    created_by: uuid.UUID
    created_at: datetime
