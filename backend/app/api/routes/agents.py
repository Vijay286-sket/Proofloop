"""Agent Registry and immutable AgentVersion REST endpoints."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.core.config import Settings
from app.core.security import agent_signing_key
from app.database.session import get_db
from app.models.agent import Agent, AgentVersion
from app.models.user import User
from app.schemas.agent import (
    AgentCreateRequest,
    AgentResponse,
    AgentUpdateRequest,
    AgentVersionCreateRequest,
    AgentVersionResponse,
)
from app.services.agent_service import (
    create_agent,
    create_agent_version,
    get_agent_by_id,
    get_agent_version,
    list_agent_versions,
    list_agents,
    update_agent,
)

router = APIRouter(prefix="/agents", tags=["agents"])


def _get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


@router.post(
    "",
    response_model=AgentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new AI agent",
)
def register_agent(
    payload: AgentCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles("admin", "engineer"))],
) -> Agent:
    """Register a logical AI agent (admin or engineer only)."""
    return create_agent(db, payload=payload, user_id=current_user.id)


@router.get(
    "",
    response_model=list[AgentResponse],
    status_code=status.HTTP_200_OK,
    summary="List registered AI agents",
)
def get_agents(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
    is_active: Annotated[bool | None, Query()] = None,
) -> list[Agent]:
    """List registered AI agents."""
    return list_agents(db, is_active=is_active)


@router.get(
    "/{agent_id}",
    response_model=AgentResponse,
    status_code=status.HTTP_200_OK,
    summary="Get an AI agent by ID",
)
def get_agent(
    agent_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
) -> Agent:
    """Retrieve a single registered AI agent."""
    return get_agent_by_id(db, agent_id=agent_id)


@router.patch(
    "/{agent_id}",
    response_model=AgentResponse,
    status_code=status.HTTP_200_OK,
    summary="Update AI agent metadata",
)
def patch_agent(
    agent_id: uuid.UUID,
    payload: AgentUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer"))],
) -> Agent:
    """Update mutable metadata on an AI agent (admin or engineer only)."""
    return update_agent(db, agent_id=agent_id, payload=payload)


@router.post(
    "/{agent_id}/versions",
    response_model=AgentVersionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register an immutable agent version",
)
def register_agent_version(
    agent_id: uuid.UUID,
    payload: AgentVersionCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles("admin", "engineer"))],
    settings: Annotated[Settings, Depends(_get_app_settings)],
) -> AgentVersion:
    """Create an immutable version snapshot for an agent (admin or engineer only)."""
    return create_agent_version(
        db,
        agent_id=agent_id,
        payload=payload,
        user_id=current_user.id,
        settings=settings,
    )


@router.get(
    "/{agent_id}/versions",
    response_model=list[AgentVersionResponse],
    status_code=status.HTTP_200_OK,
    summary="List versions of an AI agent",
)
def get_versions(
    agent_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
) -> list[AgentVersion]:
    """List immutable versions for a specific AI agent."""
    return list_agent_versions(db, agent_id=agent_id)


@router.get(
    "/{agent_id}/versions/{version_id}",
    response_model=AgentVersionResponse,
    status_code=status.HTTP_200_OK,
    summary="Get a specific version of an AI agent",
)
def get_version(
    agent_id: uuid.UUID,
    version_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
) -> AgentVersion:
    """Retrieve an agent version scoped strictly to its parent agent."""
    return get_agent_version(db, agent_id=agent_id, version_id=version_id)


@router.get(
    "/{agent_id}/versions/{version_id}/signing-key",
    summary="Get the key that proves a request came from ProofLoop",
)
def get_signing_key(
    agent_id: uuid.UUID,
    version_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer"))],
    settings: Annotated[Settings, Depends(_get_app_settings)],
) -> dict[str, str]:
    """Return the key of an HTTP agent version, to check signatures with."""
    version = get_agent_version(db, agent_id=agent_id, version_id=version_id)
    return {"key": agent_signing_key(version.id, settings=settings)}
