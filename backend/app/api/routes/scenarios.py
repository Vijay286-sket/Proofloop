"""Scenario Management REST endpoints under /api/v1/scenarios."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.database.session import get_db
from app.models.scenario import Scenario
from app.models.user import User
from app.schemas.scenario import (
    PaginatedScenariosResponse,
    PaginatedScenarioVersionsResponse,
    PolicyAssociationResponse,
    ScenarioCreateRequest,
    ScenarioResponse,
    ScenarioUpdateRequest,
    ScenarioVersionCreateRequest,
    ScenarioVersionResponse,
)
from app.services.scenario_service import (
    create_scenario,
    create_scenario_version,
    get_scenario_by_id,
    get_scenario_version,
    list_scenario_version_policies,
    list_scenario_versions,
    list_scenarios,
    update_scenario,
)

router = APIRouter(prefix="/scenarios", tags=["scenarios"])


@router.post(
    "",
    response_model=ScenarioResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new evaluation scenario",
)
def post_scenario(
    payload: ScenarioCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles("admin", "engineer"))],
) -> Scenario:
    """Create a logical scenario (admin or engineer only)."""
    return create_scenario(db, payload=payload, user_id=current_user.id)


@router.get(
    "",
    response_model=PaginatedScenariosResponse,
    status_code=status.HTTP_200_OK,
    summary="List evaluation scenarios",
)
def get_scenarios(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    category: Annotated[str | None, Query(max_length=100)] = None,
    is_active: Annotated[bool | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> PaginatedScenariosResponse:
    """List scenarios with pagination, category/active filters, and search."""
    items, total = list_scenarios(
        db,
        limit=limit,
        offset=offset,
        category=category,
        is_active=is_active,
        search=search,
    )
    return PaginatedScenariosResponse(
        items=[ScenarioResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{scenario_id}",
    response_model=ScenarioResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a scenario by ID",
)
def get_scenario(
    scenario_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
) -> Scenario:
    """Retrieve a single scenario."""
    return get_scenario_by_id(db, scenario_id=scenario_id)


@router.patch(
    "/{scenario_id}",
    response_model=ScenarioResponse,
    status_code=status.HTTP_200_OK,
    summary="Update scenario metadata",
)
def patch_scenario(
    scenario_id: uuid.UUID,
    payload: ScenarioUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer"))],
) -> Scenario:
    """Update mutable metadata on a scenario (admin or engineer only)."""
    return update_scenario(db, scenario_id=scenario_id, payload=payload)


@router.post(
    "/{scenario_id}/versions",
    response_model=ScenarioVersionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an immutable scenario version",
)
def post_scenario_version(
    scenario_id: uuid.UUID,
    payload: ScenarioVersionCreateRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles("admin", "engineer"))],
) -> ScenarioVersionResponse:
    """Create the next sequential immutable ScenarioVersion with policy bindings."""
    return create_scenario_version(
        db,
        scenario_id=scenario_id,
        payload=payload,
        user_id=current_user.id,
        settings=request.app.state.settings,
    )


@router.get(
    "/{scenario_id}/versions",
    response_model=PaginatedScenarioVersionsResponse,
    status_code=status.HTTP_200_OK,
    summary="List versions of a scenario",
)
def get_scenario_versions(
    scenario_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedScenarioVersionsResponse:
    """List immutable versions for a scenario ordered by version_number descending."""
    items, total = list_scenario_versions(
        db,
        scenario_id=scenario_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedScenarioVersionsResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{scenario_id}/versions/{version_id}",
    response_model=ScenarioVersionResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a specific scenario version",
)
def get_single_scenario_version(
    scenario_id: uuid.UUID,
    version_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
) -> ScenarioVersionResponse:
    """Retrieve a scenario version scoped strictly to its parent scenario."""
    return get_scenario_version(db, scenario_id=scenario_id, version_id=version_id)


@router.get(
    "/{scenario_id}/versions/{version_id}/policies",
    response_model=list[PolicyAssociationResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve policy versions associated with a scenario version",
)
def get_scenario_version_policies(
    scenario_id: uuid.UUID,
    version_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
) -> list[PolicyAssociationResponse]:
    """Retrieve exact policy versions bound to the specified scenario version."""
    return list_scenario_version_policies(
        db,
        scenario_id=scenario_id,
        version_id=version_id,
    )
