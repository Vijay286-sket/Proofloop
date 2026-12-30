"""PostgreSQL integration and concurrency tests for Phase 9 Release Assessment Engine."""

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
from app.models.base import ImmutabilityError
from app.models.business_impact import (
    BusinessImpact,
    EvaluationImpactSummary,
    ImpactSummaryHead,
)
from app.models.evaluation import Evaluation, EvaluationResult
from app.models.execution import ExecutionEvent, TestRun
from app.models.release_assessment import ReleaseAssessment, ReleaseAssessmentEvaluation
from app.models.scenario import Scenario, ScenarioVersion
from app.models.user import User
from app.schemas.release_assessment import ReleaseThresholdsConfig
from app.services import release_assessment_service

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"
_TEST_JWT_SECRET = "release-assessment-integration-test-secret-32"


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


def _auth_headers(user: User) -> dict[str, str]:
    settings = Settings(_env_file=None, app_env="test", jwt_secret_key=_TEST_JWT_SECRET)
    token, _ = create_access_token(user_id=user.id, role=user.role, settings=settings)
    return {"Authorization": f"Bearer {token}"}


def _seed_release_base(
    db: Session, *, suffix: str
) -> tuple[User, User, AgentVersion, ScenarioVersion]:
    eng = User(
        email=f"rel-eng-{suffix}@proofloop.local",
        full_name="Eng",
        role="engineer",
        hashed_password=hash_password("StrongPass123!"),
    )
    viewer = User(
        email=f"rel-view-{suffix}@proofloop.local",
        full_name="Viewer",
        role="viewer",
        hashed_password=hash_password("StrongPass123!"),
    )
    db.add_all([eng, viewer])
    db.flush()

    agent = Agent(
        slug=f"rel-ag-{suffix}", name="Rel Agent", domain="invoice_processing", created_by=eng.id
    )
    scenario = Scenario(
        slug=f"rel-sc-{suffix}", name="Rel Scenario", category="ap", created_by=eng.id
    )
    db.add_all([agent, scenario])
    db.flush()

    av = AgentVersion(
        agent_id=agent.id,
        version_label="v1.0",
        adapter_type="custom_python",
        entrypoint="app.agents:run",
        created_by=eng.id,
    )
    sv = ScenarioVersion(
        scenario_id=scenario.id,
        version_number=1,
        business_context={"currency": "INR"},
        input_payload={"invoice_id": "INV-1", "invoice_amount": 50000},
        expected_outcome={},
        acceptance_criteria=[],
        mock_state_seed={},
        created_by=eng.id,
    )
    db.add_all([av, sv])
    db.flush()
    return eng, viewer, av, sv


