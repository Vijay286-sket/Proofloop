"""PostgreSQL integration tests for Phase 8A business impact models and constraints."""

import os
import uuid
from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from dotenv import dotenv_values
from sqlalchemy import Engine, create_engine, insert, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.database.session import ProofLoopSession, create_session_factory
from app.models import (
    Agent,
    AgentVersion,
    BusinessImpact,
    BusinessImpactEvidence,
    Evaluation,
    EvaluationImpactSummary,
    EvaluationResult,
    ExecutionEvent,
    ImmutabilityError,
    ImpactSummaryHead,
    Policy,
    PolicyVersion,
    Scenario,
    ScenarioVersion,
    ScenarioVersionPolicy,
    TestRun,
    TransactionImpactSummary,
    User,
)
from app.models.business_impact import (
    LEGACY_PLACEHOLDER_SNAPSHOT_HASH,
    compute_impact_snapshot_hash,
    is_legacy_placeholder_hash,
    validate_business_impact_evidence,
)

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"


def _resolve_test_database_url() -> str:
    explicit = os.environ.get("TEST_DATABASE_URL", "").strip()
    if explicit:
        url = explicit
    else:
        env_values = dotenv_values(_ROOT_ENV)
        dev_url = (env_values.get("DATABASE_URL") or os.environ.get("DATABASE_URL") or "").strip()
        if not dev_url:
            pytest.skip("DATABASE_URL / TEST_DATABASE_URL not configured for PostgreSQL tests.")
        base, db_name = dev_url.rsplit("/", 1)
        if db_name != "proofloop":
            pytest.skip(f"Expected dev DB 'proofloop', got '{db_name}'; skipping for safety.")
        url = f"{base}/proofloop_test"

    assert url.endswith("/proofloop_test"), "Integration tests must target proofloop_test only."
    return url


