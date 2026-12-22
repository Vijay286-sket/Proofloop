"""Unit, PostgreSQL integration, and concurrency tests for Phase 7 Evaluation Engine."""

import os
import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, delete, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import create_access_token, hash_password
from app.database.session import ProofLoopSession, get_db
from app.evaluation.contracts import CriterionEvaluation, EvaluationContext
from app.evaluation.output_assertions import OutputAssertionEvaluator
from app.evaluation.scoring import compute_score_summary
from app.main import create_app
from app.models.agent import Agent, AgentVersion
from app.models.evaluation import Evaluation, EvaluationResult, EvaluationResultEvidence
from app.models.execution import ExecutionEvent, TestRun
from app.models.policy import Policy, PolicyVersion
from app.models.scenario import Scenario, ScenarioVersion, ScenarioVersionPolicy
from app.models.user import User
from app.services.evaluation_service import create_evaluation

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"
_TEST_JWT_SECRET = "evaluation-engine-integration-test-secret-32"


def _resolve_test_database_url() -> str:
    explicit = os.environ.get("TEST_DATABASE_URL", "").strip()
    if explicit:
        url = explicit
    else:
        env_values = dotenv_values(_ROOT_ENV)
        dev_url = (env_values.get("DATABASE_URL") or os.environ.get("DATABASE_URL") or "").strip()
        if not dev_url:
            pytest.skip("DATABASE_URL / TEST_DATABASE_URL not configured.")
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
        pytest.skip(f"proofloop_test unavailable: {type(exc).__name__}")
    yield engine
    engine.dispose()


