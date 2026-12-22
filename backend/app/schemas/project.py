"""Schemas for projects, members and API keys."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import UserRole


class ProjectCreateRequest(BaseModel):
    """Create a project for a company or team."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name: str = Field(min_length=1, max_length=200)
    allow_local_code: bool = False


class ProjectResponse(BaseModel):
    """A project, with what the current user may do in it."""

    id: uuid.UUID
    slug: str
    name: str
    allow_local_code: bool
    role: UserRole


class MemberAddRequest(BaseModel):
    """Give somebody with an account access, or change their role."""

    model_config = ConfigDict(extra="forbid")

    # Only looked up, never written to, so any account that exists can be named.
    email: str = Field(min_length=3, max_length=320)
    role: UserRole


class MemberResponse(BaseModel):
    """Somebody who can open the project."""

    user_id: uuid.UUID
    email: str
    full_name: str
    role: UserRole


class ApiKeyCreateRequest(BaseModel):
    """Create a key for one of the company's systems."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)


class ApiKeyResponse(BaseModel):
    """A key, without the secret itself."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreatedResponse(ApiKeyResponse):
    """The only response that ever shows the whole key."""

    key: str
