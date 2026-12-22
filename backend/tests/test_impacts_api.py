"""PostgreSQL integration, concurrency, and API tests for Phases 8D-8F (Impacts & Aggregation)."""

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
from app.core.security import create_access_token, hash_password
from app.database.session import ProofLoopSession, get_db
from app.main import create_app
from app.models.agent import Agent, AgentVersion
from app.models.business_impact import (
    BusinessImpact,
    BusinessImpactEvidence,
    EvaluationImpactSummary,
    ImpactSummaryHead,
    TransactionImpactSummary,
)
from app.models.evaluation import Evaluation, EvaluationResult
from app.models.execution import ExecutionEvent, TestRun
from app.models.policy import Policy, PolicyVersion
from app.models.scenario import Scenario, ScenarioVersion, ScenarioVersionPolicy
from app.models.user import User
from app.services import aggregation_service, impact_service

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"
_TEST_JWT_SECRET = "impacts-api-integration-test-secret-32-chars"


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
            pytest.skip(f"Expected dev DB 'proofloop', got '{db_name}'.")
        url = f"{base}/proofloop_test"
    assert url.endswith("/proofloop_test")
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
    settings = Settings(app_env="test", jwt_secret_key=_TEST_JWT_SECRET)
    app = create_app(settings=settings)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client


def _auth_headers(user: User) -> dict[str, str]:
    settings = Settings(_env_file=None, app_env="test", jwt_secret_key=_TEST_JWT_SECRET)
    token, _ = create_access_token(user_id=user.id, role=user.role, settings=settings)
    return {"Authorization": f"Bearer {token}"}


def _seed_evaluation_graph(db: Session, *, suffix: str) -> dict[str, object]:
    eng = User(
        email=f"eng-imp-{suffix}@proofloop.local",
        full_name="Eng",
        role="engineer",
        hashed_password=hash_password("StrongPass123!"),
    )
    viewer = User(
        email=f"view-imp-{suffix}@proofloop.local",
        full_name="Viewer",
        role="viewer",
        hashed_password=hash_password("StrongPass123!"),
    )
    stakeholder = User(
        email=f"stake-imp-{suffix}@proofloop.local",
        full_name="Stakeholder",
        role="stakeholder",
        hashed_password=hash_password("StrongPass123!"),
    )
    db.add_all([eng, viewer, stakeholder])
    db.flush()

    agent = Agent(slug=f"ag-imp-{suffix}", name="A", domain="invoice_processing", created_by=eng.id)
    policy = Policy(
        code=f"POL-IMP-{suffix}", name="P", domain="invoice_processing", created_by=eng.id
    )
    scenario = Scenario(slug=f"sc-imp-{suffix}", name="S", category="ap", created_by=eng.id)
    db.add_all([agent, policy, scenario])
    db.flush()

    av = AgentVersion(
        agent_id=agent.id,
        version_label="v1",
        adapter_type="custom_python",
        entrypoint="app.agents:run",
        created_by=eng.id,
    )
    pv = PolicyVersion(
        policy_id=policy.id,
        version_number=1,
        title="PO & Rework Impact",
        description="Excess PO + Rework + Compliance",
        severity="mandatory",
        rule_type="deterministic",
        rule_config={
            "impact_rules": [
                {
                    "rule_id": f"R-FIN-{suffix}",
                    "rule_type": "financial_exposure",
                    "formula_id": "FIN-EXCESS-PO",
                    "formula_version": "1.0",
                    "required_inputs": ["invoice_amount", "purchase_order_amount"],
                    "currency": "INR",
                    "severity_bands": [{"min_value": "20000", "severity": "high"}],
                },
                {
                    "rule_id": f"R-OPS-{suffix}",
                    "rule_type": "operational_rework",
                    "formula_id": "OPS-REWORK-TIME",
                    "formula_version": "1.0",
                    "required_inputs": ["evaluation_results"],
                    "average_minutes": "20",
                    "hourly_rate": "600",
                    "currency": "INR",
                },
                {
                    "rule_id": f"R-COMP-{suffix}",
                    "rule_type": "compliance_violation",
                    "formula_id": "COMP-POLICY-VIOLATION",
                    "formula_version": "1.0",
                    "required_inputs": ["evaluation_results"],
                },
            ]
        },
        created_by=eng.id,
    )
    sv = ScenarioVersion(
        scenario_id=scenario.id,
        version_number=1,
        business_context={"currency": "INR"},
        input_payload={"invoice_id": "INV-120K", "invoice_amount": 120000, "po_amount": 90000},
        expected_outcome={"decision": "escalate"},
        acceptance_criteria=[],
        mock_state_seed={},
        created_by=eng.id,
    )
    db.add_all([av, pv, sv])
    db.flush()
    db.add(ScenarioVersionPolicy(scenario_version_id=sv.id, policy_version_id=pv.id))

    run = TestRun(
        agent_version_id=av.id,
        scenario_version_id=sv.id,
        triggered_by=eng.id,
        status="completed",
    )
    db.add(run)
    db.flush()

    ev = ExecutionEvent(
        test_run_id=run.id,
        sequence_no=1,
        event_type="tool_result",
        source_framework="custom_python",
        observed_at=datetime.now(UTC),
        payload={"tool_name": "fetch_po", "result": {"po_amount": 90000, "currency": "INR"}},
    )
    evaluation = Evaluation(
        test_run_id=run.id,
        agent_version_id=av.id,
        evaluator_version="1.0.0",
        overall_status="failed",
        llm_used=False,
    )
    db.add_all([ev, evaluation])
    db.flush()

    eval_res = EvaluationResult(
        evaluation_id=evaluation.id,
        test_run_id=run.id,
        policy_version_id=pv.id,
        criterion_code="POL-PO-MATCH",
        category="policy_compliance",
        evaluation_method="deterministic",
        outcome="fail",
        is_mandatory=True,
        explanation="Invoice exceeds PO",
    )
    db.add(eval_res)
    db.flush()

    return {
        "engineer": eng,
        "viewer": viewer,
        "stakeholder": stakeholder,
        "run": run,
        "evaluation": evaluation,
    }


