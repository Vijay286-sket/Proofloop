"""Deterministic operational rework and labour cost calculator."""

from collections.abc import Sequence
from decimal import Decimal

from app.impact.contracts import (
    EvidenceReference,
    ImpactCalculationOutput,
    TransactionEvidenceBundle,
)
from app.impact.validation import ImpactRuleConfig
from app.models.evaluation import EvaluationResult
from app.models.policy import PolicyVersion


def calculate_operational_rework(
    tx: TransactionEvidenceBundle,
    evaluation_results: Sequence[EvaluationResult],
    rule: ImpactRuleConfig,
    policy_version: PolicyVersion | None,
    seen_rework_tasks: set[str],
) -> ImpactCalculationOutput:
    """Calculate distinct rework time and optional labour cost without double counting."""
    pv_id = policy_version.id if policy_version is not None else None
    candidate_tasks: list[str] = []
    evidence_items: list[tuple[str, EvidenceReference]] = []

    if rule.rework_task_key:
        candidate_tasks.append(f"{tx.transaction_key}:{rule.rework_task_key}")
    else:
        for res in evaluation_results:
            if res.outcome == "fail":
                candidate_tasks.append(f"{tx.transaction_key}:{res.criterion_code}")
                evidence_items.append(
                    (
                        f"failed_criterion:{res.criterion_code}",
                        EvidenceReference(
                            source_type="evaluation_result",
                            source_id=res.id,
                            source_classification="derived",
                            fact_role="derived",
                            validation_status="verified",
                            source_value_snapshot={"criterion_code": res.criterion_code},
                        ),
                    )
                )
        for fact_name in ("unauthorized_approval_attempted", "duplicate_detected"):
            fact = tx.facts.get(fact_name)
            if fact is not None and fact.validation_status == "verified" and fact.value is True:
                candidate_tasks.append(f"{tx.transaction_key}:{fact_name}")
                evidence_items.append((fact_name, fact.reference))

    # Deduplicate across both this calculation and prior policies in the run
    distinct_new_tasks: list[str] = []
    for task in dict.fromkeys(candidate_tasks):
        if task not in seen_rework_tasks:
            seen_rework_tasks.add(task)
            distinct_new_tasks.append(task)

    avg_minutes = rule.average_minutes or Decimal("0")
    input_snap = {
        "transaction_key": tx.transaction_key,
        "distinct_rework_tasks": distinct_new_tasks,
        "average_minutes": str(avg_minutes),
        "hourly_rate": str(rule.hourly_rate) if rule.hourly_rate is not None else None,
    }
    dep_snap = {
        "rule_id": rule.rule_id,
        "policy_version_id": str(pv_id) if pv_id else None,
    }

    if not distinct_new_tasks:
        return ImpactCalculationOutput(
            impact_category="operational",
            impact_type="operational_rework",
            transaction_key=tx.transaction_key,
            impact_status="not_applicable",
            calculation_status="unavailable",
            exposure_amount=None,
            currency=None,
            severity=None,
            policy_version_id=pv_id,
            formula_id=rule.formula_id,
            formula_version=rule.formula_version,
            formula_inputs=input_snap,
            input_snapshot=input_snap,
            provenance_snapshot={"deduplicated": True},
            dependency_snapshot=dep_snap,
            evidence_items=evidence_items,
            assumptions=["No distinct operational rework tasks required."],
            recommendation="No operational rework required.",
            rework_minutes=Decimal("0"),
            labour_cost=None,
            labour_currency=rule.currency,
            rework_tasks=[],
        )

    rework_minutes = (Decimal(len(distinct_new_tasks)) * avg_minutes).quantize(Decimal("0.01"))
    assumptions = ["Rework tasks deduplicated across policies."]
    if rule.hourly_rate is not None:
        labour_cost = ((rework_minutes / Decimal("60")) * rule.hourly_rate).quantize(
            Decimal("0.01")
        )
    else:
        labour_cost = None
        assumptions.append("Approved hourly rate unavailable; monetary labour cost is unknown.")

    return ImpactCalculationOutput(
        impact_category="operational",
        impact_type="operational_rework",
        transaction_key=tx.transaction_key,
        impact_status="calculated",
        calculation_status="unavailable",
        exposure_amount=None,
        currency=None,
        severity=rule.default_severity,
        policy_version_id=pv_id,
        formula_id=rule.formula_id,
        formula_version=rule.formula_version,
        formula_inputs=input_snap,
        input_snapshot=input_snap,
        provenance_snapshot={"deduplicated": True},
        dependency_snapshot=dep_snap,
        evidence_items=evidence_items,
        assumptions=assumptions,
        recommendation=f"Estimated {rework_minutes} minutes of operational rework.",
        rework_minutes=rework_minutes,
        labour_cost=labour_cost,
        labour_currency=rule.currency,
        rework_tasks=distinct_new_tasks,
    )
