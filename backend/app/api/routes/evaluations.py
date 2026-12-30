"""Deterministic Evaluation Engine REST endpoints under /api/v1/evaluations."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.database.session import get_db
from app.models.evaluation import Evaluation
from app.models.user import User
from app.schemas.evaluation import (
    EvaluationCreateRequest,
    EvaluationResponse,
    EvidenceEventResponse,
    PaginatedEvaluationResultsResponse,
)
from app.services.evaluation_service import (
    create_evaluation,
    get_evaluation,
    list_evaluation_results,
    list_result_evidence,
)

router = APIRouter(prefix="/evaluations", tags=["evaluations"])


@router.post(
    "",
    response_model=EvaluationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Evaluate a completed, failed, or timed-out TestRun deterministically",
)
def start_evaluation(
    payload: EvaluationCreateRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer"))],
) -> EvaluationResponse:
    """Run deterministic evaluators against a terminal TestRun and persist results."""
    return create_evaluation(
        db, test_run_id=payload.test_run_id, llm_provider=request.app.state.llm
    )


@router.get(
    "",
    response_model=list[EvaluationResponse],
    status_code=status.HTTP_200_OK,
    summary="List evaluations with pagination",
)
def list_evaluations(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[EvaluationResponse]:
    rows = list(
        db.scalars(
            select(Evaluation).order_by(Evaluation.created_at.desc()).limit(limit).offset(offset)
        )
    )
    return [get_evaluation(db, evaluation_id=row.id) for row in rows]


@router.get(
    "/{evaluation_id}",
    response_model=EvaluationResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve an evaluation summary and score",
)
def get_single_evaluation(
    evaluation_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
) -> EvaluationResponse:
    """Retrieve a persisted Evaluation."""
    return get_evaluation(db, evaluation_id=evaluation_id)


@router.get(
    "/{evaluation_id}/results",
    response_model=PaginatedEvaluationResultsResponse,
    status_code=status.HTTP_200_OK,
    summary="List criterion-level results for an evaluation",
)
def get_evaluation_results(
    evaluation_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedEvaluationResultsResponse:
    """List paginated EvaluationResults for an evaluation."""
    items, total = list_evaluation_results(
        db,
        evaluation_id=evaluation_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedEvaluationResultsResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{evaluation_id}/results/{result_id}/evidence",
    response_model=list[EvidenceEventResponse],
    status_code=status.HTTP_200_OK,
    summary="Retrieve ordered execution evidence for an evaluation result",
)
def get_result_evidence(
    evaluation_id: uuid.UUID,
    result_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))],
) -> list[EvidenceEventResponse]:
    """Retrieve ordered ExecutionEvent evidence for a specific EvaluationResult."""
    return list_result_evidence(
        db,
        evaluation_id=evaluation_id,
        result_id=result_id,
    )
