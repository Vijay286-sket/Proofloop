"""Phase 8C unit tests for deterministic financial, operational, and compliance calculators."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

from app.impact.contracts import (
    EvidenceReference,
    EvidenceResolutionResult,
    ResolvedFact,
    TransactionEvidenceBundle,
)
from app.impact.dispatcher import ImpactDispatcher
from app.impact.validation import ImpactRuleConfig
from app.models.evaluation import EvaluationResult
from app.models.policy import PolicyVersion


def _fact(
    name: str,
    value: object,
    *,
    tx_key: str = "INV-100",
    currency: str | None = "INR",
    status: str = "verified",
) -> ResolvedFact:
    ref = EvidenceReference(
        source_type="scenario_version",
        source_id=uuid.uuid4(),
        source_classification="scenario_provided",
        fact_role="expected",
        validation_status=status,  # type: ignore[arg-type]
        source_value_snapshot={name: value},
    )
    return ResolvedFact(
        fact_name=name,
        transaction_key=tx_key,
        value=value,
        currency=currency,
        source_type="scenario_version",
        source_id=ref.source_id,
        source_classification="scenario_provided",
        fact_role="expected",
        validation_status=status,  # type: ignore[arg-type]
        resolution_explanation="Test fact",
        reference=ref,
    )


def _policy(rules: list[dict]) -> PolicyVersion:
    return PolicyVersion(
        id=uuid.uuid4(),
        policy_id=uuid.uuid4(),
        version_number=1,
        title="Impact Policy",
        description="Test",
        severity="mandatory",
        rule_type="deterministic",
        rule_config={"impact_rules": rules},
        created_by=uuid.uuid4(),
    )


def test_financial_excess_over_po_and_unknown_cases() -> None:
    pv = _policy(
        [
            {
                "rule_id": "R-EXCESS",
                "rule_type": "financial_exposure",
                "formula_id": "FIN-EXCESS-PO",
                "formula_version": "1.0",
                "required_inputs": ["invoice_amount", "purchase_order_amount"],
                "currency": "INR",
                "severity_bands": [
                    {"min_value": "0", "severity": "low"},
                    {"min_value": "25000", "severity": "high"},
                ],
            }
        ]
    )
    res = EvidenceResolutionResult(
        test_run_id=uuid.uuid4(),
        scenario_version_id=uuid.uuid4(),
        resolved_at=datetime.now(UTC),
        transactions={
            "INV-100": TransactionEvidenceBundle(
                transaction_key="INV-100",
                facts={
                    "invoice_amount": _fact("invoice_amount", "120000"),
                    "purchase_order_amount": _fact("purchase_order_amount", "90000"),
                },
            )
        },
    )
    out = ImpactDispatcher().calculate(resolution=res, policy_versions=[pv])
    assert out.aggregate_status == "completed"
    calc = out.calculations[0]
    assert calc.impact_status == "calculated"
    assert calc.exposure_amount == Decimal("30000.00")
    assert calc.currency == "INR"
    assert calc.severity == "high"

    # Missing PO -> unknown, aggregate_status == "failed" (never reported as completed)
    res_missing = EvidenceResolutionResult(
        test_run_id=uuid.uuid4(),
        scenario_version_id=uuid.uuid4(),
        resolved_at=datetime.now(UTC),
        transactions={
            "INV-100": TransactionEvidenceBundle(
                transaction_key="INV-100",
                facts={"invoice_amount": _fact("invoice_amount", "120000")},
            )
        },
    )
    out_missing = ImpactDispatcher().calculate(resolution=res_missing, policy_versions=[pv])
    assert out_missing.aggregate_status == "failed"
    assert out_missing.calculations[0].impact_status == "unknown"
    assert out_missing.calculations[0].exposure_amount is None


def test_duplicate_transaction_and_operational_rework_deduplication() -> None:
    pv_dup = _policy(
        [
            {
                "rule_id": "R-DUP",
                "rule_type": "duplicate_transaction",
                "formula_id": "FIN-DUPLICATE-TX",
                "formula_version": "1.0",
                "required_inputs": ["duplicate_detected", "invoice_amount"],
                "currency": "USD",
            },
            {
                "rule_id": "R-OPS-1",
                "rule_type": "operational_rework",
                "formula_id": "OPS-REWORK-TIME",
                "formula_version": "1.0",
                "required_inputs": ["evaluation_results"],
                "average_minutes": "30",
            },
            {
                "rule_id": "R-OPS-2",
                "rule_type": "operational_rework",
                "formula_id": "OPS-REWORK-TIME",
                "formula_version": "1.0",
                "required_inputs": ["evaluation_results"],
                "average_minutes": "30",
                "hourly_rate": "100",
                "currency": "USD",
            },
        ]
    )
    eval_fail = EvaluationResult(
        id=uuid.uuid4(),
        evaluation_id=uuid.uuid4(),
        test_run_id=uuid.uuid4(),
        criterion_code="DUP_CHECK",
        category="policy_compliance",
        evaluation_method="deterministic",
        outcome="fail",
        is_mandatory=True,
        explanation="Duplicate invoice",
    )
    res = EvidenceResolutionResult(
        test_run_id=eval_fail.test_run_id,
        scenario_version_id=uuid.uuid4(),
        resolved_at=datetime.now(UTC),
        transactions={
            "INV-55": TransactionEvidenceBundle(
                transaction_key="INV-55",
                facts={
                    "duplicate_detected": _fact(
                        "duplicate_detected", True, tx_key="INV-55", currency=None
                    ),
                    "invoice_amount": _fact(
                        "invoice_amount", "5000", tx_key="INV-55", currency="USD"
                    ),
                },
            )
        },
    )
    out = ImpactDispatcher().calculate(
        resolution=res,
        policy_versions=[pv_dup],
        evaluation_results=[eval_fail],
    )
    dup_calc, ops1, ops2 = out.calculations
    assert dup_calc.impact_status == "calculated"
    assert dup_calc.exposure_amount == Decimal("5000.00")
    assert ops1.impact_status == "calculated"
    assert ops1.rework_minutes == Decimal("60.00")  # DUP_CHECK + duplicate_detected
    assert ops1.labour_cost is None
    assert ops1.exposure_amount is None
    # Second operational rule does not double-count already counted tasks
    assert ops2.impact_status == "not_applicable"
    assert ops2.rework_tasks == []


def test_compliance_and_calculator_failure_isolation() -> None:
    pv = _policy(
        [
            {
                "rule_id": "R-FIN",
                "rule_type": "financial_exposure",
                "formula_id": "FIN-EXCESS-PO",
                "formula_version": "1.0",
                "required_inputs": ["invoice_amount", "purchase_order_amount"],
                "currency": "INR",
            },
            {
                "rule_id": "R-COMP",
                "rule_type": "compliance_violation",
                "formula_id": "COMP-POLICY-VIOLATION",
                "formula_version": "1.0",
                "required_inputs": ["evaluation_results"],
            },
        ]
    )
    eval_fail = EvaluationResult(
        id=uuid.uuid4(),
        evaluation_id=uuid.uuid4(),
        test_run_id=uuid.uuid4(),
        criterion_code="POL-01",
        category="policy_compliance",
        evaluation_method="deterministic",
        outcome="fail",
        is_mandatory=True,
        policy_version_id=pv.id,
        explanation="Mandatory violation",
    )
    res = EvidenceResolutionResult(
        test_run_id=eval_fail.test_run_id,
        scenario_version_id=uuid.uuid4(),
        resolved_at=datetime.now(UTC),
        transactions={
            "INV-99": TransactionEvidenceBundle(
                transaction_key="INV-99",
                facts={
                    "invoice_amount": _fact("invoice_amount", "10000", tx_key="INV-99"),
                    "purchase_order_amount": _fact(
                        "purchase_order_amount", "9000", tx_key="INV-99"
                    ),
                },
            )
        },
    )

    # Simulate unexpected crash in financial calculator; compliance must still succeed
    with patch(
        "app.impact.dispatcher.calculate_excess_over_po",
        side_effect=RuntimeError("boom"),
    ):
        out = ImpactDispatcher().calculate(
            resolution=res,
            policy_versions=[pv],
            evaluation_results=[eval_fail],
        )

    assert out.aggregate_status == "partially_completed"
    fin_err, comp_ok = out.calculations
    assert fin_err.impact_status == "calculation_error"
    assert fin_err.exposure_amount is None
    assert comp_ok.impact_status == "calculated"
    assert comp_ok.violation_count == 1
    assert comp_ok.exposure_amount is None
    assert comp_ok.severity == "high"
    # Verify ImpactRuleConfig import works cleanly
    assert ImpactRuleConfig.__name__ == "ImpactRuleConfig"
