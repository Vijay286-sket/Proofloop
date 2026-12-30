"""Schemas for repeated trials (/api/v1/trial-batches)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TrialBatchCreateRequest(BaseModel):
    """Ask for one test to be run several times."""

    model_config = ConfigDict(extra="forbid")

    agent_version_id: uuid.UUID
    scenario_version_id: uuid.UUID
    planned_trials: int = Field(ge=1, le=100)
    min_valid_trials: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def check_minimum(self) -> "TrialBatchCreateRequest":
        """Reject a minimum that could never be reached."""
        if self.min_valid_trials is not None and self.min_valid_trials > self.planned_trials:
            raise ValueError("min_valid_trials cannot be more than planned_trials.")
        return self


class CheckTally(BaseModel):
    """How often one check passed across the valid trials."""

    criterion_code: str
    description: str | None
    harm: str | None
    is_mandatory: bool
    passed: int
    failed: int
    not_applicable: int
    errors: int


class TrialResult(BaseModel):
    """One trial. Invalid trials have no evaluation."""

    trial_number: int
    run_id: uuid.UUID
    run_status: str
    evaluation_id: uuid.UUID | None
    passed: bool | None
    failed_checks: list[str]
    invalid_reason: str | None


class TrialBatchSummary(BaseModel):
    """What the results page needs, worked out from the stored evaluations."""

    id: uuid.UUID
    agent_name: str
    agent_version_id: uuid.UUID
    version_label: str
    model_name: str | None
    scenario_name: str
    scenario_version_id: uuid.UUID
    scenario_version_number: int
    status: str
    stop_requested: bool
    stop_reason: str | None
    planned_trials: int
    valid_trials: int
    invalid_trials: int
    failed_trials: int
    # Only when no trial failed: the highest true failure rate that still fits the
    # results, at 95% confidence.
    failure_rate_upper_bound: float | None
    recommendation: str | None
    rationale: str | None
    blocking_issues: list[str]
    insufficiency_issues: list[str]
    checks: list[CheckTally]
    trials: list[TrialResult]
    created_at: datetime
    completed_at: datetime | None


class PaginatedTrialBatchesResponse(BaseModel):
    """Paginated list of trial batches."""

    items: list[TrialBatchSummary]
    total: int
    limit: int
    offset: int
    # False means that queued trials will wait until somebody starts a worker.
    worker_online: bool
