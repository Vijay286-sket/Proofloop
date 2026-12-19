"""Tests for centralized error handling, standardized envelope, and logging."""

import json
import logging

from fastapi import Query
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import StructuredJsonFormatter, request_id_ctx
from app.main import create_app


def test_not_found_uses_standard_error_envelope() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))
    with TestClient(app) as client:
        response = client.get("/does-not-exist", headers={"X-Request-ID": "req-404"})

    assert response.status_code == 404
    assert response.headers["X-Request-ID"] == "req-404"
    assert response.json() == {
        "error": {
            "code": "NOT_FOUND",
            "message": "Not Found",
            "request_id": "req-404",
            "details": None,
        }
    }


def test_validation_error_uses_standard_error_envelope() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))

    @app.get("/test-validation")
    def _validated_route(limit: int = Query(ge=1)) -> dict[str, int]:
        return {"limit": limit}

    with TestClient(app) as client:
        response = client.get("/test-validation?limit=0", headers={"X-Request-ID": "req-422"})

    assert response.status_code == 422
    assert response.headers["X-Request-ID"] == "req-422"
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["message"] == "Request validation failed"
    assert body["error"]["request_id"] == "req-422"
    assert isinstance(body["error"]["details"], list)
    assert len(body["error"]["details"]) == 1


def test_custom_app_error_uses_standard_error_envelope() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))

    @app.get("/test-app-error")
    def _app_error_route() -> None:
        raise AppError(
            code="POLICY_CONFLICT",
            message="Scenario policy mismatch",
            status_code=409,
            details={"policy_id": "POL-TEST-001"},
        )

    with TestClient(app) as client:
        response = client.get("/test-app-error", headers={"X-Request-ID": "req-app"})

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "POLICY_CONFLICT",
            "message": "Scenario policy mismatch",
            "request_id": "req-app",
            "details": {"policy_id": "POL-TEST-001"},
        }
    }


def test_unhandled_exception_returns_sanitized_500() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))

    @app.get("/test-crash")
    def _crash_route() -> None:
        raise RuntimeError("internal secret detail should not leak")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/test-crash", headers={"X-Request-ID": "req-500"})

    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "req-500"
    assert response.json() == {
        "error": {
            "code": "INTERNAL_SERVER_ERROR",
            "message": "An unexpected internal error occurred",
            "request_id": "req-500",
            "details": None,
        }
    }
    assert "internal secret detail" not in response.text


def test_structured_json_formatter_includes_request_id() -> None:
    formatter = StructuredJsonFormatter()
    token = request_id_ctx.set("req-log-123")
    try:
        record = logging.LogRecord(
            name="proofloop.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello world",
            args=(),
            exc_info=None,
        )
        formatted = formatter.format(record)
    finally:
        request_id_ctx.reset(token)

    parsed = json.loads(formatted)
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "proofloop.test"
    assert parsed["message"] == "hello world"
    assert parsed["request_id"] == "req-log-123"
