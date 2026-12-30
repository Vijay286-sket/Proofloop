"""Pydantic schemas for Release Assessment Engine (Phase 9)."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ReleaseThresholdsConfig(BaseModel):
    """Explicit policy-configured thresholds for release readiness decisions."""

    model_config = ConfigDict(extra="allow")

    max_exposure_by_currency: dict[str, Decimal] = Field(default_factory=dict)
    allow_advisory_failures: bool = True
    require_current_impact_summaries: bool = True
    forbidden_tool_blocks_release: bool = True
    # For trial batches. None means every planned trial must be valid.
    min_valid_trials: int | None = Field(default=None, ge=1)


class ReleaseAssessmentCreateRequest(BaseModel):
    """Request to generate an immutable release assessment for an AgentVersion."""

    agent_version_id: uuid.UUID
    evaluation_ids: list[uuid.UUID] | None = None
    required_scenario_version_ids: list[uuid.UUID] = Field(default_factory=list)
    thresholds_config: ReleaseThresholdsConfig = Field(default_factory=ReleaseThresholdsConfig)


class ReleaseAssessmentResponse(BaseModel):
    """Immutable release assessment recommendation and evidence summary."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_version_id: uuid.UUID
    version_number: int
    status: str
    thresholds_config: dict[str, Any]
    summary: dict[str, Any]
    conditions: list[Any]
    rationale: str
    assessed_by: uuid.UUID
    created_at: datetime


class ReleaseAssessmentListResponse(BaseModel):
    items: list[ReleaseAssessmentResponse]
    total: int
    limit: int
    offset: int


class ReleaseAssessmentComparisonResponse(BaseModel):
    left_assessment_id: uuid.UUID
    right_assessment_id: uuid.UUID
    left_agent_version_id: uuid.UUID
    right_agent_version_id: uuid.UUID
    left_status: str
    right_status: str
    status_changed: bool
    blockers_added: list[str]
    blockers_resolved: list[str]
    left_exposure_by_currency: dict[str, str]
    right_exposure_by_currency: dict[str, str]
    summary_diff: dict[str, Any]


class ReleaseAssessmentEvidenceResponse(BaseModel):
    assessment_id: uuid.UUID
    agent_version_id: uuid.UUID
    version_number: int
    status: str
    evaluation_ids: list[uuid.UUID]
    impact_summary_references: list[dict[str, Any]]
    policy_version_ids: list[uuid.UUID]
    evidence_references: list[dict[str, Any]]
