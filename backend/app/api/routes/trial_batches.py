"""Repeated trials under /api/v1/trial-batches.

Starting trials only queues them, because they can take many minutes. A separate worker
(`python -m app.cli.worker`) runs them.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.database.session import get_db
from app.models.user import User
from app.schemas.trial import (
    PaginatedTrialBatchesResponse,
    TrialBatchCreateRequest,
    TrialBatchSummary,
)
from app.services import trial_queue, trial_service

router = APIRouter(prefix="/trial-batches", tags=["trial-batches"])

DbSession = Annotated[Session, Depends(get_db)]
Reader = Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))]
Writer = Annotated[User, Depends(require_roles("admin", "engineer"))]


@router.post(
    "",
    response_model=TrialBatchSummary,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue a trial batch",
)
def start_batch(
    payload: TrialBatchCreateRequest, db: DbSession, current_user: Writer
) -> TrialBatchSummary:
    """Queue trials for a worker and return at once."""
    batch = trial_service.queue_trials(db, payload=payload, triggered_by=current_user.id)
    return trial_service.get_batch(db, batch_id=batch.id)


@router.post("/{batch_id}/stop", response_model=TrialBatchSummary, summary="Stop a trial batch")
def stop_batch(batch_id: uuid.UUID, db: DbSession, _user: Writer) -> TrialBatchSummary:
    """Stop now if waiting, or after the current trial if running."""
    trial_service.request_stop(db, batch_id=batch_id)
    return trial_service.get_batch(db, batch_id=batch_id)


@router.get("", response_model=PaginatedTrialBatchesResponse, summary="List trial batches")
def get_batches(
    db: DbSession,
    _user: Reader,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedTrialBatchesResponse:
    """List batches, newest first."""
    items, total = trial_service.list_batches(db, limit=limit, offset=offset)
    return PaginatedTrialBatchesResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        worker_online=trial_queue.is_worker_online(db),
    )


@router.get("/{batch_id}", response_model=TrialBatchSummary, summary="Get one trial batch")
def get_batch(batch_id: uuid.UUID, db: DbSession, _user: Reader) -> TrialBatchSummary:
    """Return the results of one batch."""
    return trial_service.get_batch(db, batch_id=batch_id)
