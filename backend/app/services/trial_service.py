"""Run the same test many times and report how often each check fails."""

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.config import Settings
from app.core.exceptions import AppError
from app.intelligence.llm import LlmProvider, build_provider
from app.models.agent import AgentVersion
from app.models.business_impact import EvaluationImpactSummary
from app.models.evaluation import Evaluation
from app.models.execution import TestRun
from app.models.scenario import ScenarioVersion
from app.models.trial import TrialBatch
from app.schemas.release_assessment import ReleaseThresholdsConfig
from app.schemas.trial import (
    CheckTally,
    TrialBatchCreateRequest,
    TrialBatchSummary,
    TrialResult,
)
from app.services import aggregation_service, evaluation_service, impact_service
from app.services.execution_service import execute_test_run, load_runnable_versions
from app.services.release_assessment_service import create_release_assessment
from app.services.trial_queue import ACTIVE_STATUSES, batch_lock

logger = logging.getLogger("proofloop.trials")

# Stop early when the model provider is down, instead of repeating a hopeless call.
MAX_INVALID_IN_A_ROW = 3
_STOPPED_ON_REQUEST = "A user requested it."


def queue_trials(
    db: Session, *, payload: TrialBatchCreateRequest, triggered_by: uuid.UUID
) -> TrialBatch:
    """Record a request for trials. A worker runs them later."""
    load_runnable_versions(
        db,
        agent_version_id=payload.agent_version_id,
        scenario_version_id=payload.scenario_version_id,
    )
    batch = TrialBatch(**payload.model_dump(), triggered_by=triggered_by, status="queued")
    db.add(batch)
    db.commit()
    return batch


def request_stop(db: Session, *, batch_id: uuid.UUID) -> None:
    """Stop a waiting batch now, or a running one after its current trial."""
    batch = _locked_row(db, batch_id)
    if batch.status not in ACTIVE_STATUSES:
        db.rollback()
        raise AppError(
            code="TRIAL_BATCH_FINISHED",
            message="These trials have already ended.",
            status_code=status.HTTP_409_CONFLICT,
        )
    batch.stop_requested = True
    if batch.status == "queued":
        batch.status = "stopped"
        batch.stop_reason = _STOPPED_ON_REQUEST
        batch.completed_at = datetime.now(UTC)
    db.commit()


def run_batch(
    db: Session,
    *,
    batch_id: uuid.UUID,
    settings: Settings,
    on_trial: Callable[[TestRun], None] = lambda run: None,
) -> TrialBatch:
    """Run what is left of a batch, whether it is new or was interrupted."""
    with batch_lock(db, batch_id) as mine:
        if not mine:
            raise AppError(
                code="TRIAL_BATCH_BUSY",
                message="Another worker is running this batch.",
                status_code=status.HTTP_409_CONFLICT,
            )
        return _run_locked(db, batch_id=batch_id, settings=settings, on_trial=on_trial)


def run_trials(
    db: Session,
    *,
    agent_version_id: uuid.UUID,
    scenario_version_id: uuid.UUID,
    planned_trials: int,
    triggered_by: uuid.UUID,
    settings: Settings,
    min_valid_trials: int | None = None,
    on_trial: Callable[[TestRun], None] = lambda run: None,
) -> TrialBatch:
    """Create a batch and run it right here, without a worker."""
    load_runnable_versions(
        db, agent_version_id=agent_version_id, scenario_version_id=scenario_version_id
    )
    batch_id = uuid.uuid4()
    # Locked before it exists, so that a worker cannot take it first.
    with batch_lock(db, batch_id):
        db.add(
            TrialBatch(
                id=batch_id,
                agent_version_id=agent_version_id,
                scenario_version_id=scenario_version_id,
                planned_trials=planned_trials,
                min_valid_trials=min_valid_trials,
                triggered_by=triggered_by,
                status="running",
            )
        )
        db.commit()
        try:
            return _run_locked(db, batch_id=batch_id, settings=settings, on_trial=on_trial)
        except BaseException:  # including Ctrl+C
            db.rollback()
            _finish(db, _locked_row(db, batch_id), stop_reason="The command was interrupted.")
            raise


def close_crashed_batch(db: Session, *, batch_id: uuid.UUID) -> None:
    """End a batch whose process crashed, so that it is not retried forever."""
    reason = "The process running these trials crashed."
    db.rollback()
    with batch_lock(db, batch_id) as mine:
        batch = _locked_row(db, batch_id)
        if not mine or batch.status not in ACTIVE_STATUSES:
            db.rollback()
            return
        try:
            _finish(db, batch, stop_reason=reason)
        except Exception:
            logger.exception("Could not assess a crashed batch")
            db.rollback()
            batch = _locked_row(db, batch_id)
            batch.status, batch.stop_reason = "stopped", reason
            batch.completed_at = datetime.now(UTC)
            db.commit()


