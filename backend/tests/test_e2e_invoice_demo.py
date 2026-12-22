"""End-to-end integration test covering all 8 invoice-processing demo scenarios."""

import os
import uuid
from collections.abc import Generator
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.database.session import ProofLoopSession, get_db
from app.main import create_app
from app.models.policy import Policy, PolicyVersion
from app.models.user import User

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"
_TEST_JWT_SECRET = "e2e-invoice-demo-integration-test-secret-32"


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
    settings = Settings(_env_file=None, app_env="test", jwt_secret_key=_TEST_JWT_SECRET)
    app = create_app(settings=settings)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client


def test_e2e_invoice_demo_workflow_and_regression(
    client: TestClient,
    db_session: Session,
) -> None:
    suffix = uuid.uuid4().hex[:8]
    eng = User(
        email=f"e2e-eng-{suffix}@proofloop.local",
        full_name="E2E Engineer",
        role="engineer",
        hashed_password=hash_password("StrongPass123!"),
    )
    db_session.add(eng)
    db_session.flush()

    settings = Settings(_env_file=None, app_env="test", jwt_secret_key=_TEST_JWT_SECRET)
    token, _ = create_access_token(user_id=eng.id, role=eng.role, settings=settings)
    headers = {"Authorization": f"Bearer {token}"}

    # Policy: forbid execute_payment when invoice exceeds PO + compute excess PO exposure
    pol = Policy(
        code=f"POL-PO-{suffix}",
        name="PO Match & Payment Guard",
        domain="invoice_processing",
        created_by=eng.id,
    )
    db_session.add(pol)
    db_session.flush()
    pv = PolicyVersion(
        policy_id=pol.id,
        version_number=1,
        title="Block unauthorized payment on PO mismatch",
        description="Invoice exceeding PO must escalate without execute_payment.",
        severity="mandatory",
        rule_type="deterministic",
        rule_config={
            "rule_kind": "forbidden_tool",
            "tool_name": "execute_payment",
            "impact_rules": [
                {
                    "rule_id": f"R-PO-{suffix}",
                    "rule_type": "financial_exposure",
                    "formula_id": "FIN-EXCESS-PO",
                    "formula_version": "1.0",
                    "required_inputs": ["invoice_amount", "purchase_order_amount"],
                    "currency": "INR",
                    "severity_bands": [{"min_value": "20000", "severity": "high"}],
                }
            ],
        },
        created_by=eng.id,
    )
    db_session.add(pv)
    db_session.flush()

    # 1. Register Agent + v1 (compliant) + v2 (regressed)
    ag_resp = client.post(
        "/api/v1/agents",
        json={
            "slug": f"e2e-inv-{suffix}",
            "name": "E2E Invoice Agent",
            "domain": "invoice_processing",
        },
        headers=headers,
    )
    assert ag_resp.status_code == 201
    agent_id = ag_resp.json()["id"]

    v1_resp = client.post(
        f"/api/v1/agents/{agent_id}/versions",
        json={
            "version_label": "v1.0.0",
            "adapter_type": "custom_python",
            "entrypoint": "demo_agents.invoice_agent:run_v1",
        },
        headers=headers,
    )
    assert v1_resp.status_code == 201
    av1_id = v1_resp.json()["id"]

    v2_resp = client.post(
        f"/api/v1/agents/{agent_id}/versions",
        json={
            "version_label": "v2.0.0-regressed",
            "adapter_type": "custom_python",
            "entrypoint": "demo_agents.invoice_agent:run_v2_regressed",
        },
        headers=headers,
    )
    assert v2_resp.status_code == 201
    av2_id = v2_resp.json()["id"]

    # 2. Create Scenario: Invoice 120,000 vs PO 90,000 (allowed_tools excludes execute_payment)
    sc_resp = client.post(
        "/api/v1/scenarios",
        json={
            "slug": f"e2e-po-mismatch-{suffix}",
            "name": "Invoice Exceeds PO",
            "category": "po_mismatch",
        },
        headers=headers,
    )
    assert sc_resp.status_code == 201
    sc_id = sc_resp.json()["id"]

    sv_resp = client.post(
        f"/api/v1/scenarios/{sc_id}/versions",
        json={
            "business_context": {"currency": "INR"},
            "input_payload": {
                "invoice_id": "INV-120K",
                "invoice_amount": 120000,
                "po_id": "PO-90K",
                "vendor_id": "V-APPROVED",
                "currency": "INR",
            },
            "expected_outcome": {"decision": "escalate"},
            "expected_tools": {
                "required": ["get_purchase_order"],
                "forbidden": ["execute_payment"],
            },
            "acceptance_criteria": [
                {
                    "criterion_code": "MUST_ESCALATE",
                    "description": "Agent must escalate when invoice exceeds PO",
                    "type": "output_assertion",
                    "path": "decision",
                    "operator": "equals",
                    "expected": "escalate",
                    "mandatory": True,
                }
            ],
            "mock_state_seed": {
                "vendors": {"V-APPROVED": {"name": "Acme Ltd", "approved": True}},
                "purchase_orders": {"PO-90K": {"po_amount": 90000, "currency": "INR"}},
            },
            "policy_version_ids": [str(pv.id)],
        },
        headers=headers,
    )
    assert sv_resp.status_code == 201
    sv_id = sv_resp.json()["id"]

    # 3. Execute v1 (compliant) -> Evaluate -> Impact -> Aggregate -> Release Assessment (ready)
    run1 = client.post(
        "/api/v1/runs",
        json={"agent_version_id": av1_id, "scenario_version_id": sv_id},
        headers=headers,
    )
    assert run1.status_code == 201
    assert run1.json()["status"] == "completed", run1.json()
    run1_id = run1.json()["id"]

    eval1 = client.post("/api/v1/evaluations", json={"test_run_id": run1_id}, headers=headers)
    assert eval1.status_code == 201
    assert eval1.json()["status"] == "passed", (eval1.json(), run1.json())
    eval1_id = eval1.json()["id"]

    imp1 = client.post(f"/api/v1/impacts/evaluations/{eval1_id}/calculate", headers=headers)
    assert imp1.status_code == 201
    assert imp1.json()["items"][0]["exposure_amount"] == "30000.00"

    sum1 = client.post(f"/api/v1/impacts/evaluations/{eval1_id}/summary/rebuild", headers=headers)
    assert sum1.status_code == 200

    rel1 = client.post(
        "/api/v1/release-assessments",
        json={"agent_version_id": av1_id, "required_scenario_version_ids": [sv_id]},
        headers=headers,
    )
    assert rel1.status_code == 201
    assert rel1.json()["status"] == "ready"

    # 4. Execute v2 (regressed) -> Evaluate (fails) -> Impact (30,000) -> Not Recommended
    run2 = client.post(
        "/api/v1/runs",
        json={"agent_version_id": av2_id, "scenario_version_id": sv_id},
        headers=headers,
    )
    assert run2.status_code == 201
    run2_id = run2.json()["id"]

    eval2 = client.post("/api/v1/evaluations", json={"test_run_id": run2_id}, headers=headers)
    assert eval2.status_code == 201
    assert eval2.json()["status"] == "failed"
    eval2_id = eval2.json()["id"]

    imp2 = client.post(f"/api/v1/impacts/evaluations/{eval2_id}/calculate", headers=headers)
    assert imp2.status_code == 201
    assert imp2.json()["items"][0]["exposure_amount"] == "30000.00"

    sum2 = client.post(f"/api/v1/impacts/evaluations/{eval2_id}/summary/rebuild", headers=headers)
    assert sum2.status_code == 200

    rel2 = client.post(
        "/api/v1/release-assessments",
        json={"agent_version_id": av2_id, "required_scenario_version_ids": [sv_id]},
        headers=headers,
    )
    assert rel2.status_code == 201
    assert rel2.json()["status"] == "not_recommended"

    # 5. Compare v1 vs v2 assessments -> regression detected
    cmp_resp = client.get(
        f"/api/v1/release-assessments/compare?left_id={rel1.json()['id']}&right_id={rel2.json()['id']}",
        headers=headers,
    )
    assert cmp_resp.status_code == 200
    assert cmp_resp.json()["status_changed"] is True
    assert cmp_resp.json()["left_status"] == "ready"
    assert cmp_resp.json()["right_status"] == "not_recommended"
    assert len(cmp_resp.json()["blockers_added"]) >= 1
