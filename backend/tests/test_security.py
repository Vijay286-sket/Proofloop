"""Unit tests for Argon2id password hashing and PyJWT token handling."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.main import create_app

_TEST_SECRET = "unit-test-high-entropy-secret-key-at-least-32-chars"


def test_argon2id_hash_and_verify() -> None:
    hashed = hash_password("CorrectHorseBatteryStaple1!")
    assert hashed.startswith("$argon2id$")
    assert verify_password("CorrectHorseBatteryStaple1!", hashed) is True
    assert verify_password("WrongPassword1!", hashed) is False


def test_create_and_decode_access_token() -> None:
    settings = Settings(_env_file=None, jwt_secret_key=_TEST_SECRET)
    user_id = uuid.uuid4()

    token, expires_in = create_access_token(user_id=user_id, role="engineer", settings=settings)
    assert expires_in == 900

    payload = decode_access_token(token, settings=settings)
    assert payload["sub"] == str(user_id)
    assert payload["role"] == "engineer"


def test_expired_jwt_is_rejected_with_www_authenticate() -> None:
    settings = Settings(_env_file=None, jwt_secret_key=_TEST_SECRET)
    now = datetime.now(UTC)
    expired = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "role": "viewer",
            "iat": int((now - timedelta(minutes=20)).timestamp()),
            "exp": int((now - timedelta(minutes=5)).timestamp()),
        },
        _TEST_SECRET,
        algorithm="HS256",
    )

    with pytest.raises(AppError) as exc_info:
        decode_access_token(expired, settings=settings)

    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "INVALID_TOKEN"
    assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_malformed_or_alg_none_jwt_is_rejected() -> None:
    settings = Settings(_env_file=None, jwt_secret_key=_TEST_SECRET)

    for bad_token in ("not-a-jwt", "eyJhbGciOiJub25lIn0.eyJzdWIiOiIxIn0."):
        with pytest.raises(AppError) as exc_info:
            decode_access_token(bad_token, settings=settings)
        assert exc_info.value.status_code == 401
        assert exc_info.value.headers == {"WWW-Authenticate": "Bearer"}


def test_missing_jwt_secret_fails_closed() -> None:
    settings = Settings(_env_file=None, jwt_secret_key=None)
    with pytest.raises(AppError) as exc_info:
        create_access_token(user_id=uuid.uuid4(), role="viewer", settings=settings)
    assert exc_info.value.status_code == 500
    assert exc_info.value.code == "AUTH_NOT_CONFIGURED"


def test_weak_jwt_secret_rejected_by_settings() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, jwt_secret_key="too-short-secret")


def test_missing_jwt_secret_fails_app_startup() -> None:
    app = create_app(Settings(_env_file=None, app_env="development", jwt_secret_key=None))
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        with TestClient(app):
            pass
