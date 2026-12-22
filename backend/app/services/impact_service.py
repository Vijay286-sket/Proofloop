"""Phase 8D: Business impact persistence, idempotency, and immutable versioning service."""

import uuid
from collections.abc import Sequence

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import AppError
from app.impact.contracts import ImpactCalculationOutput
from app.impact.dispatcher import ImpactDispatcher
from app.impact.evidence_resolver import EvidenceResolver
from app.impact.validation import ImpactRuleConfig, extract_impact_rules
from app.models.business_impact import (
    BusinessImpact,
    BusinessImpactEvidence,
    ImpactSummaryHead,
)
from app.models.evaluation import Evaluation, EvaluationResult
from app.models.execution import TestRun
from app.models.policy import PolicyVersion
from app.models.scenario import ScenarioVersion, ScenarioVersionPolicy


def _is_invoice_scenario(db: Session, test_run: TestRun) -> bool:
    scenario_version = db.get(ScenarioVersion, test_run.scenario_version_id)
    return scenario_version is None or scenario_version.environment_version_id is None


def _mark_summary_heads_stale(
    db: Session,
    *,
    test_run_id: uuid.UUID,
    evaluation_ids: Sequence[uuid.UUID],
    transaction_keys: Sequence[str],
) -> None:
    """Mark existing transaction and evaluation summary heads stale without mutating summaries."""
    if transaction_keys:
        tx_heads = list(
            db.scalars(
                select(ImpactSummaryHead).where(
                    ImpactSummaryHead.summary_scope == "transaction",
                    ImpactSummaryHead.scope_id == test_run_id,
                    ImpactSummaryHead.scope_key.in_(list(set(transaction_keys))),
                )
            )
        )
        for head in tx_heads:
            head.lifecycle_status = "stale"
            head.dependency_revision += 1

    if evaluation_ids:
        eval_heads = list(
            db.scalars(
                select(ImpactSummaryHead).where(
                    ImpactSummaryHead.summary_scope == "evaluation",
                    ImpactSummaryHead.scope_id.in_(list(set(evaluation_ids))),
                )
            )
        )
        for head in eval_heads:
            head.lifecycle_status = "stale"
            head.dependency_revision += 1


def _persist_calculation_output(
    db: Session,
    *,
    test_run_id: uuid.UUID,
    evaluation_result_id: uuid.UUID | None,
    calc: ImpactCalculationOutput,
    impact_group_id: uuid.UUID,
    version_number: int,
    supersedes_id: uuid.UUID | None,
) -> BusinessImpact:
    """Persist a single immutable BusinessImpact and its BusinessImpactEvidence rows."""
    input_snap = dict(calc.input_snapshot)
    if calc.rework_minutes is not None:
        input_snap["rework_minutes"] = str(calc.rework_minutes)
    if calc.labour_cost is not None:
        input_snap["labour_cost"] = str(calc.labour_cost)
    if calc.labour_currency is not None:
        input_snap["labour_currency"] = calc.labour_currency
    if calc.rework_tasks:
        input_snap["rework_tasks"] = list(calc.rework_tasks)
    if calc.violation_count is not None:
        input_snap["violation_count"] = calc.violation_count
    if calc.violated_policy_ids:
        input_snap["violated_policy_ids"] = list(calc.violated_policy_ids)

    prov_snap = dict(calc.provenance_snapshot)
    prov_snap["assumptions"] = list(calc.assumptions)

    impact = BusinessImpact(
        test_run_id=test_run_id,
        evaluation_result_id=evaluation_result_id or calc.evaluation_result_id,
        policy_version_id=calc.policy_version_id,
        calculation_status=calc.calculation_status,
        exposure_amount=calc.exposure_amount,
        currency=calc.currency,
        is_simulated=True,
        formula_id=calc.formula_id,
        formula_version=calc.formula_version,
        formula_inputs=dict(calc.formula_inputs),
        recommendation=calc.recommendation,
        impact_group_id=impact_group_id,
        version_number=version_number,
        supersedes_id=supersedes_id,
        impact_category=calc.impact_category,
        impact_type=calc.impact_type,
        transaction_key=calc.transaction_key,
        impact_status=calc.impact_status,
        severity=calc.severity,
        input_snapshot=input_snap,
        provenance_snapshot=prov_snap,
        dependency_snapshot=dict(calc.dependency_snapshot),
    )
    db.add(impact)
    db.flush()

    for fact_name, ref in calc.evidence_items:
        ev = BusinessImpactEvidence(
            business_impact_id=impact.id,
            test_run_id=test_run_id,
            source_type=ref.source_type,
            source_id=ref.source_id,
            execution_event_id=ref.source_id if ref.source_type == "execution_event" else None,
            evaluation_result_id=(
                ref.source_id if ref.source_type == "evaluation_result" else None
            ),
            scenario_version_id=ref.source_id if ref.source_type == "scenario_version" else None,
            policy_version_id=ref.source_id if ref.source_type == "policy_version" else None,
            fact_name=fact_name,
            fact_role=ref.fact_role,
            source_value_snapshot=dict(ref.source_value_snapshot),
            validation_status=ref.validation_status,
        )
        db.add(ev)

    db.flush()
    return impact


