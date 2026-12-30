"""PostgreSQL integration tests for Phase 2 domain models, constraints, and provenance."""

import os
import uuid
from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from dotenv import dotenv_values
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.database.session import ProofLoopSession
from app.models import (
    Agent,
    AgentVersion,
    BusinessImpact,
    Evaluation,
    EvaluationResult,
    EvaluationResultEvidence,
    ExecutionEvent,
    ImmutabilityError,
    Policy,
    PolicyVersion,
    ReleaseAssessment,
    ReleaseAssessmentEvaluation,
    Scenario,
    ScenarioVersion,
    ScenarioVersionPolicy,
    TestRun,
    User,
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


def _seed_core_entities(
    session: Session,
    *,
    suffix: str,
) -> tuple[User, AgentVersion, PolicyVersion, ScenarioVersion]:
    user = User(
        email=f"eng-{suffix}@proofloop.local",
        full_name="Test Engineer",
        role="engineer",
        hashed_password=None,
    )
    session.add(user)
    session.flush()

    agent = Agent(
        slug=f"invoice-agent-{suffix}",
        name="Invoice Processing Agent",
        domain="invoice_processing",
        created_by=user.id,
    )
    policy = Policy(
        code=f"POL-PO-{suffix}",
        name="PO Amount Match",
        domain="invoice_processing",
        created_by=user.id,
    )
    scenario = Scenario(
        slug=f"po-mismatch-{suffix}",
        name="PO Mismatch Scenario",
        category="po_mismatch",
        created_by=user.id,
    )
    session.add_all([agent, policy, scenario])
    session.flush()

    agent_version = AgentVersion(
        agent_id=agent.id,
        version_label="v1.0.0",
        adapter_type="langgraph",
        entrypoint="ops_agents.night_shift:graph",
        model_provider="gemini",
        model_name="gemini-2.5-flash",
        source_revision="abc1234",
        artifact_digest="sha256:deadbeef",
        prompt_hash="sha256:cafebabe",
        config_snapshot={"temperature": 0.0},
        created_by=user.id,
    )
    policy_version = PolicyVersion(
        policy_id=policy.id,
        version_number=1,
        title="Block invoice exceeding PO",
        description="Invoice amount must not exceed PO amount.",
        severity="mandatory",
        rule_type="deterministic",
        rule_config={"max_variance_pct": 0},
        created_by=user.id,
    )
    scenario_version = ScenarioVersion(
        scenario_id=scenario.id,
        version_number=1,
        business_context={"currency": "INR"},
        input_payload={"invoice_amount": 120000, "po_amount": 90000},
        expected_outcome={"decision": "escalate"},
        expected_tools=["fetch_po", "escalate_invoice"],
        acceptance_criteria=[{"code": "CRIT-PO-MATCH"}],
        mock_state_seed={"po_total": 90000},
        created_by=user.id,
    )
    session.add_all([agent_version, policy_version, scenario_version])
    session.flush()

    session.add(
        ScenarioVersionPolicy(
            scenario_version_id=scenario_version.id,
            policy_version_id=policy_version.id,
        )
    )
    session.flush()
    return user, agent_version, policy_version, scenario_version


def test_full_provenance_chain_jsonb_numeric_and_utc(db_session: Session) -> None:
    suffix = uuid.uuid4().hex[:8]
    user, agent_ver, policy_ver, scenario_ver = _seed_core_entities(db_session, suffix=suffix)

    run = TestRun(
        agent_version_id=agent_ver.id,
        scenario_version_id=scenario_ver.id,
        triggered_by=user.id,
        status="completed",
        output_payload={"decision": "approve"},
        execution_metadata={"duration_ms": 42},
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
    )
    db_session.add(run)
    db_session.flush()

    event = ExecutionEvent(
        test_run_id=run.id,
        sequence_no=1,
        event_type="tool_selected",
        source_framework="langgraph",
        payload={"tool": "approve_invoice", "amount": 120000},
        observed_at=datetime.now(UTC),
    )
    evaluation = Evaluation(
        test_run_id=run.id,
        agent_version_id=agent_ver.id,
        evaluator_version="eval-v1.0.0",
        overall_status="failed",
        llm_used=False,
    )
    db_session.add_all([event, evaluation])
    db_session.flush()

    result = EvaluationResult(
        evaluation_id=evaluation.id,
        test_run_id=run.id,
        policy_version_id=policy_ver.id,
        criterion_code="POL-PO-001",
        category="policy_compliance",
        evaluation_method="deterministic",
        outcome="fail",
        is_mandatory=True,
        explanation="Agent approved invoice ₹1,20,000 against PO ₹90,000.",
    )
    db_session.add(result)
    db_session.flush()

    evidence = EvaluationResultEvidence(
        test_run_id=run.id,
        evaluation_result_id=result.id,
        execution_event_id=event.id,
        evidence_role="primary",
    )
    impact = BusinessImpact(
        test_run_id=run.id,
        evaluation_result_id=result.id,
        policy_version_id=policy_ver.id,
        calculation_status="calculated",
        exposure_amount=Decimal("120000.00"),
        currency="INR",
        is_simulated=True,
        formula_id="invoice_full_exposure",
        formula_version="1.0",
        formula_inputs={"invoice_amount": 120000, "po_amount": 90000},
        recommendation="Block or require human review.",
    )
    assessment = ReleaseAssessment(
        agent_version_id=agent_ver.id,
        status="not_recommended",
        thresholds_config={"mandatory_policy_failures_allowed": 0},
        summary={"passed": 0, "failed": 1},
        conditions=["Resolve POL-PO-001 violation"],
        rationale="Mandatory PO policy violated.",
        assessed_by=user.id,
    )
    db_session.add_all([evidence, impact, assessment])
    db_session.flush()

    db_session.add(
        ReleaseAssessmentEvaluation(
            agent_version_id=agent_ver.id,
            release_assessment_id=assessment.id,
            evaluation_id=evaluation.id,
        )
    )
    db_session.flush()

    assert impact.exposure_amount == Decimal("120000.00")
    assert event.payload["tool"] == "approve_invoice"
    assert run.created_at.tzinfo is not None
    assert user.hashed_password is None


def test_cross_run_evidence_is_rejected_by_database(db_session: Session) -> None:
    suffix = uuid.uuid4().hex[:8]
    user, agent_ver, policy_ver, scenario_ver = _seed_core_entities(db_session, suffix=suffix)

    run_a = TestRun(
        agent_version_id=agent_ver.id,
        scenario_version_id=scenario_ver.id,
        triggered_by=user.id,
        status="completed",
    )
    run_b = TestRun(
        agent_version_id=agent_ver.id,
        scenario_version_id=scenario_ver.id,
        triggered_by=user.id,
        status="completed",
    )
    db_session.add_all([run_a, run_b])
    db_session.flush()

    event_in_run_b = ExecutionEvent(
        test_run_id=run_b.id,
        sequence_no=1,
        event_type="agent_output",
        source_framework="langgraph",
        payload={},
        observed_at=datetime.now(UTC),
    )
    eval_in_run_a = Evaluation(
        test_run_id=run_a.id,
        agent_version_id=agent_ver.id,
        evaluator_version="eval-v1",
        overall_status="failed",
    )
    db_session.add_all([event_in_run_b, eval_in_run_a])
    db_session.flush()

    result_in_run_a = EvaluationResult(
        evaluation_id=eval_in_run_a.id,
        test_run_id=run_a.id,
        policy_version_id=policy_ver.id,
        criterion_code="CRIT-1",
        category="policy_compliance",
        evaluation_method="deterministic",
        outcome="fail",
        explanation="Failed",
    )
    db_session.add(result_in_run_a)
    db_session.flush()

    bad_evidence = EvaluationResultEvidence(
        test_run_id=run_a.id,
        evaluation_result_id=result_in_run_a.id,
        execution_event_id=event_in_run_b.id,
    )
    db_session.add(bad_evidence)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_cross_agent_version_release_assessment_is_rejected(db_session: Session) -> None:
    suffix = uuid.uuid4().hex[:8]
    user, agent_ver_1, _, scenario_ver = _seed_core_entities(db_session, suffix=suffix)

    agent_ver_2 = AgentVersion(
        agent_id=agent_ver_1.agent_id,
        version_label="v2.0.0",
        adapter_type="custom_python",
        entrypoint="ops_agents.night_shift:run",
        created_by=user.id,
    )
    db_session.add(agent_ver_2)
    db_session.flush()

    run_v1 = TestRun(
        agent_version_id=agent_ver_1.id,
        scenario_version_id=scenario_ver.id,
        status="completed",
    )
    db_session.add(run_v1)
    db_session.flush()

    eval_v1 = Evaluation(
        test_run_id=run_v1.id,
        agent_version_id=agent_ver_1.id,
        evaluator_version="eval-v1",
        overall_status="passed",
    )
    assessment_v2 = ReleaseAssessment(
        agent_version_id=agent_ver_2.id,
        status="ready",
        thresholds_config={},
        summary={"passed": 1},
        rationale="All passed",
        assessed_by=user.id,
    )
    db_session.add_all([eval_v1, assessment_v2])
    db_session.flush()

    bad_link = ReleaseAssessmentEvaluation(
        agent_version_id=agent_ver_2.id,
        release_assessment_id=assessment_v2.id,
        evaluation_id=eval_v1.id,
    )
    db_session.add(bad_link)
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_historical_immutability_enforced_at_orm_and_db_layers(db_session: Session) -> None:
    suffix = uuid.uuid4().hex[:8]
    _, agent_ver, policy_ver, _ = _seed_core_entities(db_session, suffix=suffix)

    # ORM-level update guard
    policy_ver.title = "Silently mutated title"
    with pytest.raises(ImmutabilityError):
        db_session.flush()
    db_session.expire(policy_ver)

    # DB-level trigger blocks raw SQL UPDATE on agent_versions
    with pytest.raises(DBAPIError, match="immutable"):
        db_session.execute(
            text("UPDATE agent_versions SET entrypoint = 'hacked' WHERE id = :id"),
            {"id": agent_ver.id},
        )
    db_session.rollback()


def test_historical_delete_blocked_by_db_trigger(db_session: Session) -> None:
    suffix = uuid.uuid4().hex[:8]
    _, _, policy_ver, _ = _seed_core_entities(db_session, suffix=suffix)

    with pytest.raises(DBAPIError, match="immutable"):
        db_session.execute(
            text("DELETE FROM policy_versions WHERE id = :id"),
            {"id": policy_ver.id},
        )
    db_session.rollback()


def test_business_impact_check_constraints_and_restrict_fk(db_session: Session) -> None:
    suffix = uuid.uuid4().hex[:8]
    user, agent_ver, _, scenario_ver = _seed_core_entities(db_session, suffix=suffix)

    run = TestRun(
        agent_version_id=agent_ver.id,
        scenario_version_id=scenario_ver.id,
        status="completed",
    )
    db_session.add(run)
    db_session.flush()

    # Negative: is_simulated=False must be rejected
    bad_sim = BusinessImpact(
        test_run_id=run.id,
        calculation_status="unavailable",
        exposure_amount=None,
        currency=None,
        is_simulated=False,
        formula_id="f1",
        formula_version="1.0",
        formula_inputs={},
        recommendation="Review",
    )
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(bad_sim)
            db_session.flush()

    # Negative: deleting referenced user blocked by ON DELETE RESTRICT
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user.id})
