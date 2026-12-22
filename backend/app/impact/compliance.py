"""Deterministic compliance impact calculator (no invented monetary penalties)."""

from collections.abc import Sequence

from app.impact.contracts import (
    EvidenceReference,
    ImpactCalculationOutput,
    TransactionEvidenceBundle,
)
from app.impact.validation import ImpactRuleConfig
from app.models.evaluation import EvaluationResult
from app.models.policy import PolicyVersion


def calculate_compliance_violation(
    tx: TransactionEvidenceBundle,
    evaluation_results: Sequence[EvaluationResult],
    rule: ImpactRuleConfig,
    policy_version: PolicyVersion | None,
) -> ImpactCalculationOutput:
    """Count distinct evidenced policy violations with supporting evidence and severity."""
    pv_id = policy_version.id if policy_version is not None else None
    evidence_items: list[tuple[str, EvidenceReference]] = []
    violated_ids: list[str] = []
    primary_eval_result_id = None

    for res in evaluation_results:
        if res.outcome != "fail":
            continue
        if pv_id is not None and res.policy_version_id != pv_id:
            continue
        if primary_eval_result_id is None:
            primary_eval_result_id = res.id
        pid = str(res.policy_version_id) if res.policy_version_id else res.criterion_code
        if pid not in violated_ids:
            violated_ids.append(pid)
        evidence_items.append(
            (
                f"violation:{res.criterion_code}",
                EvidenceReference(
                    source_type="evaluation_result",
                    source_id=res.id,
                    source_classification="derived",
                    fact_role="derived",
                    validation_status="verified",
                    source_value_snapshot={
                        "criterion_code": res.criterion_code,
                        "is_mandatory": res.is_mandatory,
                    },
                ),
            )
        )

    unauth_fact = tx.facts.get("unauthorized_approval_attempted")
    if (
        unauth_fact is not None
        and unauth_fact.validation_status == "verified"
        and unauth_fact.value is True
    ):
        tag = f"unauthorized_action:{tx.transaction_key}"
        if tag not in violated_ids:
            violated_ids.append(tag)
        evidence_items.append(("unauthorized_approval_attempted", unauth_fact.reference))

    violation_count = len(violated_ids)
    severity = rule.default_severity
    if (
        policy_version is not None
        and policy_version.severity == "mandatory"
        and violation_count > 0
    ):
        severity = "high"

    input_snap = {
        "transaction_key": tx.transaction_key,
        "violation_count": violation_count,
        "violated_policy_ids": violated_ids,
    }
    dep_snap = {
        "rule_id": rule.rule_id,
        "policy_version_id": str(pv_id) if pv_id else None,
    }

    if violation_count == 0:
        return ImpactCalculationOutput(
            impact_category="compliance",
            impact_type="compliance_violation",
            transaction_key=tx.transaction_key,
            impact_status="not_applicable",
            calculation_status="unavailable",
            exposure_amount=None,
            currency=None,
            severity=None,
            policy_version_id=pv_id,
            evaluation_result_id=primary_eval_result_id,
            formula_id=rule.formula_id,
            formula_version=rule.formula_version,
            formula_inputs=input_snap,
            input_snapshot=input_snap,
            provenance_snapshot={"monetary_penalties_invented": False},
            dependency_snapshot=dep_snap,
            evidence_items=evidence_items,
            assumptions=["No evidenced policy violations found for this rule."],
            recommendation="Compliant with evaluated policy rules.",
            violation_count=0,
            violated_policy_ids=[],
        )

    return ImpactCalculationOutput(
        impact_category="compliance",
        impact_type="compliance_violation",
        transaction_key=tx.transaction_key,
        impact_status="calculated",
        calculation_status="unavailable",
        exposure_amount=None,
        currency=None,
        severity=severity,
        policy_version_id=pv_id,
        evaluation_result_id=primary_eval_result_id,
        formula_id=rule.formula_id,
        formula_version=rule.formula_version,
        formula_inputs=input_snap,
        input_snapshot=input_snap,
        provenance_snapshot={"monetary_penalties_invented": False},
        dependency_snapshot=dep_snap,
        evidence_items=evidence_items,
        assumptions=["Compliance counts do not invent regulatory monetary penalties."],
        recommendation="Escalate policy violations for compliance and governance review.",
        violation_count=violation_count,
        violated_policy_ids=violated_ids,
    )
