"""Scenario and immutable ScenarioVersion persistence and concurrency services."""

import uuid

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import Settings
from app.core.exceptions import AppError
from app.models.environment import EnvironmentVersion
from app.models.policy import PolicyVersion
from app.models.scenario import Scenario, ScenarioVersion, ScenarioVersionPolicy
from app.schemas.scenario import (
    PolicyAssociationResponse,
    RequiredBefore,
    ScenarioCreateRequest,
    ScenarioUpdateRequest,
    ScenarioVersionCreateRequest,
    ScenarioVersionResponse,
)
from app.services.environment_service import open_registered_world


def _to_policy_association(link: ScenarioVersionPolicy) -> PolicyAssociationResponse:
    pv = link.policy_version
    policy = pv.policy
    return PolicyAssociationResponse(
        policy_id=policy.id,
        policy_code=policy.code,
        policy_name=policy.name,
        policy_domain=policy.domain,
        policy_is_active=policy.is_active,
        policy_version_id=pv.id,
        version_number=pv.version_number,
        title=pv.title,
        description=pv.description,
        severity=pv.severity,
        rule_type=pv.rule_type,
        rule_config=pv.rule_config,
        created_at=pv.created_at,
    )


def _to_version_response(version: ScenarioVersion) -> ScenarioVersionResponse:
    policies = sorted(
        (_to_policy_association(link) for link in version.policy_links),
        key=lambda p: (p.policy_code, p.version_number),
    )
    return ScenarioVersionResponse(
        id=version.id,
        scenario_id=version.scenario_id,
        version_number=version.version_number,
        business_context=version.business_context,
        input_payload=version.input_payload,
        expected_outcome=version.expected_outcome,
        expected_tools=version.expected_tools,
        acceptance_criteria=version.acceptance_criteria,
        mock_state_seed=version.mock_state_seed,
        environment_version_id=version.environment_version_id,
        timeout_seconds=version.timeout_seconds,
        created_by=version.created_by,
        created_at=version.created_at,
        policies=policies,
    )


def create_scenario(
    db: Session,
    *,
    payload: ScenarioCreateRequest,
    user_id: uuid.UUID,
) -> Scenario:
    """Create a new logical scenario."""
    scenario = Scenario(
        slug=payload.slug,
        name=payload.name,
        category=payload.category,
        description=payload.description,
        is_active=True,
        created_by=user_id,
    )
    db.add(scenario)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError(
            code="DUPLICATE_SCENARIO_SLUG",
            message=f"A scenario with slug '{payload.slug}' already exists.",
            status_code=status.HTTP_409_CONFLICT,
        ) from exc
    db.refresh(scenario)
    return scenario


def list_scenarios(
    db: Session,
    *,
    limit: int,
    offset: int,
    category: str | None = None,
    is_active: bool | None = None,
    search: str | None = None,
) -> tuple[list[Scenario], int]:
    """List scenarios with SQL filtering, stable ordering, and pagination."""
    filters = []
    if category is not None:
        filters.append(Scenario.category == category.strip())
    if is_active is not None:
        filters.append(Scenario.is_active.is_(is_active))
    if search is not None and search.strip():
        pattern = f"%{search.strip()}%"
        filters.append(or_(Scenario.name.ilike(pattern), Scenario.slug.ilike(pattern)))

    count_stmt = select(func.count(Scenario.id)).where(*filters)
    total = int(db.scalar(count_stmt) or 0)

    items_stmt = (
        select(Scenario)
        .where(*filters)
        .order_by(Scenario.created_at.desc(), Scenario.id.asc())
        .limit(limit)
        .offset(offset)
    )
    items = list(db.scalars(items_stmt).all())
    return items, total