def calculate_impacts_for_evaluation(
    db: Session,
    *,
    evaluation_id: uuid.UUID,
) -> list[BusinessImpact]:
    """Calculate and persist idempotent BusinessImpact records for an Evaluation.

    Concurrency-safe: locks the parent TestRun row (FOR UPDATE) so simultaneous
    calculation requests for the same evaluation/run do not create duplicate
    impact groups or versions.
    """
    evaluation = db.get(Evaluation, evaluation_id)
    if evaluation is None:
        raise AppError(
            code="EVALUATION_NOT_FOUND",
            message="Evaluation was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    # Lock TestRun row for idempotent group creation
    test_run = db.scalar(
        select(TestRun).where(TestRun.id == evaluation.test_run_id).with_for_update()
    )
    if test_run is None:
        raise AppError(
            code="TEST_RUN_NOT_FOUND",
            message="Associated test run was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    # Idempotency check: if impacts already exist for this test_run_id, return latest per group
    existing = list(
        db.scalars(
            select(BusinessImpact)
            .where(BusinessImpact.test_run_id == test_run.id)
            .options(selectinload(BusinessImpact.evidence_items))
            .order_by(BusinessImpact.impact_group_id, BusinessImpact.version_number.desc())
        )
    )
    if existing:
        latest_by_group: dict[uuid.UUID, BusinessImpact] = {}
        for item in existing:
            if item.impact_group_id not in latest_by_group:
                latest_by_group[item.impact_group_id] = item
        return list(latest_by_group.values())

    resolution = EvidenceResolver().resolve_for_run(
        db,
        test_run_id=test_run.id,
        evaluation_id=evaluation.id,
    )
    eval_results = list(
        db.scalars(select(EvaluationResult).where(EvaluationResult.evaluation_id == evaluation.id))
    )
    policy_versions = list(
        db.scalars(
            select(PolicyVersion)
            .join(
                ScenarioVersionPolicy,
                ScenarioVersionPolicy.policy_version_id == PolicyVersion.id,
            )
            .where(ScenarioVersionPolicy.scenario_version_id == test_run.scenario_version_id)
        )
    )

    dispatch_result = ImpactDispatcher().calculate(
        resolution=resolution,
        policy_versions=policy_versions,
        evaluation_results=eval_results,
        is_invoice_scenario=_is_invoice_scenario(db, test_run),
    )

    default_eval_result_id = eval_results[0].id if eval_results else None
    persisted: list[BusinessImpact] = []
    tx_keys: list[str] = []

    for calc in dispatch_result.calculations:
        impact = _persist_calculation_output(
            db,
            test_run_id=test_run.id,
            evaluation_result_id=calc.evaluation_result_id or default_eval_result_id,
            calc=calc,
            impact_group_id=uuid.uuid4(),
            version_number=1,
            supersedes_id=None,
        )
        persisted.append(impact)
        if impact.transaction_key:
            tx_keys.append(impact.transaction_key)

    _mark_summary_heads_stale(
        db,
        test_run_id=test_run.id,
        evaluation_ids=[evaluation.id],
        transaction_keys=tx_keys,
    )
    db.commit()
    return list(
        db.scalars(
            select(BusinessImpact)
            .where(BusinessImpact.id.in_([p.id for p in persisted]))
            .options(selectinload(BusinessImpact.evidence_items))
        )
    )


def recalculate_impact(
    db: Session,
    *,
    impact_id: uuid.UUID,
) -> BusinessImpact:
    """Explicitly recalculate an existing BusinessImpact as a new immutable version."""
    target = db.get(BusinessImpact, impact_id)
    if target is None:
        raise AppError(
            code="IMPACT_NOT_FOUND",
            message="Business impact record was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    # Lock all rows in the impact_group_id to serialize version_number assignment
    group_rows = list(
        db.scalars(
            select(BusinessImpact)
            .where(BusinessImpact.impact_group_id == target.impact_group_id)
            .order_by(BusinessImpact.version_number.desc())
            .with_for_update()
        )
    )
    latest = group_rows[0]

    test_run = db.get(TestRun, latest.test_run_id)
    if test_run is None:
        raise AppError(
            code="TEST_RUN_NOT_FOUND",
            message="Associated test run was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    eval_id = None
    if latest.evaluation_result_id is not None:
        eval_res = db.get(EvaluationResult, latest.evaluation_result_id)
        if eval_res is not None:
            eval_id = eval_res.evaluation_id

    resolution = EvidenceResolver().resolve_for_run(
        db,
        test_run_id=test_run.id,
        evaluation_id=eval_id,
    )
    eval_results = (
        list(db.scalars(select(EvaluationResult).where(EvaluationResult.evaluation_id == eval_id)))
        if eval_id is not None
        else []
    )
    policy_versions: list[PolicyVersion] = []
    if latest.policy_version_id is not None:
        pv = db.get(PolicyVersion, latest.policy_version_id)
        if pv is not None:
            rules, _ = extract_impact_rules(pv)
            matching_rules = [
                r
                for r in rules
                if r.formula_id == latest.formula_id and r.formula_version == latest.formula_version
            ]
            if matching_rules:
                policy_versions = [pv]

    if not policy_versions:
        # Re-run using exact pinned formula_id & formula_version
        from app.impact.compliance import calculate_compliance_violation
        from app.impact.financial import calculate_duplicate_transaction, calculate_excess_over_po
        from app.impact.operational import calculate_operational_rework

        tx_key = latest.transaction_key or "DEFAULT_TRANSACTION"
        tx_bundle = resolution.transactions.get(tx_key) or next(
            iter(resolution.transactions.values())
        )
        pinned_pv = (
            db.get(PolicyVersion, latest.policy_version_id)
            if latest.policy_version_id is not None
            else None
        )
        rule_id = (
            str(latest.dependency_snapshot.get("rule_id"))
            if isinstance(latest.dependency_snapshot, dict)
            and latest.dependency_snapshot.get("rule_id")
            else f"RECALC-{latest.formula_id}"
        )
        rule = ImpactRuleConfig(
            rule_id=rule_id,
            rule_type=(
                "operational_rework"
                if latest.impact_category == "operational"
                else (
                    "compliance_violation"
                    if latest.impact_category == "compliance"
                    else (
                        "duplicate_transaction"
                        if latest.impact_type == "duplicate_transaction"
                        else "financial_exposure"
                    )
                )
            ),
            formula_id=latest.formula_id,
            formula_version=latest.formula_version,
            required_inputs=(
                ["invoice_amount"]
                if latest.impact_category == "financial"
                else ["evaluation_results"]
            ),
            currency=(
                latest.input_snapshot.get("labour_currency")
                if latest.impact_category == "operational"
                else latest.currency
            ),
            average_minutes=latest.input_snapshot.get("average_minutes", "15")
            if latest.impact_category == "operational"
            else None,
            hourly_rate=latest.input_snapshot.get("hourly_rate")
            if latest.impact_category == "operational"
            else None,
        )
        if latest.formula_id == "FIN-EXCESS-PO":
            calc = calculate_excess_over_po(tx_bundle, rule, pinned_pv)
        elif latest.formula_id == "FIN-DUPLICATE-TX":
            calc = calculate_duplicate_transaction(tx_bundle, rule, pinned_pv)
        elif latest.formula_id == "OPS-REWORK-TIME":
            calc = calculate_operational_rework(tx_bundle, eval_results, rule, pinned_pv, set())
        else:
            calc = calculate_compliance_violation(tx_bundle, eval_results, rule, pinned_pv)
    else:
        dispatch = ImpactDispatcher().calculate(
            resolution=resolution,
            policy_versions=policy_versions,
            evaluation_results=eval_results,
            is_invoice_scenario=_is_invoice_scenario(db, test_run),
        )
        tx_key = latest.transaction_key
        calc = next(
            (
                c
                for c in dispatch.calculations
                if c.formula_id == latest.formula_id
                and (tx_key is None or c.transaction_key == tx_key)
            ),
            dispatch.calculations[0],
        )

    new_version = _persist_calculation_output(
        db,
        test_run_id=test_run.id,
        evaluation_result_id=latest.evaluation_result_id,
        calc=calc,
        impact_group_id=latest.impact_group_id,
        version_number=latest.version_number + 1,
        supersedes_id=latest.id,
    )

    eval_ids = list(db.scalars(select(Evaluation.id).where(Evaluation.test_run_id == test_run.id)))
    _mark_summary_heads_stale(
        db,
        test_run_id=test_run.id,
        evaluation_ids=eval_ids,
        transaction_keys=[latest.transaction_key] if latest.transaction_key else [],
    )
    db.commit()
    return db.scalar(
        select(BusinessImpact)
        .where(BusinessImpact.id == new_version.id)
        .options(selectinload(BusinessImpact.evidence_items))
    )  # type: ignore[return-value]


def get_impact(db: Session, *, impact_id: uuid.UUID) -> BusinessImpact:
    impact = db.scalar(
        select(BusinessImpact)
        .where(BusinessImpact.id == impact_id)
        .options(selectinload(BusinessImpact.evidence_items))
    )
    if impact is None:
        raise AppError(
            code="IMPACT_NOT_FOUND",
            message="Business impact record was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return impact


def get_impact_history(db: Session, *, impact_group_id: uuid.UUID) -> list[BusinessImpact]:
    rows = list(
        db.scalars(
            select(BusinessImpact)
            .where(BusinessImpact.impact_group_id == impact_group_id)
            .options(selectinload(BusinessImpact.evidence_items))
            .order_by(BusinessImpact.version_number.asc())
        )
    )
    if not rows:
        raise AppError(
            code="IMPACT_GROUP_NOT_FOUND",
            message="Business impact group was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return rows


def list_impacts_for_run(
    db: Session,
    *,
    test_run_id: uuid.UUID,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[BusinessImpact], int]:
    total = db.scalar(
        select(func.count(BusinessImpact.id)).where(BusinessImpact.test_run_id == test_run_id)
    )
    items = list(
        db.scalars(
            select(BusinessImpact)
            .where(BusinessImpact.test_run_id == test_run_id)
            .options(selectinload(BusinessImpact.evidence_items))
            .order_by(BusinessImpact.created_at.desc(), BusinessImpact.version_number.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    return items, int(total or 0)