def test_impacts_api_workflow_idempotency_recalc_aggregation_and_rbac(
    client: TestClient,
    db_session: Session,
) -> None:
    seed = _seed_evaluation_graph(db_session, suffix="flow")
    eng: User = seed["engineer"]  # type: ignore[assignment]
    viewer: User = seed["viewer"]  # type: ignore[assignment]
    stakeholder: User = seed["stakeholder"]  # type: ignore[assignment]
    run: TestRun = seed["run"]  # type: ignore[assignment]
    evaluation: Evaluation = seed["evaluation"]  # type: ignore[assignment]

    # RBAC: viewer & stakeholder cannot calculate
    for forbidden_user in (viewer, stakeholder):
        resp = client.post(
            f"/api/v1/impacts/evaluations/{evaluation.id}/calculate",
            headers=_auth_headers(forbidden_user),
        )
        assert resp.status_code == 403

    # 1. Calculate impacts (engineer)
    calc_resp = client.post(
        f"/api/v1/impacts/evaluations/{evaluation.id}/calculate",
        headers=_auth_headers(eng),
    )
    assert calc_resp.status_code == 201
    items = calc_resp.json()["items"]
    assert len(items) == 3
    fin_item = next(i for i in items if i["impact_category"] == "financial")
    assert fin_item["exposure_amount"] == "30000.00"
    assert fin_item["currency"] == "INR"
    assert fin_item["version_number"] == 1

    # 2. Idempotency: second calculate call returns the exact same impact IDs
    calc_resp_2 = client.post(
        f"/api/v1/impacts/evaluations/{evaluation.id}/calculate",
        headers=_auth_headers(eng),
    )
    assert calc_resp_2.status_code == 201
    assert {i["id"] for i in calc_resp_2.json()["items"]} == {i["id"] for i in items}

    # 3. Stakeholder & viewer can list and inspect impacts
    list_resp = client.get(
        f"/api/v1/impacts/runs/{run.id}?limit=2&offset=0",
        headers=_auth_headers(stakeholder),
    )
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 3
    assert len(list_resp.json()["items"]) == 2

    get_resp = client.get(
        f"/api/v1/impacts/{fin_item['id']}",
        headers=_auth_headers(viewer),
    )
    assert get_resp.status_code == 200
    assert len(get_resp.json()["evidence_items"]) >= 1

    # 4. Build transaction & evaluation summaries
    tx_sum_resp = client.post(
        f"/api/v1/impacts/runs/{run.id}/transactions/INV-120K/summary/rebuild",
        headers=_auth_headers(eng),
    )
    assert tx_sum_resp.status_code == 200
    tx_sum = tx_sum_resp.json()
    assert tx_sum["version_number"] == 1
    assert tx_sum["lifecycle_status"] == "current"
    assert tx_sum["summary_payload"]["financial_exposure_by_currency"] == {"INR": "30000.00"}
    assert tx_sum["summary_payload"]["compliance_violation_count"] == 1

    eval_sum_resp = client.post(
        f"/api/v1/impacts/evaluations/{evaluation.id}/summary/rebuild",
        headers=_auth_headers(eng),
    )
    assert eval_sum_resp.status_code == 200
    eval_sum = eval_sum_resp.json()
    assert eval_sum["version_number"] == 1
    assert eval_sum["lifecycle_status"] == "current"
    assert eval_sum["dependency_snapshot"]["transaction_summaries"][0]["version_number"] == 1

    # 5. Recalculate financial impact -> creates v2, marks summaries stale
    recalc_resp = client.post(
        f"/api/v1/impacts/{fin_item['id']}/recalculate",
        headers=_auth_headers(eng),
    )
    assert recalc_resp.status_code == 200
    v2 = recalc_resp.json()
    assert v2["version_number"] == 2
    assert v2["supersedes_id"] == fin_item["id"]

    hist_resp = client.get(
        f"/api/v1/impacts/groups/{fin_item['impact_group_id']}/history",
        headers=_auth_headers(viewer),
    )
    assert hist_resp.status_code == 200
    assert [h["version_number"] for h in hist_resp.json()] == [1, 2]

    # Summaries must now report lifecycle_status == "stale"
    stale_tx = client.get(
        f"/api/v1/impacts/runs/{run.id}/transactions/INV-120K/summary",
        headers=_auth_headers(stakeholder),
    )
    assert stale_tx.status_code == 200
    assert stale_tx.json()["lifecycle_status"] == "stale"

    stale_eval = client.get(
        f"/api/v1/impacts/evaluations/{evaluation.id}/summary",
        headers=_auth_headers(stakeholder),
    )
    assert stale_eval.status_code == 200
    assert stale_eval.json()["lifecycle_status"] == "stale"

    # Rebuild transaction then evaluation summary -> v2 current
    rebuilt_tx = client.post(
        f"/api/v1/impacts/runs/{run.id}/transactions/INV-120K/summary/rebuild",
        headers=_auth_headers(eng),
    )
    assert rebuilt_tx.json()["version_number"] == 2
    assert rebuilt_tx.json()["lifecycle_status"] == "current"

    rebuilt_eval = client.post(
        f"/api/v1/impacts/evaluations/{evaluation.id}/summary/rebuild",
        headers=_auth_headers(eng),
    )
    assert rebuilt_eval.json()["version_number"] == 2
    assert rebuilt_eval.json()["lifecycle_status"] == "current"

    eval_hist = client.get(
        f"/api/v1/impacts/evaluations/{evaluation.id}/summary/history",
        headers=_auth_headers(viewer),
    )
    assert eval_hist.status_code == 200
    assert [h["version_number"] for h in eval_hist.json()] == [1, 2]