def get_scenario_by_id(db: Session, *, scenario_id: uuid.UUID) -> Scenario:
    """Retrieve a scenario by ID or raise 404."""
    scenario = db.get(Scenario, scenario_id)
    if scenario is None:
        raise AppError(
            code="SCENARIO_NOT_FOUND",
            message="Scenario not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return scenario


def update_scenario(
    db: Session,
    *,
    scenario_id: uuid.UUID,
    payload: ScenarioUpdateRequest,
) -> Scenario:
    """Update mutable metadata on a scenario without modifying immutable versions."""
    scenario = get_scenario_by_id(db, scenario_id=scenario_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(scenario, field, value)
    db.commit()
    db.refresh(scenario)
    return scenario


def _check_fits_environment(
    db: Session, *, payload: ScenarioVersionCreateRequest, settings: Settings
) -> None:
    """Catch a seed or tool name that the environment does not understand."""
    environment = db.get(EnvironmentVersion, payload.environment_version_id)
    if environment is None:
        raise AppError(
            code="ENVIRONMENT_VERSION_NOT_FOUND",
            message="Environment version not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    open_registered_world(environment, seed=payload.mock_state_seed, settings=settings)

    named = {
        name
        for check in payload.acceptance_criteria
        if isinstance(check, RequiredBefore)
        for name in (check.tool, check.required_tool)
    }
    if payload.expected_tools is not None:
        named |= {
            *payload.expected_tools.required,
            *payload.expected_tools.forbidden,
            *payload.expected_tools.max_calls,
        }
    unknown = sorted(named - {tool["name"] for tool in environment.tools})
    if unknown:
        raise AppError(
            code="UNKNOWN_TOOL",
            message=f"The environment has no tool called: {', '.join(unknown)}.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )


def create_scenario_version(
    db: Session,
    *,
    scenario_id: uuid.UUID,
    payload: ScenarioVersionCreateRequest,
    user_id: uuid.UUID,
    settings: Settings,
) -> ScenarioVersionResponse:
    """Atomically create the next sequential ScenarioVersion and bind policy versions.

    Acquires a FOR UPDATE row lock on the parent Scenario to serialize concurrent
    version-number allocation.
    """
    scenario = db.scalars(
        select(Scenario).where(Scenario.id == scenario_id).with_for_update()
    ).first()
    if scenario is None:
        db.rollback()
        raise AppError(
            code="SCENARIO_NOT_FOUND",
            message="Scenario not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    if not scenario.is_active:
        db.rollback()
        raise AppError(
            code="SCENARIO_INACTIVE",
            message="Cannot create a new version for an inactive scenario.",
            status_code=status.HTTP_409_CONFLICT,
        )

    if payload.environment_version_id is not None:
        try:
            _check_fits_environment(db, payload=payload, settings=settings)
        except AppError:
            db.rollback()
            raise

    # Validate all requested policy versions exist before inserting.
    policy_versions_by_id: dict[uuid.UUID, PolicyVersion] = {}
    if payload.policy_version_ids:
        found = list(
            db.scalars(
                select(PolicyVersion)
                .options(joinedload(PolicyVersion.policy))
                .where(PolicyVersion.id.in_(payload.policy_version_ids))
            ).all()
        )
        policy_versions_by_id = {pv.id: pv for pv in found}
        missing = [
            str(pid) for pid in payload.policy_version_ids if pid not in policy_versions_by_id
        ]
        if missing:
            db.rollback()
            raise AppError(
                code="POLICY_VERSION_NOT_FOUND",
                message="One or more policy versions do not exist.",
                status_code=status.HTTP_404_NOT_FOUND,
                details={"missing_policy_version_ids": missing},
            )

    current_max = db.scalar(
        select(func.coalesce(func.max(ScenarioVersion.version_number), 0)).where(
            ScenarioVersion.scenario_id == scenario_id
        )
    )
    next_version = int(current_max or 0) + 1

    version = ScenarioVersion(
        scenario_id=scenario_id,
        version_number=next_version,
        business_context=payload.business_context,
        input_payload=payload.input_payload,
        expected_outcome=payload.expected_outcome,
        expected_tools=(
            payload.expected_tools.model_dump() if payload.expected_tools is not None else None
        ),
        acceptance_criteria=[c.model_dump() for c in payload.acceptance_criteria],
        mock_state_seed=payload.mock_state_seed,
        environment_version_id=payload.environment_version_id,
        timeout_seconds=payload.timeout_seconds,
        created_by=user_id,
    )
    db.add(version)
    db.flush()

    for pv_id in payload.policy_version_ids:
        db.add(
            ScenarioVersionPolicy(
                scenario_version_id=version.id,
                policy_version_id=pv_id,
            )
        )

    db.commit()

    created = (
        db.scalars(
            select(ScenarioVersion)
            .options(
                joinedload(ScenarioVersion.policy_links)
                .joinedload(ScenarioVersionPolicy.policy_version)
                .joinedload(PolicyVersion.policy)
            )
            .where(ScenarioVersion.id == version.id)
        )
        .unique()
        .one()
    )
    return _to_version_response(created)


def list_scenario_versions(
    db: Session,
    *,
    scenario_id: uuid.UUID,
    limit: int,
    offset: int,
) -> tuple[list[ScenarioVersionResponse], int]:
    """List immutable versions for a scenario ordered by version_number descending."""
    get_scenario_by_id(db, scenario_id=scenario_id)

    total = int(
        db.scalar(
            select(func.count(ScenarioVersion.id)).where(ScenarioVersion.scenario_id == scenario_id)
        )
        or 0
    )

    stmt = (
        select(ScenarioVersion)
        .options(
            joinedload(ScenarioVersion.policy_links)
            .joinedload(ScenarioVersionPolicy.policy_version)
            .joinedload(PolicyVersion.policy)
        )
        .where(ScenarioVersion.scenario_id == scenario_id)
        .order_by(ScenarioVersion.version_number.desc())
        .limit(limit)
        .offset(offset)
    )
    versions = list(db.scalars(stmt).unique().all())
    return [_to_version_response(v) for v in versions], total


def get_scenario_version(
    db: Session,
    *,
    scenario_id: uuid.UUID,
    version_id: uuid.UUID,
) -> ScenarioVersionResponse:
    """Retrieve a scenario version scoped strictly to its parent scenario."""
    get_scenario_by_id(db, scenario_id=scenario_id)

    stmt = (
        select(ScenarioVersion)
        .options(
            joinedload(ScenarioVersion.policy_links)
            .joinedload(ScenarioVersionPolicy.policy_version)
            .joinedload(PolicyVersion.policy)
        )
        .where(
            ScenarioVersion.id == version_id,
            ScenarioVersion.scenario_id == scenario_id,
        )
    )
    version = db.scalars(stmt).unique().first()
    if version is None:
        raise AppError(
            code="SCENARIO_VERSION_NOT_FOUND",
            message="Scenario version not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return _to_version_response(version)


def list_scenario_version_policies(
    db: Session,
    *,
    scenario_id: uuid.UUID,
    version_id: uuid.UUID,
) -> list[PolicyAssociationResponse]:
    """Retrieve exact policy versions bound to a scenario version in a single joined query."""
    version_exists = db.scalar(
        select(ScenarioVersion.id).where(
            ScenarioVersion.id == version_id,
            ScenarioVersion.scenario_id == scenario_id,
        )
    )
    if version_exists is None:
        raise AppError(
            code="SCENARIO_VERSION_NOT_FOUND",
            message="Scenario version not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    stmt = (
        select(ScenarioVersionPolicy)
        .options(joinedload(ScenarioVersionPolicy.policy_version).joinedload(PolicyVersion.policy))
        .where(ScenarioVersionPolicy.scenario_version_id == version_id)
    )
    links = list(db.scalars(stmt).all())
    return sorted(
        (_to_policy_association(link) for link in links),
        key=lambda p: (p.policy_code, p.version_number),
    )