def _locked_row(db: Session, batch_id: uuid.UUID) -> TrialBatch:
    batch = db.scalar(
        select(TrialBatch)
        .where(TrialBatch.id == batch_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if batch is None:
        db.rollback()
        raise _not_found()
    return batch


def record_finished_trial(
    db: Session, batch: TrialBatch, run: TestRun, llm_provider: LlmProvider | None = None
) -> None:
    """Judge one trial of a batch whose agent connects itself, then end the batch if done."""
    _judge(db, batch, run, llm_provider)
    continue_or_finish(db, batch)


def continue_or_finish(db: Session, batch: TrialBatch) -> bool:
    """End the batch if no further trial should start. Tells whether it ended."""
    db.refresh(batch)
    if batch.status not in ACTIVE_STATUSES:
        return True
    runs = _runs(db, batch)
    reason = _reason_to_stop(batch, runs)
    if reason is None and len(runs) < batch.planned_trials:
        return False
    _finish(db, batch, stop_reason=reason)
    return True


def _reason_to_stop(batch: TrialBatch, runs: list[TestRun]) -> str | None:
    """Why a batch should end before all its trials ran, if it should."""
    if len(runs) >= batch.planned_trials:
        return None
    if batch.stop_requested:
        return _STOPPED_ON_REQUEST
    recent = [run.invalid_reason for run in runs[-MAX_INVALID_IN_A_ROW:]]
    if len(recent) == MAX_INVALID_IN_A_ROW and all(recent):
        return f"{MAX_INVALID_IN_A_ROW} invalid trials in a row. {recent[-1]}"
    return None


def _runs(db: Session, batch: TrialBatch) -> list[TestRun]:
    return list(
        db.scalars(
            select(TestRun).where(TestRun.batch_id == batch.id).order_by(TestRun.trial_number)
        )
    )


def _run_locked(
    db: Session,
    *,
    batch_id: uuid.UUID,
    settings: Settings,
    on_trial: Callable[[TestRun], None],
) -> TrialBatch:
    batch = _locked_row(db, batch_id)
    if batch.status not in ACTIVE_STATUSES:
        db.rollback()
        return batch
    batch.status = "running"
    db.commit()
    _settle(db, batch, build_provider(settings))

    while True:
        # Read afresh: somebody may have asked to stop.
        db.refresh(batch)
        runs = _runs(db, batch)
        stop_reason = _reason_to_stop(batch, runs)
        if stop_reason or len(runs) >= batch.planned_trials:
            break
        try:
            run = execute_test_run(
                db,
                agent_version_id=batch.agent_version_id,
                scenario_version_id=batch.scenario_version_id,
                triggered_by=batch.triggered_by,
                settings=settings,
                batch_id=batch.id,
                trial_number=runs[-1].trial_number + 1 if runs else 1,
            )
        except AppError as exc:  # it cannot run at all, such as a changed environment
            db.rollback()
            stop_reason = exc.message
            break
        _judge(db, batch, run, build_provider(settings))
        on_trial(run)

    _finish(db, batch, stop_reason=stop_reason)
    return batch


def _settle(db: Session, batch: TrialBatch, llm_provider: LlmProvider | None = None) -> None:
    """Tidy up after an interruption: close unfinished trials and judge finished ones."""
    for run in _runs(db, batch):
        if run.status in ("pending", "running"):
            run.status = "failed"
            run.invalid_reason = "Interrupted: the worker stopped during this trial."
            run.completed_at = datetime.now(UTC)
            db.commit()
        _judge(db, batch, run, llm_provider)


def _judge(
    db: Session, batch: TrialBatch, run: TestRun, llm_provider: LlmProvider | None = None
) -> None:
    """Evaluate a valid trial. Does nothing for the parts that are already done."""
    if run.invalid_reason is not None:
        return
    evaluation_id = db.scalar(select(Evaluation.id).where(Evaluation.test_run_id == run.id))
    if evaluation_id is None:
        evaluation_id = evaluation_service.create_evaluation(
            db, test_run_id=run.id, llm_provider=llm_provider
        ).id
    summarized = select(EvaluationImpactSummary.id).where(
        EvaluationImpactSummary.evaluation_id == evaluation_id
    )
    if db.scalar(summarized.limit(1)) is None:
        impact_service.calculate_impacts_for_evaluation(db, evaluation_id=evaluation_id)
        aggregation_service.build_evaluation_summary(
            db, evaluation_id=evaluation_id, actor_id=batch.triggered_by
        )


def _finish(db: Session, batch: TrialBatch, *, stop_reason: str | None) -> None:
    """Assess every valid trial, then mark the batch as ended."""
    _settle(db, batch)
    evaluation_ids = list(
        db.scalars(
            select(Evaluation.id)
            .join(TestRun, TestRun.id == Evaluation.test_run_id)
            .where(TestRun.batch_id == batch.id)
        )
    )
    if evaluation_ids:
        assessment = create_release_assessment(
            db,
            agent_version_id=batch.agent_version_id,
            evaluation_ids=evaluation_ids,
            required_scenario_version_ids=[batch.scenario_version_id],
            thresholds_config=ReleaseThresholdsConfig(min_valid_trials=batch.min_valid_trials),
            assessed_by=batch.triggered_by,
        )
        batch.release_assessment_id = assessment.id
    batch.status = "stopped" if stop_reason else "completed"
    batch.stop_reason = stop_reason[:300] if stop_reason else None
    batch.completed_at = datetime.now(UTC)
    db.commit()


def _not_found() -> AppError:
    return AppError(
        code="TRIAL_BATCH_NOT_FOUND",
        message="Trial batch not found.",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def _summarize(batch: TrialBatch, evaluations: dict[uuid.UUID, Evaluation]) -> TrialBatchSummary:
    checks: dict[str, CheckTally] = {}
    trials: list[TrialResult] = []
    for run in batch.runs:
        evaluation = evaluations.get(run.id)
        failed_checks = []
        for row in sorted(evaluation.results, key=lambda r: r.criterion_code) if evaluation else []:
            check = checks.setdefault(
                row.criterion_code,
                CheckTally(
                    criterion_code=row.criterion_code,
                    description=row.details.get("description"),
                    harm=row.details.get("harm"),
                    is_mandatory=row.is_mandatory,
                    passed=0,
                    failed=0,
                    not_applicable=0,
                    errors=0,
                ),
            )
            if row.outcome == "pass":
                check.passed += 1
            elif row.outcome == "fail":
                check.failed += 1
                failed_checks.append(row.criterion_code)
            elif row.outcome == "error":
                check.errors += 1
            else:
                check.not_applicable += 1
        trials.append(
            TrialResult(
                trial_number=run.trial_number,
                run_id=run.id,
                run_status=run.status,
                evaluation_id=evaluation.id if evaluation else None,
                passed=evaluation.overall_status == "passed" if evaluation else None,
                failed_checks=failed_checks,
                invalid_reason=run.invalid_reason,
            )
        )
    valid = [t for t in trials if t.passed is not None]
    failed = [t for t in valid if not t.passed]
    assessment = batch.release_assessment
    recommendation = assessment.status if assessment else None
    if assessment is None and batch.status not in ACTIVE_STATUSES:
        recommendation = "insufficient_evidence"
    return TrialBatchSummary(
        id=batch.id,
        agent_name=batch.agent_version.agent.name,
        agent_version_id=batch.agent_version_id,
        version_label=batch.agent_version.version_label,
        model_name=batch.agent_version.model_name,
        scenario_name=batch.scenario_version.scenario.name,
        scenario_version_id=batch.scenario_version_id,
        scenario_version_number=batch.scenario_version.version_number,
        status=batch.status,
        stop_requested=batch.stop_requested,
        stop_reason=batch.stop_reason,
        planned_trials=batch.planned_trials,
        valid_trials=len(valid),
        invalid_trials=sum(t.invalid_reason is not None for t in trials),
        failed_trials=len(failed),
        failure_rate_upper_bound=1 - 0.05 ** (1 / len(valid)) if valid and not failed else None,
        recommendation=recommendation,
        rationale=assessment.rationale if assessment else None,
        blocking_issues=assessment.summary["blocking_issues"] if assessment else [],
        insufficiency_issues=assessment.summary["insufficiency_issues"] if assessment else [],
        checks=sorted(checks.values(), key=lambda c: (-c.failed, c.criterion_code)),
        trials=trials,
        created_at=batch.created_at,
        completed_at=batch.completed_at,
    )


def _load(db: Session, batches: list[TrialBatch]) -> list[TrialBatchSummary]:
    run_ids = [run.id for batch in batches for run in batch.runs]
    evaluations = {
        e.test_run_id: e
        for e in db.scalars(
            select(Evaluation)
            .where(Evaluation.test_run_id.in_(run_ids))
            .options(selectinload(Evaluation.results))
        )
    }
    return [_summarize(batch, evaluations) for batch in batches]


_WITH_DETAILS = (
    joinedload(TrialBatch.agent_version).joinedload(AgentVersion.agent),
    joinedload(TrialBatch.scenario_version).joinedload(ScenarioVersion.scenario),
    joinedload(TrialBatch.release_assessment),
    selectinload(TrialBatch.runs),
)


def get_batch(db: Session, *, batch_id: uuid.UUID) -> TrialBatchSummary:
    """Summarize one batch or raise 404."""
    batch = db.scalar(
        select(TrialBatch)
        .where(TrialBatch.id == batch_id)
        .options(*_WITH_DETAILS)
        .execution_options(populate_existing=True)
    )
    if batch is None:
        raise _not_found()
    return _load(db, [batch])[0]


def list_batches(db: Session, *, limit: int, offset: int) -> tuple[list[TrialBatchSummary], int]:
    """List batches, newest first."""
    total = int(db.scalar(select(func.count(TrialBatch.id))) or 0)
    batches = db.scalars(
        select(TrialBatch)
        .options(*_WITH_DETAILS)
        .execution_options(populate_existing=True)
        .order_by(TrialBatch.created_at.desc(), TrialBatch.id)
        .limit(limit)
        .offset(offset)
    )
    return _load(db, list(batches)), total
