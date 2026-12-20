"""Pydantic v2 schemas for the deterministic Agent Evaluation Engine (/api/v1/evaluations)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class EvaluationCreateRequest(BaseModel):
    """Request to deterministically evaluate a terminal TestRun."""

    model_config = ConfigDict(extra="forbid")

    test_run_id: uuid.UUID


class EvaluationSummary(BaseModel):
    """Transparent breakdown of evaluation counts and mandatory-failure status."""

    total_criteria: int
    evaluable_criteria: int
    passed_criteria: int
    failed_criteria: int
    unevaluable_criteria: int
    mandatory_failed_count: int
    advisory_failed_count: int
    has_mandatory_failures: bool


class EvaluationResponse(BaseModel):
    """Evaluation header, deterministic score, and summary."""

    id: uuid.UUID
    test_run_id: uuid.UUID
    agent_version_id: uuid.UUID
    evaluator_version: str
    status: Literal["passed", "failed", "error"]
    score: float | None
    summary: EvaluationSummary
    llm_used: bool
    created_at: datetime


class EvaluationResultResponse(BaseModel):
    """Single evaluated criterion outcome with expected/actual comparison."""

    id: uuid.UUID
    evaluation_id: uuid.UUID
    policy_version_id: uuid.UUID | None
    criterion_code: str
    criterion_type: str
    status: Literal["passed", "failed", "unevaluable"]
    outcome: Literal["pass", "fail", "error", "not_applicable"]
    severity: Literal["mandatory", "advisory"]
    expected_value: Any
    actual_value: Any
    explanation: str
    evidence_count: int
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class PaginatedEvaluationResultsResponse(BaseModel):
    """Paginated EvaluationResult list."""

    items: list[EvaluationResultResponse]
    total: int
    limit: int
    offset: int


class EvidenceEventResponse(BaseModel):
    """ExecutionEvent evidence record linked to an EvaluationResult."""

    execution_event_id: uuid.UUID
    test_run_id: uuid.UUID
    sequence_no: int
    event_type: str
    source_framework: str
    observed_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)
    evidence_role: str
