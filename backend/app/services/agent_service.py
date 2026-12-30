"""Agent Registry and AgentVersion persistence services."""

import uuid

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents import outbound
from app.agents.base import EntrypointValidationError, validate_entrypoint_format
from app.agents.redaction import redact_sensitive_data
from app.agents.registry import LOCAL_ADAPTER_TYPES
from app.core.config import Settings
from app.core.exceptions import AppError
from app.models.agent import Agent, AgentVersion
from app.schemas.agent import AgentCreateRequest, AgentUpdateRequest, AgentVersionCreateRequest
from app.services.project_service import require_local_code


def create_agent(db: Session, *, payload: AgentCreateRequest, user_id: uuid.UUID) -> Agent:
    """Register a new logical AI agent."""
    agent = Agent(
        slug=payload.slug,
        name=payload.name,
        domain=payload.domain,
        description=payload.description,
        is_active=True,
        created_by=user_id,
    )
    db.add(agent)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(
            code="DUPLICATE_AGENT_SLUG",
            message=f"An agent with slug '{payload.slug}' already exists.",
            status_code=status.HTTP_409_CONFLICT,
        ) from exc
    db.refresh(agent)
    return agent


def list_agents(db: Session, *, is_active: bool | None = None) -> list[Agent]:
    """List registered agents ordered by creation time descending."""
    stmt = select(Agent).order_by(Agent.created_at.desc())
    if is_active is not None:
        stmt = stmt.where(Agent.is_active.is_(is_active))
    return list(db.scalars(stmt).all())


def get_agent_by_id(db: Session, *, agent_id: uuid.UUID) -> Agent:
    """Fetch a registered agent or raise 404."""
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise AppError(
            code="AGENT_NOT_FOUND",
            message="Agent not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return agent


def update_agent(
    db: Session,
    *,
    agent_id: uuid.UUID,
    payload: AgentUpdateRequest,
) -> Agent:
    """Update mutable metadata on an existing agent (never modifies versions or slug)."""
    agent = get_agent_by_id(db, agent_id=agent_id)
    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(agent, field, value)
    db.commit()
    db.refresh(agent)
    return agent


def create_agent_version(
    db: Session,
    *,
    agent_id: uuid.UUID,
    payload: AgentVersionCreateRequest,
    user_id: uuid.UUID,
    settings: Settings,
) -> AgentVersion:
    """Register an immutable agent version with validated entrypoint and redacted config."""
    get_agent_by_id(db, agent_id=agent_id)
    _check_entrypoint(db, payload=payload, settings=settings)

    sanitized_config = redact_sensitive_data(payload.config_snapshot)
    if not isinstance(sanitized_config, dict):
        sanitized_config = {}

    version = AgentVersion(
        agent_id=agent_id,
        version_label=payload.version_label,
        adapter_type=payload.adapter_type,
        entrypoint=payload.entrypoint,
        model_provider=payload.model_provider,
        model_name=payload.model_name,
        source_revision=payload.source_revision,
        artifact_digest=payload.artifact_digest,
        prompt_hash=payload.prompt_hash,
        config_snapshot=sanitized_config,
        created_by=user_id,
    )
    db.add(version)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(
            code="DUPLICATE_AGENT_VERSION",
            message=(f"Version '{payload.version_label}' already exists for this agent."),
            status_code=status.HTTP_409_CONFLICT,
        ) from exc
    db.refresh(version)
    return version


def _check_entrypoint(
    db: Session, *, payload: AgentVersionCreateRequest, settings: Settings
) -> None:
    """Refuse local code from untrusted projects, and addresses that are not safe to call."""
    try:
        if payload.adapter_type in LOCAL_ADAPTER_TYPES:
            require_local_code(db)
            validate_entrypoint_format(
                payload.entrypoint,
                allowed_prefixes=settings.allowed_agent_entrypoint_prefixes,
            )
        elif payload.adapter_type == "http":
            outbound.check_url(
                payload.entrypoint, allowed_hosts=settings.allowed_remote_agent_hosts
            )
    except (EntrypointValidationError, outbound.UnsafeAddressError) as exc:
        raise AppError(
            code="INVALID_ENTRYPOINT",
            message=str(exc),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        ) from exc


def list_agent_versions(db: Session, *, agent_id: uuid.UUID) -> list[AgentVersion]:
    """List immutable versions belonging to a specific agent."""
    get_agent_by_id(db, agent_id=agent_id)
    stmt = (
        select(AgentVersion)
        .where(AgentVersion.agent_id == agent_id)
        .order_by(AgentVersion.created_at.desc())
    )
    return list(db.scalars(stmt).all())


def get_agent_version(
    db: Session,
    *,
    agent_id: uuid.UUID,
    version_id: uuid.UUID,
) -> AgentVersion:
    """Fetch an agent version scoped strictly to its parent agent_id."""
    stmt = select(AgentVersion).where(
        AgentVersion.id == version_id,
        AgentVersion.agent_id == agent_id,
    )
    version = db.scalars(stmt).first()
    if version is None:
        raise AppError(
            code="AGENT_VERSION_NOT_FOUND",
            message="Agent version not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return version
