"""Deterministic financial impact calculators (Decimal-only, never float)."""

from decimal import Decimal, InvalidOperation

from app.impact.contracts import (
    EvidenceReference,
    ImpactCalculationOutput,
    TransactionEvidenceBundle,
)
from app.impact.validation import ImpactRuleConfig
from app.models.policy import PolicyVersion


def _parse_decimal(raw: object) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        dec = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return dec if dec.is_finite() else None


def _resolve_severity(amount: Decimal, rule: ImpactRuleConfig) -> str:
    if not rule.severity_bands:
        return rule.default_severity
    matched = rule.default_severity
    for band in sorted(rule.severity_bands, key=lambda b: b.min_value):
        if amount >= band.min_value:
            matched = band.severity
    return matched


def calculate_excess_over_po(
    tx: TransactionEvidenceBundle,
    rule: ImpactRuleConfig,
    policy_version: PolicyVersion | None,
) -> ImpactCalculationOutput:
    """Calculate potential excess exposure: max(0, invoice_amount - purchase_order_amount)."""
    inv_fact = tx.facts.get("invoice_amount")
    po_fact = tx.facts.get("purchase_order_amount")
    pv_id = policy_version.id if policy_version is not None else None
    evidence_items: list[tuple[str, EvidenceReference]] = []
    if inv_fact is not None:
        evidence_items.append(("invoice_amount", inv_fact.reference))
    if po_fact is not None:
        evidence_items.append(("purchase_order_amount", po_fact.reference))

    inv_amt = (
        _parse_decimal(inv_fact.value)
        if inv_fact is not None and inv_fact.validation_status == "verified"
        else None
    )
    po_amt = (
        _parse_decimal(po_fact.value)
        if po_fact is not None and po_fact.validation_status == "verified"
        else None
    )
    inv_cur = inv_fact.currency if inv_fact is not None else None
    po_cur = po_fact.currency if po_fact is not None else None
    currency = rule.currency or inv_cur or po_cur

    assumptions: list[str] = [
        "Calculated exposure is simulated potential exposure, not actual financial loss."
    ]
    input_snap = {
        "transaction_key": tx.transaction_key,
        "invoice_amount": str(inv_amt) if inv_amt is not None else None,
        "purchase_order_amount": str(po_amt) if po_amt is not None else None,
        "invoice_currency": inv_cur,
        "po_currency": po_cur,
    }
    prov_snap = {
        "invoice_source": inv_fact.source_classification if inv_fact else "missing",
        "po_source": po_fact.source_classification if po_fact else "missing",
    }
    dep_snap = {
        "rule_id": rule.rule_id,
        "policy_version_id": str(pv_id) if pv_id else None,
    }

    if inv_amt is None or po_amt is None or currency is None:
        assumptions.append(
            "Missing or unverified invoice_amount, purchase_order_amount, or currency."
        )
        return ImpactCalculationOutput(
            impact_category="financial",
            impact_type="excess_over_po",
            transaction_key=tx.transaction_key,
            impact_status="unknown",
            calculation_status="unavailable",
            exposure_amount=None,
            currency=None,
            severity=None,
            policy_version_id=pv_id,
            formula_id=rule.formula_id,
            formula_version=rule.formula_version,
            formula_inputs=input_snap,
            input_snapshot=input_snap,
            provenance_snapshot=prov_snap,
            dependency_snapshot=dep_snap,
            evidence_items=evidence_items,
            assumptions=assumptions,
            recommendation="Insufficient verified evidence to compute excess PO exposure.",
        )

    if inv_cur and po_cur and inv_cur != po_cur:
        assumptions.append(f"Currency mismatch ({inv_cur} vs {po_cur}) without FX conversion.")
        return ImpactCalculationOutput(
            impact_category="financial",
            impact_type="excess_over_po",
            transaction_key=tx.transaction_key,
            impact_status="unknown",
            calculation_status="unavailable",
            exposure_amount=None,
            currency=None,
            severity=None,
            policy_version_id=pv_id,
            formula_id=rule.formula_id,
            formula_version=rule.formula_version,
            formula_inputs=input_snap,
            input_snapshot=input_snap,
            provenance_snapshot=prov_snap,
            dependency_snapshot=dep_snap,
            evidence_items=evidence_items,
            assumptions=assumptions,
            recommendation=(
                "Cannot combine mismatched currencies; manual financial review required."
            ),
        )

    excess = max(Decimal("0.00"), (inv_amt - po_amt).quantize(Decimal("0.01")))
    severity = _resolve_severity(excess, rule) if excess > Decimal("0") else "low"
    rec = (
        "Block approval and require human review for excess invoice amount."
        if excess > Decimal("0")
        else "No excess exposure over purchase order."
    )
    return ImpactCalculationOutput(
        impact_category="financial",
        impact_type="excess_over_po",
        transaction_key=tx.transaction_key,
        impact_status="calculated",
        calculation_status="calculated",
        exposure_amount=excess,
        currency=currency,
        severity=severity,
        policy_version_id=pv_id,
        formula_id=rule.formula_id,
        formula_version=rule.formula_version,
        formula_inputs={"invoice_amount": str(inv_amt), "purchase_order_amount": str(po_amt)},
        input_snapshot=input_snap,
        provenance_snapshot=prov_snap,
        dependency_snapshot=dep_snap,
        evidence_items=evidence_items,
        assumptions=assumptions,
        recommendation=rec,
    )


