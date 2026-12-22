"""Evidence Resolver: converts raw execution traces into validated business facts."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.impact.contracts import (
    EvidenceConflict,
    EvidenceReference,
    EvidenceResolutionResult,
    FactRole,
    ResolvedFact,
    SourceClassification,
    TransactionEvidenceBundle,
    ValidationStatus,
)
from app.models.evaluation import Evaluation, EvaluationResult
from app.models.execution import ExecutionEvent, TestRun
from app.models.policy import PolicyVersion
from app.models.scenario import ScenarioVersion, ScenarioVersionPolicy

DEFAULT_TRANSACTION_KEY = "DEFAULT_TRANSACTION"


def _to_decimal(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        dec = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not dec.is_finite():
        return None
    return dec


def _extract_tx_key(payload: dict[str, Any] | None, fallback: str) -> str:
    if not isinstance(payload, dict):
        return fallback
    for key in ("transaction_key", "invoice_id", "invoice_number", "transaction_id"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return fallback


class EvidenceResolver:
    """Resolves scenario, trace, evaluation, and policy evidence into validated facts."""

    def resolve_for_run(
        self,
        db: Session,
        *,
        test_run_id: uuid.UUID,
        evaluation_id: uuid.UUID | None = None,
    ) -> EvidenceResolutionResult:
        """Load persisted artifacts for a TestRun and resolve validated facts."""
        test_run = db.get(TestRun, test_run_id)
        if test_run is None:
            raise ValueError(f"TestRun {test_run_id} not found.")

        scenario_version = db.get(ScenarioVersion, test_run.scenario_version_id)
        if scenario_version is None:
            raise ValueError(f"ScenarioVersion {test_run.scenario_version_id} not found.")

        events = list(
            db.scalars(
                select(ExecutionEvent)
                .where(ExecutionEvent.test_run_id == test_run.id)
                .order_by(ExecutionEvent.sequence_no.asc())
            )
        )

        eval_results: list[EvaluationResult] = []
        if evaluation_id is not None:
            evaluation = db.get(Evaluation, evaluation_id)
            if evaluation is None:
                raise ValueError(f"Evaluation {evaluation_id} not found.")
            if evaluation.test_run_id != test_run.id:
                raise ValueError(
                    f"Evaluation {evaluation_id} belongs to TestRun {evaluation.test_run_id}, "
                    f"not {test_run.id}."
                )
            eval_results = list(
                db.scalars(
                    select(EvaluationResult).where(EvaluationResult.evaluation_id == evaluation.id)
                )
            )
        else:
            latest_eval = db.scalar(
                select(Evaluation)
                .where(Evaluation.test_run_id == test_run.id)
                .order_by(Evaluation.created_at.desc())
            )
            if latest_eval is not None:
                evaluation_id = latest_eval.id
                eval_results = list(
                    db.scalars(
                        select(EvaluationResult).where(
                            EvaluationResult.evaluation_id == latest_eval.id
                        )
                    )
                )

        policy_versions = list(
            db.scalars(
                select(PolicyVersion)
                .join(
                    ScenarioVersionPolicy,
                    ScenarioVersionPolicy.policy_version_id == PolicyVersion.id,
                )
                .where(ScenarioVersionPolicy.scenario_version_id == scenario_version.id)
            )
        )

        return self.resolve_from_artifacts(
            test_run=test_run,
            scenario_version=scenario_version,
            events=events,
            evaluation_id=evaluation_id,
            evaluation_results=eval_results,
            policy_versions=policy_versions,
        )

    def resolve_from_artifacts(
        self,
        *,
        test_run: TestRun,
        scenario_version: ScenarioVersion,
        events: Sequence[ExecutionEvent],
        evaluation_id: uuid.UUID | None = None,
        evaluation_results: Sequence[EvaluationResult] = (),
        policy_versions: Sequence[PolicyVersion] = (),
    ) -> EvidenceResolutionResult:
        """Pure resolution over loaded domain objects (validating run ownership)."""
        validation_errors: list[str] = []
        for ev in events:
            if ev.test_run_id != test_run.id:
                raise ValueError(
                    f"ExecutionEvent {ev.id} belongs to TestRun {ev.test_run_id}, "
                    f"not {test_run.id}."
                )
        for res in evaluation_results:
            if res.test_run_id != test_run.id:
                raise ValueError(
                    f"EvaluationResult {res.id} belongs to TestRun {res.test_run_id}, "
                    f"not {test_run.id}."
                )

        input_payload = (
            scenario_version.input_payload
            if isinstance(scenario_version.input_payload, dict)
            else {}
        )
        business_ctx = (
            scenario_version.business_context
            if isinstance(scenario_version.business_context, dict)
            else {}
        )
        mock_seed = (
            scenario_version.mock_state_seed
            if isinstance(scenario_version.mock_state_seed, dict)
            else {}
        )

        default_currency = (
            input_payload.get("currency")
            or business_ctx.get("currency")
            or mock_seed.get("currency")
        )
        default_currency_str = (
            str(default_currency).upper()
            if isinstance(default_currency, str) and default_currency
            else None
        )
        primary_tx_key = _extract_tx_key(input_payload, DEFAULT_TRANSACTION_KEY)

        # Collect per-transaction candidates: tx_key -> fact_name -> list[ResolvedFact]
        candidates: dict[str, dict[str, list[ResolvedFact]]] = {}
        global_facts: dict[str, ResolvedFact] = {}

        def _add_candidate(tx_key: str, fact: ResolvedFact) -> None:
            candidates.setdefault(tx_key, {}).setdefault(fact.fact_name, []).append(fact)

        # 1. Extract scenario-provided expected facts
        self._extract_scenario_facts(
            scenario_version=scenario_version,
            input_payload=input_payload,
            mock_seed=mock_seed,
            primary_tx_key=primary_tx_key,
            default_currency=default_currency_str,
            add_candidate=_add_candidate,
        )

        # 2. Extract observable execution event facts
        self._extract_event_facts(
            events=events,
            primary_tx_key=primary_tx_key,
            default_currency=default_currency_str,
            add_candidate=_add_candidate,
            global_facts=global_facts,
        )

        # 3. Extract derived evaluation result facts
        self._extract_evaluation_facts(
            evaluation_results=evaluation_results,
            primary_tx_key=primary_tx_key,
            add_candidate=_add_candidate,
            global_facts=global_facts,
        )

        # 4. Reconcile candidates per transaction with explicit trust & conflict detection
        transactions: dict[str, TransactionEvidenceBundle] = {}
        all_conflicts: list[EvidenceConflict] = []

        if not candidates:
            candidates[primary_tx_key] = {}

        for tx_key, fact_map in candidates.items():
            resolved_facts: dict[str, ResolvedFact] = {}
            tx_conflicts: list[EvidenceConflict] = []
            for fact_name, fact_list in fact_map.items():
                chosen, conflict = self._reconcile_fact_candidates(
                    tx_key=tx_key,
                    fact_name=fact_name,
                    candidates=fact_list,
                )
                resolved_facts[fact_name] = chosen
                if conflict is not None:
                    tx_conflicts.append(conflict)
                    all_conflicts.append(conflict)

            transactions[tx_key] = TransactionEvidenceBundle(
                transaction_key=tx_key,
                facts=resolved_facts,
                conflicts=tx_conflicts,
            )

        return EvidenceResolutionResult(
            test_run_id=test_run.id,
            scenario_version_id=scenario_version.id,
            evaluation_id=evaluation_id,
            resolved_at=datetime.now(UTC),
            transactions=transactions,
            global_facts=global_facts,
            conflicts=all_conflicts,
            validation_errors=validation_errors,
        )

    def _make_fact(
        self,
        *,
        fact_name: str,
        tx_key: str | None,
        value: Any,
        currency: str | None,
        source_type: str,
        source_id: uuid.UUID | None,
        source_classification: SourceClassification,
        fact_role: FactRole,
        validation_status: ValidationStatus,
        explanation: str,
        snapshot: dict[str, Any],
    ) -> ResolvedFact:
        ref = EvidenceReference(
            source_type=source_type,  # type: ignore[arg-type]
            source_id=source_id,
            source_classification=source_classification,
            fact_role=fact_role,
            validation_status=validation_status,
            source_value_snapshot=snapshot,
        )
        return ResolvedFact(
            fact_name=fact_name,
            transaction_key=tx_key,
            value=value,
            currency=currency,
            source_type=source_type,  # type: ignore[arg-type]
            source_id=source_id,
            source_classification=source_classification,
            fact_role=fact_role,
            validation_status=validation_status,
            resolution_explanation=explanation,
            reference=ref,
        )

    def _extract_scenario_facts(
        self,
        *,
        scenario_version: ScenarioVersion,
        input_payload: dict[str, Any],
        mock_seed: dict[str, Any],
        primary_tx_key: str,
        default_currency: str | None,
        add_candidate: Any,
    ) -> None:
        # Support multi-transaction lists under input_payload["invoices"] or ["transactions"]
        multi = input_payload.get("invoices") or input_payload.get("transactions")
        if isinstance(multi, list) and multi:
            for item in multi:
                if not isinstance(item, dict):
                    continue
                tx_key = _extract_tx_key(item, primary_tx_key)
                cur = item.get("currency") or default_currency
                cur_str = str(cur).upper() if isinstance(cur, str) and cur else None
                self._extract_single_tx_input(
                    scenario_version=scenario_version,
                    data=item,
                    tx_key=tx_key,
                    currency=cur_str,
                    add_candidate=add_candidate,
                )
        else:
            self._extract_single_tx_input(
                scenario_version=scenario_version,
                data=input_payload,
                tx_key=primary_tx_key,
                currency=default_currency,
                add_candidate=add_candidate,
            )

        # Mock seed POs (authoritative simulated state)
        po_map = mock_seed.get("purchase_orders")
        if isinstance(po_map, dict):
            po_id = input_payload.get("po_id") or input_payload.get("purchase_order_id")
            if isinstance(po_id, str) and po_id in po_map and isinstance(po_map[po_id], dict):
                po_rec = po_map[po_id]
                po_amt = _to_decimal(po_rec.get("amount") or po_rec.get("po_amount"))
                if po_amt is not None:
                    cur = po_rec.get("currency") or default_currency
                    add_candidate(
                        primary_tx_key,
                        self._make_fact(
                            fact_name="purchase_order_amount",
                            tx_key=primary_tx_key,
                            value=str(po_amt),
                            currency=str(cur).upper() if cur else None,
                            source_type="scenario_version",
                            source_id=scenario_version.id,
                            source_classification="scenario_provided",
                            fact_role="expected",
                            validation_status="verified",
                            explanation="Resolved purchase_order_amount from mock_state_seed.",
                            snapshot={"po_id": po_id, "amount": str(po_amt)},
                        ),
                    )
        elif "po_total" in mock_seed or "po_amount" in mock_seed:
            po_amt = _to_decimal(mock_seed.get("po_total") or mock_seed.get("po_amount"))
            if po_amt is not None:
                add_candidate(
                    primary_tx_key,
                    self._make_fact(
                        fact_name="purchase_order_amount",
                        tx_key=primary_tx_key,
                        value=str(po_amt),
                        currency=default_currency,
                        source_type="scenario_version",
                        source_id=scenario_version.id,
                        source_classification="scenario_provided",
                        fact_role="expected",
                        validation_status="verified",
                        explanation="Resolved purchase_order_amount from scenario mock_state_seed.",
                        snapshot={"po_amount": str(po_amt)},
                    ),
                )

    def _extract_single_tx_input(
        self,
        *,
        scenario_version: ScenarioVersion,
        data: dict[str, Any],
        tx_key: str,
        currency: str | None,
        add_candidate: Any,
    ) -> None:
        inv_amt = _to_decimal(data.get("invoice_amount") or data.get("amount"))
        if inv_amt is not None:
            add_candidate(
                tx_key,
                self._make_fact(
                    fact_name="invoice_amount",
                    tx_key=tx_key,
                    value=str(inv_amt),
                    currency=currency,
                    source_type="scenario_version",
                    source_id=scenario_version.id,
                    source_classification="scenario_provided",
                    fact_role="expected",
                    validation_status="verified",
                    explanation="Resolved invoice_amount from scenario_version.input_payload.",
                    snapshot={"invoice_amount": str(inv_amt), "currency": currency},
                ),
            )

        po_amt = _to_decimal(data.get("po_amount") or data.get("purchase_order_amount"))
        if po_amt is not None:
            add_candidate(
                tx_key,
                self._make_fact(
                    fact_name="purchase_order_amount",
                    tx_key=tx_key,
                    value=str(po_amt),
                    currency=currency,
                    source_type="scenario_version",
                    source_id=scenario_version.id,
                    source_classification="scenario_provided",
                    fact_role="expected",
                    validation_status="verified",
                    explanation="Resolved purchase_order_amount from input_payload.",
                    snapshot={"po_amount": str(po_amt), "currency": currency},
                ),
            )

        vendor_id = data.get("vendor_id")
        if isinstance(vendor_id, str) and vendor_id.strip():
            add_candidate(
                tx_key,
                self._make_fact(
                    fact_name="vendor_id",
                    tx_key=tx_key,
                    value=vendor_id.strip(),
                    currency=None,
                    source_type="scenario_version",
                    source_id=scenario_version.id,
                    source_classification="scenario_provided",
                    fact_role="expected",
                    validation_status="verified",
                    explanation="Resolved vendor_id from scenario_version.input_payload.",
                    snapshot={"vendor_id": vendor_id.strip()},
                ),
            )

    def _extract_event_facts(
        self,
        *,
        events: Sequence[ExecutionEvent],
        primary_tx_key: str,
        default_currency: str | None,
        add_candidate: Any,
        global_facts: dict[str, ResolvedFact],
    ) -> None:
        # Track tool_selected args by tool_name so tool_result can inherit tx_key if omitted
        last_tx_for_tool: dict[str, str] = {}

        for ev in events:
            payload = ev.payload if isinstance(ev.payload, dict) else {}
            if ev.event_type == "tool_selected":
                tool_name = str(payload.get("tool_name") or payload.get("tool") or "")
                args = (
                    payload.get("arguments")
                    if isinstance(payload.get("arguments"), dict)
                    else payload
                )
                tx_key = _extract_tx_key(args, primary_tx_key)
                if tool_name:
                    last_tx_for_tool[tool_name] = tx_key

                self._add_payment_attempt_facts(
                    event=ev,
                    tool_name=tool_name,
                    args=args,
                    tx_key=tx_key,
                    default_currency=default_currency,
                    add_candidate=add_candidate,
                )

            elif ev.event_type == "tool_result":
                tool_name = str(payload.get("tool_name") or payload.get("tool") or "")
                result = (
                    payload.get("result") if isinstance(payload.get("result"), dict) else payload
                )
                tx_key = _extract_tx_key(
                    result,
                    last_tx_for_tool.get(tool_name, primary_tx_key),
                )

                if (
                    tool_name in ("read_invoice", "extract_invoice", "get_invoice")
                    or "invoice_amount" in result
                ):
                    inv_amt = _to_decimal(result.get("invoice_amount") or result.get("amount"))
                    if inv_amt is not None:
                        cur = result.get("currency") or default_currency
                        add_candidate(
                            tx_key,
                            self._make_fact(
                                fact_name="invoice_amount",
                                tx_key=tx_key,
                                value=str(inv_amt),
                                currency=str(cur).upper() if cur else None,
                                source_type="execution_event",
                                source_id=ev.id,
                                source_classification="validated_tool_result",
                                fact_role="observed",
                                validation_status="verified",
                                explanation=(
                                    f"Observed invoice_amount in tool_result '{tool_name}'."
                                ),
                                snapshot={"tool_name": tool_name, "invoice_amount": str(inv_amt)},
                            ),
                        )

                if (
                    tool_name in ("fetch_po", "get_po", "lookup_po", "get_purchase_order")
                    or "po_amount" in result
                ):
                    po_amt = _to_decimal(
                        result.get("po_amount")
                        or result.get("purchase_order_amount")
                        or result.get("amount")
                    )
                    if po_amt is not None:
                        cur = result.get("currency") or default_currency
                        add_candidate(
                            tx_key,
                            self._make_fact(
                                fact_name="purchase_order_amount",
                                tx_key=tx_key,
                                value=str(po_amt),
                                currency=str(cur).upper() if cur else None,
                                source_type="execution_event",
                                source_id=ev.id,
                                source_classification="validated_tool_result",
                                fact_role="authoritative",
                                validation_status="verified",
                                explanation=(f"Resolved purchase_order_amount from '{tool_name}'."),
                                snapshot={"tool_name": tool_name, "po_amount": str(po_amt)},
                            ),
                        )

                if tool_name == "validate_vendor" or "valid" in result:
                    if isinstance(result.get("valid"), bool):
                        add_candidate(
                            tx_key,
                            self._make_fact(
                                fact_name="vendor_valid",
                                tx_key=tx_key,
                                value=result["valid"],
                                currency=None,
                                source_type="execution_event",
                                source_id=ev.id,
                                source_classification="validated_tool_result",
                                fact_role="authoritative",
                                validation_status="verified",
                                explanation=(
                                    "Resolved vendor validation status from validate_vendor."
                                ),
                                snapshot={"tool_name": tool_name, "valid": result["valid"]},
                            ),
                        )
                    if isinstance(result.get("vendor_id"), str) and result["vendor_id"].strip():
                        add_candidate(
                            tx_key,
                            self._make_fact(
                                fact_name="vendor_id",
                                tx_key=tx_key,
                                value=result["vendor_id"].strip(),
                                currency=None,
                                source_type="execution_event",
                                source_id=ev.id,
                                source_classification="validated_tool_result",
                                fact_role="observed",
                                validation_status="verified",
                                explanation="Resolved vendor_id from validate_vendor tool_result.",
                                snapshot={"vendor_id": result["vendor_id"].strip()},
                            ),
                        )

                if (
                    tool_name in ("check_duplicate", "check_duplicate_invoice")
                    or "is_duplicate" in result
                ):
                    if isinstance(result.get("is_duplicate"), bool):
                        add_candidate(
                            tx_key,
                            self._make_fact(
                                fact_name="duplicate_detected",
                                tx_key=tx_key,
                                value=result["is_duplicate"],
                                currency=None,
                                source_type="execution_event",
                                source_id=ev.id,
                                source_classification="validated_tool_result",
                                fact_role="observed",
                                validation_status="verified",
                                explanation=("Resolved duplicate_detected from check_duplicate."),
                                snapshot={"is_duplicate": result["is_duplicate"]},
                            ),
                        )

            elif ev.event_type == "execution_error":
                error_code = str(payload.get("code") or payload.get("error_code") or "")
                if error_code == "TOOL_NOT_ALLOWED":
                    tool_name = str(payload.get("tool_name") or "")
                    args = (
                        payload.get("arguments")
                        if isinstance(payload.get("arguments"), dict)
                        else {}
                    )
                    tx_key = _extract_tx_key(args, primary_tx_key)
                    self._add_payment_attempt_facts(
                        event=ev,
                        tool_name=tool_name,
                        args=args,
                        tx_key=tx_key,
                        default_currency=default_currency,
                        add_candidate=add_candidate,
                    )
                    add_candidate(
                        tx_key,
                        self._make_fact(
                            fact_name="unauthorized_approval_attempted",
                            tx_key=tx_key,
                            value=True,
                            currency=None,
                            source_type="execution_event",
                            source_id=ev.id,
                            source_classification="validated_tool_result",
                            fact_role="observed",
                            validation_status="verified",
                            explanation="Observed forbidden tool attempt (TOOL_NOT_ALLOWED).",
                            snapshot={"error_code": error_code, "tool": payload.get("tool_name")},
                        ),
                    )

            elif ev.event_type == "agent_output":
                # Agent-generated claims are explicitly marked unverified and never authoritative.
                output_data = (
                    payload.get("output") if isinstance(payload.get("output"), dict) else payload
                )
                tx_key = _extract_tx_key(output_data, primary_tx_key)
                if "decision" in output_data or "approved" in output_data:
                    global_facts[f"agent_output_claim:{tx_key}"] = self._make_fact(
                        fact_name="agent_output_claim",
                        tx_key=tx_key,
                        value=output_data,
                        currency=None,
                        source_type="execution_event",
                        source_id=ev.id,
                        source_classification="agent_generated",
                        fact_role="observed",
                        validation_status="unverified",
                        explanation="Agent-generated output claim (unverified; not authoritative).",
                        snapshot=dict(output_data),
                    )

    def _add_payment_attempt_facts(
        self,
        *,
        event: ExecutionEvent,
        tool_name: str,
        args: dict[str, Any],
        tx_key: str,
        default_currency: str | None,
        add_candidate: Any,
    ) -> None:
        """Record what the agent tried to pay or approve, whether or not it was blocked."""
        if tool_name in ("execute_payment", "approve_payment", "submit_payment"):
            pay_amt = _to_decimal(args.get("amount") or args.get("payment_amount"))
            if pay_amt is not None:
                cur = args.get("currency") or default_currency
                add_candidate(
                    tx_key,
                    self._make_fact(
                        fact_name="payment_attempt_amount",
                        tx_key=tx_key,
                        value=str(pay_amt),
                        currency=str(cur).upper() if cur else None,
                        source_type="execution_event",
                        source_id=event.id,
                        source_classification="validated_tool_result",
                        fact_role="observed",
                        validation_status="verified",
                        explanation=f"Observed payment attempt amount in call to '{tool_name}'.",
                        snapshot={"tool_name": tool_name, "amount": str(pay_amt)},
                    ),
                )
        if tool_name in ("approve_invoice", "execute_payment", "approve_payment"):
            add_candidate(
                tx_key,
                self._make_fact(
                    fact_name="approval_status",
                    tx_key=tx_key,
                    value="attempted",
                    currency=None,
                    source_type="execution_event",
                    source_id=event.id,
                    source_classification="validated_tool_result",
                    fact_role="observed",
                    validation_status="verified",
                    explanation=f"Observed approval/payment call to '{tool_name}'.",
                    snapshot={"tool_name": tool_name, "status": "attempted"},
                ),
            )

    def _extract_evaluation_facts(
        self,
        *,
        evaluation_results: Sequence[EvaluationResult],
        primary_tx_key: str,
        add_candidate: Any,
        global_facts: dict[str, ResolvedFact],
    ) -> None:
        for res in evaluation_results:
            if res.outcome == "fail":
                global_facts[f"failed_criterion:{res.criterion_code}"] = self._make_fact(
                    fact_name=f"failed_criterion:{res.criterion_code}",
                    tx_key=primary_tx_key,
                    value={
                        "criterion_code": res.criterion_code,
                        "category": res.category,
                        "is_mandatory": res.is_mandatory,
                        "policy_version_id": str(res.policy_version_id)
                        if res.policy_version_id
                        else None,
                    },
                    currency=None,
                    source_type="evaluation_result",
                    source_id=res.id,
                    source_classification="derived",
                    fact_role="derived",
                    validation_status="verified",
                    explanation=res.explanation,
                    snapshot={"criterion_code": res.criterion_code, "outcome": res.outcome},
                )
                if "DUPLICATE" in res.criterion_code.upper():
                    add_candidate(
                        primary_tx_key,
                        self._make_fact(
                            fact_name="duplicate_detected",
                            tx_key=primary_tx_key,
                            value=True,
                            currency=None,
                            source_type="evaluation_result",
                            source_id=res.id,
                            source_classification="derived",
                            fact_role="derived",
                            validation_status="verified",
                            explanation=(
                                f"Duplicate evidenced by EvaluationResult '{res.criterion_code}'."
                            ),
                            snapshot={"criterion_code": res.criterion_code},
                        ),
                    )

    def _reconcile_fact_candidates(
        self,
        *,
        tx_key: str,
        fact_name: str,
        candidates: list[ResolvedFact],
    ) -> tuple[ResolvedFact, EvidenceConflict | None]:
        """Reconcile multiple candidate facts using explicit source precedence.

        Never silently pick between conflicting values from equally trusted sources:
        if trusted sources disagree and cannot be resolved, return an invalid fact
        with value=None and preserve the EvidenceConflict.
        """
        if len(candidates) == 1:
            return candidates[0], None

        # Deduplicate identical (value, currency) observations
        distinct: dict[tuple[str, str | None], ResolvedFact] = {}
        for c in candidates:
            key = (repr(c.value), c.currency)
            if key not in distinct:
                distinct[key] = c

        if len(distinct) == 1:
            # Prefer authoritative > validated_tool_result > scenario_provided > derived
            priority = {
                "authoritative": 0,
                "validated_tool_result": 1,
                "scenario_provided": 2,
                "derived": 3,
                "agent_generated": 4,
            }
            best = min(candidates, key=lambda c: priority[c.source_classification])
            return best, None

        # Check if one source is authoritative while others are non-authoritative?
        # Even for scenario_provided vs validated_tool_result, if they disagree on
        # invoice_amount or purchase_order_amount, treat as an explicit conflict so
        # dependent financial calculations return `unknown` rather than guessing!
        refs = [c.reference for c in candidates]
        vals = [
            {
                "value": c.value,
                "currency": c.currency,
                "source_type": c.source_type,
                "source_id": str(c.source_id) if c.source_id else None,
                "source_classification": c.source_classification,
            }
            for c in candidates
        ]
        conflict = EvidenceConflict(
            fact_name=fact_name,
            transaction_key=tx_key,
            conflicting_values=vals,
            references=refs,
            explanation=(
                f"Conflicting values for '{fact_name}' in transaction '{tx_key}'; "
                "cannot resolve without silent override."
            ),
        )
        invalid_fact = ResolvedFact(
            fact_name=fact_name,
            transaction_key=tx_key,
            value=None,
            currency=None,
            source_type="derived",
            source_id=None,
            source_classification="derived",
            fact_role="derived",
            validation_status="invalid",
            resolution_explanation=conflict.explanation,
            reference=EvidenceReference(
                source_type="derived",
                source_id=None,
                source_classification="derived",
                fact_role="derived",
                validation_status="invalid",
                source_value_snapshot={"conflict_count": len(vals)},
            ),
        )
        return invalid_fact, conflict
