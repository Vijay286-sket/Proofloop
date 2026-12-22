"""Impact calculation dispatcher isolating individual calculator failures."""

from collections.abc import Sequence

from app.impact.compliance import calculate_compliance_violation
from app.impact.contracts import (
    AggregateCalculationStatus,
    EvidenceResolutionResult,
    ImpactCalculationOutput,
    ImpactDispatchResult,
)
from app.impact.financial import calculate_duplicate_transaction, calculate_excess_over_po
from app.impact.operational import calculate_operational_rework
from app.impact.validation import ImpactRuleConfig, validate_policy_impact_rules
from app.models.evaluation import EvaluationResult
from app.models.policy import PolicyVersion


class ImpactDispatcher:
    """Runs independent financial, operational, and compliance calculators deterministically."""

    def calculate(
        self,
        *,
        resolution: EvidenceResolutionResult,
        policy_versions: Sequence[PolicyVersion] = (),
        evaluation_results: Sequence[EvaluationResult] = (),
        is_invoice_scenario: bool = True,
    ) -> ImpactDispatchResult:
        configured_rules, val_res = validate_policy_impact_rules(policy_versions)
        errors: list[str] = list(val_res.errors)

        rules_to_run: list[tuple[PolicyVersion | None, ImpactRuleConfig]] = list(configured_rules)
        if not rules_to_run:
            # Default deterministic assurance rules when policies have no explicit impact_rules
            rules_to_run = [
                (
                    None,
                    ImpactRuleConfig(
                        rule_id="DEFAULT-FIN-EXCESS-PO",
                        rule_type="financial_exposure",
                        formula_id="FIN-EXCESS-PO",
                        formula_version="1.0",
                        required_inputs=["invoice_amount", "purchase_order_amount"],
                    ),
                ),
                (
                    None,
                    ImpactRuleConfig(
                        rule_id="DEFAULT-COMP-VIOLATION",
                        rule_type="compliance_violation",
                        formula_id="COMP-POLICY-VIOLATION",
                        formula_version="1.0",
                        required_inputs=["evaluation_results"],
                    ),
                ),
            ]

            if not is_invoice_scenario:
                # Without purchase orders this formula can only answer "unknown".
                rules_to_run = [r for r in rules_to_run if r[1].formula_id != "FIN-EXCESS-PO"]

        calculations: list[ImpactCalculationOutput] = []
        seen_rework_tasks: set[str] = set()

        for tx in resolution.transactions.values():
            for pv, rule in rules_to_run:
                try:
                    if rule.formula_id == "FIN-EXCESS-PO":
                        out = calculate_excess_over_po(tx, rule, pv)
                    elif rule.formula_id == "FIN-DUPLICATE-TX":
                        out = calculate_duplicate_transaction(tx, rule, pv)
                    elif rule.formula_id == "OPS-REWORK-TIME":
                        out = calculate_operational_rework(
                            tx, evaluation_results, rule, pv, seen_rework_tasks
                        )
                    elif rule.formula_id == "COMP-POLICY-VIOLATION":
                        out = calculate_compliance_violation(tx, evaluation_results, rule, pv)
                    else:
                        raise ValueError(f"Unsupported formula '{rule.formula_id}'.")
                    calculations.append(out)
                except Exception as exc:  # noqa: BLE001 - isolate calculator failure
                    err_msg = f"Calculator {rule.formula_id} failed: {type(exc).__name__}: {exc}"
                    errors.append(err_msg)
                    category = (
                        "financial"
                        if rule.rule_type in ("financial_exposure", "duplicate_transaction")
                        else (
                            "operational"
                            if rule.rule_type == "operational_rework"
                            else "compliance"
                        )
                    )
                    calculations.append(
                        ImpactCalculationOutput(
                            impact_category=category,  # type: ignore[arg-type]
                            impact_type=rule.rule_type,
                            transaction_key=tx.transaction_key,
                            impact_status="calculation_error",
                            calculation_status="unavailable",
                            exposure_amount=None,
                            currency=None,
                            severity=None,
                            policy_version_id=pv.id if pv else None,
                            formula_id=rule.formula_id,
                            formula_version=rule.formula_version,
                            formula_inputs={"rule_id": rule.rule_id},
                            input_snapshot={"transaction_key": tx.transaction_key},
                            provenance_snapshot={},
                            dependency_snapshot={"rule_id": rule.rule_id},
                            assumptions=[err_msg],
                            recommendation="Impact calculation failed; inspect calculator error.",
                        )
                    )

        aggregate_status = self._compute_aggregate_status(calculations, errors)
        return ImpactDispatchResult(
            aggregate_status=aggregate_status,
            calculations=calculations,
            errors=errors,
        )

    @staticmethod
    def _compute_aggregate_status(
        calculations: Sequence[ImpactCalculationOutput],
        errors: Sequence[str],
    ) -> AggregateCalculationStatus:
        if not calculations:
            return "failed" if errors else "not_applicable"
        statuses = {c.impact_status for c in calculations}
        if statuses == {"not_applicable"} and not errors:
            return "not_applicable"
        if "calculated" not in statuses:
            return "failed"
        if "unknown" in statuses or "calculation_error" in statuses or errors:
            return "partially_completed"
        return "completed"
