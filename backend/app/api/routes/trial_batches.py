"""Read-only results of repeated trials under /api/v1/trial-batches.

Batches are started with `python -m app.cli.run_trials`: they can take many minutes.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.database.session import get_db
from app.models.user import User
from app.schemas.trial import PaginatedTrialBatchesResponse, TrialBatchSummary
from app.services import trial_service

router = APIRouter(prefix="/trial-batches", tags=["trial-batches"])

DbSession = Annotated[Session, Depends(get_db)]
Reader = Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))]


@router.get("", response_model=PaginatedTrialBatchesResponse, summary="List trial batches")
def get_batches(
    db: DbSession,
    _user: Reader,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaginatedTrialBatchesResponse:
    """List batches, newest first."""
    items, total = trial_service.list_batches(db, limit=limit, offset=offset)
    return PaginatedTrialBatchesResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/{batch_id}", response_model=TrialBatchSummary, summary="Get one trial batch")
def get_batch(batch_id: uuid.UUID, db: DbSession, _user: Reader) -> TrialBatchSummary:
    """Return the results of one batch."""
    return trial_service.get_batch(db, batch_id=batch_id)