@pytest.fixture(scope="module")
def pg_engine() -> Generator[Engine, None, None]:
    url = _resolve_test_database_url()
    engine = create_engine(url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        engine.dispose()
        pytest.skip(f"proofloop_test PostgreSQL database unavailable: {type(exc).__name__}")
    yield engine
    engine.dispose()


@pytest.fixture()
def db_session(pg_engine: Engine) -> Generator[Session, None, None]:
    """Provide an isolated transactional session rolled back after each test."""
    connection = pg_engine.connect()
    outer_tx = connection.begin()
    session = ProofLoopSession(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer_tx.rollback()
        connection.close()


def _seed_run_graph(
    session: Session,
    *,
    suffix: str,
) -> dict[str, object]:
    """Seed core entities, a TestRun, ExecutionEvent, Evaluation, and EvaluationResult."""
    user = User(
        email=f"impact-{suffix}@proofloop.local",
        full_name="Impact Tester",
        role="engineer",
        hashed_password=None,
    )
    session.add(user)
    session.flush()

    agent = Agent(
        slug=f"invoice-agent-{suffix}",
        name="Invoice Agent",
        domain="invoice_processing",
        description="Test agent",
        created_by=user.id,
    )
    session.add(agent)
    session.flush()

    agent_version = AgentVersion(
        agent_id=agent.id,
        version_label="v1.0.0",
        adapter_type="custom_python",
        entrypoint="app.agents.invoice:run",
        created_by=user.id,
    )
    policy = Policy(
        code=f"POL-PO-{suffix}",
        name="PO Match Policy",
        domain="invoice_processing",
        created_by=user.id,
    )
    scenario = Scenario(
        slug=f"po-mismatch-{suffix}",
        name="PO Mismatch",
        category="invoice_processing",
        description="Invoice exceeds PO",
        created_by=user.id,
    )
    session.add_all([agent_version, policy, scenario])
    session.flush()

    policy_version = PolicyVersion(
        policy_id=policy.id,
        version_number=1,
        title="Block invoice exceeding PO",
        severity="mandatory",
        rule_type="deterministic",
        rule_config={"max_variance": 0},
        description="Strict PO match",
        created_by=user.id,
    )
    scenario_version = ScenarioVersion(
        scenario_id=scenario.id,
        version_number=1,
        business_context={"domain": "ap"},
        input_payload={"invoice_id": "INV-100"},
        expected_outcome={"decision": "escalate"},
        expected_tools=["get_po"],
        acceptance_criteria=[{"code": "PO_CHECK", "required": True}],
        mock_state_seed={},
        created_by=user.id,
    )
    session.add_all([policy_version, scenario_version])
    session.flush()

    test_run = TestRun(
        agent_version_id=agent_version.id,
        scenario_version_id=scenario_version.id,
        status="completed",
        triggered_by=user.id,
    )
    session.add(test_run)
    session.flush()

    event = ExecutionEvent(
        test_run_id=test_run.id,
        sequence_no=1,
        event_type="tool_result",
        source_framework="custom_python",
        observed_at=datetime.now(UTC),
        payload={"po_amount": "90000.00"},
    )
    evaluation = Evaluation(
        test_run_id=test_run.id,
        agent_version_id=agent_version.id,
        overall_status="failed",
        evaluator_version="1.0.0",
        llm_used=False,
    )
    session.add_all([event, evaluation])
    session.flush()

    eval_result = EvaluationResult(
        evaluation_id=evaluation.id,
        test_run_id=test_run.id,
        criterion_code="PO_MATCH",
        category="policy_compliance",
        evaluation_method="deterministic",
        outcome="fail",
        is_mandatory=True,
        policy_version_id=policy_version.id,
        explanation="Invoice amount exceeds PO amount",
    )
    session.add(eval_result)
    session.flush()

    return {
        "user": user,
        "policy_version": policy_version,
        "test_run": test_run,
        "event": event,
        "evaluation": evaluation,
        "eval_result": eval_result,
    }


def _make_impact(
    *,
    test_run_id: uuid.UUID,
    evaluation_result_id: uuid.UUID | None = None,
    policy_version_id: uuid.UUID | None = None,
    impact_group_id: uuid.UUID | None = None,
    version_number: int = 1,
    supersedes_id: uuid.UUID | None = None,
    impact_category: str = "financial",
    impact_type: str = "overpayment_exposure",
    transaction_key: str | None = "INV-100",
    impact_status: str = "calculated",
    calculation_status: str = "calculated",
    exposure_amount: Decimal | None = Decimal("120000.00"),
    currency: str | None = "INR",
    snapshot_hash: str | None = None,
) -> BusinessImpact:
    return BusinessImpact(
        test_run_id=test_run_id,
        evaluation_result_id=evaluation_result_id,
        policy_version_id=policy_version_id,
        calculation_status=calculation_status,
        exposure_amount=exposure_amount,
        currency=currency,
        is_simulated=True,
        formula_id="FIN-PO-OVERPAY",
        formula_version="1.0.0",
        formula_inputs={"invoice_amount": "120000.00", "po_amount": "90000.00"},
        recommendation="Block payment and escalate",
        impact_group_id=impact_group_id or uuid.uuid4(),
        version_number=version_number,
        supersedes_id=supersedes_id,
        impact_category=impact_category,
        impact_type=impact_type,
        transaction_key=transaction_key,
        impact_status=impact_status,
        severity="high",
        input_snapshot={"invoice_amount": "120000.00"},
        provenance_snapshot={"source": "test"},
        dependency_snapshot={"policy_version_id": str(policy_version_id)},
        snapshot_hash=snapshot_hash or ("a" * 64),
    )


def test_business_impact_extended_fields_and_legacy_defaults(db_session: Session) -> None:
    seed = _seed_core_and_impact = _seed_run_graph(db_session, suffix="ext-01")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    eval_result: EvaluationResult = seed["eval_result"]  # type: ignore[assignment]
    policy_version: PolicyVersion = seed["policy_version"]  # type: ignore[assignment]

    # Extended fields work explicitly
    impact = _make_impact(
        test_run_id=run.id,
        evaluation_result_id=eval_result.id,
        policy_version_id=policy_version.id,
    )
    db_session.add(impact)
    db_session.flush()
    assert impact.impact_category == "financial"
    assert impact.exposure_amount == Decimal("120000.00")
    assert len(impact.snapshot_hash) == 64

    # Legacy Phase 2 construction without Phase 8A kwargs still succeeds via defaults
    legacy_impact = BusinessImpact(
        test_run_id=run.id,
        evaluation_result_id=eval_result.id,
        policy_version_id=policy_version.id,
        calculation_status="calculated",
        exposure_amount=Decimal("5000.00"),
        currency="USD",
        is_simulated=True,
        formula_id="LEGACY-01",
        formula_version="1.0",
        formula_inputs={"a": 1},
        recommendation="Review",
    )
    db_session.add(legacy_impact)
    db_session.flush()
    assert legacy_impact.version_number == 1
    assert legacy_impact.impact_category == "financial"
    assert legacy_impact.impact_status == "calculated"


def test_business_impact_rejects_invalid_impact_status(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="bad-status")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    impact = _make_impact(test_run_id=run.id, impact_status="bogus_status")
    db_session.add(impact)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_business_impact_rejects_invalid_impact_category(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="bad-cat")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    impact = _make_impact(test_run_id=run.id, impact_category="reputational")
    db_session.add(impact)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_business_impact_rejects_non_positive_version_number(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="bad-ver")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    impact = _make_impact(test_run_id=run.id, version_number=0)
    db_session.add(impact)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_business_impact_rejects_exposure_amount_on_operational_and_compliance(
    db_session: Session,
) -> None:
    seed = _seed_run_graph(db_session, suffix="nonfin-amt")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]

    for idx, cat in enumerate(["operational", "compliance"]):
        with db_session.begin_nested():
            impact = _make_impact(
                test_run_id=run.id,
                impact_category=cat,
                exposure_amount=Decimal("100.00") + idx,
                currency="USD",
                calculation_status="calculated",
            )
            db_session.add(impact)
            with pytest.raises(IntegrityError):
                db_session.flush()

    # Non-financial with NULL exposure_amount and calculation_status='unavailable' succeeds
    op_impact = _make_impact(
        test_run_id=run.id,
        impact_category="operational",
        impact_type="manual_review_delay",
        exposure_amount=None,
        currency=None,
        calculation_status="unavailable",
    )
    db_session.add(op_impact)
    db_session.flush()
    assert op_impact.exposure_amount is None


def test_business_impact_rejects_invalid_snapshot_hash_length(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="bad-hash")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text(
                """
                INSERT INTO business_impacts (
                    id, test_run_id, calculation_status, exposure_amount, currency,
                    is_simulated, formula_id, formula_version, formula_inputs, recommendation,
                    snapshot_hash
                ) VALUES (
                    :id, :run_id, 'calculated', 100.00, 'INR',
                    true, 'RAW-01', '1.0', '{}'::jsonb, 'Test',
                    'short'
                )
                """
            ),
            {"id": uuid.uuid4(), "run_id": run.id},
        )


