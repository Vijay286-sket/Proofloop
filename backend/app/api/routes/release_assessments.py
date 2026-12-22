"""FastAPI routes for Release Assessment Engine (/api/v1/release-assessments)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.database.session import get_db
from app.models.release_assessment import ReleaseAssessment
from app.models.user import User
from app.schemas.release_assessment import (
    ReleaseAssessmentComparisonResponse,
    ReleaseAssessmentCreateRequest,
    ReleaseAssessmentEvidenceResponse,
    ReleaseAssessmentListResponse,
    ReleaseAssessmentResponse,
)
from app.services import release_assessment_service

router = APIRouter(prefix="/release-assessments", tags=["release-assessments"])

_READ_ROLES = require_roles("admin", "engineer", "stakeholder", "viewer")
_WRITE_ROLES = require_roles("admin", "engineer")


@router.post(
    "",
    response_model=ReleaseAssessmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_release_assessment_endpoint(
    payload: ReleaseAssessmentCreateRequest,
    user: Annotated[User, Depends(_WRITE_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> ReleaseAssessmentResponse:
    """Create an immutable release recommendation for an AgentVersion."""
    item = release_assessment_service.create_release_assessment(
        db,
        agent_version_id=payload.agent_version_id,
        evaluation_ids=payload.evaluation_ids,
        required_scenario_version_ids=payload.required_scenario_version_ids,
        thresholds_config=payload.thresholds_config,
        assessed_by=user.id,
    )
    return ReleaseAssessmentResponse.model_validate(item)


@router.get("", response_model=ReleaseAssessmentListResponse)
def list_release_assessments_endpoint(
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReleaseAssessmentListResponse:
    """List release assessments with pagination."""
    total = db.scalar(select(func.count(ReleaseAssessment.id)))
    items = list(
        db.scalars(
            select(ReleaseAssessment)
            .order_by(ReleaseAssessment.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    return ReleaseAssessmentListResponse(
        items=[ReleaseAssessmentResponse.model_validate(item) for item in items],
        total=int(total or 0),
        limit=limit,
        offset=offset,
    )


@router.get("/compare", response_model=ReleaseAssessmentComparisonResponse)
def compare_release_assessments_endpoint(
    left_id: Annotated[uuid.UUID, Query()],
    right_id: Annotated[uuid.UUID, Query()],
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> ReleaseAssessmentComparisonResponse:
    """Compare two release assessments (including across agent versions)."""
    diff = release_assessment_service.compare_release_assessments(
        db, left_id=left_id, right_id=right_id
    )
    return ReleaseAssessmentComparisonResponse(**diff)


@router.get(
    "/agent-versions/{agent_version_id}/history",
    response_model=ReleaseAssessmentListResponse,
)
def get_release_assessment_history_endpoint(
    agent_version_id: uuid.UUID,
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReleaseAssessmentListResponse:
    """Retrieve immutable release assessment history for an AgentVersion."""
    items, total = release_assessment_service.get_release_assessment_history(
        db, agent_version_id=agent_version_id, limit=limit, offset=offset
    )
    return ReleaseAssessmentListResponse(
        items=[ReleaseAssessmentResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{assessment_id}", response_model=ReleaseAssessmentResponse)
def get_release_assessment_endpoint(
    assessment_id: uuid.UUID,
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> ReleaseAssessmentResponse:
    """Retrieve a single immutable release assessment."""
    item = release_assessment_service.get_release_assessment(db, assessment_id=assessment_id)
    return ReleaseAssessmentResponse.model_validate(item)


@router.get("/{assessment_id}/evidence", response_model=ReleaseAssessmentEvidenceResponse)
def get_release_assessment_evidence_endpoint(
    assessment_id: uuid.UUID,
    _user: Annotated[User, Depends(_READ_ROLES)],
    db: Annotated[Session, Depends(get_db)],
) -> ReleaseAssessmentEvidenceResponse:
    """Retrieve exact linked evaluations, impact summaries, policies, and evidence references."""
    item = release_assessment_service.get_release_assessment(db, assessment_id=assessment_id)
    summary = item.summary or {}
    return ReleaseAssessmentEvidenceResponse(
        assessment_id=item.id,
        agent_version_id=item.agent_version_id,
        version_number=item.version_number,
        status=item.status,
        evaluation_ids=[link.evaluation_id for link in item.evaluation_links],
        impact_summary_references=list(summary.get("impact_summary_references") or []),
        policy_version_ids=[uuid.UUID(p) for p in (summary.get("policy_version_ids") or [])],
        evidence_references=list(summary.get("evidence_references") or []),
    )
