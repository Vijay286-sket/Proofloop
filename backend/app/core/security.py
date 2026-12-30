"""Argon2id password hashing and PyJWT access-token utilities."""

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import status
from jwt import InvalidTokenError

from app.core.config import Settings
from app.core.exceptions import AppError

_password_hasher = PasswordHasher(type=Type.ID)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


# Computed once at startup for constant-time dummy verification on unknown emails.
DUMMY_PASSWORD_HASH: str = hash_password("proofloop-dummy-timing-guard-value")


def _require_jwt_secret(settings: Settings) -> str:
    secret = settings.get_jwt_secret_key()
    if not secret:
        raise AppError(
            code="AUTH_NOT_CONFIGURED",
            message="Authentication signing key is not configured.",
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
    return secret


def create_access_token(
    *,
    user_id: uuid.UUID,
    role: str,
    settings: Settings,
) -> tuple[str, int]:
    """Create a signed HS256 JWT access token and return (token, expires_in_seconds)."""
    secret = _require_jwt_secret(settings)
    now = datetime.now(UTC)
    expires_in = settings.jwt_access_token_expire_minutes * 60
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=expires_in)).timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=settings.jwt_algorithm)
    return token, expires_in


def decode_access_token(token: str, *, settings: Settings) -> dict[str, Any]:
    """Decode and validate an HS256 JWT access token."""
    secret = _require_jwt_secret(settings)
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "iat"]},
        )
    except InvalidTokenError as exc:
        raise AppError(
            code="INVALID_TOKEN",
            message="Invalid or expired authentication token.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    return payload


def agent_signing_key(agent_version_id: uuid.UUID, *, settings: Settings) -> str:
    """Derive the key that signs requests to one remote agent version. Nothing is stored."""
    return hmac.new(
        _require_jwt_secret(settings).encode(),
        f"remote-agent:{agent_version_id}".encode(),
        hashlib.sha256,
    ).hexdigest()
