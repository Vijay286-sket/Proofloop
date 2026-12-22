"""FastAPI routes for Business Impact calculation, history, and aggregation (/api/v1/impacts)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.database.session import get_db
from app.models.user import User
from app.schemas.impact import (
    BusinessImpactListResponse,
    BusinessImpactResponse,
    EvaluationImpactSummaryResponse,
    ImpactCalculationBatchResponse,
    TransactionImpactSummaryResponse,
)
from app.services import aggregation_service, impact_service

router = APIRouter(prefix="/impacts", tags=["impacts"])

_READ_ROLES = require_roles("admin", "engineer", "stakeholder", "viewer")
_WRITE_ROLES = require_roles("admin", "engineer")


@router.post(
    "/evaluations/{evaluation_id}/calculate",
    response_model=ImpactCalculationBatchResponse,
    status_code=status.HTTP_201_CREATED,
)
def calculate_impacts_endpoint(
    evaluation_id: uuid.UUID,
    _user: Annotated[User, Depends(_WRITE_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> ImpactCalculationBatchResponse:
    """Calculate and persist idempotent business impacts for an evaluation."""
    items = impact_service.calculate_impacts_for_evaluation(db, evaluation_id=evaluation_id)
    return ImpactCalculationBatchResponse(
        evaluation_id=evaluation_id,
        items=[BusinessImpactResponse.model_validate(item) for item in items],
    )


@router.get("/runs/{test_run_id}", response_model=BusinessImpactListResponse)
def list_run_impacts_endpoint(
    test_run_id: uuid.UUID,
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> BusinessImpactListResponse:
    """List business impacts for a test run with pagination."""
    items, total = impact_service.list_impacts_for_run(
        db, test_run_id=test_run_id, limit=limit, offset=offset
    )
    return BusinessImpactListResponse(
        items=[BusinessImpactResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{impact_id}", response_model=BusinessImpactResponse)
def get_impact_endpoint(
    impact_id: uuid.UUID,
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> BusinessImpactResponse:
    """Retrieve a single immutable business impact and its evidence provenance."""
    item = impact_service.get_impact(db, impact_id=impact_id)
    return BusinessImpactResponse.model_validate(item)


@router.get("/groups/{impact_group_id}/history", response_model=list[BusinessImpactResponse])
def get_impact_history_endpoint(
    impact_group_id: uuid.UUID,
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> list[BusinessImpactResponse]:
    """Retrieve immutable version history for an impact group."""
    items = impact_service.get_impact_history(db, impact_group_id=impact_group_id)
    return [BusinessImpactResponse.model_validate(item) for item in items]


@router.post("/{impact_id}/recalculate", response_model=BusinessImpactResponse)
def recalculate_impact_endpoint(
    impact_id: uuid.UUID,
    _user: Annotated[User, Depends(_WRITE_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> BusinessImpactResponse:
    """Explicitly recalculate an impact as a new immutable version."""
    item = impact_service.recalculate_impact(db, impact_id=impact_id)
    return BusinessImpactResponse.model_validate(item)


@router.get(
    "/runs/{test_run_id}/transactions/{transaction_key}/summary",
    response_model=TransactionImpactSummaryResponse,
)
def get_transaction_summary_endpoint(
    test_run_id: uuid.UUID,
    transaction_key: str,
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> TransactionImpactSummaryResponse:
    """Retrieve the latest transaction-level impact summary and lifecycle status."""
    summary, head = aggregation_service.get_transaction_summary(
        db, test_run_id=test_run_id, transaction_key=transaction_key
    )
    resp = TransactionImpactSummaryResponse.model_validate(summary)
    resp.lifecycle_status = head.lifecycle_status if head is not None else None
    return resp


@router.post(
    "/runs/{test_run_id}/transactions/{transaction_key}/summary/rebuild",
    response_model=TransactionImpactSummaryResponse,
)
def rebuild_transaction_summary_endpoint(
    test_run_id: uuid.UUID,
    transaction_key: str,
    user: Annotated[User, Depends(_WRITE_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> TransactionImpactSummaryResponse:
    """Explicitly rebuild a transaction-level impact summary as a new immutable version."""
    summary, head = aggregation_service.build_transaction_summary(
        db, test_run_id=test_run_id, transaction_key=transaction_key, actor_id=user.id
    )
    resp = TransactionImpactSummaryResponse.model_validate(summary)
    resp.lifecycle_status = head.lifecycle_status
    return resp


@router.get(
    "/evaluations/{evaluation_id}/summary",
    response_model=EvaluationImpactSummaryResponse,
)
def get_evaluation_summary_endpoint(
    evaluation_id: uuid.UUID,
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> EvaluationImpactSummaryResponse:
    """Retrieve the latest evaluation-level impact summary and lifecycle status."""
    summary, head = aggregation_service.get_evaluation_summary(db, evaluation_id=evaluation_id)
    resp = EvaluationImpactSummaryResponse.model_validate(summary)
    resp.lifecycle_status = head.lifecycle_status if head is not None else None
    return resp


@router.get(
    "/evaluations/{evaluation_id}/summary/history",
    response_model=list[EvaluationImpactSummaryResponse],
)
def get_evaluation_summary_history_endpoint(
    evaluation_id: uuid.UUID,
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> list[EvaluationImpactSummaryResponse]:
    """Retrieve immutable version history for an evaluation's impact summaries."""
    items = aggregation_service.get_evaluation_summary_history(db, evaluation_id=evaluation_id)
    return [EvaluationImpactSummaryResponse.model_validate(item) for item in items]


@router.post(
    "/evaluations/{evaluation_id}/summary/rebuild",
    response_model=EvaluationImpactSummaryResponse,
)
def rebuild_evaluation_summary_endpoint(
    evaluation_id: uuid.UUID,
    user: Annotated[User, Depends(_WRITE_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> EvaluationImpactSummaryResponse:
    """Explicitly rebuild an evaluation-level impact summary from transaction summaries."""
    summary, head = aggregation_service.build_evaluation_summary(
        db, evaluation_id=evaluation_id, actor_id=user.id
    )
    resp = EvaluationImpactSummaryResponse.model_validate(summary)
    resp.lifecycle_status = head.lifecycle_status
    return resp