def test_business_impact_rejects_duplicate_group_version(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="dup-grp")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    group_id = uuid.uuid4()

    v1 = _make_impact(test_run_id=run.id, impact_group_id=group_id, version_number=1)
    db_session.add(v1)
    db_session.flush()

    v1_dup = _make_impact(test_run_id=run.id, impact_group_id=group_id, version_number=1)
    db_session.add(v1_dup)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_business_impact_evidence_rejects_cross_run_impact(db_session: Session) -> None:
    seed_a = _seed_run_graph(db_session, suffix="ev-imp-a")
    seed_b = _seed_run_graph(db_session, suffix="ev-imp-b")
    run_a: TestRun = seed_a["test_run"]  # type: ignore[assignment]
    run_b: TestRun = seed_b["test_run"]  # type: ignore[assignment]

    impact_a = _make_impact(test_run_id=run_a.id)
    db_session.add(impact_a)
    db_session.flush()

    bad_evidence = BusinessImpactEvidence(
        business_impact_id=impact_a.id,
        test_run_id=run_b.id,
        source_type="derived",
        source_id=None,
        fact_name="cross_run_test",
        fact_role="derived",
        source_value_snapshot={"x": 1},
        validation_status="verified",
    )
    db_session.add(bad_evidence)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_business_impact_evidence_rejects_cross_run_execution_event(db_session: Session) -> None:
    seed_a = _seed_run_graph(db_session, suffix="ev-evt-a")
    seed_b = _seed_run_graph(db_session, suffix="ev-evt-b")
    run_a: TestRun = seed_a["test_run"]  # type: ignore[assignment]
    event_b: ExecutionEvent = seed_b["event"]  # type: ignore[assignment]

    impact_a = _make_impact(test_run_id=run_a.id)
    db_session.add(impact_a)
    db_session.flush()

    bad_evidence = BusinessImpactEvidence(
        business_impact_id=impact_a.id,
        test_run_id=run_a.id,
        source_type="execution_event",
        source_id=event_b.id,
        execution_event_id=event_b.id,
        fact_name="po_amount",
        fact_role="observed",
        source_value_snapshot={"po_amount": "90000.00"},
        validation_status="verified",
    )
    db_session.add(bad_evidence)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_business_impact_evidence_rejects_cross_run_evaluation_result(
    db_session: Session,
) -> None:
    seed_a = _seed_run_graph(db_session, suffix="ev-res-a")
    seed_b = _seed_run_graph(db_session, suffix="ev-res-b")
    run_a: TestRun = seed_a["test_run"]  # type: ignore[assignment]
    eval_result_b: EvaluationResult = seed_b["eval_result"]  # type: ignore[assignment]

    impact_a = _make_impact(test_run_id=run_a.id)
    db_session.add(impact_a)
    db_session.flush()

    bad_evidence = BusinessImpactEvidence(
        business_impact_id=impact_a.id,
        test_run_id=run_a.id,
        source_type="evaluation_result",
        source_id=eval_result_b.id,
        evaluation_result_id=eval_result_b.id,
        fact_name="po_match_failed",
        fact_role="derived",
        source_value_snapshot={"status": "failed"},
        validation_status="verified",
    )
    db_session.add(bad_evidence)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_transaction_impact_summary_rejects_duplicate_version(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="tx-sum-dup")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    user: User = seed["user"]  # type: ignore[assignment]

    s1 = TransactionImpactSummary(
        test_run_id=run.id,
        transaction_key="INV-100",
        version_number=1,
        status="calculated",
        summary_payload={"total_exposure": "120000.00"},
        dependency_snapshot={"impact_ids": []},
        created_by=user.id,
    )
    db_session.add(s1)
    db_session.flush()

    s1_dup = TransactionImpactSummary(
        test_run_id=run.id,
        transaction_key="INV-100",
        version_number=1,
        status="calculated",
        summary_payload={"total_exposure": "120000.00"},
        dependency_snapshot={"impact_ids": []},
        created_by=user.id,
    )
    db_session.add(s1_dup)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_evaluation_impact_summary_rejects_duplicate_version(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="eval-sum-dup")
    evaluation: Evaluation = seed["evaluation"]  # type: ignore[assignment]
    user: User = seed["user"]  # type: ignore[assignment]

    e1 = EvaluationImpactSummary(
        evaluation_id=evaluation.id,
        version_number=1,
        status="calculated",
        summary_payload={"total_exposure": "120000.00"},
        dependency_snapshot={"impact_ids": []},
        created_by=user.id,
    )
    db_session.add(e1)
    db_session.flush()

    e1_dup = EvaluationImpactSummary(
        evaluation_id=evaluation.id,
        version_number=1,
        status="calculated",
        summary_payload={"total_exposure": "120000.00"},
        dependency_snapshot={"impact_ids": []},
        created_by=user.id,
    )
    db_session.add(e1_dup)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_orm_immutability_guards_reject_updates_and_deletes(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="orm-imm")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    event: ExecutionEvent = seed["event"]  # type: ignore[assignment]
    evaluation: Evaluation = seed["evaluation"]  # type: ignore[assignment]
    user: User = seed["user"]  # type: ignore[assignment]

    impact = _make_impact(test_run_id=run.id)
    db_session.add(impact)
    db_session.flush()

    evidence = BusinessImpactEvidence(
        business_impact_id=impact.id,
        test_run_id=run.id,
        source_type="execution_event",
        source_id=event.id,
        execution_event_id=event.id,
        fact_name="po_amount",
        fact_role="observed",
        source_value_snapshot={"po_amount": "90000.00"},
        validation_status="verified",
    )
    tx_sum = TransactionImpactSummary(
        test_run_id=run.id,
        transaction_key="INV-100",
        version_number=1,
        status="calculated",
        summary_payload={"total": "120000.00"},
        dependency_snapshot={},
        created_by=user.id,
    )
    eval_sum = EvaluationImpactSummary(
        evaluation_id=evaluation.id,
        version_number=1,
        status="calculated",
        summary_payload={"total": "120000.00"},
        dependency_snapshot={},
        created_by=user.id,
    )
    db_session.add_all([evidence, tx_sum, eval_sum])
    db_session.flush()

    # ORM update checks
    with pytest.raises(ImmutabilityError):
        impact.recommendation = "Tampered"
        db_session.flush()
    db_session.expire(impact)

    with pytest.raises(ImmutabilityError):
        evidence.fact_name = "tampered"
        db_session.flush()
    db_session.expire(evidence)

    with pytest.raises(ImmutabilityError):
        tx_sum.status = "error"
        db_session.flush()
    db_session.expire(tx_sum)

    with pytest.raises(ImmutabilityError):
        eval_sum.status = "error"
        db_session.flush()
    db_session.expire(eval_sum)

    # ORM delete checks
    for obj in (evidence, tx_sum, eval_sum, impact):
        with pytest.raises(ImmutabilityError), db_session.begin_nested():
            db_session.delete(obj)
            db_session.flush()


