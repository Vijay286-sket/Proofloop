"""Evaluation orchestration, persistence, and evidence query service."""

import hashlib
import uuid
from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.exceptions import AppError
from app.evaluation.contracts import EVALUATOR_VERSION, CriterionEvaluation, EvaluationContext
from app.evaluation.execution_status import ExecutionStatusEvaluator
from app.evaluation.output_assertions import OutputAssertionEvaluator
from app.evaluation.policy_evaluator import PolicyEvaluator
from app.evaluation.scoring import compute_score_summary
from app.evaluation.semantic import SemanticEvaluator
from app.evaluation.tool_usage import ToolUsageEvaluator
from app.evaluation.world_checks import WorldCheckEvaluator
from app.intelligence import knowledge
from app.intelligence.llm import LlmProvider
from app.models.agent import Agent, AgentVersion
from app.models.evaluation import Evaluation, EvaluationResult, EvaluationResultEvidence
from app.models.execution import ExecutionEvent, TestRun
from app.models.policy import PolicyVersion
from app.models.scenario import ScenarioVersion, ScenarioVersionPolicy
from app.schemas.evaluation import (
    EvaluationResponse,
    EvaluationResultResponse,
    EvaluationSummary,
    EvidenceEventResponse,
)

_TERMINAL_RUN_STATUSES: frozenset[str] = frozenset({"completed", "failed", "timed_out"})


def _summarize_persisted_results(
    results: list[EvaluationResult],
    *,
    overall_status: str,
) -> tuple[float | None, EvaluationSummary]:
    """Recompute deterministic score and summary from persisted EvaluationResult rows."""
    evaluable = [
        r
        for r in results
        if bool((r.details or {}).get("evaluable", r.outcome in ("pass", "fail")))
    ]
    passed = [r for r in evaluable if r.outcome == "pass"]
    failed = [r for r in evaluable if r.outcome == "fail"]
    unevaluable = [r for r in results if r not in evaluable]
    mandatory_failed = [r for r in failed if r.is_mandatory]
    advisory_failed = [r for r in failed if not r.is_mandatory]

    score = round((len(passed) / len(evaluable)) * 100.0, 2) if evaluable else None
    summary = EvaluationSummary(
        total_criteria=len(results),
        evaluable_criteria=len(evaluable),
        passed_criteria=len(passed),
        failed_criteria=len(failed),
        unevaluable_criteria=len(unevaluable),
        mandatory_failed_count=len(mandatory_failed),
        advisory_failed_count=len(advisory_failed),
        has_mandatory_failures=len(mandatory_failed) > 0,
    )
    return score, summary


def _to_evaluation_response(evaluation: Evaluation) -> EvaluationResponse:
    score, summary = _summarize_persisted_results(
        evaluation.results,
        overall_status=evaluation.overall_status,
    )
    return EvaluationResponse(
        id=evaluation.id,
        test_run_id=evaluation.test_run_id,
        agent_version_id=evaluation.agent_version_id,
        evaluator_version=evaluation.evaluator_version,
        status=evaluation.overall_status,  # type: ignore[arg-type]
        score=score,
        summary=summary,
        llm_used=evaluation.llm_used,
        created_at=evaluation.created_at,
    )


def _to_result_response(row: EvaluationResult) -> EvaluationResultResponse:
    details = row.details or {}
    status_label = details.get("status_label")
    if status_label not in ("passed", "failed", "unevaluable"):
        status_label = (
            "passed"
            if row.outcome == "pass"
            else ("failed" if row.outcome == "fail" else "unevaluable")
        )
    return EvaluationResultResponse(
        id=row.id,
        evaluation_id=row.evaluation_id,
        policy_version_id=row.policy_version_id,
        criterion_code=row.criterion_code,
        criterion_type=row.category,
        status=status_label,
        outcome=row.outcome,  # type: ignore[arg-type]
        severity="mandatory" if row.is_mandatory else "advisory",
        expected_value=details.get("expected_value"),
        actual_value=details.get("actual_value"),
        explanation=row.explanation,
        evidence_count=len(row.evidence_links),
        details=details,
        created_at=row.created_at,
    )