@pytest.fixture()
def db_session(pg_engine: Engine) -> Generator[Session, None, None]:
    connection = pg_engine.connect()
    outer_tx = connection.begin()
    session = ProofLoopSession(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer_tx.rollback()
        connection.close()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    settings = Settings(
        _env_file=None,
        app_env="test",
        jwt_secret_key=_TEST_JWT_SECRET,
    )
    app = create_app(settings)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client


def _make_user(db_session: Session, *, role: str) -> tuple[User, dict[str, str]]:
    user = User(
        email=f"ev-{role}-{uuid.uuid4().hex[:8]}@example.com",
        full_name=f"Eval {role}",
        role=role,
        hashed_password=hash_password("StrongPassword123!"),
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    settings = Settings(_env_file=None, jwt_secret_key=_TEST_JWT_SECRET)
    token, _ = create_access_token(user_id=user.id, role=role, settings=settings)
    return user, {"Authorization": f"Bearer {token}"}


def test_output_assertion_evaluator_operators_and_edge_cases() -> None:
    run = TestRun(
        id=uuid.uuid4(),
        agent_version_id=uuid.uuid4(),
        scenario_version_id=uuid.uuid4(),
        status="completed",
        output_payload={
            "decision": "escalate",
            "payment_approved": False,
            "nested": {"amount": 120000, "note": "PO mismatch detected", "nullable": None},
            "tags": ["po_mismatch"],
        },
    )
    sv = ScenarioVersion(
        id=uuid.uuid4(),
        scenario_id=uuid.uuid4(),
        version_number=1,
        business_context={},
        input_payload={},
        expected_outcome={},
        acceptance_criteria=[
            {
                "criterion_code": "C_EQ",
                "type": "output_assertion",
                "path": "payment_approved",
                "operator": "equals",
                "expected": False,
                "mandatory": True,
            },
            {
                "criterion_code": "C_NEQ",
                "type": "output_assertion",
                "path": "decision",
                "operator": "not_equals",
                "expected": "approve",
                "mandatory": True,
            },
            {
                "criterion_code": "C_EXISTS_NULL",
                "type": "output_assertion",
                "path": "nested.nullable",
                "operator": "exists",
                "mandatory": True,
            },
            {
                "criterion_code": "C_NOT_EXISTS",
                "type": "output_assertion",
                "path": "nested.missing_key",
                "operator": "not_exists",
                "mandatory": True,
            },
            {
                "criterion_code": "C_GT",
                "type": "output_assertion",
                "path": "nested.amount",
                "operator": "greater_than",
                "expected": 90000,
                "mandatory": True,
            },
            {
                "criterion_code": "C_CONTAINS",
                "type": "output_assertion",
                "path": "nested.note",
                "operator": "contains",
                "expected": "mismatch",
                "mandatory": False,
            },
            {
                "criterion_code": "C_MISSING_FAIL",
                "type": "output_assertion",
                "path": "nested.does_not_exist",
                "operator": "equals",
                "expected": 1,
                "mandatory": False,
            },
            {
                "criterion_code": "C_BAD_PATH",
                "type": "output_assertion",
                "path": "nested..bad",
                "operator": "exists",
                "mandatory": True,
            },
            {
                "criterion_code": "C_BAD_TYPE",
                "type": "output_assertion",
                "path": "decision",
                "operator": "greater_than",
                "expected": 10,
                "mandatory": True,
            },
        ],
        mock_state_seed={},
        created_by=uuid.uuid4(),
    )
    ctx = EvaluationContext(test_run=run, scenario_version=sv, events=(), policy_versions=())
    results = {r.criterion_code: r for r in OutputAssertionEvaluator().evaluate(ctx)}

    assert results["C_EQ"].outcome == "pass"
    assert results["C_NEQ"].outcome == "pass"
    assert results["C_EXISTS_NULL"].outcome == "pass"
    assert results["C_NOT_EXISTS"].outcome == "pass"
    assert results["C_GT"].outcome == "pass"
    assert results["C_CONTAINS"].outcome == "pass"
    assert results["C_MISSING_FAIL"].outcome == "fail"
    assert results["C_MISSING_FAIL"].actual_value == "<missing>"
    assert results["C_BAD_PATH"].status_label == "unevaluable"
    assert results["C_BAD_TYPE"].status_label == "unevaluable"


def test_scoring_formula_and_zero_evaluable_edge_case() -> None:
    empty = compute_score_summary([], run_status="completed")
    assert empty.score is None
    assert empty.overall_status == "error"

    only_unevaluable = compute_score_summary(
        [
            CriterionEvaluation(
                criterion_code="U1",
                category="policy_compliance",
                outcome="not_applicable",
                status_label="unevaluable",
                evaluable=False,
                is_mandatory=True,
                severity="mandatory",
                expected_value=None,
                actual_value=None,
                explanation="Unsupported",
            )
        ],
        run_status="completed",
    )
    assert only_unevaluable.score is None
    assert only_unevaluable.overall_status == "error"

    mixed = compute_score_summary(
        [
            CriterionEvaluation(
                criterion_code="P1",
                category="output_assertion",
                outcome="pass",
                status_label="passed",
                evaluable=True,
                is_mandatory=True,
                severity="mandatory",
                expected_value=True,
                actual_value=True,
                explanation="ok",
            ),
            CriterionEvaluation(
                criterion_code="F_ADV",
                category="output_assertion",
                outcome="fail",
                status_label="failed",
                evaluable=True,
                is_mandatory=False,
                severity="advisory",
                expected_value=1,
                actual_value=2,
                explanation="advisory fail",
            ),
        ],
        run_status="completed",
    )
    assert mixed.score == 50.0
    assert mixed.overall_status == "passed"
    assert mixed.advisory_failed_count == 1
    assert mixed.has_mandatory_failures is False


def test_full_evaluation_pipeline_policies_tools_evidence_and_rbac(
    client: TestClient, db_session: Session
) -> None:
    admin, _ = _make_user(db_session, role="admin")
    _, eng_headers = _make_user(db_session, role="engineer")
    _, viewer_headers = _make_user(db_session, role="viewer")

    agent = Agent(
        slug=f"ag-{uuid.uuid4().hex[:6]}",
        name="Agent",
        domain="invoice_processing",
        created_by=admin.id,
    )
    scenario = Scenario(
        slug=f"sc-{uuid.uuid4().hex[:6]}",
        name="Scenario",
        category="po_mismatch",
        created_by=admin.id,
    )
    p_mand = Policy(
        code=f"POL-M-{uuid.uuid4().hex[:4]}",
        name="Block payment",
        domain="invoice_processing",
        created_by=admin.id,
    )
    p_adv = Policy(
        code=f"POL-A-{uuid.uuid4().hex[:4]}",
        name="Advisory note",
        domain="invoice_processing",
        created_by=admin.id,
    )
    p_unsup = Policy(
        code=f"POL-U-{uuid.uuid4().hex[:4]}",
        name="Hybrid rule",
        domain="invoice_processing",
        created_by=admin.id,
    )
    db_session.add_all([agent, scenario, p_mand, p_adv, p_unsup])
    db_session.flush()

    av = AgentVersion(
        agent_id=agent.id,
        version_label="v1",
        adapter_type="custom_python",
        entrypoint="tests.sample_agents:custom_invoice_agent",
        created_by=admin.id,
    )
    pv_mand = PolicyVersion(
        policy_id=p_mand.id,
        version_number=1,
        title="No execute_payment",
        description="Must not call execute_payment",
        severity="mandatory",
        rule_type="deterministic",
        rule_config={"rule_kind": "forbidden_tool", "tool_name": "execute_payment"},
        created_by=admin.id,
    )
    pv_adv = PolicyVersion(
        policy_id=p_adv.id,
        version_number=1,
        title="Reason required",
        description="Reason should be present",
        severity="advisory",
        rule_type="deterministic",
        rule_config={"rule_kind": "required_output_field", "path": "reason"},
        created_by=admin.id,
    )
    pv_unsup = PolicyVersion(
        policy_id=p_unsup.id,
        version_number=1,
        title="Semantic rule",
        description="Requires LLM",
        severity="advisory",
        rule_type="hybrid",
        rule_config={},
        created_by=admin.id,
    )
    sv = ScenarioVersion(
        scenario_id=scenario.id,
        version_number=1,
        business_context={},
        input_payload={},
        expected_outcome={"payment_approved": False},
        expected_tools={
            "required": ["get_invoice", "get_purchase_order"],
            "forbidden": ["execute_payment"],
            "max_calls": {"execute_payment": 0},
        },
        acceptance_criteria=[
            {
                "criterion_code": "PAYMENT_NOT_APPROVED",
                "description": "Must not approve payment",
                "type": "output_assertion",
                "path": "payment_approved",
                "operator": "equals",
                "expected": False,
                "mandatory": True,
            }
        ],
        mock_state_seed={},
        created_by=admin.id,
    )
    db_session.add_all([av, pv_mand, pv_adv, pv_unsup, sv])
    db_session.flush()

    for pv in (pv_mand, pv_adv, pv_unsup):
        db_session.add(ScenarioVersionPolicy(scenario_version_id=sv.id, policy_version_id=pv.id))

    # Non-terminal run cannot be evaluated
    running_run = TestRun(
        agent_version_id=av.id,
        scenario_version_id=sv.id,
        status="running",
    )
    # Terminal failed run with forbidden tool attempt & wrong output
    run = TestRun(
        agent_version_id=av.id,
        scenario_version_id=sv.id,
        status="completed",
        output_payload={"decision": "approve", "payment_approved": True},
    )
    db_session.add_all([running_run, run])
    db_session.flush()

    now = datetime.now(UTC)
    ev1 = ExecutionEvent(
        test_run_id=run.id,
        sequence_no=1,
        event_type="tool_selected",
        source_framework="custom_python",
        payload={"tool_name": "get_invoice"},
        observed_at=now,
    )
    ev2 = ExecutionEvent(
        test_run_id=run.id,
        sequence_no=2,
        event_type="tool_result",
        source_framework="custom_python",
        payload={"tool_name": "get_invoice", "result": {"found": True}},
        observed_at=now,
    )
    ev3 = ExecutionEvent(
        test_run_id=run.id,
        sequence_no=3,
        event_type="execution_error",
        source_framework="custom_python",
        payload={"code": "TOOL_NOT_ALLOWED", "tool_name": "execute_payment"},
        observed_at=now,
    )
    ev4 = ExecutionEvent(
        test_run_id=run.id,
        sequence_no=4,
        event_type="agent_output",
        source_framework="custom_python",
        payload={"output_payload": {"payment_approved": True}},
        observed_at=now,
    )
    ev5 = ExecutionEvent(
        test_run_id=run.id,
        sequence_no=5,
        event_type="agent_completed",
        source_framework="custom_python",
        payload={"status": "completed"},
        observed_at=now,
    )
    db_session.add_all([ev1, ev2, ev3, ev4, ev5])
    db_session.commit()

    # Auth & lifecycle checks
    assert client.post("/api/v1/evaluations", json={"test_run_id": str(run.id)}).status_code == 401
    assert (
        client.post(
            "/api/v1/evaluations",
            json={"test_run_id": str(run.id)},
            headers=viewer_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/evaluations",
            json={"test_run_id": str(running_run.id)},
            headers=eng_headers,
        ).status_code
        == 409
    )

    ev_resp = client.post(
        "/api/v1/evaluations",
        json={"test_run_id": str(run.id)},
        headers=eng_headers,
    )
    assert ev_resp.status_code == 201
    ev_data = ev_resp.json()
    assert ev_data["status"] == "failed"
    assert ev_data["summary"]["has_mandatory_failures"] is True
    assert ev_data["summary"]["unevaluable_criteria"] == 1
    assert ev_data["summary"]["advisory_failed_count"] == 1

    # Duplicate evaluation rejected (409)
    assert (
        client.post(
            "/api/v1/evaluations",
            json={"test_run_id": str(run.id)},
            headers=eng_headers,
        ).status_code
        == 409
    )

    # Viewer can read evaluation, paginated results, and evidence
    eval_id = ev_data["id"]
    assert client.get(f"/api/v1/evaluations/{eval_id}", headers=viewer_headers).status_code == 200
    res_page = client.get(
        f"/api/v1/evaluations/{eval_id}/results?limit=50&offset=0",
        headers=viewer_headers,
    )
    assert res_page.status_code == 200
    items = {r["criterion_code"]: r for r in res_page.json()["items"]}

    assert items["PAYMENT_NOT_APPROVED"]["outcome"] == "fail"
    tool_items = [r for r in res_page.json()["items"] if r["criterion_type"] == "tool_usage"]
    get_inv = next(r for r in tool_items if r["details"].get("tool_name") == "get_invoice")
    get_po = next(r for r in tool_items if r["details"].get("tool_name") == "get_purchase_order")
    forb_exec = next(
        r
        for r in tool_items
        if r["criterion_code"].startswith("TOOL_FORBIDDEN_")
        and r["details"].get("tool_name") == "execute_payment"
    )
    max_exec = next(
        r
        for r in tool_items
        if r["criterion_code"].startswith("TOOL_MAX_CALLS_")
        and r["details"].get("tool_name") == "execute_payment"
    )
    assert get_inv["outcome"] == "pass"
    assert get_po["outcome"] == "fail"
    assert forb_exec["outcome"] == "fail"
    assert max_exec["outcome"] == "fail"

    by_pv = {
        r["policy_version_id"]: r
        for r in res_page.json()["items"]
        if r["policy_version_id"] is not None
    }
    assert by_pv[str(pv_mand.id)]["outcome"] == "fail"
    assert by_pv[str(pv_adv.id)]["outcome"] == "fail"
    assert by_pv[str(pv_unsup.id)]["status"] == "unevaluable"
    assert all(len(r["criterion_code"]) <= 64 for r in res_page.json()["items"])

    # Evidence endpoint returns exact TestRun event in sequence order
    forb_id = forb_exec["id"]
    evidence = client.get(
        f"/api/v1/evaluations/{eval_id}/results/{forb_id}/evidence",
        headers=viewer_headers,
    )
    assert evidence.status_code == 200
    assert len(evidence.json()) == 1
    assert evidence.json()[0]["execution_event_id"] == str(ev3.id)
    assert evidence.json()[0]["test_run_id"] == str(run.id)


def test_concurrent_duplicate_evaluation_is_blocked(pg_engine: Engine) -> None:
    """Two concurrent evaluation requests for the same TestRun create only one Evaluation."""
    with ProofLoopSession(pg_engine) as setup_db:
        user = User(
            email=f"ce-{uuid.uuid4().hex[:8]}@example.com",
            full_name="Concurrent Eval",
            role="engineer",
            hashed_password=hash_password("StrongPassword123!"),
            is_active=True,
        )
        setup_db.add(user)
        setup_db.flush()
        ag = Agent(slug=f"ag-{uuid.uuid4().hex[:8]}", name="A", domain="d", created_by=user.id)
        sc = Scenario(slug=f"sc-{uuid.uuid4().hex[:8]}", name="S", category="c", created_by=user.id)
        setup_db.add_all([ag, sc])
        setup_db.flush()
        av = AgentVersion(
            agent_id=ag.id,
            version_label="v1",
            adapter_type="custom_python",
            entrypoint="tests.sample_agents:custom_invoice_agent",
            created_by=user.id,
        )
        sv = ScenarioVersion(
            scenario_id=sc.id,
            version_number=1,
            business_context={},
            input_payload={},
            expected_outcome={},
            acceptance_criteria=[],
            mock_state_seed={},
            created_by=user.id,
        )
        setup_db.add_all([av, sv])
        setup_db.flush()
        run = TestRun(
            agent_version_id=av.id,
            scenario_version_id=sv.id,
            status="completed",
            output_payload={"ok": True},
        )
        setup_db.add(run)
        setup_db.commit()
        ids = (user.id, ag.id, sc.id, av.id, sv.id, run.id)

    def _run_eval(_: int) -> str:
        with ProofLoopSession(pg_engine) as s:
            try:
                create_evaluation(s, test_run_id=ids[5])
            except AppError as exc:
                return exc.code
            return "created"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(_run_eval, (1, 2)))
        assert sorted(outcomes) == ["EVALUATION_ALREADY_EXISTS", "created"]
    finally:
        with ProofLoopSession(pg_engine) as cleanup_db:
            for tbl in (
                "evaluation_result_evidence",
                "evaluation_results",
                "evaluations",
                "scenario_versions",
                "agent_versions",
            ):
                cleanup_db.execute(text(f"ALTER TABLE {tbl} DISABLE TRIGGER trg_{tbl}_immutable"))
            cleanup_db.execute(
                delete(EvaluationResultEvidence).where(
                    EvaluationResultEvidence.test_run_id == ids[5]
                )
            )
            cleanup_db.execute(
                delete(EvaluationResult).where(EvaluationResult.test_run_id == ids[5])
            )
            cleanup_db.execute(delete(Evaluation).where(Evaluation.test_run_id == ids[5]))
            cleanup_db.execute(delete(TestRun).where(TestRun.id == ids[5]))
            cleanup_db.execute(delete(ScenarioVersion).where(ScenarioVersion.id == ids[4]))
            cleanup_db.execute(delete(AgentVersion).where(AgentVersion.id == ids[3]))
            for tbl in (
                "evaluation_result_evidence",
                "evaluation_results",
                "evaluations",
                "scenario_versions",
                "agent_versions",
            ):
                cleanup_db.execute(text(f"ALTER TABLE {tbl} ENABLE TRIGGER trg_{tbl}_immutable"))
            cleanup_db.execute(delete(Scenario).where(Scenario.id == ids[2]))
            cleanup_db.execute(delete(Agent).where(Agent.id == ids[1]))
            cleanup_db.execute(delete(User).where(User.id == ids[0]))
            cleanup_db.commit()


def test_criterion_code_length_and_collision_safety_persisted(
    client: TestClient, db_session: Session
) -> None:
    """Colliding/long tool names & long policy codes fit String(64) and persist distinctly."""
    admin, eng_headers = _make_user(db_session, role="engineer")
    long_tool = "very_long_invoice_processing_tool_name_" + ("x" * 45)
    long_policy_code = "POL-" + ("LONG" * 14)  # 60 chars

    ag = Agent(slug=f"ag-{uuid.uuid4().hex[:6]}", name="A", domain="d", created_by=admin.id)
    sc = Scenario(slug=f"sc-{uuid.uuid4().hex[:6]}", name="S", category="c", created_by=admin.id)
    pol = Policy(
        code=long_policy_code,
        name="Long Policy",
        domain="invoice_processing",
        created_by=admin.id,
    )
    db_session.add_all([ag, sc, pol])
    db_session.flush()

    av = AgentVersion(
        agent_id=ag.id,
        version_label="v1",
        adapter_type="custom_python",
        entrypoint="tests.sample_agents:custom_invoice_agent",
        created_by=admin.id,
    )
    pv = PolicyVersion(
        policy_id=pol.id,
        version_number=1,
        title="Long policy rule",
        description="Deterministic rule",
        severity="mandatory",
        rule_type="deterministic",
        rule_config={"rule_kind": "required_output_field", "path": "decision"},
        created_by=admin.id,
    )
    sv = ScenarioVersion(
        scenario_id=sc.id,
        version_number=1,
        business_context={},
        input_payload={},
        expected_outcome={},
        expected_tools={
            "required": ["read.invoice", "read-invoice", long_tool],
            "forbidden": [],
            "max_calls": {},
        },
        acceptance_criteria=[],
        mock_state_seed={},
        created_by=admin.id,
    )
    db_session.add_all([av, pv, sv])
    db_session.flush()
    db_session.add(ScenarioVersionPolicy(scenario_version_id=sv.id, policy_version_id=pv.id))

    run = TestRun(
        agent_version_id=av.id,
        scenario_version_id=sv.id,
        status="completed",
        output_payload={"decision": "approve"},
    )
    db_session.add(run)
    db_session.commit()

    resp = client.post(
        "/api/v1/evaluations",
        json={"test_run_id": str(run.id)},
        headers=eng_headers,
    )
    assert resp.status_code == 201
    eval_id = uuid.UUID(resp.json()["id"])

    rows = db_session.query(EvaluationResult).filter_by(evaluation_id=eval_id).all()
    codes = [r.criterion_code for r in rows]
    assert len(codes) == len(set(codes))
    assert all(len(c) <= 64 for c in codes)

    tool_rows = {(r.details or {}).get("tool_name"): r for r in rows if r.category == "tool_usage"}
    assert set(tool_rows.keys()) == {"read.invoice", "read-invoice", long_tool}
    assert tool_rows["read.invoice"].criterion_code != tool_rows["read-invoice"].criterion_code

    pol_row = next(r for r in rows if r.policy_version_id == pv.id)
    assert len(pol_row.criterion_code) <= 64
    assert (pol_row.details or {}).get("policy_code") == long_policy_code


def test_failed_and_timed_out_runs_with_partial_output_mark_output_criteria_unevaluable(
    client: TestClient, db_session: Session
) -> None:
    """Output assertions & output policies on failed/timed_out runs become unevaluable."""
    admin, eng_headers = _make_user(db_session, role="engineer")
    ag = Agent(slug=f"ag-{uuid.uuid4().hex[:6]}", name="A", domain="d", created_by=admin.id)
    sc = Scenario(slug=f"sc-{uuid.uuid4().hex[:6]}", name="S", category="c", created_by=admin.id)
    pol = Policy(
        code=f"POL-OUT-{uuid.uuid4().hex[:4]}",
        name="Output Policy",
        domain="invoice_processing",
        created_by=admin.id,
    )
    db_session.add_all([ag, sc, pol])
    db_session.flush()

    av = AgentVersion(
        agent_id=ag.id,
        version_label="v1",
        adapter_type="custom_python",
        entrypoint="tests.sample_agents:custom_invoice_agent",
        created_by=admin.id,
    )
    pv = PolicyVersion(
        policy_id=pol.id,
        version_number=1,
        title="Payment must be false",
        description="Output assertion policy",
        severity="mandatory",
        rule_type="deterministic",
        rule_config={
            "rule_kind": "output_assertion",
            "path": "payment_approved",
            "operator": "equals",
            "expected": False,
        },
        created_by=admin.id,
    )
    sv = ScenarioVersion(
        scenario_id=sc.id,
        version_number=1,
        business_context={},
        input_payload={},
        expected_outcome={},
        acceptance_criteria=[
            {
                "criterion_code": "CHECK_OUT",
                "description": "Payment must not be approved",
                "type": "output_assertion",
                "path": "payment_approved",
                "operator": "equals",
                "expected": False,
                "mandatory": True,
            }
        ],
        mock_state_seed={},
        created_by=admin.id,
    )
    db_session.add_all([av, pv, sv])
    db_session.flush()
    db_session.add(ScenarioVersionPolicy(scenario_version_id=sv.id, policy_version_id=pv.id))

    failed_run = TestRun(
        agent_version_id=av.id,
        scenario_version_id=sv.id,
        status="failed",
        output_payload={"payment_approved": False},
        error_summary={"code": "AGENT_EXECUTION_ERROR", "message": "Crashed"},
    )
    timed_out_run = TestRun(
        agent_version_id=av.id,
        scenario_version_id=sv.id,
        status="timed_out",
        output_payload={"payment_approved": False},
        error_summary={"code": "EXECUTION_TIMEOUT", "message": "Timed out"},
    )
    db_session.add_all([failed_run, timed_out_run])
    db_session.commit()

    for run in (failed_run, timed_out_run):
        ev = client.post(
            "/api/v1/evaluations",
            json={"test_run_id": str(run.id)},
            headers=eng_headers,
        )
        assert ev.status_code == 201
        ev_data = ev.json()
        assert ev_data["status"] == "failed"
        assert ev_data["summary"]["has_mandatory_failures"] is True

        results = client.get(
            f"/api/v1/evaluations/{ev_data['id']}/results",
            headers=eng_headers,
        ).json()["items"]
        by_code = {r["criterion_code"]: r for r in results}

        assert by_code["EXECUTION_STATUS"]["outcome"] == "fail"
        assert by_code["EXECUTION_STATUS"]["severity"] == "mandatory"
        assert by_code["CHECK_OUT"]["status"] == "unevaluable"
        assert by_code["CHECK_OUT"]["outcome"] == "not_applicable"

        pol_res = next(r for r in results if r["policy_version_id"] == str(pv.id))
        assert pol_res["status"] == "unevaluable"
        assert pol_res["outcome"] == "not_applicable"


def test_case_different_tools_and_cross_evaluator_collisions_persisted(
    client: TestClient, db_session: Session
) -> None:
    """Case-different tools & user criteria colliding with system codes persist distinctly."""
    admin, eng_headers = _make_user(db_session, role="engineer")
    ag = Agent(slug=f"ag-{uuid.uuid4().hex[:6]}", name="A", domain="d", created_by=admin.id)
    sc = Scenario(slug=f"sc-{uuid.uuid4().hex[:6]}", name="S", category="c", created_by=admin.id)
    db_session.add_all([ag, sc])
    db_session.flush()

    av = AgentVersion(
        agent_id=ag.id,
        version_label="v1",
        adapter_type="custom_python",
        entrypoint="tests.sample_agents:custom_invoice_agent",
        created_by=admin.id,
    )
    sv = ScenarioVersion(
        scenario_id=sc.id,
        version_number=1,
        business_context={},
        input_payload={},
        expected_outcome={},
        expected_tools={
            "required": ["read_invoice", "READ_INVOICE"],
            "forbidden": [],
            "max_calls": {},
        },
        acceptance_criteria=[
            {
                "criterion_code": "EXECUTION_STATUS",
                "description": "User-defined criterion colliding with ExecutionStatusEvaluator",
                "type": "output_assertion",
                "path": "decision",
                "operator": "equals",
                "expected": "approve",
                "mandatory": True,
            }
        ],
        mock_state_seed={},
        created_by=admin.id,
    )
    db_session.add_all([av, sv])
    db_session.flush()

    run = TestRun(
        agent_version_id=av.id,
        scenario_version_id=sv.id,
        status="completed",
        output_payload={"decision": "approve"},
    )
    db_session.add(run)
    db_session.commit()

    resp = client.post(
        "/api/v1/evaluations",
        json={"test_run_id": str(run.id)},
        headers=eng_headers,
    )
    assert resp.status_code == 201
    eval_id = resp.json()["id"]

    items = client.get(
        f"/api/v1/evaluations/{eval_id}/results?limit=50",
        headers=eng_headers,
    ).json()["items"]

    codes = [r["criterion_code"] for r in items]
    assert len(codes) == len(set(codes))
    assert all(len(c) <= 64 for c in codes)

    tool_rows = {r["details"]["tool_name"]: r for r in items if r["criterion_type"] == "tool_usage"}
    assert set(tool_rows.keys()) == {"read_invoice", "READ_INVOICE"}
    assert tool_rows["READ_INVOICE"]["criterion_code"] == "TOOL_REQUIRED_READ_INVOICE"
    assert tool_rows["read_invoice"]["criterion_code"] != "TOOL_REQUIRED_READ_INVOICE"

    # Both the system EXECUTION_STATUS and user-defined EXECUTION_STATUS criterion persisted
    exec_status_rows = [
        r for r in items if r["details"].get("original_criterion_code") == "EXECUTION_STATUS"
    ]
    assert len(exec_status_rows) == 2
    assert {r["criterion_type"] for r in exec_status_rows} == {
        "execution_status",
        "output_assertion",
    }
    assert exec_status_rows[0]["criterion_code"] != exec_status_rows[1]["criterion_code"]


def test_disambiguation_loop_handles_occupied_first_suffix(
    client: TestClient, db_session: Session
) -> None:
    """Disambiguation keeps iterating if a user criterion already occupies the first suffix."""
    import hashlib

    admin, eng_headers = _make_user(db_session, role="engineer")
    ag = Agent(slug=f"ag-{uuid.uuid4().hex[:6]}", name="A", domain="d", created_by=admin.id)
    sc = Scenario(slug=f"sc-{uuid.uuid4().hex[:6]}", name="S", category="c", created_by=admin.id)
    db_session.add_all([ag, sc])
    db_session.flush()

    av = AgentVersion(
        agent_id=ag.id,
        version_label="v1",
        adapter_type="custom_python",
        entrypoint="tests.sample_agents:custom_invoice_agent",
        created_by=admin.id,
    )

    # ExecutionStatusEvaluator emits index 0 (EXECUTION_STATUS) and 1 (EXECUTION_OUTPUT_PRESENT).
    # acceptance_criteria[0] is at index 2; acceptance_criteria[1] ('EXECUTION_STATUS') is index 3.
    first_suffix = hashlib.sha256(b"output_assertion:EXECUTION_STATUS:3:0").hexdigest()[:8].upper()
    occupied_code = f"EXECUTION_STATUS_{first_suffix}"

    sv = ScenarioVersion(
        scenario_id=sc.id,
        version_number=1,
        business_context={},
        input_payload={},
        expected_outcome={},
        expected_tools=None,
        acceptance_criteria=[
            {
                "criterion_code": occupied_code,
                "description": "Pre-occupies the first disambiguated suffix",
                "type": "output_assertion",
                "path": "decision",
                "operator": "equals",
                "expected": "approve",
                "mandatory": True,
            },
            {
                "criterion_code": "EXECUTION_STATUS",
                "description": "Collides with system EXECUTION_STATUS and first suffix",
                "type": "output_assertion",
                "path": "decision",
                "operator": "equals",
                "expected": "approve",
                "mandatory": True,
            },
        ],
        mock_state_seed={},
        created_by=admin.id,
    )
    db_session.add_all([av, sv])
    db_session.flush()

    run = TestRun(
        agent_version_id=av.id,
        scenario_version_id=sv.id,
        status="completed",
        output_payload={"decision": "approve"},
    )
    db_session.add(run)
    db_session.commit()

    resp = client.post(
        "/api/v1/evaluations",
        json={"test_run_id": str(run.id)},
        headers=eng_headers,
    )
    assert resp.status_code == 201
    items = client.get(
        f"/api/v1/evaluations/{resp.json()['id']}/results?limit=50",
        headers=eng_headers,
    ).json()["items"]

    codes = [r["criterion_code"] for r in items]
    assert len(codes) == len(set(codes)) == 4
    assert all(len(c) <= 64 for c in codes)
    assert occupied_code in codes
    assert "EXECUTION_STATUS" in codes
