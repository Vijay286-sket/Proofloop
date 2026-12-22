"""Environment endpoints under /api/v1/environments."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.database.session import get_db
from app.models.environment import Environment, EnvironmentVersion
from app.models.user import User
from app.schemas.environment import (
    EnvironmentCreateRequest,
    EnvironmentResponse,
    EnvironmentVersionCreateRequest,
    EnvironmentVersionResponse,
    PaginatedEnvironmentsResponse,
)
from app.services import environment_service

router = APIRouter(prefix="/environments", tags=["environments"])

DbSession = Annotated[Session, Depends(get_db)]
Writer = Annotated[User, Depends(require_roles("admin", "engineer"))]
Reader = Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))]


@router.post(
    "",
    response_model=EnvironmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a pretend world",
)
def create_environment(
    payload: EnvironmentCreateRequest, db: DbSession, user: Writer
) -> Environment:
    """Create an environment without versions."""
    return environment_service.create_environment(db, payload=payload, user_id=user.id)


@router.get("", response_model=PaginatedEnvironmentsResponse, summary="List environments")
def get_environments(
    db: DbSession,
    _user: Reader,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedEnvironmentsResponse:
    """List environments with their versions."""
    items, total = environment_service.list_environments(db, limit=limit, offset=offset)
    return PaginatedEnvironmentsResponse(
        items=[EnvironmentResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/{environment_id}/versions",
    response_model=EnvironmentVersionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record the environment's current code as a new version",
)
def create_version(
    environment_id: uuid.UUID,
    payload: EnvironmentVersionCreateRequest,
    request: Request,
    db: DbSession,
    user: Writer,
) -> EnvironmentVersion:
    """Read tools and source hash from trusted code."""
    return environment_service.create_environment_version(
        db,
        environment_id=environment_id,
        entrypoint=payload.entrypoint,
        user_id=user.id,
        settings=request.app.state.settings,
    )
