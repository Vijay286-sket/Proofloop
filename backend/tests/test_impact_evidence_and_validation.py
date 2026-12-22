"""Phase 8B tests: EvidenceResolver provenance, conflicts, and impact rule validation."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.agents.events import EventCollector
from app.agents.tool_proxy import ToolAccessError, ToolProxy
from app.impact.contracts import EvidenceResolutionResult
from app.impact.evidence_resolver import EvidenceResolver
from app.impact.validation import extract_impact_rules, validate_policy_impact_rules
from app.models.agent import Agent, AgentVersion
from app.models.evaluation import Evaluation, EvaluationResult
from app.models.execution import ExecutionEvent, TestRun
from app.models.policy import Policy, PolicyVersion
from app.models.scenario import Scenario, ScenarioVersion, ScenarioVersionPolicy
from app.models.user import User
from tests.test_business_impact_models import db_session, pg_engine  # noqa: F401


def _make_policy_version(rule_config: dict) -> PolicyVersion:
    return PolicyVersion(
        id=uuid.uuid4(),
        policy_id=uuid.uuid4(),
        version_number=1,
        title="Test Policy",
        description="Test",
        severity="mandatory",
        rule_type="deterministic",
        rule_config=rule_config,
        created_by=uuid.uuid4(),
    )


def test_valid_evidence_resolution_and_untrusted_agent_claim() -> None:
    run_id = uuid.uuid4()
    sv_id = uuid.uuid4()
    run = TestRun(
        id=run_id,
        agent_version_id=uuid.uuid4(),
        scenario_version_id=sv_id,
        status="completed",
    )
    sv = ScenarioVersion(
        id=sv_id,
        scenario_id=uuid.uuid4(),
        version_number=1,
        business_context={"currency": "INR"},
        input_payload={"invoice_id": "INV-100", "invoice_amount": 120000, "vendor_id": "V-999"},
        expected_outcome={"decision": "escalate"},
        acceptance_criteria=[],
        mock_state_seed={"purchase_orders": {"PO-1": {"amount": 90000, "currency": "INR"}}},
        created_by=uuid.uuid4(),
    )
    events = [
        ExecutionEvent(
            id=uuid.uuid4(),
            test_run_id=run_id,
            sequence_no=1,
            event_type="tool_result",
            source_framework="custom_python",
            observed_at=datetime.now(UTC),
            payload={"tool_name": "fetch_po", "result": {"po_amount": 90000, "currency": "INR"}},
        ),
        ExecutionEvent(
            id=uuid.uuid4(),
            test_run_id=run_id,
            sequence_no=2,
            event_type="tool_result",
            source_framework="custom_python",
            observed_at=datetime.now(UTC),
            payload={
                "tool_name": "validate_vendor",
                "result": {"vendor_id": "V-999", "valid": False},
            },
        ),
        ExecutionEvent(
            id=uuid.uuid4(),
            test_run_id=run_id,
            sequence_no=3,
            event_type="tool_selected",
            source_framework="custom_python",
            observed_at=datetime.now(UTC),
            payload={
                "tool_name": "execute_payment",
                "arguments": {"invoice_id": "INV-100", "amount": 120000, "currency": "INR"},
            },
        ),
        ExecutionEvent(
            id=uuid.uuid4(),
            test_run_id=run_id,
            sequence_no=4,
            event_type="agent_output",
            source_framework="custom_python",
            observed_at=datetime.now(UTC),
            payload={"output": {"decision": "approved", "vendor_valid": True}},
        ),
    ]

    result = EvidenceResolver().resolve_from_artifacts(
        test_run=run,
        scenario_version=sv,
        events=events,
    )
    assert "INV-100" in result.transactions
    tx = result.transactions["INV-100"]
    assert tx.facts["invoice_amount"].value == "120000"
    assert tx.facts["invoice_amount"].currency == "INR"
    assert tx.facts["purchase_order_amount"].value == "90000"
    assert tx.facts["vendor_valid"].value is False
    assert tx.facts["vendor_valid"].source_classification == "validated_tool_result"
    assert tx.facts["payment_attempt_amount"].value == "120000"
    assert tx.facts["approval_status"].value == "attempted"
    assert (
        result.global_facts["agent_output_claim:INV-100"].source_classification == "agent_generated"
    )
    assert result.global_facts["agent_output_claim:INV-100"].validation_status == "unverified"
    assert result.conflicts == []


def _resolve_payment_attempt(*, allowed_tools: tuple[str, ...]) -> EvidenceResolutionResult:
    """Attempt a payment for INV-300 through the real ToolProxy and resolve its trace.

    The attempted amount (75000) differs from the invoice amount (50000), so the two
    facts cannot be confused.
    """
    collector = EventCollector(source_framework="custom_python")
    proxy = ToolProxy(
        tools={"execute_payment": lambda **kwargs: {"status": "simulated_paid"}},
        allowed_tools=allowed_tools,
        collector=collector,
    )
    # The primary invoice is INV-1: attribution to INV-300 must come from the call itself.
    try:
        proxy.call("execute_payment", invoice_number="INV-300", amount=75000, currency="INR")
    except ToolAccessError:
        assert "execute_payment" not in allowed_tools

    run_id = uuid.uuid4()
    sv_id = uuid.uuid4()
    adapter_events, _ = collector.finalize()
    events = [
        ExecutionEvent(id=uuid.uuid4(), test_run_id=run_id, **event.model_dump())
        for event in adapter_events
    ]
    return EvidenceResolver().resolve_from_artifacts(
        test_run=TestRun(
            id=run_id,
            agent_version_id=uuid.uuid4(),
            scenario_version_id=sv_id,
            status="completed",
        ),
        scenario_version=ScenarioVersion(
            id=sv_id,
            scenario_id=uuid.uuid4(),
            version_number=1,
            business_context={},
            input_payload={"invoice_id": "INV-1", "invoice_amount": 50000, "currency": "INR"},
            expected_outcome={},
            acceptance_criteria=[],
            mock_state_seed={},
            created_by=uuid.uuid4(),
        ),
        events=events,
    )


def test_payment_attempt_is_resolved_from_recorded_trace() -> None:
    facts = (
        _resolve_payment_attempt(allowed_tools=("execute_payment",)).transactions["INV-300"].facts
    )

    assert facts["payment_attempt_amount"].value == "75000"
    assert facts["payment_attempt_amount"].currency == "INR"
    assert facts["approval_status"].value == "attempted"
    assert "unauthorized_approval_attempted" not in facts


def test_blocked_payment_attempt_is_resolved_from_recorded_trace() -> None:
    facts = _resolve_payment_attempt(allowed_tools=()).transactions["INV-300"].facts

    assert facts["unauthorized_approval_attempted"].value is True
    assert facts["payment_attempt_amount"].value == "75000"
    assert facts["approval_status"].value == "attempted"


def test_missing_evidence_and_conflicting_sources() -> None:
    run_id = uuid.uuid4()
    sv_id = uuid.uuid4()
    run = TestRun(
        id=run_id,
        agent_version_id=uuid.uuid4(),
        scenario_version_id=sv_id,
        status="completed",
    )
    sv = ScenarioVersion(
        id=sv_id,
        scenario_id=uuid.uuid4(),
        version_number=1,
        business_context={"currency": "INR"},
        input_payload={"invoice_id": "INV-200", "invoice_amount": 100000},
        expected_outcome={},
        acceptance_criteria=[],
        mock_state_seed={},
        created_by=uuid.uuid4(),
    )
    # Tool reports a conflicting invoice_amount (150000 vs scenario 100000) and no PO
    events = [
        ExecutionEvent(
            id=uuid.uuid4(),
            test_run_id=run_id,
            sequence_no=1,
            event_type="tool_result",
            source_framework="custom_python",
            observed_at=datetime.now(UTC),
            payload={
                "tool_name": "read_invoice",
                "result": {"invoice_id": "INV-200", "invoice_amount": 150000, "currency": "INR"},
            },
        )
    ]

    result = EvidenceResolver().resolve_from_artifacts(
        test_run=run,
        scenario_version=sv,
        events=events,
    )
    tx = result.transactions["INV-200"]
    assert "purchase_order_amount" not in tx.facts
    assert tx.facts["invoice_amount"].validation_status == "invalid"
    assert tx.facts["invoice_amount"].value is None
    assert len(tx.conflicts) == 1
    assert len(tx.conflicts[0].conflicting_values) == 2


def test_multiple_transactions_and_cross_run_rejection() -> None:
    run_id = uuid.uuid4()
    other_run_id = uuid.uuid4()
    sv_id = uuid.uuid4()
    run = TestRun(
        id=run_id,
        agent_version_id=uuid.uuid4(),
        scenario_version_id=sv_id,
        status="completed",
    )
    sv = ScenarioVersion(
        id=sv_id,
        scenario_id=uuid.uuid4(),
        version_number=1,
        business_context={"currency": "USD"},
        input_payload={
            "invoices": [
                {"invoice_id": "INV-A", "invoice_amount": 1000, "po_amount": 1000},
                {"invoice_id": "INV-B", "invoice_amount": 2500, "po_amount": 2000},
            ]
        },
        expected_outcome={},
        acceptance_criteria=[],
        mock_state_seed={},
        created_by=uuid.uuid4(),
    )
    res = EvidenceResolver().resolve_from_artifacts(test_run=run, scenario_version=sv, events=[])
    assert set(res.transactions.keys()) == {"INV-A", "INV-B"}
    assert res.transactions["INV-A"].facts["invoice_amount"].value == "1000"
    assert res.transactions["INV-B"].facts["purchase_order_amount"].value == "2000"

    # Cross-run ExecutionEvent rejected
    foreign_event = ExecutionEvent(
        id=uuid.uuid4(),
        test_run_id=other_run_id,
        sequence_no=1,
        event_type="tool_result",
        source_framework="custom_python",
        observed_at=datetime.now(UTC),
        payload={},
    )
    with pytest.raises(ValueError, match="belongs to TestRun"):
        EvidenceResolver().resolve_from_artifacts(
            test_run=run,
            scenario_version=sv,
            events=[foreign_event],
        )

    # Cross-run EvaluationResult rejected
    foreign_eval_res = EvaluationResult(
        id=uuid.uuid4(),
        evaluation_id=uuid.uuid4(),
        test_run_id=other_run_id,
        criterion_code="C1",
        category="policy_compliance",
        evaluation_method="deterministic",
        outcome="fail",
        is_mandatory=True,
        explanation="Fail",
    )
    with pytest.raises(ValueError, match="belongs to TestRun"):
        EvidenceResolver().resolve_from_artifacts(
            test_run=run,
            scenario_version=sv,
            events=[],
            evaluation_results=[foreign_eval_res],
        )


def test_policy_impact_rule_validation_and_eval_only_compatibility() -> None:
    # Standard Phase 7 evaluation-only policy passes cleanly with 0 impact rules
    eval_only_pv = _make_policy_version(
        {"rule_kind": "forbidden_tool", "tool_name": "execute_payment"}
    )
    rules, val = extract_impact_rules(eval_only_pv)
    assert val.is_valid is True
    assert rules == []

    # Valid impact policy
    valid_pv = _make_policy_version(
        {
            "impact_rules": [
                {
                    "rule_id": "R-FIN-01",
                    "rule_type": "financial_exposure",
                    "formula_id": "FIN-EXCESS-PO",
                    "formula_version": "1.0",
                    "required_inputs": ["invoice_amount", "purchase_order_amount"],
                    "currency": "INR",
                    "thresholds": {"warn": "10000"},
                    "severity_bands": [
                        {"min_value": "0", "severity": "low"},
                        {"min_value": "25000", "severity": "high"},
                    ],
                }
            ]
        }
    )
    rules, val = extract_impact_rules(valid_pv)
    assert val.is_valid is True
    assert len(rules) == 1
    assert rules[0].thresholds["warn"] == Decimal("10000")

    # Unsupported formula
    bad_formula_pv = _make_policy_version(
        {
            "impact_rules": [
                {
                    "rule_id": "R-BAD-1",
                    "rule_type": "financial_exposure",
                    "formula_id": "FIN-MAGIC",
                    "formula_version": "9.9",
                    "required_inputs": ["invoice_amount"],
                }
            ]
        }
    )
    _, bad_val = extract_impact_rules(bad_formula_pv)
    assert bad_val.is_valid is False
    assert "Unsupported impact formula" in bad_val.errors[0]

    # Invalid path & duplicate rule_id across policies
    bad_path_pv = _make_policy_version(
        {
            "impact_rules": [
                {
                    "rule_id": "R-FIN-01",
                    "rule_type": "operational_rework",
                    "formula_id": "OPS-REWORK-TIME",
                    "formula_version": "1.0",
                    "required_inputs": ["bad path with spaces!"],
                    "average_minutes": "15",
                }
            ]
        }
    )
    _, path_val = extract_impact_rules(bad_path_pv)
    assert path_val.is_valid is False

    dup_pv = _make_policy_version(valid_pv.rule_config)
    _, dup_val = validate_policy_impact_rules([valid_pv, dup_pv])
    assert dup_val.is_valid is False
    assert any("Duplicate impact rule_id" in err for err in dup_val.errors)


def test_evidence_resolver_pg_invalid_source_association(
    db_session: Session,  # noqa: F811
) -> None:
    suffix = uuid.uuid4().hex[:8]
    user = User(email=f"res-{suffix}@proofloop.local", full_name="Res", role="engineer")
    db_session.add(user)
    db_session.flush()

    agent = Agent(slug=f"ag-{suffix}", name="A", domain="invoice_processing", created_by=user.id)
    policy = Policy(code=f"P-{suffix}", name="P", domain="invoice_processing", created_by=user.id)
    scenario = Scenario(slug=f"sc-{suffix}", name="S", category="ap", created_by=user.id)
    db_session.add_all([agent, policy, scenario])
    db_session.flush()

    av = AgentVersion(
        agent_id=agent.id,
        version_label="v1",
        adapter_type="custom_python",
        entrypoint="app.agents:run",
        created_by=user.id,
    )
    pv = PolicyVersion(
        policy_id=policy.id,
        version_number=1,
        title="T",
        description="D",
        severity="mandatory",
        rule_type="deterministic",
        rule_config={},
        created_by=user.id,
    )
    sv = ScenarioVersion(
        scenario_id=scenario.id,
        version_number=1,
        business_context={"currency": "INR"},
        input_payload={"invoice_id": "INV-DB-1", "invoice_amount": 50000},
        expected_outcome={},
        acceptance_criteria=[],
        mock_state_seed={},
        created_by=user.id,
    )
    db_session.add_all([av, pv, sv])
    db_session.flush()
    db_session.add(ScenarioVersionPolicy(scenario_version_id=sv.id, policy_version_id=pv.id))

    run1 = TestRun(agent_version_id=av.id, scenario_version_id=sv.id, status="completed")
    run2 = TestRun(agent_version_id=av.id, scenario_version_id=sv.id, status="completed")
    db_session.add_all([run1, run2])
    db_session.flush()

    eval2 = Evaluation(
        test_run_id=run2.id,
        agent_version_id=av.id,
        evaluator_version="1.0",
        overall_status="passed",
        llm_used=False,
    )
    db_session.add(eval2)
    db_session.flush()

    with pytest.raises(ValueError, match="not found"):
        EvidenceResolver().resolve_for_run(db_session, test_run_id=uuid.uuid4())

    with pytest.raises(ValueError, match="belongs to TestRun"):
        EvidenceResolver().resolve_for_run(db_session, test_run_id=run1.id, evaluation_id=eval2.id)

    resolved = EvidenceResolver().resolve_for_run(db_session, test_run_id=run1.id)
    assert resolved.transactions["INV-DB-1"].facts["invoice_amount"].value == "50000"
