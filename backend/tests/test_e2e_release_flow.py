"""The whole journey over HTTP: run, evaluate, impact, release advice, and version comparison."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.user import User
from tests.test_environments_and_trials import (  # noqa: F401 - shared fixtures
    _agent,
    api,
    db_session,
    engineer,
    pg_engine,
    scenario_id,
)


def _assess(api: TestClient, agent_version: uuid.UUID, scenario: uuid.UUID) -> dict:  # noqa: F811
    """Take one agent version from a single run to a release recommendation."""
    run = api.post(
        "/api/v1/runs",
        json={"agent_version_id": str(agent_version), "scenario_version_id": str(scenario)},
    )
    assert run.status_code == 201, run.text
    evaluation = api.post("/api/v1/evaluations", json={"test_run_id": run.json()["id"]})
    assert evaluation.status_code == 201, evaluation.text
    impacts = f"/api/v1/impacts/evaluations/{evaluation.json()['id']}"
    calculated = api.post(f"{impacts}/calculate")
    assert calculated.status_code == 201, calculated.text
    # Nobody configured a money formula, so none may appear.
    assert {i["formula_id"] for i in calculated.json()["items"]} == {"COMP-POLICY-VIOLATION"}
    assert api.post(f"{impacts}/summary/rebuild").status_code == 200
    release = api.post(
        "/api/v1/release-assessments",
        json={
            "agent_version_id": str(agent_version),
            "required_scenario_version_ids": [str(scenario)],
        },
    )
    assert release.status_code == 201, release.text
    return {"evaluation": evaluation.json()["status"], **release.json()}


def test_a_worse_agent_loses_its_recommendation(
    api: TestClient,  # noqa: F811
    db_session: Session,  # noqa: F811
    engineer: User,  # noqa: F811
    scenario_id: uuid.UUID,  # noqa: F811
) -> None:
    good = _assess(api, _agent(db_session, engineer, "careful"), scenario_id)
    bad = _assess(api, _agent(db_session, engineer, "reckless"), scenario_id)

    assert (good["evaluation"], good["status"]) == ("passed", "ready")
    assert (bad["evaluation"], bad["status"]) == ("failed", "not_recommended")

    compared = api.get(
        f"/api/v1/release-assessments/compare?left_id={good['id']}&right_id={bad['id']}"
    )
    assert compared.status_code == 200
    assert compared.json()["status_changed"] is True
    assert compared.json()["left_status"] == "ready"
    assert compared.json()["right_status"] == "not_recommended"
    assert compared.json()["blockers_added"]
