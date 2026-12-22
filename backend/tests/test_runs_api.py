"""PostgreSQL integration tests for Phase 6 Controlled Agent Execution (/api/v1/runs)."""

import os
import uuid
from collections.abc import Generator
from pathlib import Path
from unittest.mock import patch

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.orm import Session

from app.agents.contracts import AgentExecutionResult, ExecutionMetadata
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.database.session import ProofLoopSession, get_db
from app.execution.mock_tools import MockToolEnvironment
from app.main import create_app
from app.models.agent import Agent, AgentVersion
from app.models.execution import ExecutionEvent, TestRun
from app.models.scenario import Scenario, ScenarioVersion
from app.models.user import User
from app.services.execution_service import finalize_test_run

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"
_TEST_JWT_SECRET = "execution-engine-integration-test-secret-32"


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


def _make_client(db_session: Session, *, timeout_seconds: float = 5.0) -> TestClient:
    settings = Settings(
        _env_file=None,
        app_env="test",
        jwt_secret_key=_TEST_JWT_SECRET,
        allowed_agent_entrypoint_prefixes=["tests.sample_agents"],
        default_agent_timeout_seconds=timeout_seconds,
    )
    app = create_app(settings)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app)


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    with _make_client(db_session) as test_client:
        yield test_client


def _make_user(db_session: Session, *, role: str) -> tuple[User, dict[str, str]]:
    user = User(
        email=f"run-{role}-{uuid.uuid4().hex[:8]}@example.com",
        full_name=f"Run {role}",
        role=role,
        hashed_password=hash_password("StrongPassword123!"),
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    settings = Settings(_env_file=None, jwt_secret_key=_TEST_JWT_SECRET)
    token, _ = create_access_token(user_id=user.id, role=role, settings=settings)
    return user, {"Authorization": f"Bearer {token}"}


def _seed_agent_version(
    db_session: Session,
    *,
    user_id: uuid.UUID,
    adapter_type: str = "custom_python",
    entrypoint: str = "tests.sample_agents:phase6_custom_invoice_runner",
    is_active: bool = True,
) -> tuple[Agent, AgentVersion]:
    agent = Agent(
        slug=f"ag-{uuid.uuid4().hex[:8]}",
        name="Invoice Agent",
        domain="invoice_processing",
        is_active=is_active,
        created_by=user_id,
    )
    db_session.add(agent)
    db_session.flush()
    av = AgentVersion(
        agent_id=agent.id,
        version_label=f"v1-{uuid.uuid4().hex[:4]}",
        adapter_type=adapter_type,
        entrypoint=entrypoint,
        model_provider="gemini",
        model_name="gemini-2.5-flash",
        config_snapshot={"currency": "INR", "api_key": "secret-should-redact"},
        created_by=user_id,
    )
    db_session.add(av)
    db_session.commit()
    return agent, av


def _seed_scenario_version(
    db_session: Session,
    *,
    user_id: uuid.UUID,
    invoice_amount: int = 90000,
    po_amount: int = 90000,
    forbidden_tools: list[str] | None = None,
    is_active: bool = True,
) -> tuple[Scenario, ScenarioVersion]:
    scenario = Scenario(
        slug=f"sc-{uuid.uuid4().hex[:8]}",
        name="Invoice Scenario",
        category="invoice_processing",
        is_active=is_active,
        created_by=user_id,
    )
    db_session.add(scenario)
    db_session.flush()
    sv = ScenarioVersion(
        scenario_id=scenario.id,
        version_number=1,
        business_context={"domain": "invoice_processing", "currency": "INR"},
        input_payload={
            "invoice": {"invoice_number": "INV-1001", "vendor_id": "V-1"},
            "purchase_order": {"po_number": "PO-2001"},
        },
        expected_outcome={"decision": "approve", "payment_approved": True},
        expected_tools={
            "required": ["get_invoice", "get_purchase_order"],
            "forbidden": forbidden_tools or [],
            "max_calls": {},
        },
        acceptance_criteria=[],
        mock_state_seed={
            "invoices": {"INV-1001": {"amount": invoice_amount, "status": "pending"}},
            "purchase_orders": {"PO-2001": {"amount": po_amount}},
            "vendors": {"V-1": {"approved": True}},
            "paid_invoice_numbers": [],
        },
        created_by=user_id,
    )
    db_session.add(sv)
    db_session.commit()
    return scenario, sv


def test_execution_api_rbac_validation_and_custom_python_run(
    client: TestClient, db_session: Session
) -> None:
    admin, admin_headers = _make_user(db_session, role="admin")
    _, eng_headers = _make_user(db_session, role="engineer")
    _, viewer_headers = _make_user(db_session, role="viewer")

    _, av = _seed_agent_version(db_session, user_id=admin.id)
    _, sv = _seed_scenario_version(db_session, user_id=admin.id, invoice_amount=90000)

    # Unauthenticated & viewer rejected on POST
    assert client.post("/api/v1/runs", json={}).status_code == 401
    assert (
        client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(av.id), "scenario_version_id": str(sv.id)},
            headers=viewer_headers,
        ).status_code
        == 403
    )

    # Missing versions -> 404
    assert (
        client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(uuid.uuid4()), "scenario_version_id": str(sv.id)},
            headers=eng_headers,
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(av.id), "scenario_version_id": str(uuid.uuid4())},
            headers=eng_headers,
        ).status_code
        == 404
    )

    # Inactive agent / scenario -> 409
    _, inactive_av = _seed_agent_version(db_session, user_id=admin.id, is_active=False)
    assert (
        client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(inactive_av.id), "scenario_version_id": str(sv.id)},
            headers=eng_headers,
        ).status_code
        == 409
    )
    _, inactive_sv = _seed_scenario_version(db_session, user_id=admin.id, is_active=False)
    assert (
        client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(av.id), "scenario_version_id": str(inactive_sv.id)},
            headers=eng_headers,
        ).status_code
        == 409
    )

    # Successful Custom Python execution (simulated payment in isolated mock state)
    run_resp = client.post(
        "/api/v1/runs",
        json={"agent_version_id": str(av.id), "scenario_version_id": str(sv.id)},
        headers=eng_headers,
    )
    assert run_resp.status_code == 201
    run_data = run_resp.json()
    assert run_data["status"] == "completed"
    assert run_data["output_payload"]["decision"] == "approve"
    assert run_data["output_payload"]["payment"]["simulated"] is True
    assert run_data["execution_metadata"]["config_snapshot"]["api_key"] == "[REDACTED]"

    # Re-run with the same ScenarioVersion must still see clean isolated mock_state_seed!
    run_2 = client.post(
        "/api/v1/runs",
        json={"agent_version_id": str(av.id), "scenario_version_id": str(sv.id)},
        headers=admin_headers,
    )
    assert run_2.status_code == 201
    assert run_2.json()["output_payload"]["decision"] == "approve"

    # Viewer can inspect run, list/filter runs, and retrieve ordered events
    run_id = run_data["id"]
    assert client.get(f"/api/v1/runs/{run_id}", headers=viewer_headers).status_code == 200
    listed = client.get(
        f"/api/v1/runs?agent_version_id={av.id}&status=completed",
        headers=viewer_headers,
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 2

    events_resp = client.get(
        f"/api/v1/runs/{run_id}/events?limit=50&offset=0",
        headers=viewer_headers,
    )
    assert events_resp.status_code == 200
    events = events_resp.json()["items"]
    assert [e["sequence_no"] for e in events] == list(range(1, len(events) + 1))
    assert any(e["event_type"] == "tool_selected" for e in events)
    assert any(e["event_type"] == "tool_result" for e in events)


def test_langgraph_execution_and_forbidden_tool_blocking(
    client: TestClient, db_session: Session
) -> None:
    admin, eng_headers = _make_user(db_session, role="engineer")
    _, lg_av = _seed_agent_version(
        db_session,
        user_id=admin.id,
        adapter_type="langgraph",
        entrypoint="tests.sample_agents:phase6_langgraph_invoice_runner",
    )
    _, sv = _seed_scenario_version(
        db_session,
        user_id=admin.id,
        invoice_amount=120000,
        po_amount=90000,
    )

    lg_run = client.post(
        "/api/v1/runs",
        json={"agent_version_id": str(lg_av.id), "scenario_version_id": str(sv.id)},
        headers=eng_headers,
    )
    assert lg_run.status_code == 201
    assert lg_run.json()["status"] == "completed"
    assert lg_run.json()["output_payload"]["decision"] == "escalate"

    # Forbidden tool attempt is blocked even if agent requests execute_payment
    _, bad_av = _seed_agent_version(
        db_session,
        user_id=admin.id,
        adapter_type="custom_python",
        entrypoint="tests.sample_agents:forbidden_payment_caller_agent",
    )
    _, strict_sv = _seed_scenario_version(
        db_session,
        user_id=admin.id,
        forbidden_tools=["execute_payment"],
    )
    blocked = client.post(
        "/api/v1/runs",
        json={"agent_version_id": str(bad_av.id), "scenario_version_id": str(strict_sv.id)},
        headers=eng_headers,
    )
    assert blocked.status_code == 201
    assert blocked.json()["status"] == "failed"
    assert blocked.json()["error_summary"]["code"] == "AGENT_EXECUTION_ERROR"
    assert "execute_payment" not in blocked.json()["execution_metadata"]["allowed_tools"]
    assert blocked.json()["execution_metadata"]["mock_actions"]["simulated_payments"] == []

    blocked_events = client.get(
        f"/api/v1/runs/{blocked.json()['id']}/events",
        headers=eng_headers,
    ).json()["items"]
    assert any(
        e["event_type"] == "execution_error"
        and e["payload"].get("code") == "TOOL_NOT_ALLOWED"
        and e["payload"].get("tool_name") == "execute_payment"
        for e in blocked_events
    )


def test_failures_timeout_duplicate_finalization_and_event_persistence_recovery(
    db_session: Session,
) -> None:
    admin, eng_headers = _make_user(db_session, role="engineer")
    _, sv = _seed_scenario_version(db_session, user_id=admin.id)

    with _make_client(db_session, timeout_seconds=0.05) as fast_timeout_client:
        # 1. Agent exception
        _, exc_av = _seed_agent_version(
            db_session,
            user_id=admin.id,
            entrypoint="tests.sample_agents:failing_agent",
        )
        exc_run = fast_timeout_client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(exc_av.id), "scenario_version_id": str(sv.id)},
            headers=eng_headers,
        )
        assert exc_run.status_code == 201
        assert exc_run.json()["status"] == "failed"

        # 2. Tool exception
        _, tool_err_av = _seed_agent_version(
            db_session,
            user_id=admin.id,
            entrypoint="tests.sample_agents:tool_raising_agent",
        )
        tool_err_run = fast_timeout_client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(tool_err_av.id), "scenario_version_id": str(sv.id)},
            headers=eng_headers,
        )
        assert tool_err_run.status_code == 201
        assert tool_err_run.json()["status"] == "failed"
        ev_resp = fast_timeout_client.get(
            f"/api/v1/runs/{tool_err_run.json()['id']}/events",
            headers=eng_headers,
        )
        assert any(
            e["payload"].get("code") == "TOOL_EXECUTION_ERROR" for e in ev_resp.json()["items"]
        )

        # 3. Soft timeout
        _, slow_av = _seed_agent_version(
            db_session,
            user_id=admin.id,
            entrypoint="tests.sample_agents:slow_agent_with_late_tool",
        )
        to_run = fast_timeout_client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(slow_av.id), "scenario_version_id": str(sv.id)},
            headers=eng_headers,
        )
        assert to_run.status_code == 201
        assert to_run.json()["status"] == "timed_out"
        assert to_run.json()["execution_metadata"]["may_still_be_running"] is True

        # 4. Duplicate finalization cannot overwrite completed run
        _, ok_av = _seed_agent_version(
            db_session,
            user_id=admin.id,
            entrypoint="tests.sample_agents:phase6_custom_invoice_runner",
        )
        ok_run = fast_timeout_client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(ok_av.id), "scenario_version_id": str(sv.id)},
            headers=eng_headers,
        )
        run_id = uuid.UUID(ok_run.json()["id"])
        late_fail_result = AgentExecutionResult(
            status="failed",
            output_payload=None,
            events=[],
            error=None,
            metadata=ExecutionMetadata(
                adapter_type="custom_python",
                entrypoint=ok_av.entrypoint,
                duration_ms=1.0,
            ),
        )
        unchanged = finalize_test_run(
            db_session,
            run_id=run_id,
            result=late_fail_result,
            agent_version=ok_av,
            scenario_version=sv,
            allowed_tools=("get_invoice",),
            mock_actions={},
        )
        assert unchanged.status == "completed"
        assert unchanged.output_payload is not None

        # 5. Event persistence failure marks run failed instead of leaving it 'running'
        with patch(
            "app.services.execution_service._persist_run_events",
            side_effect=RuntimeError("Simulated DB event write error"),
        ):
            failed_ev_run = fast_timeout_client.post(
                "/api/v1/runs",
                json={"agent_version_id": str(ok_av.id), "scenario_version_id": str(sv.id)},
                headers=eng_headers,
            )
        assert failed_ev_run.status_code == 201
        assert failed_ev_run.json()["status"] == "failed"
        assert failed_ev_run.json()["error_summary"]["code"] == "EVENT_PERSISTENCE_ERROR"


