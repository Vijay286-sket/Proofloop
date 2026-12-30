"""Schemas for environments (/api/v1/environments)."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EnvironmentCreateRequest(BaseModel):
    """Register a pretend world."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class EnvironmentVersionCreateRequest(BaseModel):
    """Record the current code of an environment. Tools and hash are read from the code."""

    model_config = ConfigDict(extra="forbid")

    entrypoint: str = Field(min_length=3, max_length=300)


class EnvironmentVersionResponse(BaseModel):
    """Immutable environment version."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    environment_id: uuid.UUID
    version_number: int
    entrypoint: str
    tools: list[dict[str, Any]]
    source_hash: str
    created_at: datetime


class EnvironmentResponse(BaseModel):
    """Environment with its versions."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    slug: str
    name: str
    description: str | None
    created_at: datetime
    versions: list[EnvironmentVersionResponse]


class PaginatedEnvironmentsResponse(BaseModel):
    """Paginated list of environments."""

    items: list[EnvironmentResponse]
    total: int
    limit: int
    offset: int