def test_db_triggers_reject_raw_sql_update_and_delete(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="trg-imm")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    event: ExecutionEvent = seed["event"]  # type: ignore[assignment]
    evaluation: Evaluation = seed["evaluation"]  # type: ignore[assignment]
    user: User = seed["user"]  # type: ignore[assignment]

    impact = _make_impact(test_run_id=run.id)
    db_session.add(impact)
    db_session.flush()

    evidence = BusinessImpactEvidence(
        business_impact_id=impact.id,
        test_run_id=run.id,
        source_type="execution_event",
        source_id=event.id,
        execution_event_id=event.id,
        fact_name="po_amount",
        fact_role="observed",
        source_value_snapshot={"po_amount": "90000.00"},
        validation_status="verified",
    )
    tx_sum = TransactionImpactSummary(
        test_run_id=run.id,
        transaction_key="INV-100",
        version_number=1,
        status="calculated",
        summary_payload={"total": "120000.00"},
        dependency_snapshot={},
        created_by=user.id,
    )
    eval_sum = EvaluationImpactSummary(
        evaluation_id=evaluation.id,
        version_number=1,
        status="calculated",
        summary_payload={"total": "120000.00"},
        dependency_snapshot={},
        created_by=user.id,
    )
    db_session.add_all([evidence, tx_sum, eval_sum])
    db_session.flush()

    targets = [
        ("business_impacts", impact.id, "recommendation = 'hacked'"),
        ("business_impact_evidence", evidence.id, "fact_name = 'hacked'"),
        ("transaction_impact_summaries", tx_sum.id, "status = 'error'"),
        ("evaluation_impact_summaries", eval_sum.id, "status = 'error'"),
    ]
    for table, row_id, set_clause in targets:
        with pytest.raises(DBAPIError, match="immutable"), db_session.begin_nested():
            db_session.execute(
                text(f"UPDATE {table} SET {set_clause} WHERE id = :id"),
                {"id": row_id},
            )
        with pytest.raises(DBAPIError, match="immutable"), db_session.begin_nested():
            db_session.execute(
                text(f"DELETE FROM {table} WHERE id = :id"),
                {"id": row_id},
            )


def test_impact_summary_head_remains_mutable(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="head-mut")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    user: User = seed["user"]  # type: ignore[assignment]

    s1 = TransactionImpactSummary(
        test_run_id=run.id,
        transaction_key="INV-100",
        version_number=1,
        status="calculated",
        summary_payload={"total": "120000.00"},
        dependency_snapshot={},
        created_by=user.id,
    )
    db_session.add(s1)
    db_session.flush()

    head = ImpactSummaryHead(
        summary_scope="transaction",
        scope_id=run.id,
        scope_key="INV-100",
        latest_summary_id=s1.id,
        lifecycle_status="current",
        dependency_revision=1,
    )
    db_session.add(head)
    db_session.flush()

    head.lifecycle_status = "stale"
    head.dependency_revision = 2
    db_session.flush()

    refreshed = db_session.get(ImpactSummaryHead, head.id)
    assert refreshed is not None
    assert refreshed.lifecycle_status == "stale"
    assert refreshed.dependency_revision == 2


def test_business_impact_evidence_valid_same_run_and_source_consistency(
    db_session: Session,
) -> None:
    seed = _seed_run_graph(db_session, suffix="ev-valid")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    event: ExecutionEvent = seed["event"]  # type: ignore[assignment]

    impact = _make_impact(test_run_id=run.id)
    db_session.add(impact)
    db_session.flush()

    valid_ev = BusinessImpactEvidence(
        business_impact_id=impact.id,
        test_run_id=run.id,
        source_type="execution_event",
        source_id=event.id,
        execution_event_id=event.id,
        fact_name="po_amount",
        fact_role="observed",
        source_value_snapshot={"po_amount": "90000.00"},
        validation_status="verified",
    )
    db_session.add(valid_ev)
    db_session.flush()
    assert valid_ev.id is not None

    # Mismatched source_id vs execution_event_id violates consistent_execution_event_source
    bad_ev = BusinessImpactEvidence(
        business_impact_id=impact.id,
        test_run_id=run.id,
        source_type="execution_event",
        source_id=uuid.uuid4(),
        execution_event_id=event.id,
        fact_name="po_amount",
        fact_role="observed",
        source_value_snapshot={"po_amount": "90000.00"},
        validation_status="verified",
    )
    db_session.add(bad_ev)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.flush()


def test_on_delete_restrict_for_impact_foreign_keys(db_session: Session) -> None:
    seed = _seed_run_graph(db_session, suffix="restrict-fk")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    policy_version: PolicyVersion = seed["policy_version"]  # type: ignore[assignment]
    impact = _make_impact(test_run_id=run.id, policy_version_id=policy_version.id)
    db_session.add(impact)
    db_session.flush()

    with (
        pytest.raises(DBAPIError, match="immutable|RESTRICT|violates foreign key"),
        db_session.begin_nested(),
    ):
        db_session.execute(
            text("DELETE FROM policy_versions WHERE id = :id"),
            {"id": policy_version.id},
        )


def test_historical_impact_status_backfill_maps_unavailable_to_unknown(
    db_session: Session,
) -> None:
    seed = _seed_run_graph(db_session, suffix="backfill")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    unavail_id = uuid.uuid4()
    calc_id = uuid.uuid4()

    # Simulate pre-Phase-8A rows as they would look immediately after feb0f32476f6
    # (impact_status defaulted to 'calculated', snapshot_hash defaulted to '0'*64)
    db_session.execute(
        text(
            """
            INSERT INTO business_impacts (
                id, test_run_id, calculation_status, exposure_amount, currency,
                is_simulated, formula_id, formula_version, formula_inputs, recommendation,
                impact_status, snapshot_hash
            ) VALUES
            (
                :unavail_id, :run_id, 'unavailable', NULL, NULL,
                true, 'LEGACY-01', '1.0', '{}'::jsonb, 'Unavailable',
                'calculated', :placeholder
            ),
            (
                :calc_id, :run_id, 'calculated', 120000.00, 'INR',
                true, 'LEGACY-02', '1.0', '{}'::jsonb, 'Review',
                'calculated', :placeholder
            )
            """
        ),
        {
            "unavail_id": unavail_id,
            "calc_id": calc_id,
            "run_id": run.id,
            "placeholder": LEGACY_PLACEHOLDER_SNAPSHOT_HASH,
        },
    )

    # Apply the exact backfill logic from migration 800e9d840187
    db_session.execute(
        text("ALTER TABLE business_impacts DISABLE TRIGGER trg_business_impacts_immutable;")
    )
    db_session.execute(
        text(
            """
            UPDATE business_impacts
            SET impact_status = 'unknown'
            WHERE calculation_status = 'unavailable'
              AND impact_status = 'calculated';
            """
        )
    )
    db_session.execute(
        text("ALTER TABLE business_impacts ENABLE TRIGGER trg_business_impacts_immutable;")
    )

    unavail_row = db_session.get(BusinessImpact, unavail_id)
    calc_row = db_session.get(BusinessImpact, calc_id)
    assert unavail_row is not None
    assert calc_row is not None
    assert unavail_row.impact_status == "unknown"
    assert unavail_row.exposure_amount is None
    assert is_legacy_placeholder_hash(unavail_row.snapshot_hash) is True
    assert calc_row.impact_status == "calculated"
    assert calc_row.exposure_amount == Decimal("120000.00")
    assert is_legacy_placeholder_hash(calc_row.snapshot_hash) is True


