"""Controlled Agent Execution REST endpoints under /api/v1/runs."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.core.config import Settings
from app.database.session import get_db
from app.models.execution import TestRun
from app.models.user import User
from app.schemas.run import (
    ExecutionEventResponse,
    PaginatedExecutionEventsResponse,
    PaginatedTestRunsResponse,
    RunStatus,
    TestRunCreateRequest,
    TestRunResponse,
)
from app.services.execution_service import (
    execute_test_run,
    get_test_run,
    list_run_events,
    list_test_runs,
)

router = APIRouter(prefix="/runs", tags=["runs"])


def _get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


@router.post(
    "",
    response_model=TestRunResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Execute a registered agent version against an immutable scenario version",
)
def start_run(
    payload: TestRunCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_roles("admin", "engineer"))],
    settings: Annotated[Settings, Depends(_get_app_settings)],
) -> TestRun:
    """Run a controlled in-process execution and persist trace events."""
    return execute_test_run(
        db,
        agent_version_id=payload.agent_version_id,
        scenario_version_id=payload.scenario_version_id,
        triggered_by=current_user.id,
        settings=settings,
    )


@router.get(
    "",
    response_model=PaginatedTestRunsResponse,
    status_code=status.HTTP_200_OK,
    summary="List test execution runs",
)
def get_runs(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    agent_version_id: Annotated[uuid.UUID | None, Query()] = None,
    scenario_version_id: Annotated[uuid.UUID | None, Query()] = None,
    run_status: Annotated[RunStatus | None, Query(alias="status")] = None,
) -> PaginatedTestRunsResponse:
    """List TestRuns with optional filters and pagination."""
    items, total = list_test_runs(
        db,
        limit=limit,
        offset=offset,
        agent_version_id=agent_version_id,
        scenario_version_id=scenario_version_id,
        run_status=run_status,
    )
    return PaginatedTestRunsResponse(
        items=[TestRunResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{run_id}",
    response_model=TestRunResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a test execution run",
)
def get_run(
    run_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
) -> TestRun:
    """Retrieve a single TestRun by ID."""
    return get_test_run(db, run_id=run_id)


@router.get(
    "/{run_id}/events",
    response_model=PaginatedExecutionEventsResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve ordered execution trace events for a run",
)
def get_run_events(
    run_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedExecutionEventsResponse:
    """Retrieve ordered ExecutionEvent records for a TestRun."""
    items, total = list_run_events(
        db,
        run_id=run_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedExecutionEventsResponse(
        items=[ExecutionEventResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
