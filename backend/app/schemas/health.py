"""Health check response schemas for liveness and readiness endpoints."""

from typing import Literal

from pydantic import BaseModel


class LivenessResponse(BaseModel):
    """Response model for GET /health (application process liveness)."""

    status: Literal["ok"]
    service: str
    version: str
    environment: str


class DependencyCheck(BaseModel):
    """Status of an individual backend dependency check."""

    status: Literal["ok", "not_configured", "unavailable"]
    detail: str


class ReadinessChecks(BaseModel):
    """Collection of dependency readiness checks."""

    database: DependencyCheck


class ReadinessResponse(BaseModel):
    """Response model for GET /api/v1/health (dependency readiness)."""

    status: Literal["ready", "not_ready"]
    service: str
    version: str
    environment: str
    checks: ReadinessChecks