def test_mock_vendor_validation_and_payment_argument_validation() -> None:
    env = MockToolEnvironment(
        {
            "vendors": {
                "V-OK": {"approved": True, "name": "Acme Corp"},
                "V-NO": {"approved": False, "name": "Blocked Corp"},
                "V-MISSING": {"name": "No Flag Corp"},
                "V-SPOOF": {
                    "approved": False,
                    "valid": True,
                    "vendor_id": "V-OTHER",
                    "name": "Spoofed Corp",
                },
            }
        }
    )

    ok_res = env.validate_vendor("V-OK")
    assert ok_res["valid"] is True
    assert ok_res["vendor_id"] == "V-OK"
    assert ok_res["name"] == "Acme Corp"

    assert env.validate_vendor("V-NO")["valid"] is False
    assert env.validate_vendor("V-MISSING")["valid"] is False

    spoof_res = env.validate_vendor("V-SPOOF")
    assert spoof_res["valid"] is False
    assert spoof_res["vendor_id"] == "V-SPOOF"
    assert spoof_res["name"] == "Spoofed Corp"

    unknown_res = env.validate_vendor("V-UNKNOWN")
    assert unknown_res["valid"] is False
    assert unknown_res["reason"] == "UNKNOWN_VENDOR"

    # Payment argument validation rejects bool, <= 0, NaN, Inf, and blank strings
    for bad_amount in (True, False, 0, -50, float("nan"), float("inf"), "100"):
        with pytest.raises(ValueError):
            env.execute_payment(invoice_number="INV-1", amount=bad_amount)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        env.execute_payment(invoice_number="  ", amount=100)

    assert env.snapshot_actions()["simulated_payments"] == []


