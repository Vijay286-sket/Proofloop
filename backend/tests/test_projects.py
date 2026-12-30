"""Tests that companies cannot see or touch each other's data."""

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.database.project_scope import DEFAULT_PROJECT_ID, SCOPED_MODELS, use_project
from app.models.base import Base
from app.models.user import User
from app.services import trial_service
from tests.test_environments_and_trials import (  # noqa: F401 - shared fixtures
    SETTINGS,
    _agent,
    _trials,
    api,
    engineer,
    scenario_id,
)
from tests.test_release_assessments import db_session, pg_engine  # noqa: F401

# ruff: noqa: F811

Call = Callable[..., Any]


@pytest.fixture()
def call(api: TestClient, db_session: Session) -> Call:
    """Send a request as a user. Forgets loaded rows first, as separate requests would."""

    def _call(user: User, method: str, path: str, project: Any = None, **kw: Any) -> Any:
        token, _ = create_access_token(user_id=user.id, role=user.role, settings=SETTINGS)
        headers = {"Authorization": f"Bearer {token}"}
        if project:
            headers["X-Project-ID"] = str(project)
        use_project(db_session, None)
        db_session.commit()
        for row in list(db_session):
            if isinstance(row, User):
                db_session.refresh(row)  # The tests go on using these.
        db_session.expunge_all()
        return api.request(method, f"/api/v1{path}", headers=headers, **kw)

    return _call


@pytest.fixture()
def make_user(db_session: Session) -> Callable[..., User]:
    """Create users who are in no project."""

    def _make(role: str = "viewer", name: str = "outsider") -> User:
        use_project(db_session, None)
        user = User(email=f"{name}-{uuid.uuid4().hex[:8]}@test.local", full_name="U", role=role)
        db_session.add(user)
        db_session.commit()
        return user

    return _make


@pytest.fixture()
def admin(make_user: Callable[..., User]) -> User:
    return make_user("admin")


