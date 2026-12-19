"""Pydantic request and response schemas for authentication and user RBAC."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

UserRole = Literal["admin", "engineer", "stakeholder", "viewer"]


def _normalize_email(value: str) -> str:
    return value.strip().lower()


def _validate_password_strength(value: str) -> str:
    if not value.strip():
        raise ValueError("Password must not be blank.")
    return value


class RegisterRequest(BaseModel):
    """Public registration payload (role is never accepted from caller)."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email", mode="after")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        """Normalize email to lowercase without surrounding whitespace."""
        return _normalize_email(str(value))

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str) -> str:
        """Strip whitespace and reject blank full names."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Full name must not be blank.")
        return cleaned

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        """Validate non-blank password."""
        return _validate_password_strength(value)


class LoginRequest(BaseModel):
    """JSON login payload."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email", mode="after")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        """Normalize email to lowercase without surrounding whitespace."""
        return _normalize_email(str(value))


class TokenResponse(BaseModel):
    """JWT access-token response."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class UserResponse(BaseModel):
    """Safe user representation (never exposes password hashes)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    is_active: bool
    created_at: datetime


class RoleUpdateRequest(BaseModel):
    """Admin-only user role update payload."""

    model_config = ConfigDict(extra="forbid")

    role: UserRole


class StatusUpdateRequest(BaseModel):
    """Admin-only user activation/deactivation payload."""

    model_config = ConfigDict(extra="forbid")

    is_active: bool
