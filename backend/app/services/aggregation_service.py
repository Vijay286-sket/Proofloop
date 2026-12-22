"""Phase 8E: Transaction and evaluation impact aggregation with stale lifecycle tracking."""

import uuid
from decimal import Decimal
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.business_impact import (
    BusinessImpact,
    EvaluationImpactSummary,
    ImpactSummaryHead,
    TransactionImpactSummary,
)
from app.models.evaluation import Evaluation
from app.models.execution import TestRun


def _get_latest_impacts_for_transaction(
    db: Session,
    *,
    test_run_id: uuid.UUID,
    transaction_key: str,
) -> list[BusinessImpact]:
    rows = list(
        db.scalars(
            select(BusinessImpact)
            .where(
                BusinessImpact.test_run_id == test_run_id,
                BusinessImpact.transaction_key == transaction_key,
            )
            .order_by(BusinessImpact.impact_group_id, BusinessImpact.version_number.desc())
        )
    )
    latest: dict[uuid.UUID, BusinessImpact] = {}
    for row in rows:
        if row.impact_group_id not in latest:
            latest[row.impact_group_id] = row
    return list(latest.values())


def build_transaction_summary(
    db: Session,
    *,
    test_run_id: uuid.UUID,
    transaction_key: str,
    actor_id: uuid.UUID,
) -> tuple[TransactionImpactSummary, ImpactSummaryHead]:
    """Aggregate latest BusinessImpact versions for a transaction into an immutable summary."""
    test_run = db.scalar(select(TestRun).where(TestRun.id == test_run_id).with_for_update())
    if test_run is None:
        raise AppError(
            code="TEST_RUN_NOT_FOUND",
            message="Test run was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    head = db.scalar(
        select(ImpactSummaryHead)
        .where(
            ImpactSummaryHead.summary_scope == "transaction",
            ImpactSummaryHead.scope_id == test_run_id,
            ImpactSummaryHead.scope_key == transaction_key,
        )
        .with_for_update()
    )

    latest_impacts = _get_latest_impacts_for_transaction(
        db,
        test_run_id=test_run_id,
        transaction_key=transaction_key,
    )
    if not latest_impacts:
        raise AppError(
            code="IMPACTS_NOT_FOUND",
            message=f"No business impacts found for transaction '{transaction_key}'.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    exposure_by_currency: dict[str, Decimal] = {}
    rework_minutes = Decimal("0.00")
    labour_cost_by_currency: dict[str, Decimal] = {}
    has_unknown_labour = False
    seen_rework_tasks: set[str] = set()
    violated_policy_ids: list[str] = []
    highest_severity: str | None = None
    severity_rank = {"low": 1, "medium": 2, "high": 3, "critical": 4}

    counts = {"calculated": 0, "unknown": 0, "not_applicable": 0, "calculation_error": 0}
    dependencies: list[dict[str, Any]] = []

    for imp in latest_impacts:
        counts[imp.impact_status] = counts.get(imp.impact_status, 0) + 1
        dependencies.append(
            {
                "impact_id": str(imp.id),
                "impact_group_id": str(imp.impact_group_id),
                "version_number": imp.version_number,
                "snapshot_hash": imp.snapshot_hash,
                "impact_category": imp.impact_category,
                "impact_status": imp.impact_status,
            }
        )
        if imp.severity and (
            highest_severity is None
            or severity_rank.get(imp.severity, 0) > severity_rank.get(highest_severity, 0)
        ):
            highest_severity = imp.severity

        if (
            imp.impact_category == "financial"
            and imp.impact_status == "calculated"
            and imp.exposure_amount is not None
            and imp.currency
        ):
            exposure_by_currency[imp.currency] = (
                exposure_by_currency.get(imp.currency, Decimal("0.00")) + imp.exposure_amount
            )

        elif imp.impact_category == "operational" and imp.impact_status == "calculated":
            snap = imp.input_snapshot or {}
            tasks = snap.get("rework_tasks") or []
            new_tasks = [t for t in tasks if t not in seen_rework_tasks]
            seen_rework_tasks.update(new_tasks)
            if new_tasks:
                if "average_minutes" in snap and snap["average_minutes"] is not None:
                    rework_minutes += Decimal(str(snap["average_minutes"])) * Decimal(
                        len(new_tasks)
                    )
                elif "rework_minutes" in snap:
                    rework_minutes += Decimal(str(snap["rework_minutes"]))
            if snap.get("labour_cost") is not None and snap.get("labour_currency"):
                cur = str(snap["labour_currency"])
                labour_cost_by_currency[cur] = labour_cost_by_currency.get(
                    cur, Decimal("0.00")
                ) + Decimal(str(snap["labour_cost"]))
            else:
                has_unknown_labour = True

        elif imp.impact_category == "compliance" and imp.impact_status == "calculated":
            snap = imp.input_snapshot or {}
            for pid in snap.get("violated_policy_ids") or []:
                if str(pid) not in violated_policy_ids:
                    violated_policy_ids.append(str(pid))

    if counts["calculated"] == 0 and counts["calculation_error"] > 0:
        agg_status = "error"
    elif counts["calculated"] == 0:
        agg_status = "unavailable"
    elif counts["unknown"] > 0 or counts["calculation_error"] > 0:
        agg_status = "partial"
    else:
        agg_status = "calculated"

    summary_payload = {
        "transaction_key": transaction_key,
        "financial_exposure_by_currency": {
            k: str(v) for k, v in sorted(exposure_by_currency.items())
        },
        "operational_rework_minutes": str(rework_minutes),
        "operational_labour_cost_by_currency": {
            k: str(v) for k, v in sorted(labour_cost_by_currency.items())
        },
        "operational_labour_cost_unknown": has_unknown_labour,
        "rework_tasks": sorted(seen_rework_tasks),
        "compliance_violation_count": len(violated_policy_ids),
        "violated_policy_ids": violated_policy_ids,
        "highest_severity": highest_severity,
        "status_counts": counts,
    }

    prev_summary = db.scalar(
        select(TransactionImpactSummary)
        .where(
            TransactionImpactSummary.test_run_id == test_run_id,
            TransactionImpactSummary.transaction_key == transaction_key,
        )
        .order_by(TransactionImpactSummary.version_number.desc())
        .with_for_update()
    )
    next_version = (prev_summary.version_number + 1) if prev_summary is not None else 1

    new_summary = TransactionImpactSummary(
        test_run_id=test_run_id,
        transaction_key=transaction_key,
        version_number=next_version,
        status=agg_status,
        summary_payload=summary_payload,
        dependency_snapshot={"impacts": dependencies},
        supersedes_id=prev_summary.id if prev_summary is not None else None,
        created_by=actor_id,
    )
    db.add(new_summary)
    db.flush()

    if head is None:
        head = ImpactSummaryHead(
            summary_scope="transaction",
            scope_id=test_run_id,
            scope_key=transaction_key,
            latest_summary_id=new_summary.id,
            lifecycle_status="current",
            dependency_revision=1,
        )
        db.add(head)
    else:
        head.latest_summary_id = new_summary.id
        head.lifecycle_status = "current"
        head.dependency_revision += 1

    # Mark evaluation summary heads for this test_run stale since transaction summary changed
    eval_ids = list(db.scalars(select(Evaluation.id).where(Evaluation.test_run_id == test_run_id)))
    if eval_ids:
        eval_heads = list(
            db.scalars(
                select(ImpactSummaryHead).where(
                    ImpactSummaryHead.summary_scope == "evaluation",
                    ImpactSummaryHead.scope_id.in_(eval_ids),
                )
            )
        )
        for e_head in eval_heads:
            e_head.lifecycle_status = "stale"
            e_head.dependency_revision += 1

    db.commit()
    db.refresh(new_summary)
    db.refresh(head)
    return new_summary, head


def build_evaluation_summary(
    db: Session,
    *,
    evaluation_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> tuple[EvaluationImpactSummary, ImpactSummaryHead]:
    """Aggregate exact latest TransactionImpactSummary versions into an EvaluationImpactSummary."""
    evaluation = db.scalar(
        select(Evaluation).where(Evaluation.id == evaluation_id).with_for_update()
    )
    if evaluation is None:
        raise AppError(
            code="EVALUATION_NOT_FOUND",
            message="Evaluation was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    head = db.scalar(
        select(ImpactSummaryHead)
        .where(
            ImpactSummaryHead.summary_scope == "evaluation",
            ImpactSummaryHead.scope_id == evaluation_id,
            ImpactSummaryHead.scope_key == "",
        )
        .with_for_update()
    )

    # Load all distinct transaction keys for this test run and ensure each has a summary
    tx_keys = list(
        db.scalars(
            select(BusinessImpact.transaction_key)
            .where(
                BusinessImpact.test_run_id == evaluation.test_run_id,
                BusinessImpact.transaction_key.is_not(None),
            )
            .distinct()
        )
    )
    if not tx_keys:
        raise AppError(
            code="IMPACTS_NOT_FOUND",
            message="No business impacts found to aggregate for this evaluation.",
            status_code=status.HTTP_404_NOT_FOUND,
        )

    # Fetch latest TransactionImpactSummary per transaction_key; build if missing
    tx_summaries: list[TransactionImpactSummary] = []
    for tx_key in sorted(str(k) for k in tx_keys):
        tx_sum = db.scalar(
            select(TransactionImpactSummary)
            .where(
                TransactionImpactSummary.test_run_id == evaluation.test_run_id,
                TransactionImpactSummary.transaction_key == tx_key,
            )
            .order_by(TransactionImpactSummary.version_number.desc())
        )
        if tx_sum is None:
            tx_sum, _ = build_transaction_summary(
                db,
                test_run_id=evaluation.test_run_id,
                transaction_key=tx_key,
                actor_id=actor_id,
            )
        tx_summaries.append(tx_sum)

    exposure_by_currency: dict[str, Decimal] = {}
    rework_minutes = Decimal("0.00")
    labour_cost_by_currency: dict[str, Decimal] = {}
    has_unknown_labour = False
    violated_policy_ids: list[str] = []
    tx_dependencies: list[dict[str, Any]] = []
    statuses: set[str] = set()

    for tx_sum in tx_summaries:
        statuses.add(tx_sum.status)
        tx_dependencies.append(
            {
                "transaction_summary_id": str(tx_sum.id),
                "transaction_key": tx_sum.transaction_key,
                "version_number": tx_sum.version_number,
                "status": tx_sum.status,
            }
        )
        payload = tx_sum.summary_payload or {}
        for cur, amt_str in (payload.get("financial_exposure_by_currency") or {}).items():
            exposure_by_currency[cur] = exposure_by_currency.get(cur, Decimal("0.00")) + Decimal(
                str(amt_str)
            )
        rework_minutes += Decimal(str(payload.get("operational_rework_minutes", "0")))
        for cur, amt_str in (payload.get("operational_labour_cost_by_currency") or {}).items():
            labour_cost_by_currency[cur] = labour_cost_by_currency.get(
                cur, Decimal("0.00")
            ) + Decimal(str(amt_str))
        if payload.get("operational_labour_cost_unknown"):
            has_unknown_labour = True
        for pid in payload.get("violated_policy_ids") or []:
            if str(pid) not in violated_policy_ids:
                violated_policy_ids.append(str(pid))

    if statuses == {"calculated"}:
        eval_status = "calculated"
    elif "calculated" in statuses or "partial" in statuses:
        eval_status = "partial"
    elif "error" in statuses:
        eval_status = "error"
    else:
        eval_status = "unavailable"

    summary_payload = {
        "evaluation_id": str(evaluation_id),
        "test_run_id": str(evaluation.test_run_id),
        "transaction_count": len(tx_summaries),
        "financial_exposure_by_currency": {
            k: str(v) for k, v in sorted(exposure_by_currency.items())
        },
        "operational_rework_minutes": str(rework_minutes),
        "operational_labour_cost_by_currency": {
            k: str(v) for k, v in sorted(labour_cost_by_currency.items())
        },
        "operational_labour_cost_unknown": has_unknown_labour,
        "compliance_violation_count": len(violated_policy_ids),
        "violated_policy_ids": violated_policy_ids,
    }

    prev_eval_sum = db.scalar(
        select(EvaluationImpactSummary)
        .where(EvaluationImpactSummary.evaluation_id == evaluation_id)
        .order_by(EvaluationImpactSummary.version_number.desc())
        .with_for_update()
    )
    next_version = (prev_eval_sum.version_number + 1) if prev_eval_sum is not None else 1

    new_eval_sum = EvaluationImpactSummary(
        evaluation_id=evaluation_id,
        version_number=next_version,
        status=eval_status,
        summary_payload=summary_payload,
        dependency_snapshot={"transaction_summaries": tx_dependencies},
        supersedes_id=prev_eval_sum.id if prev_eval_sum is not None else None,
        created_by=actor_id,
    )
    db.add(new_eval_sum)
    db.flush()

    if head is None:
        head = ImpactSummaryHead(
            summary_scope="evaluation",
            scope_id=evaluation_id,
            scope_key="",
            latest_summary_id=new_eval_sum.id,
            lifecycle_status="current",
            dependency_revision=1,
        )
        db.add(head)
    else:
        head.latest_summary_id = new_eval_sum.id
        head.lifecycle_status = "current"
        head.dependency_revision += 1

    db.commit()
    db.refresh(new_eval_sum)
    db.refresh(head)
    return new_eval_sum, head


def get_transaction_summary(
    db: Session,
    *,
    test_run_id: uuid.UUID,
    transaction_key: str,
) -> tuple[TransactionImpactSummary, ImpactSummaryHead | None]:
    summary = db.scalar(
        select(TransactionImpactSummary)
        .where(
            TransactionImpactSummary.test_run_id == test_run_id,
            TransactionImpactSummary.transaction_key == transaction_key,
        )
        .order_by(TransactionImpactSummary.version_number.desc())
    )
    if summary is None:
        raise AppError(
            code="TRANSACTION_SUMMARY_NOT_FOUND",
            message="Transaction impact summary was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    head = db.scalar(
        select(ImpactSummaryHead).where(
            ImpactSummaryHead.summary_scope == "transaction",
            ImpactSummaryHead.scope_id == test_run_id,
            ImpactSummaryHead.scope_key == transaction_key,
        )
    )
    return summary, head


def get_evaluation_summary(
    db: Session,
    *,
    evaluation_id: uuid.UUID,
) -> tuple[EvaluationImpactSummary, ImpactSummaryHead | None]:
    summary = db.scalar(
        select(EvaluationImpactSummary)
        .where(EvaluationImpactSummary.evaluation_id == evaluation_id)
        .order_by(EvaluationImpactSummary.version_number.desc())
    )
    if summary is None:
        raise AppError(
            code="EVALUATION_SUMMARY_NOT_FOUND",
            message="Evaluation impact summary was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    head = db.scalar(
        select(ImpactSummaryHead).where(
            ImpactSummaryHead.summary_scope == "evaluation",
            ImpactSummaryHead.scope_id == evaluation_id,
            ImpactSummaryHead.scope_key == "",
        )
    )
    return summary, head


def get_evaluation_summary_history(
    db: Session,
    *,
    evaluation_id: uuid.UUID,
) -> list[EvaluationImpactSummary]:
    rows = list(
        db.scalars(
            select(EvaluationImpactSummary)
            .where(EvaluationImpactSummary.evaluation_id == evaluation_id)
            .order_by(EvaluationImpactSummary.version_number.asc())
        )
    )
    if not rows:
        raise AppError(
            code="EVALUATION_SUMMARY_NOT_FOUND",
            message="Evaluation impact summary history was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return rows
