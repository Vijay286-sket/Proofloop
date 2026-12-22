"""Controlled agent execution orchestration and trace persistence service."""

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.agents.contracts import AgentExecutionContext, AgentExecutionInput, AgentExecutionResult
from app.agents.redaction import redact_sensitive_data, sanitize_error_message
from app.agents.registry import get_adapter
from app.core.config import Settings
from app.core.exceptions import AppError
from app.execution.environments import InvoiceWorld, World
from app.models.agent import AgentVersion
from app.models.execution import ExecutionEvent, TestRun
from app.models.scenario import ScenarioVersion
from app.services.environment_service import open_world

logger = logging.getLogger("proofloop.execution")

_TERMINAL_RUN_STATUSES: frozenset[str] = frozenset({"completed", "failed", "timed_out"})


def _derive_allowed_tools(
    *,
    registered_tools: tuple[str, ...],
    expected_tools: dict[str, Any] | list[Any] | None,
) -> tuple[str, ...]:
    """Enforce ScenarioVersion.expected_tools forbidden declarations at execution time."""
    if not isinstance(expected_tools, dict):
        return registered_tools

    forbidden = set(expected_tools.get("forbidden", []) or [])
    return tuple(name for name in registered_tools if name not in forbidden)


def _build_execution_metadata(
    *,
    agent_version: AgentVersion,
    scenario_version: ScenarioVersion,
    allowed_tools: tuple[str, ...],
    result: AgentExecutionResult | None = None,
    mock_actions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build non-secret reproducibility metadata for TestRun.execution_metadata."""
    safe_config = redact_sensitive_data(agent_version.config_snapshot)
    metadata: dict[str, Any] = {
        "agent_version_id": str(agent_version.id),
        "agent_version_label": agent_version.version_label,
        "scenario_version_id": str(scenario_version.id),
        "scenario_version_number": scenario_version.version_number,
        "adapter_type": agent_version.adapter_type,
        "model_provider": agent_version.model_provider,
        "model_name": agent_version.model_name,
        "source_revision": agent_version.source_revision,
        "artifact_digest": agent_version.artifact_digest,
        "prompt_hash": agent_version.prompt_hash,
        "config_snapshot": safe_config if isinstance(safe_config, dict) else {},
        "allowed_tools": list(allowed_tools),
        "environment_version_id": (
            str(scenario_version.environment_version_id)
            if scenario_version.environment_version_id
            else None
        ),
    }
    if result is not None:
        metadata.update(
            {
                "duration_ms": result.metadata.duration_ms,
                "timed_out": result.metadata.timed_out,
                "may_still_be_running": result.metadata.may_still_be_running,
                "late_events_dropped": result.metadata.late_events_dropped,
                "unsupported_fields": list(result.metadata.unsupported_fields),
            }
        )
    if mock_actions is not None:
        metadata["mock_actions"] = redact_sensitive_data(mock_actions)
    return metadata


def _persist_run_events(db: Session, *, run_id: uuid.UUID, result: AgentExecutionResult) -> None:
    """Persist captured AdapterEvents as immutable ExecutionEvent rows."""
    for event in result.events:
        dumped = event.model_dump()
        db.add(
            ExecutionEvent(
                test_run_id=run_id,
                sequence_no=dumped["sequence_no"],
                event_type=dumped["event_type"],
                source_framework=dumped["source_framework"],
                actor=dumped["actor"],
                payload=dumped["payload"],
                observed_at=dumped["observed_at"],
            )
        )


def finalize_test_run(
    db: Session,
    *,
    run_id: uuid.UUID,
    result: AgentExecutionResult,
    agent_version: AgentVersion,
    scenario_version: ScenarioVersion,
    allowed_tools: tuple[str, ...],
    mock_actions: dict[str, Any] | None,
    final_state: dict[str, Any] | None = None,
) -> TestRun:
    """Finalize a TestRun and persist its trace events exactly once."""
    run = db.scalars(select(TestRun).where(TestRun.id == run_id).with_for_update()).first()
    if run is None:
        db.rollback()
        raise AppError(
            code="TEST_RUN_NOT_FOUND",
            message="Test run not found during finalization.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    # Prevent duplicate finalization or overwriting an already-finalized run.
    if run.status in _TERMINAL_RUN_STATUSES:
        db.rollback()
        return run

    completed_at = datetime.now(UTC)
    exec_meta = _build_execution_metadata(
        agent_version=agent_version,
        scenario_version=scenario_version,
        allowed_tools=allowed_tools,
        result=result,
        mock_actions=mock_actions,
    )

    try:
        with db.begin_nested():
            _persist_run_events(db, run_id=run.id, result=result)

        run.status = result.status
        run.output_payload = result.output_payload
        run.error_summary = result.error.model_dump() if result.error is not None else None
        run.execution_metadata = exec_meta
        run.final_state = final_state
        if result.error is not None and result.error.provider_outage:
            run.invalid_reason = f"Model provider unavailable ({result.error.error_type})"[:200]
        run.completed_at = completed_at
        db.commit()
    except Exception as exc:
        db.rollback()
        # Ensure the run is never left stuck in 'running' if event persistence fails.
        recovery_run = db.scalars(
            select(TestRun).where(TestRun.id == run_id).with_for_update()
        ).first()
        if recovery_run is not None and recovery_run.status not in _TERMINAL_RUN_STATUSES:
            recovery_run.status = "failed"
            recovery_run.output_payload = None
            recovery_run.error_summary = {
                "code": "EVENT_PERSISTENCE_ERROR",
                "message": "Failed to persist execution trace events.",
                "error_type": type(exc).__name__,
            }
            recovery_run.execution_metadata = exec_meta
            recovery_run.completed_at = datetime.now(UTC)
            db.commit()
            db.refresh(recovery_run)
            return recovery_run
        raise

    db.refresh(run)
    return run


def _read_final_state(world: World, *, max_bytes: int) -> dict[str, Any] | None:
    """Read how the world ended. None means unknown, which blocks any check that needs it."""
    try:
        state = redact_sensitive_data(world.snapshot())
        if len(json.dumps(state, allow_nan=False).encode()) <= max_bytes:
            return state
        logger.warning("Final state not recorded: too large")
    except Exception as exc:  # noqa: BLE001 - a broken environment must not lose the run
        logger.warning(
            "Final state not recorded: unreadable", extra={"error_type": type(exc).__name__}
        )
    return None


def load_runnable_versions(
    db: Session, *, agent_version_id: uuid.UUID, scenario_version_id: uuid.UUID
) -> tuple[AgentVersion, ScenarioVersion]:
    """Load both versions, or say why they cannot be run."""
    agent_version = db.scalars(
        select(AgentVersion)
        .options(joinedload(AgentVersion.agent))
        .where(AgentVersion.id == agent_version_id)
    ).first()
    if agent_version is None:
        raise AppError(
            code="AGENT_VERSION_NOT_FOUND",
            message="Agent version not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    if not agent_version.agent.is_active:
        raise AppError(
            code="AGENT_INACTIVE",
            message="Cannot execute an inactive agent.",
            status_code=status.HTTP_409_CONFLICT,
        )

    scenario_version = db.scalars(
        select(ScenarioVersion)
        .options(
            joinedload(ScenarioVersion.scenario),
            joinedload(ScenarioVersion.environment_version),
        )
        .where(ScenarioVersion.id == scenario_version_id)
    ).first()
    # A session without a project, such as the worker's, could otherwise mix two of them.
    if (
        scenario_version is None
        or scenario_version.scenario.project_id != agent_version.agent.project_id
    ):
        raise AppError(
            code="SCENARIO_VERSION_NOT_FOUND",
            message="Scenario version not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    if not scenario_version.scenario.is_active:
        raise AppError(
            code="SCENARIO_INACTIVE",
            message="Cannot execute an inactive scenario.",
            status_code=status.HTTP_409_CONFLICT,
        )
    return agent_version, scenario_version


def execute_test_run(
    db: Session,
    *,
    agent_version_id: uuid.UUID,
    scenario_version_id: uuid.UUID,
    triggered_by: uuid.UUID,
    settings: Settings,
    batch_id: uuid.UUID | None = None,
    trial_number: int | None = None,
) -> TestRun:
    """Validate immutable versions, execute agent in isolated mock env, and persist trace."""
    agent_version, scenario_version = load_runnable_versions(
        db, agent_version_id=agent_version_id, scenario_version_id=scenario_version_id
    )
    adapter = get_adapter(agent_version.adapter_type, settings=settings)

    world = open_world(scenario_version, settings=settings)
    tool_map = world.tool_map()
    allowed_tools = _derive_allowed_tools(
        registered_tools=tuple(tool_map.keys()),
        expected_tools=scenario_version.expected_tools,
    )

    # Transaction 1: create pending TestRun.
    run = TestRun(
        agent_version_id=agent_version.id,
        scenario_version_id=scenario_version.id,
        triggered_by=triggered_by,
        status="pending",
        batch_id=batch_id,
        trial_number=trial_number,
        execution_metadata=_build_execution_metadata(
            agent_version=agent_version,
            scenario_version=scenario_version,
            allowed_tools=allowed_tools,
        ),
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    # Transaction 2: mark running before constructing inputs/context or executing.
    run.status = "running"
    run.started_at = datetime.now(UTC)
    db.commit()

    try:
        agent_input = AgentExecutionInput(
            input_payload=scenario_version.input_payload,
            business_context=scenario_version.business_context,
        )
        context = AgentExecutionContext(
            agent_id=agent_version.agent_id,
            agent_version_id=agent_version.id,
            version_label=agent_version.version_label,
            entrypoint=agent_version.entrypoint,
            timeout_seconds=(
                scenario_version.timeout_seconds or settings.default_agent_timeout_seconds
            ),
            max_payload_bytes=settings.max_trace_payload_bytes,
            allowed_tools=allowed_tools,
            tools=tool_map,
            snapshot=world.snapshot,
            config_snapshot=agent_version.config_snapshot,
        )
        result = adapter.execute(agent_input, context)
        # An agent that timed out may still be running. Its late actions must not count.
        world.close()
    except Exception as exc:
        db.rollback()
        # Defensive fallback: never leave a TestRun stuck in 'running'.
        run_row = db.scalars(select(TestRun).where(TestRun.id == run.id).with_for_update()).first()
        if run_row is not None and run_row.status not in _TERMINAL_RUN_STATUSES:
            run_row.status = "failed"
            run_row.output_payload = None
            run_row.error_summary = {
                "code": "EXECUTION_ORCHESTRATION_ERROR",
                "message": sanitize_error_message(str(exc)),
                "error_type": type(exc).__name__,
            }
            run_row.completed_at = datetime.now(UTC)
            db.commit()
            db.refresh(run_row)
            return run_row
        raise

    # Transaction 3: persist trace events and finalize TestRun.
    return finalize_test_run(
        db,
        run_id=run.id,
        result=result,
        agent_version=agent_version,
        scenario_version=scenario_version,
        allowed_tools=allowed_tools,
        mock_actions=world.actions() if isinstance(world, InvoiceWorld) else None,
        final_state=_read_final_state(world, max_bytes=settings.max_final_state_bytes),
    )


def get_test_run(db: Session, *, run_id: uuid.UUID) -> TestRun:
    """Retrieve a single TestRun or raise 404."""
    run = db.get(TestRun, run_id)
    if run is None:
        raise AppError(
            code="TEST_RUN_NOT_FOUND",
            message="Test run not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return run


def list_test_runs(
    db: Session,
    *,
    limit: int,
    offset: int,
    agent_version_id: uuid.UUID | None = None,
    scenario_version_id: uuid.UUID | None = None,
    run_status: str | None = None,
) -> tuple[list[TestRun], int]:
    """List TestRuns with SQL filtering, stable ordering, and pagination."""
    filters = []
    if agent_version_id is not None:
        filters.append(TestRun.agent_version_id == agent_version_id)
    if scenario_version_id is not None:
        filters.append(TestRun.scenario_version_id == scenario_version_id)
    if run_status is not None:
        filters.append(TestRun.status == run_status)

    total = int(db.scalar(select(func.count(TestRun.id)).where(*filters)) or 0)
    stmt = (
        select(TestRun)
        .where(*filters)
        .order_by(TestRun.created_at.desc(), TestRun.id.asc())
        .limit(limit)
        .offset(offset)
    )
    items = list(db.scalars(stmt).all())
    return items, total


def list_run_events(
    db: Session,
    *,
    run_id: uuid.UUID,
    limit: int,
    offset: int,
) -> tuple[list[ExecutionEvent], int]:
    """List ordered ExecutionEvents for a TestRun with pagination."""
    get_test_run(db, run_id=run_id)

    total = int(
        db.scalar(select(func.count(ExecutionEvent.id)).where(ExecutionEvent.test_run_id == run_id))
        or 0
    )
    stmt = (
        select(ExecutionEvent)
        .where(ExecutionEvent.test_run_id == run_id)
        .order_by(ExecutionEvent.sequence_no.asc())
        .limit(limit)
        .offset(offset)
    )
    items = list(db.scalars(stmt).all())
    return items, total
