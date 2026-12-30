"""Tests for queued trials: requesting, running, resuming and stopping them."""

import uuid
from contextlib import nullcontext
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.cli import worker
from app.core.exceptions import AppError
from app.core.security import create_access_token
from app.models.evaluation import Evaluation
from app.models.execution import TestRun
from app.models.trial import TrialBatch
from app.models.user import User
from app.services import trial_queue, trial_service
from tests.test_environments_and_trials import (  # noqa: F401 - shared fixtures
    SETTINGS,
    _agent,
    api,
    engineer,
    scenario_id,
)
from tests.test_release_assessments import db_session, pg_engine  # noqa: F401

# ruff: noqa: F811


@pytest.fixture()
def request_trials(
    api: TestClient, db_session: Session, engineer: User, scenario_id: uuid.UUID
) -> Any:
    def _request(agent: str = "careful", trials: int = 3) -> uuid.UUID:
        response = api.post(
            "/api/v1/trial-batches",
            json={
                "agent_version_id": str(_agent(db_session, engineer, agent)),
                "scenario_version_id": str(scenario_id),
                "planned_trials": trials,
            },
        )
        assert response.status_code == 202, response.text
        assert response.json()["status"] == "queued"
        assert response.json()["recommendation"] is None
        return uuid.UUID(response.json()["id"])

    return _request


def _run(db: Session, batch_id: uuid.UUID, **kw: Any) -> TrialBatch:
    return trial_service.run_batch(db, batch_id=batch_id, settings=SETTINGS, **kw)


def test_requested_trials_wait_until_a_worker_runs_them(
    request_trials: Any, db_session: Session
) -> None:
    batch_id = request_trials()
    assert trial_service.get_batch(db_session, batch_id=batch_id).trials == []
    assert trial_queue.next_batch_id(db_session) == batch_id

    _run(db_session, batch_id)
    summary = trial_service.get_batch(db_session, batch_id=batch_id)

    assert (summary.status, summary.valid_trials) == ("completed", 3)
    assert summary.recommendation == "ready"
    assert trial_queue.next_batch_id(db_session) is None


@pytest.mark.parametrize("trials", [0, 101])
def test_trial_count_is_limited(api: TestClient, trials: int) -> None:
    body = {
        "agent_version_id": str(uuid.uuid4()),
        "scenario_version_id": str(uuid.uuid4()),
        "planned_trials": trials,
    }
    assert api.post("/api/v1/trial-batches", json=body).status_code == 422


def test_unknown_or_inactive_agent_is_refused_at_once(
    api: TestClient, db_session: Session, engineer: User, scenario_id: uuid.UUID
) -> None:
    body = {
        "agent_version_id": str(uuid.uuid4()),
        "scenario_version_id": str(scenario_id),
        "planned_trials": 1,
    }
    assert api.post("/api/v1/trial-batches", json=body).status_code == 404

    version_id = _agent(db_session, engineer, "careful")
    agent_id = db_session.scalar(
        select(trial_service.AgentVersion.agent_id).where(
            trial_service.AgentVersion.id == version_id
        )
    )
    api.patch(f"/api/v1/agents/{agent_id}", json={"is_active": False})
    body["agent_version_id"] = str(version_id)
    refused = api.post("/api/v1/trial-batches", json=body)
    assert refused.json()["error"]["code"] == "AGENT_INACTIVE"


def test_only_engineers_and_admins_can_start_or_stop(
    api: TestClient, request_trials: Any, db_session: Session
) -> None:
    batch_id = request_trials()
    viewer = User(
        email=f"v-{uuid.uuid4().hex[:8]}@proofloop.local", full_name="Viewer", role="viewer"
    )
    db_session.add(viewer)
    db_session.commit()
    token, _ = create_access_token(user_id=viewer.id, role="viewer", settings=SETTINGS)
    headers = {"Authorization": f"Bearer {token}"}

    assert api.post("/api/v1/trial-batches", json={}, headers=headers).status_code == 403
    stop = api.post(f"/api/v1/trial-batches/{batch_id}/stop", headers=headers)
    assert stop.status_code == 403


def test_waiting_batch_stops_at_once(
    api: TestClient, request_trials: Any, db_session: Session
) -> None:
    batch_id = request_trials()
    stopped = api.post(f"/api/v1/trial-batches/{batch_id}/stop")

    assert stopped.json()["status"] == "stopped"
    assert trial_queue.next_batch_id(db_session) is None
    assert _run(db_session, batch_id).runs == []
    assert api.post(f"/api/v1/trial-batches/{batch_id}/stop").status_code == 409


def test_running_batch_stops_after_the_current_trial(
    api: TestClient, request_trials: Any, db_session: Session
) -> None:
    batch_id = request_trials(trials=5)

    def stop(run: TestRun) -> None:
        api.post(f"/api/v1/trial-batches/{batch_id}/stop")

    _run(db_session, batch_id, on_trial=stop)
    summary = trial_service.get_batch(db_session, batch_id=batch_id)

    assert (summary.status, len(summary.trials)) == ("stopped", 1)
    assert summary.recommendation == "insufficient_evidence"
    assert "request" in summary.stop_reason


