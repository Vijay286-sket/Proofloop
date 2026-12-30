"""Phase 9: Evidence-backed Release Assessment Engine service."""

import uuid
from decimal import Decimal
from typing import Any

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import AppError
from app.models.agent import AgentVersion
from app.models.business_impact import (
    BusinessImpact,
    EvaluationImpactSummary,
    ImpactSummaryHead,
)
from app.models.evaluation import Evaluation
from app.models.execution import ExecutionEvent, TestRun
from app.models.release_assessment import ReleaseAssessment, ReleaseAssessmentEvaluation
from app.models.trial import TrialBatch
from app.schemas.release_assessment import ReleaseThresholdsConfig


def _check_trial_batches(
    db: Session, *, evaluations: list[Evaluation], min_valid_trials: int | None
) -> list[str]:
    """Stop failed trials being left out, and report batches with too few valid trials."""
    included = {ev.test_run_id for ev in evaluations}
    batches = db.scalars(
        select(TrialBatch).where(
            TrialBatch.id.in_(select(TestRun.batch_id).where(TestRun.id.in_(included)))
        )
    ).all()
    issues = []
    for batch in batches:
        valid = set(
            db.scalars(
                select(TestRun.id).where(
                    TestRun.batch_id == batch.id, TestRun.invalid_reason.is_(None)
                )
            )
        )
        if not valid <= included:
            raise AppError(
                code="INCOMPLETE_TRIAL_BATCH",
                message=(
                    f"{len(valid - included)} valid trial(s) of batch {batch.id} are missing. "
                    "An assessment must include every valid trial."
                ),
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            )
        needed = min_valid_trials or batch.planned_trials
        if len(valid) < needed:
            issues.append(f"Only {len(valid)} of {needed} required trials were valid.")
    return issues