def test_impact_summary_head_rejects_nonexistent_and_mismatched_summaries(
    db_session: Session,
) -> None:
    seed = _seed_run_graph(db_session, suffix="head-fk")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    evaluation: Evaluation = seed["evaluation"]  # type: ignore[assignment]
    user: User = seed["user"]  # type: ignore[assignment]

    tx_sum = TransactionImpactSummary(
        test_run_id=run.id,
        transaction_key="INV-100",
        version_number=1,
        status="calculated",
        summary_payload={"total": "120000.00"},
        dependency_snapshot={},
        created_by=user.id,
    )
    eval_sum = EvaluationImpactSummary(
        evaluation_id=evaluation.id,
        version_number=1,
        status="calculated",
        summary_payload={"total": "120000.00"},
        dependency_snapshot={},
        created_by=user.id,
    )
    db_session.add_all([tx_sum, eval_sum])
    db_session.flush()

    # Nonexistent summary ID
    bad_missing = ImpactSummaryHead(
        summary_scope="transaction",
        scope_id=run.id,
        scope_key="INV-100",
        latest_summary_id=uuid.uuid4(),
        lifecycle_status="current",
        dependency_revision=1,
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(bad_missing)
        db_session.flush()

    # Transaction scope pointing to EvaluationImpactSummary
    bad_cross_type = ImpactSummaryHead(
        summary_scope="transaction",
        scope_id=run.id,
        scope_key="INV-100",
        latest_summary_id=eval_sum.id,
        lifecycle_status="current",
        dependency_revision=1,
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(bad_cross_type)
        db_session.flush()

    # Evaluation scope pointing to TransactionImpactSummary
    bad_eval_cross_type = ImpactSummaryHead(
        summary_scope="evaluation",
        scope_id=evaluation.id,
        scope_key="",
        latest_summary_id=tx_sum.id,
        lifecycle_status="current",
        dependency_revision=1,
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(bad_eval_cross_type)
        db_session.flush()

    # Transaction scope with wrong scope_key
    bad_wrong_key = ImpactSummaryHead(
        summary_scope="transaction",
        scope_id=run.id,
        scope_key="INV-999",
        latest_summary_id=tx_sum.id,
        lifecycle_status="current",
        dependency_revision=1,
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(bad_wrong_key)
        db_session.flush()


def test_impact_summary_head_allows_null_pending_and_lifecycle_transitions(
    db_session: Session,
) -> None:
    seed = _seed_run_graph(db_session, suffix="head-null")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    user: User = seed["user"]  # type: ignore[assignment]

    head = ImpactSummaryHead(
        summary_scope="transaction",
        scope_id=run.id,
        scope_key="INV-100",
        latest_summary_id=None,
        lifecycle_status="pending",
        dependency_revision=1,
    )
    db_session.add(head)
    db_session.flush()
    assert head.latest_transaction_summary_id is None

    tx_v1 = TransactionImpactSummary(
        test_run_id=run.id,
        transaction_key="INV-100",
        version_number=1,
        status="calculated",
        summary_payload={"total": "120000.00"},
        dependency_snapshot={},
        created_by=user.id,
    )
    db_session.add(tx_v1)
    db_session.flush()

    head.latest_summary_id = tx_v1.id
    head.lifecycle_status = "current"
    head.dependency_revision = 2
    db_session.flush()
    assert head.latest_transaction_summary_id == tx_v1.id


def test_supersedes_rejects_self_reference_cross_scope_and_non_older_versions(
    db_session: Session,
) -> None:
    seed_a = _seed_run_graph(db_session, suffix="sup-a")
    seed_b = _seed_run_graph(db_session, suffix="sup-b")
    run_a: TestRun = seed_a["test_run"]  # type: ignore[assignment]
    run_b: TestRun = seed_b["test_run"]  # type: ignore[assignment]
    eval_a: Evaluation = seed_a["evaluation"]  # type: ignore[assignment]
    eval_b: Evaluation = seed_b["evaluation"]  # type: ignore[assignment]
    user_a: User = seed_a["user"]  # type: ignore[assignment]

    # 1. BusinessImpact self-supersedes rejected
    self_id = uuid.uuid4()
    self_impact = _make_impact(test_run_id=run_a.id, version_number=2, supersedes_id=self_id)
    self_impact.id = self_id
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(self_impact)
        db_session.flush()

    # 2. BusinessImpact cross-group supersedes rejected
    grp1 = uuid.uuid4()
    grp2 = uuid.uuid4()
    imp_g1_v1 = _make_impact(test_run_id=run_a.id, impact_group_id=grp1, version_number=1)
    db_session.add(imp_g1_v1)
    db_session.flush()

    imp_g2_v2 = _make_impact(
        test_run_id=run_a.id,
        impact_group_id=grp2,
        version_number=2,
        supersedes_id=imp_g1_v1.id,
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(imp_g2_v2)
        db_session.flush()

    # 3. BusinessImpact non-older version rejected by trigger
    grp3 = uuid.uuid4()
    imp_g3_v3 = _make_impact(test_run_id=run_a.id, impact_group_id=grp3, version_number=3)
    db_session.add(imp_g3_v3)
    db_session.flush()

    imp_g3_v2_bad = _make_impact(
        test_run_id=run_a.id,
        impact_group_id=grp3,
        version_number=2,
        supersedes_id=imp_g3_v3.id,
    )
    with pytest.raises(DBAPIError, match="older version_number"), db_session.begin_nested():
        db_session.add(imp_g3_v2_bad)
        db_session.flush()

    # 4. TransactionImpactSummary cross-scope and non-older version rejected; valid v3 succeeds
    tx_a_v2 = TransactionImpactSummary(
        test_run_id=run_a.id,
        transaction_key="INV-100",
        version_number=2,
        status="calculated",
        summary_payload={},
        dependency_snapshot={},
        created_by=user_a.id,
    )
    tx_b_v1 = TransactionImpactSummary(
        test_run_id=run_b.id,
        transaction_key="INV-100",
        version_number=1,
        status="calculated",
        summary_payload={},
        dependency_snapshot={},
        created_by=user_a.id,
    )
    db_session.add_all([tx_a_v2, tx_b_v1])
    db_session.flush()

    tx_cross = TransactionImpactSummary(
        test_run_id=run_a.id,
        transaction_key="INV-100",
        version_number=3,
        status="calculated",
        summary_payload={},
        dependency_snapshot={},
        supersedes_id=tx_b_v1.id,
        created_by=user_a.id,
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(tx_cross)
        db_session.flush()

    tx_non_older = TransactionImpactSummary(
        test_run_id=run_a.id,
        transaction_key="INV-100",
        version_number=1,
        status="calculated",
        summary_payload={},
        dependency_snapshot={},
        supersedes_id=tx_a_v2.id,
        created_by=user_a.id,
    )
    with pytest.raises(DBAPIError, match="older version_number"), db_session.begin_nested():
        db_session.add(tx_non_older)
        db_session.flush()

    tx_a_v3 = TransactionImpactSummary(
        test_run_id=run_a.id,
        transaction_key="INV-100",
        version_number=3,
        status="calculated",
        summary_payload={},
        dependency_snapshot={},
        supersedes_id=tx_a_v2.id,
        created_by=user_a.id,
    )
    db_session.add(tx_a_v3)
    db_session.flush()

    # 5. EvaluationImpactSummary cross-eval and non-older version rejected; valid v3 succeeds
    ev_a_v2 = EvaluationImpactSummary(
        evaluation_id=eval_a.id,
        version_number=2,
        status="calculated",
        summary_payload={},
        dependency_snapshot={},
        created_by=user_a.id,
    )
    ev_b_v1 = EvaluationImpactSummary(
        evaluation_id=eval_b.id,
        version_number=1,
        status="calculated",
        summary_payload={},
        dependency_snapshot={},
        created_by=user_a.id,
    )
    db_session.add_all([ev_a_v2, ev_b_v1])
    db_session.flush()

    ev_cross = EvaluationImpactSummary(
        evaluation_id=eval_a.id,
        version_number=3,
        status="calculated",
        summary_payload={},
        dependency_snapshot={},
        supersedes_id=ev_b_v1.id,
        created_by=user_a.id,
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(ev_cross)
        db_session.flush()

    ev_non_older = EvaluationImpactSummary(
        evaluation_id=eval_a.id,
        version_number=1,
        status="calculated",
        summary_payload={},
        dependency_snapshot={},
        supersedes_id=ev_a_v2.id,
        created_by=user_a.id,
    )
    with pytest.raises(DBAPIError, match="older version_number"), db_session.begin_nested():
        db_session.add(ev_non_older)
        db_session.flush()

    ev_a_v3 = EvaluationImpactSummary(
        evaluation_id=eval_a.id,
        version_number=3,
        status="calculated",
        summary_payload={},
        dependency_snapshot={},
        supersedes_id=ev_a_v2.id,
        created_by=user_a.id,
    )
    db_session.add(ev_a_v3)
    db_session.flush()


def test_evidence_scenario_version_and_policy_version_provenance(
    db_session: Session,
) -> None:
    seed_a = _seed_run_graph(db_session, suffix="prov-a")
    seed_b = _seed_run_graph(db_session, suffix="prov-b")
    run_a: TestRun = seed_a["test_run"]  # type: ignore[assignment]
    run_b: TestRun = seed_b["test_run"]  # type: ignore[assignment]
    policy_ver_a: PolicyVersion = seed_a["policy_version"]  # type: ignore[assignment]
    policy_ver_b: PolicyVersion = seed_b["policy_version"]  # type: ignore[assignment]

    impact_a = _make_impact(test_run_id=run_a.id, policy_version_id=policy_ver_a.id)
    db_session.add(impact_a)
    db_session.flush()

    # Valid scenario_version evidence matching run_a.scenario_version_id
    valid_sv_ev = BusinessImpactEvidence(
        business_impact_id=impact_a.id,
        test_run_id=run_a.id,
        source_type="scenario_version",
        source_id=run_a.scenario_version_id,
        scenario_version_id=run_a.scenario_version_id,
        fact_name="expected_po_amount",
        fact_role="expected",
        source_value_snapshot={"po_amount": "90000.00"},
        validation_status="verified",
    )
    db_session.add(valid_sv_ev)
    db_session.flush()

    # Cross-run scenario_version rejected by composite FK fk_impact_evidence_run_scenario_ver
    bad_sv_ev = BusinessImpactEvidence(
        business_impact_id=impact_a.id,
        test_run_id=run_a.id,
        source_type="scenario_version",
        source_id=run_b.scenario_version_id,
        scenario_version_id=run_b.scenario_version_id,
        fact_name="expected_po_amount",
        fact_role="expected",
        source_value_snapshot={"po_amount": "90000.00"},
        validation_status="verified",
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(bad_sv_ev)
        db_session.flush()

    # Link policy_ver_a to run_a's scenario_version via ScenarioVersionPolicy
    db_session.add(
        ScenarioVersionPolicy(
            scenario_version_id=run_a.scenario_version_id,
            policy_version_id=policy_ver_a.id,
        )
    )
    db_session.flush()

    valid_pv_ev = BusinessImpactEvidence(
        business_impact_id=impact_a.id,
        test_run_id=run_a.id,
        source_type="policy_version",
        source_id=policy_ver_a.id,
        policy_version_id=policy_ver_a.id,
        fact_name="max_variance",
        fact_role="authoritative",
        source_value_snapshot={"max_variance": 0},
        validation_status="verified",
    )
    validate_business_impact_evidence(db_session, valid_pv_ev)
    db_session.add(valid_pv_ev)
    db_session.flush()

    # Unrelated policy_ver_b fails explicit persistence validation contract
    unrelated_pv_ev = BusinessImpactEvidence(
        business_impact_id=impact_a.id,
        test_run_id=run_a.id,
        source_type="policy_version",
        source_id=policy_ver_b.id,
        policy_version_id=policy_ver_b.id,
        fact_name="max_variance",
        fact_role="authoritative",
        source_value_snapshot={"max_variance": 0},
        validation_status="unverified",
    )
    with pytest.raises(ValueError, match="not associated"):
        validate_business_impact_evidence(db_session, unrelated_pv_ev)


def test_snapshot_hash_canonicalization_determinism_and_non_placeholder_default(
    db_session: Session,
) -> None:
    snap_1 = {
        "b": Decimal("120000.00"),
        "a": {"y": 2, "x": 1},
    }
    snap_2 = {
        "a": {"x": 1, "y": 2},
        "b": Decimal("120000.00"),
    }
    snap_diff = {
        "a": {"x": 1, "y": 3},
        "b": Decimal("120000.00"),
    }
    h1 = compute_impact_snapshot_hash(snap_1)
    h2 = compute_impact_snapshot_hash(snap_2)
    h_diff = compute_impact_snapshot_hash(snap_diff)
    assert len(h1) == 64
    assert h1 == h2
    assert h1 != h_diff
    assert h1 != LEGACY_PLACEHOLDER_SNAPSHOT_HASH

    # Newly created ORM BusinessImpact without explicit snapshot_hash gets a real SHA-256 hash
    seed = _seed_run_graph(db_session, suffix="hash-orm")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    impact = BusinessImpact(
        test_run_id=run.id,
        calculation_status="calculated",
        exposure_amount=Decimal("50000.00"),
        currency="INR",
        is_simulated=True,
        formula_id="FIN-01",
        formula_version="1.0",
        formula_inputs={"b": 2, "a": 1},
        recommendation="Escalate",
    )
    db_session.add(impact)
    db_session.flush()
    assert len(impact.snapshot_hash) == 64
    assert not is_legacy_placeholder_hash(impact.snapshot_hash)

    # Raw SQL insert without snapshot_hash is rejected (no silent all-zero default)
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(
            text(
                """
                INSERT INTO business_impacts (
                    id, test_run_id, calculation_status, exposure_amount, currency,
                    is_simulated, formula_id, formula_version, formula_inputs, recommendation
                ) VALUES (
                    :id, :run_id, 'calculated', 100.00, 'INR',
                    true, 'RAW-01', '1.0', '{}'::jsonb, 'Test'
                )
                """
            ),
            {"id": uuid.uuid4(), "run_id": run.id},
        )


def test_enforced_policy_evidence_validation_on_orm_flush_and_bulk_prohibition(
    db_session: Session,
) -> None:
    seed_a = _seed_run_graph(db_session, suffix="enf-pol-a")
    seed_b = _seed_run_graph(db_session, suffix="enf-pol-b")
    run_a: TestRun = seed_a["test_run"]  # type: ignore[assignment]
    policy_ver_a: PolicyVersion = seed_a["policy_version"]  # type: ignore[assignment]
    policy_ver_b: PolicyVersion = seed_b["policy_version"]  # type: ignore[assignment]

    impact_a = _make_impact(test_run_id=run_a.id, policy_version_id=policy_ver_a.id)
    db_session.add(impact_a)
    db_session.flush()

    # 1. Valid policy evidence (associated via ScenarioVersionPolicy) persists automatically
    db_session.add(
        ScenarioVersionPolicy(
            scenario_version_id=run_a.scenario_version_id,
            policy_version_id=policy_ver_a.id,
        )
    )
    valid_ev = BusinessImpactEvidence(
        business_impact_id=impact_a.id,
        test_run_id=run_a.id,
        source_type="policy_version",
        source_id=policy_ver_a.id,
        policy_version_id=policy_ver_a.id,
        fact_name="max_variance",
        fact_role="authoritative",
        source_value_snapshot={"max_variance": 0},
        validation_status="verified",
    )
    db_session.add(valid_ev)
    db_session.flush()
    assert valid_ev.id is not None

    # 2. Unrelated policy evidence is rejected automatically without manually calling helper
    unrelated_ev = BusinessImpactEvidence(
        business_impact_id=impact_a.id,
        test_run_id=run_a.id,
        source_type="policy_version",
        source_id=policy_ver_b.id,
        policy_version_id=policy_ver_b.id,
        fact_name="max_variance",
        fact_role="authoritative",
        source_value_snapshot={"max_variance": 0},
        validation_status="unverified",
    )
    with pytest.raises(ValueError, match="not associated"), db_session.begin_nested():
        db_session.add(unrelated_ev)
        db_session.flush()

    # 3. Missing policy_version_id is rejected automatically
    missing_pv_ev = BusinessImpactEvidence(
        business_impact_id=impact_a.id,
        test_run_id=run_a.id,
        source_type="policy_version",
        source_id=policy_ver_a.id,
        policy_version_id=None,
        fact_name="max_variance",
        fact_role="authoritative",
        source_value_snapshot={"max_variance": 0},
        validation_status="missing",
    )
    with (
        pytest.raises(ValueError, match="requires matching policy_version_id"),
        db_session.begin_nested(),
    ):
        db_session.add(missing_pv_ev)
        db_session.flush()

    # 4. Bulk ORM insert cannot bypass validation
    with pytest.raises(ValueError, match="Bulk ORM inserts are prohibited"):
        db_session.execute(
            insert(BusinessImpactEvidence).values(
                id=uuid.uuid4(),
                business_impact_id=impact_a.id,
                test_run_id=run_a.id,
                source_type="policy_version",
                source_id=policy_ver_b.id,
                policy_version_id=policy_ver_b.id,
                fact_name="bypass",
                fact_role="observed",
                source_value_snapshot={},
                validation_status="unverified",
            )
        )


def test_enforced_canonical_snapshot_hash_recomputation_and_non_finite_policy(
    db_session: Session,
) -> None:
    seed = _seed_run_graph(db_session, suffix="enf-hash")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    policy_ver: PolicyVersion = seed["policy_version"]  # type: ignore[assignment]

    # 1. Arbitrary caller-supplied hash (including all-zero placeholder) is replaced on insert
    caller_hash = "f" * 64
    imp_1 = _make_impact(
        test_run_id=run.id,
        policy_version_id=policy_ver.id,
        snapshot_hash=caller_hash,
    )
    db_session.add(imp_1)
    db_session.flush()
    assert imp_1.snapshot_hash != caller_hash
    assert imp_1.snapshot_hash != LEGACY_PLACEHOLDER_SNAPSHOT_HASH
    assert len(imp_1.snapshot_hash) == 64

    imp_placeholder = _make_impact(
        test_run_id=run.id,
        policy_version_id=policy_ver.id,
        snapshot_hash=LEGACY_PLACEHOLDER_SNAPSHOT_HASH,
    )
    db_session.add(imp_placeholder)
    db_session.flush()
    assert imp_placeholder.snapshot_hash != LEGACY_PLACEHOLDER_SNAPSHOT_HASH

    # 2. Modifying relevant snapshot fields (e.g., recommendation, severity) changes the hash
    imp_diff_rec = _make_impact(
        test_run_id=run.id,
        policy_version_id=policy_ver.id,
        impact_group_id=imp_1.impact_group_id,
        version_number=2,
        supersedes_id=imp_1.id,
    )
    imp_diff_rec.recommendation = "Approve with manual override"
    db_session.add(imp_diff_rec)
    db_session.flush()
    assert imp_diff_rec.snapshot_hash != imp_1.snapshot_hash

    # 3. Non-finite numeric values and unsupported object types are rejected
    with pytest.raises(ValueError, match="Non-finite float"):
        compute_impact_snapshot_hash({"amount": float("nan")})
    with pytest.raises(ValueError, match="Non-finite float"):
        compute_impact_snapshot_hash({"amount": float("inf")})
    with pytest.raises(ValueError, match="Non-finite Decimal"):
        compute_impact_snapshot_hash({"amount": Decimal("NaN")})
    with pytest.raises(ValueError, match="Non-finite Decimal"):
        compute_impact_snapshot_hash({"amount": Decimal("Infinity")})
    with pytest.raises(TypeError, match="Unsupported value type"):
        compute_impact_snapshot_hash({"bad": object()})

    # 4. Bulk ORM insert cannot bypass canonical hash computation
    with pytest.raises(ValueError, match="Bulk ORM inserts are prohibited"):
        db_session.execute(
            insert(BusinessImpact).values(
                id=uuid.uuid4(),
                test_run_id=run.id,
                calculation_status="calculated",
                exposure_amount=Decimal("100.00"),
                currency="INR",
                is_simulated=True,
                formula_id="BULK-01",
                formula_version="1.0",
                formula_inputs={},
                recommendation="Bypass",
                snapshot_hash=LEGACY_PLACEHOLDER_SNAPSHOT_HASH,
            )
        )


def test_proofloop_session_rejects_legacy_bulk_inserts_for_impact_models_only(
    pg_engine: Engine,
    db_session: Session,
) -> None:
    factory = create_session_factory(pg_engine)
    app_session = factory()
    try:
        assert isinstance(app_session, ProofLoopSession)
    finally:
        app_session.close()

    seed = _seed_run_graph(db_session, suffix="legacy-bulk")
    run: TestRun = seed["test_run"]  # type: ignore[assignment]
    policy_ver: PolicyVersion = seed["policy_version"]  # type: ignore[assignment]
    impact = _make_impact(test_run_id=run.id, policy_version_id=policy_ver.id)

    # 1. bulk_save_objects rejected for BusinessImpact and BusinessImpactEvidence
    with pytest.raises(ValueError, match="Legacy bulk_save_objects is prohibited"):
        db_session.bulk_save_objects([impact])

    ev = BusinessImpactEvidence(
        business_impact_id=uuid.uuid4(),
        test_run_id=run.id,
        source_type="derived",
        source_id=None,
        fact_name="x",
        fact_role="derived",
        source_value_snapshot={},
        validation_status="verified",
    )
    with pytest.raises(ValueError, match="Legacy bulk_save_objects is prohibited"):
        db_session.bulk_save_objects([ev])

    # 2. bulk_insert_mappings rejected for BusinessImpact and BusinessImpactEvidence
    with pytest.raises(ValueError, match="Legacy bulk_insert_mappings is prohibited"):
        db_session.bulk_insert_mappings(
            BusinessImpact,
            [
                {
                    "id": uuid.uuid4(),
                    "test_run_id": run.id,
                    "calculation_status": "calculated",
                    "exposure_amount": Decimal("100.00"),
                    "currency": "INR",
                    "is_simulated": True,
                    "formula_id": "BULK-01",
                    "formula_version": "1.0",
                    "formula_inputs": {},
                    "recommendation": "Bypass",
                    "snapshot_hash": LEGACY_PLACEHOLDER_SNAPSHOT_HASH,
                }
            ],
        )

    with pytest.raises(ValueError, match="Legacy bulk_insert_mappings is prohibited"):
        db_session.bulk_insert_mappings(
            BusinessImpactEvidence,
            [
                {
                    "id": uuid.uuid4(),
                    "business_impact_id": uuid.uuid4(),
                    "test_run_id": run.id,
                    "source_type": "derived",
                    "source_id": None,
                    "fact_name": "x",
                    "fact_role": "derived",
                    "source_value_snapshot": {},
                    "validation_status": "verified",
                }
            ],
        )

    # 3. Unrelated models still support ordinary bulk_save_objects and bulk_insert_mappings
    evt_bulk_save = ExecutionEvent(
        id=uuid.uuid4(),
        test_run_id=run.id,
        sequence_no=10,
        event_type="tool_result",
        source_framework="custom_python",
        observed_at=datetime.now(UTC),
        payload={"bulk": True},
    )
    db_session.bulk_save_objects([evt_bulk_save])
    db_session.bulk_insert_mappings(
        ExecutionEvent,
        [
            {
                "id": uuid.uuid4(),
                "test_run_id": run.id,
                "sequence_no": 11,
                "event_type": "tool_result",
                "source_framework": "custom_python",
                "observed_at": datetime.now(UTC),
                "payload": {"bulk_mapping": True},
            }
        ],
    )
    db_session.flush()
