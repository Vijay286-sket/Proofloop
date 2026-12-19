"""Synchronous SQLAlchemy 2.x database engine and readiness checks using psycopg v3."""

import logging
from collections.abc import Generator
from dataclasses import dataclass
from typing import Literal

from fastapi import Request, status
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import AppError

logger = logging.getLogger("proofloop.database")

DatabaseStatus = Literal["ok", "not_configured", "unavailable"]


@dataclass(frozen=True, slots=True)
class DatabaseCheckResult:
    """Result of checking live database connectivity."""

    status: DatabaseStatus
    detail: str


def create_db_engine(settings: Settings) -> Engine | None:
    """Create a synchronous SQLAlchemy engine when DATABASE_URL is configured.

    Returns None if DATABASE_URL is unset/empty or invalid, without logging secrets.
    """
    db_url = settings.get_database_url()
    if not db_url:
        return None

    try:
        return create_engine(
            db_url,
            pool_pre_ping=True,
            connect_args={"connect_timeout": settings.db_connect_timeout_seconds},
        )
    except Exception as exc:  # noqa: BLE001 - intentionally catch invalid URL/driver errors safely
        logger.error(
            "Failed to initialize SQLAlchemy database engine",
            extra={"error_type": type(exc).__name__},
        )
        return None


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a SQLAlchemy session factory bound to the given engine."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db_session(session_factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    """Yield a database session and ensure it closes after use."""
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


def get_db(request: Request) -> Generator[Session, None, None]:
    """FastAPI dependency yielding a request-scoped database session."""
    session_factory: sessionmaker[Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if session_factory is None:
        raise AppError(
            code="DATABASE_UNAVAILABLE",
            message="Database connection is not configured.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    yield from get_db_session(session_factory)


def check_database_readiness(engine: Engine | None, *, is_configured: bool) -> DatabaseCheckResult:
    """Execute a lightweight query to verify live PostgreSQL connectivity."""
    if not is_configured:
        return DatabaseCheckResult(
            status="not_configured",
            detail="Database connection is not configured.",
        )

    if engine is None:
        return DatabaseCheckResult(
            status="unavailable",
            detail="Database engine could not be initialized.",
        )

    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.warning(
            "Database readiness check failed",
            extra={"error_type": type(exc).__name__},
        )
        return DatabaseCheckResult(
            status="unavailable",
            detail="Database connectivity check failed.",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Unexpected error during database readiness check",
            extra={"error_type": type(exc).__name__},
        )
        return DatabaseCheckResult(
            status="unavailable",
            detail="Database connectivity check failed.",
        )

    return DatabaseCheckResult(
        status="ok",
        detail="Database connection verified.",
    )