def test_new_worker_resumes_where_a_dead_one_left_off(
    request_trials: Any, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch_id = request_trials(trials=4)

    class WorkerDied(BaseException):
        pass

    def die_before_judging_trial_2(db: Session, *, test_run_id: uuid.UUID, **kwargs: Any) -> Any:
        if db.get(TestRun, test_run_id).trial_number == 2:
            raise WorkerDied
        return create(db, test_run_id=test_run_id, **kwargs)

    create = trial_service.evaluation_service.create_evaluation
    with monkeypatch.context() as patch:
        patch.setattr(
            trial_service.evaluation_service, "create_evaluation", die_before_judging_trial_2
        )
        with pytest.raises(WorkerDied):
            _run(db_session, batch_id)
    db_session.rollback()
    batch = db_session.get(TrialBatch, batch_id)
    # The dead worker had also begun trial 3.
    db_session.add(
        TestRun(
            agent_version_id=batch.agent_version_id,
            scenario_version_id=batch.scenario_version_id,
            status="running",
            batch_id=batch_id,
            trial_number=3,
        )
    )
    db_session.commit()

    assert trial_queue.next_batch_id(db_session) == batch_id
    _run(db_session, batch_id)
    summary = trial_service.get_batch(db_session, batch_id=batch_id)

    assert [t.trial_number for t in summary.trials] == [1, 2, 3, 4]
    assert [t.passed for t in summary.trials] == [True, True, None, True]
    assert "worker" in summary.trials[2].invalid_reason.lower()
    assert summary.status == "completed"
    assert summary.recommendation == "insufficient_evidence"
    evaluated = db_session.scalar(
        select(func.count(Evaluation.id)).where(
            Evaluation.test_run_id.in_([t.run_id for t in summary.trials])
        )
    )
    assert evaluated == 3


def test_two_workers_never_share_a_batch(request_trials: Any, db_session: Session) -> None:
    batch_id = request_trials()
    with trial_queue.batch_lock(db_session, batch_id) as mine:
        assert mine
        assert trial_queue.next_batch_id(db_session) is None
        with pytest.raises(AppError) as caught:
            _run(db_session, batch_id)
    assert caught.value.code == "TRIAL_BATCH_BUSY"
    assert trial_queue.next_batch_id(db_session) == batch_id


def test_batch_that_cannot_run_ends_with_the_reason(
    request_trials: Any, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    batch_id = request_trials()

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AppError(code="ENVIRONMENT_CHANGED", message="The environment's code changed.")

    monkeypatch.setattr(trial_service, "execute_test_run", refuse)
    _run(db_session, batch_id)
    summary = trial_service.get_batch(db_session, batch_id=batch_id)

    assert (summary.status, summary.stop_reason) == ("stopped", "The environment's code changed.")
    assert trial_queue.next_batch_id(db_session) is None


def test_crashed_batch_is_closed_and_failures_still_count(
    request_trials: Any, db_session: Session
) -> None:
    batch_id = request_trials("reckless", trials=3)

    class Crash(BaseException):
        pass

    def crash(run: TestRun) -> None:
        raise Crash

    with pytest.raises(Crash):
        _run(db_session, batch_id, on_trial=crash)
    trial_service.close_crashed_batch(db_session, batch_id=batch_id)
    summary = trial_service.get_batch(db_session, batch_id=batch_id)

    assert (summary.status, summary.failed_trials) == ("stopped", 1)
    assert summary.recommendation == "not_recommended"
    assert "crashed" in summary.stop_reason


def test_page_can_tell_whether_a_worker_is_on(
    api: TestClient, db_session: Session, request_trials: Any
) -> None:
    assert api.get("/api/v1/trial-batches").json()["worker_online"] is False
    with trial_queue.worker_presence(db_session.get_bind().engine):
        assert api.get("/api/v1/trial-batches").json()["worker_online"] is True
    assert api.get("/api/v1/trial-batches").json()["worker_online"] is False


@pytest.fixture()
def worker_db(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> Session:
    monkeypatch.setattr(worker, "get_settings", lambda: SETTINGS)
    monkeypatch.setattr(worker, "create_db_engine", lambda _: db_session.get_bind().engine)
    monkeypatch.setattr(worker, "create_session_factory", lambda _: lambda: nullcontext(db_session))
    return db_session


def test_worker_process_runs_one_batch(request_trials: Any, worker_db: Session) -> None:
    batch_id = request_trials()
    assert worker.run_one(batch_id) == 0
    assert trial_service.get_batch(worker_db, batch_id=batch_id).recommendation == "ready"


def test_worker_hands_the_oldest_batch_to_a_process(
    request_trials: Any, db_session: Session
) -> None:
    batch_id = request_trials()
    started: list[uuid.UUID] = []

    def start(batch: uuid.UUID) -> int:
        started.append(batch)
        _run(db_session, batch)
        return 0

    sessions = lambda: nullcontext(db_session)  # noqa: E731
    assert worker.work_once(sessions, start) is True
    assert worker.work_once(sessions, start) is False
    assert started == [batch_id]


def test_worker_closes_a_batch_whose_process_crashed(
    request_trials: Any, db_session: Session
) -> None:
    batch_id = request_trials()
    worker.work_once(lambda: nullcontext(db_session), lambda _: 1)
    summary = trial_service.get_batch(db_session, batch_id=batch_id)
    assert summary.status == "stopped"
    assert "crashed" in summary.stop_reason


def test_worker_survives_a_database_outage(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    class EndTestError(Exception):
        pass

    looks: list[str] = []

    def look(*args: Any) -> bool:
        looks.append("look")
        if len(looks) == 1:
            raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))
        raise EndTestError

    monkeypatch.setattr(worker, "work_once", look)
    monkeypatch.setattr(worker.time, "sleep", lambda _: None)
    with pytest.raises(EndTestError):
        worker.serve(db_session.get_bind().engine)
    assert len(looks) == 2
