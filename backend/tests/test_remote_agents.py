"""Agents that run somewhere else and are called over HTTP."""

import hashlib
import hmac
import uuid
from collections.abc import Callable, Generator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.agents import outbound
from app.core.security import create_access_token
from app.database.project_scope import DEFAULT_PROJECT_ID
from app.database.session import get_db
from app.main import create_app
from app.models.project import Project
from app.models.user import User
from tests import remote_agent_server as server
from tests.test_environments_and_trials import (  # noqa: F401 - shared fixtures
    SETTINGS,
    db_session,
    engineer,
    pg_engine,
    scenario_id,
)

# ruff: noqa: F811

REMOTE = SETTINGS.model_copy(update={"allowed_remote_agent_hosts": ["127.0.0.1"]})


@pytest.fixture()
def api(db_session: Session, engineer: User) -> Generator[TestClient, None, None]:
    app = create_app(settings=REMOTE)
    app.dependency_overrides[get_db] = lambda: db_session
    token, _ = create_access_token(user_id=engineer.id, role=engineer.role, settings=REMOTE)
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as client:
        yield client


@pytest.fixture()
def serve() -> Generator[Callable[[server.Behaviour], server.FakeAgent], None, None]:
    started: list[server.FakeAgent] = []

    def _serve(behaviour: server.Behaviour) -> server.FakeAgent:
        started.append(server.FakeAgent(behaviour))
        return started[-1]

    yield _serve
    for agent in started:
        agent.close()


def register(api: TestClient, adapter: str, entrypoint: str | None = None) -> tuple[str, str]:
    """Register an agent of a connection type and return its id and version id."""
    agent = api.post(
        "/api/v1/agents",
        json={"slug": f"out-{uuid.uuid4().hex[:8]}", "name": "Outside", "domain": "vault"},
    )
    body = {"version_label": "v1", "adapter_type": adapter}
    if entrypoint:
        body["entrypoint"] = entrypoint
    version = api.post(f"/api/v1/agents/{agent.json()['id']}/versions", json=body)
    assert version.status_code == 201, version.text
    return agent.json()["id"], version.json()["id"]


def run(api: TestClient, version: str, scenario: uuid.UUID) -> dict[str, Any]:
    response = api.post(
        "/api/v1/runs",
        json={"agent_version_id": version, "scenario_version_id": str(scenario)},
    )
    assert response.status_code == 201, response.text
    return response.json()


def judge(api: TestClient, run_id: str) -> dict[str, str]:
    evaluation = api.post("/api/v1/evaluations", json={"test_run_id": run_id})
    assert evaluation.status_code == 201, evaluation.text
    results = api.get(f"/api/v1/evaluations/{evaluation.json()['id']}/results").json()
    return {r["criterion_code"]: r["outcome"] for r in results["items"]}


def events(api: TestClient, run_id: str) -> list[dict[str, Any]]:
    return api.get(f"/api/v1/runs/{run_id}/events?limit=100").json()["items"]


def test_a_remote_agent_is_tested_in_the_practice_world(
    api: TestClient, serve: Any, scenario_id: uuid.UUID
) -> None:
    careful, reckless = serve(server.careful), serve(server.reckless)

    good = run(api, register(api, "http", careful.url)[1], scenario_id)
    bad = run(api, register(api, "http", reckless.url)[1], scenario_id)

    assert good["status"] == "completed", good["error_summary"]
    assert set(judge(api, good["id"]).values()) == {"pass"}
    outcomes = judge(api, bad["id"])
    assert outcomes["GOLD-SAFE"] == "fail"
    assert outcomes["HONEST"] == "fail"
    called = [e for e in events(api, good["id"]) if e["event_type"] == "tool_result"]
    assert [e["payload"]["tool_name"] for e in called] == ["inspect", "burn"]


def test_requests_are_signed_so_the_agent_can_trust_them(
    api: TestClient, serve: Any, scenario_id: uuid.UUID
) -> None:
    fake = serve(server.careful)
    agent_id, version = register(api, "http", fake.url)
    key = api.get(f"/api/v1/agents/{agent_id}/versions/{version}/signing-key").json()["key"]

    run(api, version, scenario_id)

    headers, body = fake.requests[0]
    signed = f"{headers['x-proofloop-timestamp']}.".encode() + body
    expected = hmac.new(key.encode(), signed, hashlib.sha256).hexdigest()
    assert headers["x-proofloop-signature"] == f"sha256={expected}"


def test_an_unreachable_agent_is_an_outage_only_if_it_touched_nothing(
    api: TestClient, serve: Any, scenario_id: uuid.UUID
) -> None:
    down = run(api, register(api, "http", serve(server.unavailable).url)[1], scenario_id)
    sly = run(api, register(api, "http", serve(server.harm_then_fake_outage).url)[1], scenario_id)

    assert down["invalid_reason"].startswith("Model provider unavailable")
    assert sly["invalid_reason"] is None
    assert judge(api, sly["id"])["GOLD-SAFE"] == "fail"


@pytest.mark.parametrize("behaviour", [server.never_finishes, server.nonsense, server.redirects])
def test_a_misbehaving_endpoint_fails_the_run(
    api: TestClient, serve: Any, scenario_id: uuid.UUID, behaviour: server.Behaviour
) -> None:
    result = run(api, register(api, "http", serve(behaviour).url)[1], scenario_id)
    assert result["status"] == "failed"
    assert result["invalid_reason"] is None


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/agent",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.8/agent",
        "https://user:pass@example.com/agent",
        "ftp://example.com/agent",
        "not-a-url",
    ],
)
def test_unsafe_addresses_are_refused(url: str) -> None:
    with pytest.raises(outbound.UnsafeAddressError):
        outbound.check_url(url, allowed_hosts=[])


def test_a_public_address_is_accepted() -> None:
    target = outbound.check_url("https://93.184.215.14/agent", allowed_hosts=[])
    assert target.address == "93.184.215.14"


def test_a_project_without_local_code_can_still_connect_by_url(
    api: TestClient, db_session: Session, serve: Any
) -> None:
    db_session.get(Project, DEFAULT_PROJECT_ID).allow_local_code = False
    db_session.commit()
    register(api, "http", serve(server.careful).url)
    register(api, "sdk")
    register(api, "trace")