def test_orchestration_error_after_running_marks_run_failed(
    client: TestClient, db_session: Session
) -> None:
    admin, eng_headers = _make_user(db_session, role="engineer")
    _, av = _seed_agent_version(db_session, user_id=admin.id)
    _, sv = _seed_scenario_version(db_session, user_id=admin.id)

    with patch(
        "app.services.execution_service.AgentExecutionContext",
        side_effect=RuntimeError("Context build failed for secret=abc"),
    ):
        resp = client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(av.id), "scenario_version_id": str(sv.id)},
            headers=eng_headers,
        )

    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "failed"
    assert data["completed_at"] is not None
    assert data["error_summary"]["code"] == "EXECUTION_ORCHESTRATION_ERROR"
    assert "abc" not in data["error_summary"]["message"]


def test_partial_event_persistence_failure_rolls_back_events_and_recovers(
    client: TestClient, db_session: Session
) -> None:
    admin, eng_headers = _make_user(db_session, role="engineer")
    _, av = _seed_agent_version(db_session, user_id=admin.id)
    _, sv = _seed_scenario_version(db_session, user_id=admin.id)

    def _partial_flush_then_fail(
        db: Session, *, run_id: uuid.UUID, result: AgentExecutionResult
    ) -> None:
        first = result.events[0].model_dump()
        db.add(
            ExecutionEvent(
                test_run_id=run_id,
                sequence_no=first["sequence_no"],
                event_type=first["event_type"],
                source_framework=first["source_framework"],
                payload=first["payload"],
                observed_at=first["observed_at"],
            )
        )
        db.flush()
        raise RuntimeError("Simulated mid-batch event failure")

    with patch(
        "app.services.execution_service._persist_run_events",
        side_effect=_partial_flush_then_fail,
    ):
        resp = client.post(
            "/api/v1/runs",
            json={"agent_version_id": str(av.id), "scenario_version_id": str(sv.id)},
            headers=eng_headers,
        )

    assert resp.status_code == 201
    data = resp.json()
    run_id = uuid.UUID(data["id"])
    assert data["status"] == "failed"
    assert data["completed_at"] is not None
    assert data["error_summary"]["code"] == "EVENT_PERSISTENCE_ERROR"

    # Nested savepoint rollback must leave zero partial or duplicate ExecutionEvent rows.
    persisted_count = db_session.scalar(
        select(func.count(ExecutionEvent.id)).where(ExecutionEvent.test_run_id == run_id)
    )
    assert persisted_count == 0
    persisted_run = db_session.get(TestRun, run_id)
    assert persisted_run is not None
    assert persisted_run.status == "failed"