@pytest.fixture()
def acme(call: Call, admin: User) -> str:
    response = call(
        admin, "POST", "/projects", json={"slug": f"acme-{uuid.uuid4().hex[:6]}", "name": "Acme"}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture()
def acme_engineer(call: Call, admin: User, acme: str, make_user: Callable[..., User]) -> User:
    user = make_user()
    added = call(
        admin,
        "POST",
        "/project/members",
        project=acme,
        json={"email": user.email, "role": "engineer"},
    )
    assert added.status_code == 201, added.text
    return user


def test_every_table_is_scoped_or_deliberately_shared() -> None:
    shared = {"users"}
    tables = {m.class_.__tablename__ for m in Base.registry.mappers}
    assert {m.__tablename__ for m in SCOPED_MODELS} == tables - shared


def test_no_row_of_another_project_can_be_read(
    db_session: Session, engineer: User, scenario_id: uuid.UUID, acme: str
) -> None:
    use_project(db_session, None)
    batch_id = _trials(db_session, engineer, scenario_id, "reckless").id
    filled = []
    for model in SCOPED_MODELS:
        # An ORM attribute, as the app uses. Raw table columns are not filtered.
        key = getattr(model, inspect(model).primary_key[0].key)
        use_project(db_session, DEFAULT_PROJECT_ID)
        if db_session.scalar(select(func.count(key))):
            filled.append(model.__tablename__)
        use_project(db_session, uuid.UUID(acme))
        rows = db_session.scalar(select(func.count(key)))
        # The new project itself, and the fixture's members, are the only rows it may see.
        assert rows == (1 if model.__tablename__ == "projects" else 0), model.__tablename__
    # Proves that the check above had something to hide.
    assert {"agents", "test_runs", "execution_events", "evaluation_results"} <= set(filled)
    db_session.expunge_all()
    assert db_session.get(trial_service.TrialBatch, batch_id) is None
    use_project(db_session, None)
    assert db_session.get(trial_service.TrialBatch, batch_id) is not None


def test_ids_from_another_project_do_not_work(
    call: Call,
    db_session: Session,
    engineer: User,
    scenario_id: uuid.UUID,
    acme_engineer: User,
) -> None:
    use_project(db_session, None)
    batch = _trials(db_session, engineer, scenario_id, "careful")
    trial = trial_service.get_batch(db_session, batch_id=batch.id).trials[0]
    batch_id, version = batch.id, batch.agent_version_id
    scenario = db_session.get(trial_service.ScenarioVersion, scenario_id).scenario_id
    agent = db_session.get(trial_service.AgentVersion, version).agent_id
    evaluation, assessment = trial.evaluation_id, batch.release_assessment_id

    def outsider(method: str, path: str, **kw: Any) -> Any:
        return call(acme_engineer, method, path, **kw)

    for path in (
        f"/agents/{agent}",
        f"/agents/{agent}/versions",
        f"/scenarios/{scenario}",
        f"/scenarios/{scenario}/versions",
        f"/runs/{trial.run_id}",
        f"/runs/{trial.run_id}/events",
        f"/trial-batches/{batch_id}",
        f"/evaluations/{evaluation}",
        f"/evaluations/{evaluation}/results",
        f"/impacts/runs/{trial.run_id}",
        f"/impacts/evaluations/{evaluation}/summary",
        f"/release-assessments/{assessment}",
    ):
        response = outsider("GET", path)
        empty = response.status_code == 200 and response.json().get("total") == 0
        assert response.status_code == 404 or empty, (path, response.text)
        assert call(engineer, "GET", path).status_code == 200, path

    start = {
        "agent_version_id": str(version),
        "scenario_version_id": str(scenario_id),
        "planned_trials": 1,
    }
    assert outsider("POST", "/trial-batches", json=start).status_code == 404
    assert outsider("PATCH", f"/agents/{agent}", json={"name": "x"}).status_code == 404
    assert outsider("POST", f"/trial-batches/{batch_id}/stop").status_code == 404
    assess = {"agent_version_id": str(version)}
    assert outsider("POST", "/release-assessments", json=assess).status_code == 404
    for path in ("/agents", "/scenarios", "/runs", "/trial-batches", "/evaluations"):
        body = outsider("GET", path).json()
        assert (body if isinstance(body, list) else body["items"]) == [], path


def test_two_projects_can_use_the_same_names(call: Call, admin: User, acme: str) -> None:
    body = {"slug": f"same-{uuid.uuid4().hex[:6]}", "name": "Same", "domain": "x"}
    assert call(admin, "POST", "/agents", project=acme, json=body).status_code == 201
    default = call(admin, "POST", "/agents", project=DEFAULT_PROJECT_ID, json=body)
    assert default.status_code == 201
    assert call(admin, "POST", "/agents", project=acme, json=body).status_code == 409
    assert len(call(admin, "GET", "/agents", project=acme).json()) == 1


def test_strangers_get_nothing(call: Call, make_user: Callable[..., User], acme: str) -> None:
    stranger = make_user("engineer")
    assert call(stranger, "GET", "/projects").json() == []
    assert call(stranger, "GET", "/agents").json()["error"]["code"] == "NO_PROJECT"
    assert call(stranger, "GET", "/agents", project=acme).status_code == 403


def test_role_can_differ_per_project(
    call: Call, admin: User, acme: str, engineer: User, acme_engineer: User
) -> None:
    body = {"slug": f"a-{uuid.uuid4().hex[:6]}", "name": "A", "domain": "x"}
    # The account's own role is viewer. In this project it is engineer.
    assert call(acme_engineer, "POST", "/agents", json=body).status_code == 201
    join = {"email": engineer.email, "role": "viewer"}
    assert call(admin, "POST", "/project/members", project=acme, json=join).status_code == 201
    assert call(engineer, "POST", "/agents", project=acme, json=body).status_code == 403
    roles = {p["id"]: p["role"] for p in call(engineer, "GET", "/projects").json()}
    assert roles == {acme: "viewer", str(DEFAULT_PROJECT_ID): "engineer"}


def test_project_admin_manages_only_their_project(
    call: Call, admin: User, acme: str, make_user: Callable[..., User], acme_engineer: User
) -> None:
    boss, friend = make_user(), make_user()
    invite = {"email": boss.email, "role": "admin"}
    call(admin, "POST", "/project/members", project=acme, json=invite)
    invite = {"email": friend.email, "role": "viewer"}
    assert call(boss, "POST", "/project/members", json=invite).status_code == 201
    assert call(acme_engineer, "POST", "/project/members", json=invite).status_code == 403
    assert len(call(boss, "GET", "/project/members").json()) == 3
    assert call(boss, "DELETE", f"/project/members/{friend.id}").status_code == 204
    assert call(friend, "GET", "/agents").status_code == 403
    # Running a project does not make somebody an operator of ProofLoop.
    assert call(boss, "POST", "/projects", json={"slug": "mine", "name": "M"}).status_code == 403
    patch = {"role": "admin"}
    assert call(boss, "PATCH", f"/admin/users/{boss.id}/role", json=patch).status_code == 403
    other = call(boss, "GET", "/project/members", project=DEFAULT_PROJECT_ID)
    assert other.status_code == 404
    # A project that does not exist looks the same as one that is hidden.
    assert call(boss, "GET", "/agents", project="nonsense").json()["error"] | {
        "request_id": ""
    } == other.json()["error"] | {"request_id": ""}


def test_only_trusted_projects_may_run_code_on_the_server(
    call: Call, admin: User, acme_engineer: User
) -> None:
    agent = call(
        acme_engineer,
        "POST",
        "/agents",
        json={"slug": f"a-{uuid.uuid4().hex[:6]}", "name": "A", "domain": "x"},
    ).json()
    version = {
        "version_label": "v1",
        "adapter_type": "custom_python",
        "entrypoint": "tests.sample_worlds:careful",
    }
    refused = call(acme_engineer, "POST", f"/agents/{agent['id']}/versions", json=version)
    assert refused.json()["error"]["code"] == "LOCAL_CODE_NOT_ALLOWED"
    world = call(
        acme_engineer,
        "POST",
        "/environments",
        json={"slug": f"w-{uuid.uuid4().hex[:6]}", "name": "W"},
    ).json()
    refused = call(
        acme_engineer,
        "POST",
        f"/environments/{world['id']}/versions",
        json={"entrypoint": "tests.sample_worlds:VaultWorld"},
    )
    assert refused.json()["error"]["code"] == "LOCAL_CODE_NOT_ALLOWED"
