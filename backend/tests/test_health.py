"""Tests for liveness, readiness, and OpenAPI documentation endpoints."""

from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.main import create_app


def test_liveness_returns_200_and_request_id() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))
    with TestClient(app) as client:
        response = client.get("/health", headers={"X-Request-ID": "req-liveness-1"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req-liveness-1"
    assert response.json() == {
        "status": "ok",
        "service": "ProofLoop",
        "version": "0.1.0",
        "environment": "test",
    }


def test_readiness_returns_503_when_database_not_configured() -> None:
    app = create_app(Settings(_env_file=None, app_env="test", database_url=None))
    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 503
    assert "X-Request-ID" in response.headers
    assert response.json() == {
        "status": "not_ready",
        "service": "ProofLoop",
        "version": "0.1.0",
        "environment": "test",
        "checks": {
            "database": {
                "status": "not_configured",
                "detail": "Database connection is not configured.",
            }
        },
    }


def test_readiness_returns_503_when_database_unavailable_without_leaking_url() -> None:
    secret_url = "postgresql+psycopg://user:very_secret_pass@127.0.0.1:5432/proofloop"
    mock_engine = MagicMock()
    mock_engine.connect.side_effect = OperationalError(
        "SELECT 1", {}, Exception("connection failed for very_secret_pass")
    )

    with patch("app.main.create_db_engine", return_value=mock_engine):
        app = create_app(Settings(_env_file=None, app_env="test", database_url=secret_url))
        with TestClient(app) as client:
            response = client.get("/api/v1/health")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"]["status"] == "unavailable"
    assert "very_secret_pass" not in response.text
    assert "postgresql+psycopg" not in response.text
    mock_engine.dispose.assert_called_once()


def test_readiness_returns_200_when_database_check_succeeds_mocked() -> None:
    mock_conn = MagicMock()
    mock_engine = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    with patch("app.main.create_db_engine", return_value=mock_engine):
        app = create_app(
            Settings(
                _env_file=None,
                app_env="test",
                database_url="postgresql+psycopg://user:pass@127.0.0.1:5432/proofloop",
            )
        )
        with TestClient(app) as client:
            response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["checks"]["database"] == {
        "status": "ok",
        "detail": "Database connection verified.",
    }
    mock_conn.execute.assert_called_once()
    mock_engine.dispose.assert_called_once()


def test_openapi_and_swagger_docs_are_accessible() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))
    with TestClient(app) as client:
        openapi_resp = client.get("/openapi.json")
        docs_resp = client.get("/docs")

    assert openapi_resp.status_code == 200
    schema = openapi_resp.json()
    assert "/health" in schema["paths"]
    assert "/api/v1/health" in schema["paths"]
    readiness_responses = schema["paths"]["/api/v1/health"]["get"]["responses"]
    assert "200" in readiness_responses
    assert "503" in readiness_responses
    assert docs_resp.status_code == 200