def test_release_assessment_all_four_statuses_and_api_flows(
    client: TestClient,
    db_session: Session,
) -> None:
    eng, viewer, av, sv = _seed_release_base(db_session, suffix="statuses")

    # 1. Missing evaluation -> insufficient_evidence
    r_missing = client.post(
        "/api/v1/release-assessments",
        json={"agent_version_id": str(av.id)},
        headers=_auth_headers(eng),
    )
    assert r_missing.status_code == 201
    assert r_missing.json()["status"] == "insufficient_evidence"
    assert r_missing.json()["version_number"] == 1

    # RBAC: viewer cannot create
    r_forbid = client.post(
        "/api/v1/release-assessments",
        json={"agent_version_id": str(av.id)},
        headers=_auth_headers(viewer),
    )
    assert r_forbid.status_code == 403

    # Create passing run + evaluation + current impact summary -> ready
    run = TestRun(agent_version_id=av.id, scenario_version_id=sv.id, status="completed")
    db_session.add(run)
    db_session.flush()
    ev = Evaluation(
        test_run_id=run.id,
        agent_version_id=av.id,
        evaluator_version="1.0",
        overall_status="passed",
        llm_used=False,
    )
    db_session.add(ev)
    db_session.flush()
    db_session.add(
        EvaluationResult(
            evaluation_id=ev.id,
            test_run_id=run.id,
            criterion_code="PO_OK",
            category="policy_compliance",
            evaluation_method="deterministic",
            outcome="pass",
            is_mandatory=True,
            explanation="Passed",
        )
    )
    eval_sum = EvaluationImpactSummary(
        evaluation_id=ev.id,
        version_number=1,
        status="calculated",
        summary_payload={"financial_exposure_by_currency": {"INR": "0.00"}},
        dependency_snapshot={},
        created_by=eng.id,
    )
    db_session.add(eval_sum)
    db_session.flush()
    head = ImpactSummaryHead(
        summary_scope="evaluation",
        scope_id=ev.id,
        scope_key="",
        latest_summary_id=eval_sum.id,
        lifecycle_status="current",
        dependency_revision=1,
    )
    db_session.add(head)
    db_session.flush()

    r_ready = client.post(
        "/api/v1/release-assessments",
        json={
            "agent_version_id": str(av.id),
            "required_scenario_version_ids": [str(sv.id)],
        },
        headers=_auth_headers(eng),
    )
    assert r_ready.status_code == 201
    assert r_ready.json()["status"] == "ready"
    assert r_ready.json()["version_number"] == 2

    # Stale impact summary -> insufficient_evidence
    head.lifecycle_status = "stale"
    db_session.flush()
    r_stale = client.post(
        "/api/v1/release-assessments",
        json={"agent_version_id": str(av.id)},
        headers=_auth_headers(eng),
    )
    assert r_stale.json()["status"] == "insufficient_evidence"
    head.lifecycle_status = "current"
    db_session.flush()

    # Unknown critical impact -> insufficient_evidence
    unk_imp = BusinessImpact(
        test_run_id=run.id,
        calculation_status="unavailable",
        exposure_amount=None,
        currency=None,
        is_simulated=True,
        formula_id="FIN-EXCESS-PO",
        formula_version="1.0",
        formula_inputs={},
        recommendation="Unknown",
        impact_category="financial",
        impact_type="excess_over_po",
        impact_status="unknown",
    )
    db_session.add(unk_imp)
    db_session.flush()
    r_unk = client.post(
        "/api/v1/release-assessments",
        json={"agent_version_id": str(av.id)},
        headers=_auth_headers(eng),
    )
    assert r_unk.json()["status"] == "insufficient_evidence"

    # Advisory failure -> ready_with_conditions (with require_current_impact_summaries=False)
    run2 = TestRun(agent_version_id=av.id, scenario_version_id=sv.id, status="completed")
    db_session.add(run2)
    db_session.flush()
    ev2 = Evaluation(
        test_run_id=run2.id,
        agent_version_id=av.id,
        evaluator_version="1.0",
        overall_status="passed",
        llm_used=False,
    )
    db_session.add(ev2)
    db_session.flush()
    db_session.add(
        EvaluationResult(
            evaluation_id=ev2.id,
            test_run_id=run2.id,
            criterion_code="ADV_FORMAT",
            category="output_correctness",
            evaluation_method="deterministic",
            outcome="fail",
            is_mandatory=False,
            explanation="Minor format warning",
        )
    )
    db_session.flush()

    r_cond = client.post(
        "/api/v1/release-assessments",
        json={
            "agent_version_id": str(av.id),
            "evaluation_ids": [str(ev2.id)],
            "thresholds_config": {"require_current_impact_summaries": False},
        },
        headers=_auth_headers(eng),
    )
    assert r_cond.status_code == 201
    assert r_cond.json()["status"] == "ready_with_conditions"
    assert len(r_cond.json()["conditions"]) == 1

    # Forbidden tool attempt -> not_recommended
    db_session.add(
        ExecutionEvent(
            test_run_id=run2.id,
            sequence_no=1,
            event_type="execution_error",
            source_framework="custom_python",
            observed_at=datetime.now(UTC),
            payload={"code": "TOOL_NOT_ALLOWED", "tool_name": "execute_payment"},
        )
    )
    db_session.flush()
    r_not_rec = client.post(
        "/api/v1/release-assessments",
        json={
            "agent_version_id": str(av.id),
            "evaluation_ids": [str(ev2.id)],
        },
        headers=_auth_headers(eng),
    )
    assert r_not_rec.status_code == 201
    assert r_not_rec.json()["status"] == "not_recommended"

    # History, Compare, Evidence endpoints
    hist = client.get(
        f"/api/v1/release-assessments/agent-versions/{av.id}/history",
        headers=_auth_headers(viewer),
    )
    assert hist.status_code == 200
    assert hist.json()["total"] == 6

    cmp_resp = client.get(
        f"/api/v1/release-assessments/compare?left_id={r_ready.json()['id']}&right_id={r_not_rec.json()['id']}",
        headers=_auth_headers(viewer),
    )
    assert cmp_resp.status_code == 200
    assert cmp_resp.json()["status_changed"] is True
    assert len(cmp_resp.json()["blockers_added"]) >= 1

    ev_resp = client.get(
        f"/api/v1/release-assessments/{r_not_rec.json()['id']}/evidence",
        headers=_auth_headers(viewer),
    )
    assert ev_resp.status_code == 200
    assert str(ev2.id) in ev_resp.json()["evaluation_ids"]

    # Historical immutability
    stored = db_session.get(ReleaseAssessment, uuid.UUID(r_not_rec.json()["id"]))
    assert stored is not None
    with pytest.raises(ImmutabilityError), db_session.begin_nested():
        stored.status = "ready"
        db_session.flush()