def test_concurrent_impact_calculation_and_aggregation(pg_engine: Engine) -> None:
    suffix = uuid.uuid4().hex[:8]
    with ProofLoopSession(pg_engine) as setup_db:
        seed = _seed_evaluation_graph(setup_db, suffix=f"conc-{suffix}")
        eng_id = seed["engineer"].id  # type: ignore[attr-defined]
        run_id = seed["run"].id  # type: ignore[attr-defined]
        eval_id = seed["evaluation"].id  # type: ignore[attr-defined]
        setup_db.commit()

    try:

        def _calc_worker() -> list[uuid.UUID]:
            with ProofLoopSession(pg_engine) as s:
                items = impact_service.calculate_impacts_for_evaluation(s, evaluation_id=eval_id)
                return [i.id for i in items]

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: _calc_worker(), range(3)))

        # All concurrent callers must observe the exact same 3 idempotent impact IDs
        assert len({tuple(sorted(r)) for r in results}) == 1
        assert len(results[0]) == 3

        def _agg_worker() -> int:
            with ProofLoopSession(pg_engine) as s:
                summary, _ = aggregation_service.build_transaction_summary(
                    s,
                    test_run_id=run_id,
                    transaction_key="INV-120K",
                    actor_id=eng_id,
                )
                return summary.version_number

        with ThreadPoolExecutor(max_workers=3) as pool:
            versions = list(pool.map(lambda _: _agg_worker(), range(3)))

        assert sorted(versions) == [1, 2, 3]
    finally:
        # Clean up committed concurrency test rows
        with ProofLoopSession(pg_engine) as cleanup_db:
            for tbl in (
                "impact_summary_heads",
                "evaluation_impact_summaries",
                "transaction_impact_summaries",
                "business_impact_evidence",
                "business_impacts",
                "evaluation_results",
                "evaluations",
                "execution_events",
                "test_runs",
            ):
                if tbl != "impact_summary_heads" and tbl != "test_runs":
                    cleanup_db.execute(text(f"ALTER TABLE {tbl} DISABLE TRIGGER ALL"))
            cleanup_db.execute(
                delete(ImpactSummaryHead).where(ImpactSummaryHead.scope_id.in_([run_id, eval_id]))
            )
            cleanup_db.execute(
                delete(EvaluationImpactSummary).where(
                    EvaluationImpactSummary.evaluation_id == eval_id
                )
            )
            cleanup_db.execute(
                delete(TransactionImpactSummary).where(
                    TransactionImpactSummary.test_run_id == run_id
                )
            )
            cleanup_db.execute(
                delete(BusinessImpactEvidence).where(BusinessImpactEvidence.test_run_id == run_id)
            )
            cleanup_db.execute(delete(BusinessImpact).where(BusinessImpact.test_run_id == run_id))
            cleanup_db.execute(
                delete(EvaluationResult).where(EvaluationResult.test_run_id == run_id)
            )
            cleanup_db.execute(delete(Evaluation).where(Evaluation.test_run_id == run_id))
            cleanup_db.execute(delete(ExecutionEvent).where(ExecutionEvent.test_run_id == run_id))
            cleanup_db.execute(delete(TestRun).where(TestRun.id == run_id))
            for tbl in (
                "evaluation_impact_summaries",
                "transaction_impact_summaries",
                "business_impact_evidence",
                "business_impacts",
                "evaluation_results",
                "evaluations",
                "execution_events",
            ):
                cleanup_db.execute(text(f"ALTER TABLE {tbl} ENABLE TRIGGER ALL"))
            cleanup_db.commit()