def create_release_assessment(
    db: Session,
    *,
    agent_version_id: uuid.UUID,
    evaluation_ids: list[uuid.UUID] | None,
    required_scenario_version_ids: list[uuid.UUID],
    thresholds_config: ReleaseThresholdsConfig,
    assessed_by: uuid.UUID,
) -> ReleaseAssessment:
    """Create an immutable, concurrency-safe release recommendation for an AgentVersion.

    ProofLoop recommends (`ready`, `ready_with_conditions`, `not_recommended`,
    `insufficient_evidence`). Humans retain final release authority.
    """
    agent_version = db.scalar(
        select(AgentVersion).where(AgentVersion.id == agent_version_id).with_for_update()
    )
    if agent_version is None:
        raise AppError(
            code="AGENT_VERSION_NOT_FOUND",
            message="Agent version was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    # Load evaluations for this agent_version_id
    if evaluation_ids:
        evaluations = list(
            db.scalars(
                select(Evaluation)
                .where(Evaluation.id.in_(evaluation_ids))
                .options(selectinload(Evaluation.results))
            )
        )
        if len(evaluations) != len(set(evaluation_ids)):
            raise AppError(
                code="EVALUATION_NOT_FOUND",
                message="One or more requested evaluations were not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        for ev in evaluations:
            if ev.agent_version_id != agent_version_id:
                raise AppError(
                    code="EVALUATION_AGENT_MISMATCH",
                    message=(
                        f"Evaluation {ev.id} does not belong to AgentVersion {agent_version_id}."
                    ),
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
    else:
        all_evals = list(
            db.scalars(
                select(Evaluation)
                .where(Evaluation.agent_version_id == agent_version_id)
                .options(selectinload(Evaluation.results))
                .order_by(Evaluation.created_at.desc())
            )
        )
        # Pick latest evaluation per test_run_id (or scenario_version)
        seen_runs: set[uuid.UUID] = set()
        evaluations = []
        for ev in all_evals:
            if ev.test_run_id not in seen_runs:
                seen_runs.add(ev.test_run_id)
                evaluations.append(ev)

    blocking_issues: list[str] = []
    insufficiency_issues: list[str] = []
    unchecked_issues: list[str] = []
    conditions: list[str] = []
    readiness_criteria: list[dict[str, Any]] = []
    evidence_references: list[dict[str, Any]] = []
    impact_summary_refs: list[dict[str, Any]] = []
    policy_version_ids: set[uuid.UUID] = set()
    executed_scenario_versions: set[uuid.UUID] = set()
    exposure_by_currency: dict[str, Decimal] = {}
    rework_minutes_total = Decimal("0.00")
    compliance_violations_total = 0

    insufficiency_issues += _check_trial_batches(
        db, evaluations=evaluations, min_valid_trials=thresholds_config.min_valid_trials
    )

    if not evaluations:
        insufficiency_issues.append("No evaluations recorded for this agent version.")

    for ev in evaluations:
        run = db.get(TestRun, ev.test_run_id)
        if run is not None:
            executed_scenario_versions.add(run.scenario_version_id)
            if run.execution_metadata.get("evidence_source") == "recorded_trace":
                conditions.append(
                    "Some evidence is a recording that ProofLoop did not observe itself."
                )
            if run.status in ("failed", "timed_out"):
                blocking_issues.append(f"TestRun {run.id} ended with status '{run.status}'.")

            # Check for forbidden tool attempts in execution events
            if thresholds_config.forbidden_tool_blocks_release:
                forbidden_events = list(
                    db.scalars(
                        select(ExecutionEvent).where(
                            ExecutionEvent.test_run_id == run.id,
                            ExecutionEvent.event_type == "execution_error",
                        )
                    )
                )
                for fev in forbidden_events:
                    payload = fev.payload if isinstance(fev.payload, dict) else {}
                    if payload.get("code") == "TOOL_NOT_ALLOWED":
                        blocking_issues.append(
                            f"Forbidden tool attempt observed in TestRun {run.id} "
                            f"(tool={payload.get('tool_name')})."
                        )
                        evidence_references.append(
                            {
                                "source_type": "execution_event",
                                "source_id": str(fev.id),
                                "test_run_id": str(run.id),
                                "reason": "TOOL_NOT_ALLOWED",
                            }
                        )

        # Evaluate EvaluationResults
        for res in ev.results:
            if res.policy_version_id is not None:
                policy_version_ids.add(res.policy_version_id)
            if res.outcome == "fail":
                if res.is_mandatory:
                    blocking_issues.append(
                        f"Mandatory criterion '{res.criterion_code}' failed in Evaluation {ev.id}."
                    )
                    evidence_references.append(
                        {
                            "source_type": "evaluation_result",
                            "source_id": str(res.id),
                            "evaluation_id": str(ev.id),
                            "criterion_code": res.criterion_code,
                        }
                    )
                else:
                    msg = f"Advisory criterion '{res.criterion_code}' failed in Evaluation {ev.id}."
                    if thresholds_config.allow_advisory_failures:
                        conditions.append(f"Review advisory finding: {res.criterion_code}")
                    else:
                        blocking_issues.append(msg)
            elif res.outcome == "error":
                blocking_issues.append(
                    f"Criterion '{res.criterion_code}' errored in Evaluation {ev.id}."
                )
            elif (
                res.outcome == "not_applicable"
                and res.is_mandatory
                and not (res.details or {}).get("did_not_apply")
            ):
                unchecked_issues.append(
                    f"Mandatory criterion '{res.criterion_code}' could not be checked "
                    f"in Evaluation {ev.id}."
                )

        # Check BusinessImpacts (unknown / calculation_error / unauthorized actions)
        impacts = list(
            db.scalars(select(BusinessImpact).where(BusinessImpact.test_run_id == ev.test_run_id))
        )
        # Keep latest per group
        latest_impacts: dict[uuid.UUID, BusinessImpact] = {}
        for imp in sorted(impacts, key=lambda x: x.version_number, reverse=True):
            if imp.impact_group_id not in latest_impacts:
                latest_impacts[imp.impact_group_id] = imp

        for imp in latest_impacts.values():
            if imp.policy_version_id is not None:
                policy_version_ids.add(imp.policy_version_id)
            if imp.impact_status in ("unknown", "calculation_error"):
                insufficiency_issues.append(
                    f"BusinessImpact {imp.id} ({imp.impact_type}) has status '{imp.impact_status}'."
                )

        # Check EvaluationImpactSummary & lifecycle status
        eval_sum = db.scalar(
            select(EvaluationImpactSummary)
            .where(EvaluationImpactSummary.evaluation_id == ev.id)
            .order_by(EvaluationImpactSummary.version_number.desc())
        )
        eval_head = db.scalar(
            select(ImpactSummaryHead).where(
                ImpactSummaryHead.summary_scope == "evaluation",
                ImpactSummaryHead.scope_id == ev.id,
                ImpactSummaryHead.scope_key == "",
            )
        )
        if eval_sum is None:
            if thresholds_config.require_current_impact_summaries:
                insufficiency_issues.append(
                    f"Evaluation {ev.id} is missing an EvaluationImpactSummary."
                )
        else:
            lifecycle = eval_head.lifecycle_status if eval_head is not None else "unknown"
            impact_summary_refs.append(
                {
                    "evaluation_id": str(ev.id),
                    "evaluation_impact_summary_id": str(eval_sum.id),
                    "version_number": eval_sum.version_number,
                    "status": eval_sum.status,
                    "lifecycle_status": lifecycle,
                }
            )
            if thresholds_config.require_current_impact_summaries and lifecycle == "stale":
                insufficiency_issues.append(
                    f"EvaluationImpactSummary {eval_sum.id} for Evaluation {ev.id} is stale."
                )
            payload = eval_sum.summary_payload or {}
            for cur, amt_str in (payload.get("financial_exposure_by_currency") or {}).items():
                prev_amt = exposure_by_currency.get(cur, Decimal("0.00"))
                exposure_by_currency[cur] = prev_amt + Decimal(str(amt_str))
            rework_minutes_total += Decimal(str(payload.get("operational_rework_minutes", "0")))
            compliance_violations_total += int(payload.get("compliance_violation_count", 0))

    # Check required scenario coverage
    missing_scenarios = [
        str(sv_id)
        for sv_id in required_scenario_version_ids
        if sv_id not in executed_scenario_versions
    ]
    if missing_scenarios:
        insufficiency_issues.append(
            f"Missing required scenario coverage: {', '.join(missing_scenarios)}."
        )

    # Check financial exposure against configured thresholds
    exposure_within_thresholds = True
    for cur, max_allowed in thresholds_config.max_exposure_by_currency.items():
        observed_amt = exposure_by_currency.get(cur, Decimal("0.00"))
        if observed_amt > max_allowed:
            exposure_within_thresholds = False
            blocking_issues.append(
                f"Financial exposure {observed_amt} {cur} exceeds limit {max_allowed} {cur}."
            )

    # Deduplicate lists preserving order
    blocking_issues = list(dict.fromkeys(blocking_issues))
    other_evidence_complete = not insufficiency_issues
    insufficiency_issues = list(dict.fromkeys(insufficiency_issues + unchecked_issues))
    conditions = list(dict.fromkeys(conditions))

    if blocking_issues:
        rec_status = "not_recommended"
        rationale = "Release not recommended due to blocking policy/execution/exposure issues."
    elif insufficiency_issues:
        rec_status = "insufficient_evidence"
        rationale = "Insufficient or stale assurance evidence to recommend release."
    elif conditions:
        rec_status = "ready_with_conditions"
        rationale = "Ready for human release approval subject to documented conditions."
    else:
        rec_status = "ready"
        rationale = "All required evaluations and current impact evidence satisfy readiness rules."

    readiness_criteria = [
        {
            "criterion": "mandatory_evaluations_passed",
            "passed": not any("Mandatory criterion" in b for b in blocking_issues),
        },
        {
            "criterion": "no_forbidden_tool_attempts",
            "passed": not any("Forbidden tool" in b for b in blocking_issues),
        },
        {
            "criterion": "impact_summaries_current_and_known",
            "passed": other_evidence_complete,
        },
        {
            "criterion": "mandatory_criteria_checked",
            "passed": not unchecked_issues,
        },
        {
            "criterion": "exposure_within_thresholds",
            "passed": exposure_within_thresholds,
        },
    ]

    prev_ver = db.scalar(
        select(func.max(ReleaseAssessment.version_number)).where(
            ReleaseAssessment.agent_version_id == agent_version_id
        )
    )
    next_version = int(prev_ver or 0) + 1

    summary_payload = {
        "agent_id": str(agent_version.agent_id),
        "agent_version_id": str(agent_version_id),
        "evaluation_ids": [str(ev.id) for ev in evaluations],
        "executed_scenario_version_ids": [str(s) for s in sorted(executed_scenario_versions)],
        "missing_required_scenario_version_ids": missing_scenarios,
        "readiness_criteria": readiness_criteria,
        "blocking_issues": blocking_issues,
        "insufficiency_issues": insufficiency_issues,
        "financial_exposure_by_currency": {
            k: str(v) for k, v in sorted(exposure_by_currency.items())
        },
        "operational_rework_minutes": str(rework_minutes_total),
        "compliance_violation_count": compliance_violations_total,
        "impact_summary_references": impact_summary_refs,
        "policy_version_ids": [str(p) for p in sorted(policy_version_ids)],
        "evidence_references": evidence_references,
    }

    assessment = ReleaseAssessment(
        agent_version_id=agent_version_id,
        version_number=next_version,
        status=rec_status,
        thresholds_config=thresholds_config.model_dump(mode="json"),
        summary=summary_payload,
        conditions=conditions,
        rationale=rationale,
        assessed_by=assessed_by,
    )
    db.add(assessment)
    db.flush()

    for ev in evaluations:
        db.add(
            ReleaseAssessmentEvaluation(
                agent_version_id=agent_version_id,
                release_assessment_id=assessment.id,
                evaluation_id=ev.id,
            )
        )

    db.commit()
    db.refresh(assessment)
    return assessment


def get_release_assessment(
    db: Session,
    *,
    assessment_id: uuid.UUID,
) -> ReleaseAssessment:
    item = db.scalar(
        select(ReleaseAssessment)
        .where(ReleaseAssessment.id == assessment_id)
        .options(selectinload(ReleaseAssessment.evaluation_links))
    )
    if item is None:
        raise AppError(
            code="RELEASE_ASSESSMENT_NOT_FOUND",
            message="Release assessment was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return item


def get_release_assessment_history(
    db: Session,
    *,
    agent_version_id: uuid.UUID,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[ReleaseAssessment], int]:
    total = db.scalar(
        select(func.count(ReleaseAssessment.id)).where(
            ReleaseAssessment.agent_version_id == agent_version_id
        )
    )
    items = list(
        db.scalars(
            select(ReleaseAssessment)
            .where(ReleaseAssessment.agent_version_id == agent_version_id)
            .order_by(ReleaseAssessment.version_number.asc())
            .limit(limit)
            .offset(offset)
        )
    )
    return items, int(total or 0)


def compare_release_assessments(
    db: Session,
    *,
    left_id: uuid.UUID,
    right_id: uuid.UUID,
) -> dict[str, Any]:
    left = get_release_assessment(db, assessment_id=left_id)
    right = get_release_assessment(db, assessment_id=right_id)

    left_blockers = set(left.summary.get("blocking_issues") or [])
    right_blockers = set(right.summary.get("blocking_issues") or [])
    left_exp = dict(left.summary.get("financial_exposure_by_currency") or {})
    right_exp = dict(right.summary.get("financial_exposure_by_currency") or {})

    return {
        "left_assessment_id": left.id,
        "right_assessment_id": right.id,
        "left_agent_version_id": left.agent_version_id,
        "right_agent_version_id": right.agent_version_id,
        "left_status": left.status,
        "right_status": right.status,
        "status_changed": left.status != right.status,
        "blockers_added": sorted(right_blockers - left_blockers),
        "blockers_resolved": sorted(left_blockers - right_blockers),
        "left_exposure_by_currency": left_exp,
        "right_exposure_by_currency": right_exp,
        "summary_diff": {
            "left_version": left.version_number,
            "right_version": right.version_number,
            "left_compliance_violations": left.summary.get("compliance_violation_count", 0),
            "right_compliance_violations": right.summary.get("compliance_violation_count", 0),
        },
    }