def _passages_for(db: Session, run: TestRun, llm_provider: LlmProvider | None) -> Any:
    """Look up the project documents that bear on a rubric."""
    project_id = db.scalar(
        select(Agent.project_id)
        .join(AgentVersion, AgentVersion.agent_id == Agent.id)
        .where(AgentVersion.id == run.agent_version_id)
    )
    return lambda query: [
        passage.text
        for passage in knowledge.search(
            db, project_id=project_id, query=query, provider=llm_provider, limit=3
        )
    ]


def create_evaluation(
    db: Session, *, test_run_id: uuid.UUID, llm_provider: LlmProvider | None = None
) -> EvaluationResponse:
    """Evaluate a terminal TestRun and persist results and evidence."""
    # Lock TestRun row to prevent concurrent duplicate evaluations for the same run.
    run = db.scalars(select(TestRun).where(TestRun.id == test_run_id).with_for_update()).first()
    if run is None:
        db.rollback()
        raise AppError(
            code="TEST_RUN_NOT_FOUND",
            message="Test run not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    if run.status not in _TERMINAL_RUN_STATUSES:
        db.rollback()
        raise AppError(
            code="TEST_RUN_NOT_TERMINAL",
            message=f"Cannot evaluate a TestRun in '{run.status}' status.",
            status_code=status.HTTP_409_CONFLICT,
        )

    if run.invalid_reason is not None:
        db.rollback()
        raise AppError(
            code="TEST_RUN_INVALID",
            message=f"This run says nothing about the agent: {run.invalid_reason}",
            status_code=status.HTTP_409_CONFLICT,
        )

    existing = db.scalar(
        select(Evaluation.id).where(Evaluation.test_run_id == test_run_id).limit(1)
    )
    if existing is not None:
        db.rollback()
        raise AppError(
            code="EVALUATION_ALREADY_EXISTS",
            message="An evaluation already exists for this TestRun.",
            status_code=status.HTTP_409_CONFLICT,
        )

    scenario_version = (
        db.scalars(
            select(ScenarioVersion)
            .options(
                joinedload(ScenarioVersion.policy_links)
                .joinedload(ScenarioVersionPolicy.policy_version)
                .joinedload(PolicyVersion.policy)
            )
            .where(ScenarioVersion.id == run.scenario_version_id)
        )
        .unique()
        .one()
    )

    events = tuple(
        db.scalars(
            select(ExecutionEvent)
            .where(ExecutionEvent.test_run_id == run.id)
            .order_by(ExecutionEvent.sequence_no.asc())
        ).all()
    )
    valid_event_ids = {ev.id for ev in events}

    policy_versions = tuple(
        sorted(
            (link.policy_version for link in scenario_version.policy_links),
            key=lambda pv: (pv.policy.code, pv.version_number),
        )
    )

    context = EvaluationContext(
        test_run=run,
        scenario_version=scenario_version,
        events=events,
        policy_versions=policy_versions,
    )

    semantic = SemanticEvaluator(llm_provider, _passages_for(db, run, llm_provider))
    evaluators = (
        ExecutionStatusEvaluator(),
        OutputAssertionEvaluator(),
        WorldCheckEvaluator(),
        ToolUsageEvaluator(),
        PolicyEvaluator(),
        semantic,
    )
    criteria_results: list[CriterionEvaluation] = []
    for evaluator in evaluators:
        criteria_results.extend(evaluator.evaluate(context))

    score_summary = compute_score_summary(criteria_results, run_status=run.status)

    evaluation = Evaluation(
        test_run_id=run.id,
        agent_version_id=run.agent_version_id,
        evaluator_version=EVALUATOR_VERSION,
        overall_status=score_summary.overall_status,
        llm_used=semantic.used,
        llm_config=({"model": llm_provider.model} if semantic.used and llm_provider else None),
    )
    db.add(evaluation)
    db.flush()

    seen_codes: set[str] = set()
    for index, item in enumerate(criteria_results):
        final_code = item.criterion_code[:64]
        attempt = 0
        while final_code in seen_codes:
            disambig = (
                hashlib.sha256(f"{item.category}:{item.criterion_code}:{index}:{attempt}".encode())
                .hexdigest()[:8]
                .upper()
            )
            final_code = f"{item.criterion_code[:55]}_{disambig}"
            attempt += 1
        seen_codes.add(final_code)

        linked_ids = list(
            dict.fromkeys(eid for eid in item.evidence_event_ids if eid in valid_event_ids)
        )
        details_payload: dict[str, Any] = {
            **item.details,
            "original_criterion_code": item.criterion_code,
            "evaluable": item.evaluable,
            "status_label": item.status_label,
            "expected_value": item.expected_value,
            "actual_value": item.actual_value,
            "evidence_available": len(linked_ids) > 0,
        }
        row = EvaluationResult(
            evaluation_id=evaluation.id,
            test_run_id=run.id,
            policy_version_id=item.policy_version_id,
            criterion_code=final_code,
            category=item.category,
            evaluation_method=item.details.get("method", "deterministic"),
            outcome=item.outcome,
            is_mandatory=item.is_mandatory,
            explanation=item.explanation,
            details=details_payload,
        )
        db.add(row)
        db.flush()

        for eid in linked_ids:
            db.add(
                EvaluationResultEvidence(
                    test_run_id=run.id,
                    evaluation_result_id=row.id,
                    execution_event_id=eid,
                    evidence_role="primary",
                )
            )

    db.commit()
    return get_evaluation(db, evaluation_id=evaluation.id)


def get_evaluation(db: Session, *, evaluation_id: uuid.UUID) -> EvaluationResponse:
    """Retrieve an Evaluation with its deterministic score and summary."""
    evaluation = (
        db.scalars(
            select(Evaluation)
            .options(joinedload(Evaluation.results).joinedload(EvaluationResult.evidence_links))
            .where(Evaluation.id == evaluation_id)
        )
        .unique()
        .first()
    )
    if evaluation is None:
        raise AppError(
            code="EVALUATION_NOT_FOUND",
            message="Evaluation not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return _to_evaluation_response(evaluation)


def list_evaluation_results(
    db: Session,
    *,
    evaluation_id: uuid.UUID,
    limit: int,
    offset: int,
) -> tuple[list[EvaluationResultResponse], int]:
    """List paginated EvaluationResults for an evaluation."""
    exists = db.scalar(select(Evaluation.id).where(Evaluation.id == evaluation_id))
    if exists is None:
        raise AppError(
            code="EVALUATION_NOT_FOUND",
            message="Evaluation not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    total = int(
        db.scalar(
            select(func.count(EvaluationResult.id)).where(
                EvaluationResult.evaluation_id == evaluation_id
            )
        )
        or 0
    )

    stmt = (
        select(EvaluationResult)
        .options(joinedload(EvaluationResult.evidence_links))
        .where(EvaluationResult.evaluation_id == evaluation_id)
        .order_by(EvaluationResult.created_at.asc(), EvaluationResult.criterion_code.asc())
        .limit(limit)
        .offset(offset)
    )
    rows = list(db.scalars(stmt).unique().all())
    return [_to_result_response(r) for r in rows], total


def list_result_evidence(
    db: Session,
    *,
    evaluation_id: uuid.UUID,
    result_id: uuid.UUID,
) -> list[EvidenceEventResponse]:
    """Retrieve ordered ExecutionEvent evidence linked to a specific EvaluationResult."""
    evaluation = db.get(Evaluation, evaluation_id)
    if evaluation is None:
        raise AppError(
            code="EVALUATION_NOT_FOUND",
            message="Evaluation not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    result = db.scalars(
        select(EvaluationResult).where(
            EvaluationResult.id == result_id,
            EvaluationResult.evaluation_id == evaluation_id,
        )
    ).first()
    if result is None:
        raise AppError(
            code="EVALUATION_RESULT_NOT_FOUND",
            message="Evaluation result not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    stmt = (
        select(EvaluationResultEvidence, ExecutionEvent)
        .join(
            ExecutionEvent,
            EvaluationResultEvidence.execution_event_id == ExecutionEvent.id,
        )
        .where(
            EvaluationResultEvidence.evaluation_result_id == result_id,
            ExecutionEvent.test_run_id == evaluation.test_run_id,
        )
        .order_by(ExecutionEvent.sequence_no.asc())
    )
    rows = list(db.execute(stmt).all())
    return [
        EvidenceEventResponse(
            execution_event_id=ev.id,
            test_run_id=ev.test_run_id,
            sequence_no=ev.sequence_no,
            event_type=ev.event_type,
            source_framework=ev.source_framework,
            observed_at=ev.observed_at,
            payload=ev.payload,
            evidence_role=link.evidence_role,
        )
        for link, ev in rows
    ]
