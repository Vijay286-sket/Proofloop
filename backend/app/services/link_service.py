"""Hand trials to agents on other machines and record what they do."""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.redaction import redact_sensitive_data, sanitize_error_message
from app.core.config import Settings
from app.core.exceptions import AppError
from app.intelligence.llm import build_provider
from app.models.agent import AgentVersion
from app.models.execution import TestRun
from app.models.trial import TrialBatch
from app.schemas.link import ClaimedRun
from app.services import live_runs, trial_service
from app.services.execution_service import StartedRun, start_run
from app.services.trial_queue import ACTIVE_STATUSES

_OPEN = ("pending", "running")
# Kept between a claim and its completion, so that the run is stored the same way it began.
_STARTED: dict[uuid.UUID, StartedRun] = {}


def claim(db: Session, *, agent_version_id: uuid.UUID, settings: Settings) -> ClaimedRun | None:
    """Start the next waiting trial of an agent version, if there is one."""
    version = db.scalar(select(AgentVersion).where(AgentVersion.id == agent_version_id))
    if version is None or version.adapter_type != "sdk":
        raise AppError(
            code="AGENT_VERSION_NOT_FOUND",
            message="No agent version that connects itself has this id in this project.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    batches = db.scalars(
        select(TrialBatch)
        .where(TrialBatch.agent_version_id == version.id, TrialBatch.status.in_(ACTIVE_STATUSES))
        .order_by(TrialBatch.created_at, TrialBatch.id)
    ).all()
    for batch in batches:
        claimed = _claim_from(db, batch.id, settings=settings)
        if claimed is not None:
            return claimed
    return None


def _claim_from(db: Session, batch_id: uuid.UUID, *, settings: Settings) -> ClaimedRun | None:
    # Locked until the run exists, so that two clients cannot take the same trial.
    batch = db.scalar(
        select(TrialBatch)
        .where(TrialBatch.id == batch_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if batch is None or batch.status not in ACTIVE_STATUSES:
        db.rollback()
        return None
    runs = db.scalars(
        select(TestRun).where(TestRun.batch_id == batch.id).order_by(TestRun.trial_number)
    ).all()
    for run in runs:
        if run.status in _OPEN and not _settle_open_run(db, batch, run):
            db.rollback()
            return None
    if trial_service.continue_or_finish(db, batch):
        return None
    count = max((run.trial_number for run in runs), default=0)
    batch.status = "running"
    started = start_run(
        db,
        agent_version_id=batch.agent_version_id,
        scenario_version_id=batch.scenario_version_id,
        triggered_by=batch.triggered_by,
        settings=settings,
        batch_id=batch.id,
        trial_number=count + 1,
    )
    context, agent_input = started.context(), started.agent_input()
    _STARTED[started.run.id] = started
    live_runs.open_run(
        started.run.id, agent_input=agent_input, context=context, world=started.world
    )
    safe_config = redact_sensitive_data(context.config_snapshot)
    return ClaimedRun(
        run_id=started.run.id,
        input=agent_input.input_payload,
        business_context=agent_input.business_context,
        config=safe_config if isinstance(safe_config, dict) else {},
        tools=context.tool_definitions,
        timeout_seconds=context.timeout_seconds,
    )


def _settle_open_run(db: Session, batch: TrialBatch, run: TestRun) -> bool:
    """Close a run that will never be completed. False means that it is still going."""
    live = live_runs.get(run.id)
    if live is None:
        run.status = "failed"
        run.invalid_reason = "Interrupted: ProofLoop restarted during this trial."
        run.completed_at = datetime.now(UTC)
        db.commit()
        return True
    if not live.result.done():
        return False
    # It ran out of time without the client coming back.
    _close(db, run.id, output=None, error=None)
    return True


def call_tool(
    db: Session, *, run_id: uuid.UUID, tool: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Carry out one action in the run's practice world."""
    _require_run(db, run_id)
    live = live_runs.get(run_id)
    answer = live.call(tool, arguments) if live else None
    if answer is None:
        raise _closed()
    return answer


def complete(
    db: Session, *, run_id: uuid.UUID, output: dict[str, Any] | None, error: str | None
) -> TestRun:
    """Record the agent's final answer, or its failure, and judge the trial."""
    run = _require_run(db, run_id)
    if run.status not in _OPEN or live_runs.get(run_id) is None:
        raise _closed()
    return _close(db, run_id, output=output, error=sanitize_error_message(error) if error else None)


def _close(
    db: Session, run_id: uuid.UUID, *, output: dict[str, Any] | None, error: str | None
) -> TestRun:
    live, started = live_runs.get(run_id), _STARTED.pop(run_id, None)
    if live is None or started is None:
        raise _closed()
    result = live.finish(output=output, error=error)
    live_runs.forget(run_id)
    run = started.finish(db, result)
    batch = db.get(TrialBatch, run.batch_id)
    if batch is not None:
        trial_service.record_finished_trial(db, batch, run, build_provider(started.settings))
    return run


def _require_run(db: Session, run_id: uuid.UUID) -> TestRun:
    """Load a run of this project, or refuse."""
    run = db.scalar(select(TestRun).where(TestRun.id == run_id))
    if run is None:
        raise AppError(
            code="TEST_RUN_NOT_FOUND",
            message="Test run not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return run


def _closed() -> AppError:
    return AppError(
        code="RUN_CLOSED",
        message="This run has ended. Claim the next one.",
        status_code=status.HTTP_409_CONFLICT,
    )