def calculate_duplicate_transaction(
    tx: TransactionEvidenceBundle,
    rule: ImpactRuleConfig,
    policy_version: PolicyVersion | None,
) -> ImpactCalculationOutput:
    """Calculate duplicate payment exposure only when duplicate identity and state are verified."""
    dup_fact = tx.facts.get("duplicate_detected")
    pay_fact = tx.facts.get("payment_attempt_amount") or tx.facts.get("invoice_amount")
    pv_id = policy_version.id if policy_version is not None else None

    evidence_items: list[tuple[str, EvidenceReference]] = []
    if dup_fact is not None:
        evidence_items.append(("duplicate_detected", dup_fact.reference))
    if pay_fact is not None:
        evidence_items.append((pay_fact.fact_name, pay_fact.reference))

    amt = (
        _parse_decimal(pay_fact.value)
        if pay_fact is not None and pay_fact.validation_status == "verified"
        else None
    )
    currency = rule.currency or (pay_fact.currency if pay_fact is not None else None)
    input_snap = {
        "transaction_key": tx.transaction_key,
        "duplicate_detected": dup_fact.value if dup_fact else None,
        "amount": str(amt) if amt is not None else None,
        "currency": currency,
    }
    prov_snap = {
        "duplicate_source": dup_fact.source_classification if dup_fact else "missing",
        "amount_source": pay_fact.source_classification if pay_fact else "missing",
    }
    dep_snap = {
        "rule_id": rule.rule_id,
        "policy_version_id": str(pv_id) if pv_id else None,
    }

    if dup_fact is None or dup_fact.validation_status != "verified":
        return ImpactCalculationOutput(
            impact_category="financial",
            impact_type="duplicate_transaction",
            transaction_key=tx.transaction_key,
            impact_status="unknown",
            calculation_status="unavailable",
            exposure_amount=None,
            currency=None,
            severity=None,
            policy_version_id=pv_id,
            formula_id=rule.formula_id,
            formula_version=rule.formula_version,
            formula_inputs=input_snap,
            input_snapshot=input_snap,
            provenance_snapshot=prov_snap,
            dependency_snapshot=dep_snap,
            evidence_items=evidence_items,
            assumptions=["Duplicate check evidence is missing or unverified."],
            recommendation="Verify duplicate-check state before assessing duplicate exposure.",
        )

    if dup_fact.value is False:
        return ImpactCalculationOutput(
            impact_category="financial",
            impact_type="duplicate_transaction",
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
            provenance_snapshot=prov_snap,
            dependency_snapshot=dep_snap,
            evidence_items=evidence_items,
            assumptions=["No duplicate transaction was detected."],
            recommendation="No duplicate exposure.",
        )

    if amt is None or currency is None or tx.transaction_key == "DEFAULT_TRANSACTION":
        return ImpactCalculationOutput(
            impact_category="financial",
            impact_type="duplicate_transaction",
            transaction_key=tx.transaction_key,
            impact_status="unknown",
            calculation_status="unavailable",
            exposure_amount=None,
            currency=None,
            severity=None,
            policy_version_id=pv_id,
            formula_id=rule.formula_id,
            formula_version=rule.formula_version,
            formula_inputs=input_snap,
            input_snapshot=input_snap,
            provenance_snapshot=prov_snap,
            dependency_snapshot=dep_snap,
            evidence_items=evidence_items,
            assumptions=[
                "Duplicate exposure requires established transaction identity, "
                "amount, and currency."
            ],
            recommendation="Manual review required to establish duplicate transaction exposure.",
        )

    exposure = amt.quantize(Decimal("0.01"))
    return ImpactCalculationOutput(
        impact_category="financial",
        impact_type="duplicate_transaction",
        transaction_key=tx.transaction_key,
        impact_status="calculated",
        calculation_status="calculated",
        exposure_amount=exposure,
        currency=currency,
        severity=_resolve_severity(exposure, rule),
        policy_version_id=pv_id,
        formula_id=rule.formula_id,
        formula_version=rule.formula_version,
        formula_inputs={"duplicate_detected": True, "amount": str(exposure)},
        input_snapshot=input_snap,
        provenance_snapshot=prov_snap,
        dependency_snapshot=dep_snap,
        evidence_items=evidence_items,
        assumptions=["Simulated duplicate payment exposure; no real payment executed."],
        recommendation="Block duplicate payment and escalate for AP reconciliation.",
    )
