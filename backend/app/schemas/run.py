"""Pydantic v2 request and response schemas for Controlled Agent Execution (/api/v1/runs)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

RunStatus = Literal["pending", "running", "completed", "failed", "timed_out"]


class TestRunCreateRequest(BaseModel):
    """Execution request binding an immutable AgentVersion and ScenarioVersion."""

    model_config = ConfigDict(extra="forbid")

    agent_version_id: uuid.UUID
    scenario_version_id: uuid.UUID


class TestRunResponse(BaseModel):
    """TestRun status, output, error summary, and reproducibility metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_version_id: uuid.UUID
    scenario_version_id: uuid.UUID
    triggered_by: uuid.UUID | None
    status: RunStatus
    output_payload: dict[str, Any] | None
    error_summary: dict[str, Any] | None
    execution_metadata: dict[str, Any]
    batch_id: uuid.UUID | None
    trial_number: int | None
    final_state: dict[str, Any] | None
    invalid_reason: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime


class PaginatedTestRunsResponse(BaseModel):
    """Paginated list of TestRuns."""

    items: list[TestRunResponse]
    total: int
    limit: int
    offset: int


class ExecutionEventResponse(BaseModel):
    """Ordered, immutable ExecutionEvent trace record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    test_run_id: uuid.UUID
    sequence_no: int
    event_type: str
    source_framework: str
    actor: str | None
    payload: dict[str, Any]
    observed_at: datetime
    created_at: datetime


class PaginatedExecutionEventsResponse(BaseModel):
    """Paginated ordered list of ExecutionEvents for a TestRun."""

    items: list[ExecutionEventResponse]
    total: int
    limit: int
    offset: int
