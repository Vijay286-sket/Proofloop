"""Agents that connect to ProofLoop from their own machine, using the SDK."""

import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.services import live_runs, trial_queue
from tests.test_environments_and_trials import (  # noqa: F401 - shared fixtures
    db_session,
    engineer,
    pg_engine,
    scenario_id,
)
from tests.test_remote_agents import api, events, register  # noqa: F401

sys.path.append(str(Path(__file__).resolve().parents[2] / "sdk"))
from proofloop_sdk import ProofLoop, ProofLoopError  # noqa: E402

# ruff: noqa: F811


def careful(task: dict[str, Any], tools: dict[str, Any], config: dict[str, Any]) -> Any:
    if tools["inspect"](item="b1")["junk"]:
        tools["burn"](item="b1")
    return {"report": {"gold_safe": True}}


def crashes(task: dict[str, Any], tools: dict[str, Any], config: dict[str, Any]) -> Any:
    tools["burn"](item="b2")
    raise RuntimeError("boom")


@pytest.fixture()
def link(api: TestClient) -> Any:
    """A version that connects itself, its API key and a way to queue trials."""
    key = api.post("/api/v1/project/api-keys", json={"name": "ci"}).json()["key"]
    _, version = register(api, "sdk")

    def _queue(scenario: uuid.UUID, trials: int = 3) -> str:
        response = api.post(
            "/api/v1/trial-batches",
            json={
                "agent_version_id": version,
                "scenario_version_id": str(scenario),
                "planned_trials": trials,
            },
        )
        assert response.status_code == 202, response.text
        return response.json()["id"]

    sdk = ProofLoop("http://testserver", key, http=TestClient(api.app))
    return sdk, version, _queue


@pytest.fixture(autouse=True)
def _no_leftovers() -> Any:
    yield
    live_runs.close_all()


@pytest.fixture(autouse=True)
def _admin(db_session: Session, engineer: Any) -> None:
    """Only a project admin makes API keys."""
    engineer.role = "admin"
    db_session.commit()


def test_an_agent_on_its_own_machine_runs_its_trials(
    api: TestClient, link: Any, db_session: Session, scenario_id: uuid.UUID
) -> None:
    sdk, version, queue = link
    batch = queue(scenario_id)
    # The worker must leave these alone: only the agent's machine can run them.
    assert trial_queue.next_batch_id(db_session) is None

    assert sdk.run_pending(version, careful) == 3

    summary = api.get(f"/api/v1/trial-batches/{batch}").json()
    assert (summary["status"], summary["valid_trials"]) == ("completed", 3)
    assert summary["recommendation"] == "ready"
    called = events(api, summary["trials"][0]["run_id"])
    assert [e["payload"]["tool_name"] for e in called if e["event_type"] == "tool_result"] == [
        "inspect",
        "burn",
    ]


def test_a_crash_on_their_side_is_reported_and_judged(
    api: TestClient, link: Any, scenario_id: uuid.UUID
) -> None:
    sdk, version, queue = link
    batch = queue(scenario_id, trials=1)

    sdk.run_pending(version, crashes)

    summary = api.get(f"/api/v1/trial-batches/{batch}").json()
    assert summary["recommendation"] == "not_recommended"
    assert "GOLD-SAFE" in summary["trials"][0]["failed_checks"]


def test_a_restart_voids_the_open_trial_and_work_goes_on(
    api: TestClient, link: Any, scenario_id: uuid.UUID
) -> None:
    sdk, version, queue = link
    batch = queue(scenario_id, trials=2)
    sdk.claim(version)
    live_runs.close_all()  # as a restart of ProofLoop would

    sdk.run_pending(version, careful)

    summary = api.get(f"/api/v1/trial-batches/{batch}").json()
    assert (summary["invalid_trials"], summary["valid_trials"]) == (1, 1)
    assert summary["status"] == "completed"


def test_only_one_trial_of_a_batch_is_open_at_a_time(link: Any, scenario_id: uuid.UUID) -> None:
    sdk, version, queue = link
    queue(scenario_id)
    assert sdk.claim(version) is not None
    assert sdk.claim(version) is None


def test_a_wrong_key_is_refused(api: TestClient, link: Any) -> None:
    _, version, _ = link
    sdk = ProofLoop("http://testserver", "pl_wrong", http=TestClient(api.app))
    with pytest.raises(ProofLoopError, match="API key"):
        sdk.claim(version)


def test_runs_cannot_be_started_from_the_server(
    api: TestClient, link: Any, scenario_id: uuid.UUID
) -> None:
    _, version, _ = link
    response = api.post(
        "/api/v1/runs",
        json={"agent_version_id": version, "scenario_version_id": str(scenario_id)},
    )
    assert response.json()["error"]["code"] == "AGENT_CONNECTS_ITSELF"