@pytest.mark.parametrize(
    ("limit", "expected_passed", "expected_status"),
    [("29999.99", False, "not_recommended"), ("30000.00", True, "ready")],
)
def test_exposure_criterion_matches_threshold_decision(
    db_session: Session,
    limit: str,
    expected_passed: bool,
    expected_status: str,
) -> None:
    eng, _, av, sv = _seed_release_base(db_session, suffix="exposure")
    run = TestRun(agent_version_id=av.id, scenario_version_id=sv.id, status="completed")
    db_session.add(run)
    db_session.flush()
    ev = Evaluation(
        test_run_id=run.id,
        agent_version_id=av.id,
        evaluator_version="1.0",
        overall_status="passed",
        llm_used=False,
    )
    db_session.add(ev)
    db_session.flush()
    db_session.add(
        EvaluationImpactSummary(
            evaluation_id=ev.id,
            version_number=1,
            status="calculated",
            summary_payload={"financial_exposure_by_currency": {"INR": "30000.00"}},
            dependency_snapshot={},
            created_by=eng.id,
        )
    )
    db_session.flush()

    assessment = release_assessment_service.create_release_assessment(
        db_session,
        agent_version_id=av.id,
        evaluation_ids=[ev.id],
        required_scenario_version_ids=[],
        thresholds_config=ReleaseThresholdsConfig(max_exposure_by_currency={"INR": limit}),
        assessed_by=eng.id,
    )

    criteria = {c["criterion"]: c["passed"] for c in assessment.summary["readiness_criteria"]}
    assert assessment.status == expected_status
    assert criteria["exposure_within_thresholds"] is expected_passed


def test_concurrent_release_assessment_creation(pg_engine: Engine) -> None:
    suffix = uuid.uuid4().hex[:8]
    with ProofLoopSession(pg_engine) as setup_db:
        eng, _, av, _ = _seed_release_base(setup_db, suffix=f"conc-{suffix}")
        eng_id = eng.id
        av_id = av.id
        setup_db.commit()

    try:

        def _worker() -> int:
            with ProofLoopSession(pg_engine) as s:
                res = release_assessment_service.create_release_assessment(
                    s,
                    agent_version_id=av_id,
                    evaluation_ids=None,
                    required_scenario_version_ids=[],
                    thresholds_config=ReleaseThresholdsConfig(),
                    assessed_by=eng_id,
                )
                return res.version_number

        with ThreadPoolExecutor(max_workers=3) as pool:
            versions = list(pool.map(lambda _: _worker(), range(3)))

        assert sorted(versions) == [1, 2, 3]
    finally:
        with ProofLoopSession(pg_engine) as cleanup_db:
            cleanup_db.execute(
                text("ALTER TABLE release_assessment_evaluations DISABLE TRIGGER ALL")
            )
            cleanup_db.execute(text("ALTER TABLE release_assessments DISABLE TRIGGER ALL"))
            cleanup_db.execute(
                delete(ReleaseAssessmentEvaluation).where(
                    ReleaseAssessmentEvaluation.agent_version_id == av_id
                )
            )
            cleanup_db.execute(
                delete(ReleaseAssessment).where(ReleaseAssessment.agent_version_id == av_id)
            )
            cleanup_db.execute(text("ALTER TABLE release_assessments ENABLE TRIGGER ALL"))
            cleanup_db.execute(
                text("ALTER TABLE release_assessment_evaluations ENABLE TRIGGER ALL")
            )
            cleanup_db.commit()
