"""Registering environments and creating a fresh world for each run."""

import uuid

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.exceptions import AppError
from app.execution import environments
from app.execution.environments import (
    EnvironmentLoadError,
    EnvironmentWorld,
    InvoiceWorld,
    ToolDefinition,
)
from app.models.environment import Environment, EnvironmentVersion
from app.models.scenario import ScenarioVersion
from app.schemas.environment import EnvironmentCreateRequest
from app.services.project_service import require_local_code


def _invalid(message: str) -> AppError:
    return AppError(
        code="ENVIRONMENT_INVALID",
        message=message,
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )


def create_environment(
    db: Session, *, payload: EnvironmentCreateRequest, user_id: uuid.UUID
) -> Environment:
    """Register an environment. Its code is added as a version."""
    environment = Environment(**payload.model_dump(), created_by=user_id)
    db.add(environment)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(
            code="DUPLICATE_ENVIRONMENT_SLUG",
            message=f"An environment with slug '{payload.slug}' already exists.",
            status_code=status.HTTP_409_CONFLICT,
        ) from exc
    return environment


def create_environment_version(
    db: Session,
    *,
    environment_id: uuid.UUID,
    entrypoint: str,
    user_id: uuid.UUID,
    settings: Settings,
) -> EnvironmentVersion:
    """Record the environment's current code and tools."""
    require_local_code(db)
    environment = db.scalar(
        select(Environment).where(Environment.id == environment_id).with_for_update()
    )
    if environment is None:
        raise AppError(
            code="ENVIRONMENT_NOT_FOUND",
            message="Environment not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    try:
        environment_class = environments.load_environment(
            entrypoint, allowed_prefixes=settings.allowed_agent_entrypoint_prefixes
        )
        tools = environments.describe_tools(environment_class)
    except EnvironmentLoadError as exc:
        db.rollback()
        raise _invalid(str(exc)) from exc
    latest = db.scalar(
        select(func.max(EnvironmentVersion.version_number)).where(
            EnvironmentVersion.environment_id == environment_id
        )
    )
    version = EnvironmentVersion(
        environment_id=environment_id,
        version_number=(latest or 0) + 1,
        entrypoint=entrypoint.strip(),
        tools=[tool.model_dump() for tool in tools],
        source_hash=environments.source_hash(environment_class),
        created_by=user_id,
    )
    db.add(version)
    db.commit()
    return version


def list_environments(db: Session, *, limit: int, offset: int) -> tuple[list[Environment], int]:
    """List environments with their versions."""
    total = int(db.scalar(select(func.count(Environment.id))) or 0)
    items = db.scalars(
        select(Environment)
        .options(selectinload(Environment.versions))
        .execution_options(populate_existing=True)
        .order_by(Environment.created_at.desc(), Environment.id)
        .limit(limit)
        .offset(offset)
    )
    return list(items), total


def open_registered_world(
    version: EnvironmentVersion, *, seed: dict, settings: Settings
) -> EnvironmentWorld:
    """Start a fresh world, but only if the code is exactly what was registered."""
    try:
        environment_class = environments.load_environment(
            version.entrypoint, allowed_prefixes=settings.allowed_agent_entrypoint_prefixes
        )
    except EnvironmentLoadError as exc:
        raise _invalid(str(exc)) from exc
    if environments.source_hash(environment_class) != version.source_hash:
        raise AppError(
            code="ENVIRONMENT_CHANGED",
            message=(
                "The environment's code changed after it was registered. "
                "Register a new version, so results stay comparable."
            ),
            status_code=status.HTTP_409_CONFLICT,
        )
    tools = [ToolDefinition.model_validate(tool) for tool in version.tools]
    try:
        world = EnvironmentWorld(environment_class, tools, seed)
        world.snapshot()
    except Exception as exc:
        raise AppError(
            code="ENVIRONMENT_SEED_INVALID",
            message=f"The world could not start: {type(exc).__name__}: {exc}",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        ) from exc
    return world


def open_world(
    scenario_version: ScenarioVersion, *, settings: Settings
) -> EnvironmentWorld | InvoiceWorld:
    """Start a fresh world for one run."""
    if scenario_version.environment_version is None:
        return InvoiceWorld(scenario_version.mock_state_seed)
    return open_registered_world(
        scenario_version.environment_version,
        seed=scenario_version.mock_state_seed,
        settings=settings,
    )
