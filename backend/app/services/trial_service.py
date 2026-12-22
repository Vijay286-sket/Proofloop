"""Run the same test many times and report how often each check fails."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.config import Settings
from app.core.exceptions import AppError
from app.models.agent import AgentVersion
from app.models.evaluation import Evaluation
from app.models.execution import TestRun
from app.models.scenario import ScenarioVersion
from app.models.trial import TrialBatch
from app.schemas.release_assessment import ReleaseThresholdsConfig
from app.schemas.trial import CheckTally, TrialBatchSummary, TrialResult
from app.services import aggregation_service, evaluation_service, impact_service
from app.services.execution_service import execute_test_run
from app.services.release_assessment_service import create_release_assessment

# Stop early when the model provider is down, instead of repeating a hopeless call.
MAX_INVALID_IN_A_ROW = 3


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
    """Run, evaluate and assess a batch. Trials run one after another."""
    batch = TrialBatch(
        agent_version_id=agent_version_id,
        scenario_version_id=scenario_version_id,
        planned_trials=planned_trials,
        triggered_by=triggered_by,
        status="running",
    )
    db.add(batch)
    db.commit()

    finished = False
    invalid_in_a_row = 0
    try:
        for number in range(1, planned_trials + 1):
            run = execute_test_run(
                db,
                agent_version_id=agent_version_id,
                scenario_version_id=scenario_version_id,
                triggered_by=triggered_by,
                settings=settings,
                batch_id=batch.id,
                trial_number=number,
            )
            if run.invalid_reason is None:
                invalid_in_a_row = 0
                evaluation = evaluation_service.create_evaluation(db, test_run_id=run.id)
                impact_service.calculate_impacts_for_evaluation(db, evaluation_id=evaluation.id)
                aggregation_service.build_evaluation_summary(
                    db, evaluation_id=evaluation.id, actor_id=triggered_by
                )
            else:
                invalid_in_a_row += 1
            on_trial(run)
            if invalid_in_a_row == MAX_INVALID_IN_A_ROW:
                break
        else:
            finished = True
    finally:
        # Also reached when the user presses Ctrl+C.
        db.rollback()
        batch.status = "completed" if finished else "stopped"
        batch.completed_at = datetime.now(UTC)
        db.commit()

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
            agent_version_id=agent_version_id,
            evaluation_ids=evaluation_ids,
            required_scenario_version_ids=[scenario_version_id],
            thresholds_config=ReleaseThresholdsConfig(min_valid_trials=min_valid_trials),
            assessed_by=triggered_by,
        )
        batch.release_assessment_id = assessment.id
        db.commit()
    return batch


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
    if assessment is None and batch.status != "running":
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
        raise AppError(
            code="TRIAL_BATCH_NOT_FOUND",
            message="Trial batch not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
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
