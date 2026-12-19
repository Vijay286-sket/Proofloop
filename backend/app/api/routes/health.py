"""Liveness and dependency readiness endpoints."""

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.core.config import Settings
from app.database.session import check_database_readiness
from app.schemas.health import (
    DependencyCheck,
    LivenessResponse,
    ReadinessChecks,
    ReadinessResponse,
)

liveness_router = APIRouter(tags=["health"])
readiness_router = APIRouter(tags=["health"])


@liveness_router.get(
    "/health",
    response_model=LivenessResponse,
    summary="Application liveness check",
    description=(
        "Verify that the FastAPI application process is running and able to serve requests."
    ),
)
def get_liveness(request: Request) -> LivenessResponse:
    """Return application liveness status without checking external dependencies."""
    settings: Settings = request.app.state.settings
    return LivenessResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
    )


@readiness_router.get(
    "/health",
    response_model=ReadinessResponse,
    responses={
        status.HTTP_200_OK: {
            "model": ReadinessResponse,
            "description": "Application and required dependencies are ready.",
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "Required database connectivity is unconfigured or unavailable.",
        },
    },
    summary="Dependency readiness check",
    description=(
        "Verify live database connectivity. Returns HTTP 200 when ready, or HTTP 503 when "
        "required dependencies are unconfigured or unavailable."
    ),
)
def get_readiness(request: Request) -> JSONResponse:
    """Verify required backend dependencies and return HTTP 200 or 503."""
    settings: Settings = request.app.state.settings
    engine = getattr(request.app.state, "db_engine", None)
    is_configured = settings.get_database_url() is not None

    db_result = check_database_readiness(engine, is_configured=is_configured)
    is_ready = db_result.status == "ok"

    payload = ReadinessResponse(
        status="ready" if is_ready else "not_ready",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        checks=ReadinessChecks(
            database=DependencyCheck(
                status=db_result.status,
                detail=db_result.detail,
            )
        ),
    )

    http_status = status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=http_status, content=payload.model_dump())
