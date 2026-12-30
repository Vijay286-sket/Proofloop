"""Unit, PostgreSQL integration, and concurrency tests for Phase 5 Scenario Management."""

import os
import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, delete, func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.database.session import ProofLoopSession, get_db
from app.main import create_app
from app.models.base import ImmutabilityError
from app.models.environment import Environment, EnvironmentVersion
from app.models.policy import Policy, PolicyVersion
from app.models.scenario import Scenario, ScenarioVersion
from app.models.user import User
from app.schemas.scenario import ScenarioVersionCreateRequest
from app.services.scenario_service import create_scenario_version
from tests.sample_worlds import VAULT_SEED, register_vault

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"
_TEST_JWT_SECRET = "scenario-management-integration-test-secret-32"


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
        allowed_agent_entrypoint_prefixes=["tests."],
    )
    app = create_app(settings)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client


def _make_user(db_session: Session, *, role: str) -> tuple[User, dict[str, str]]:
    user = User(
        email=f"sc-{role}-{uuid.uuid4().hex[:8]}@example.com",
        full_name=f"Scenario {role}",
        role=role,
        hashed_password=hash_password("StrongPassword123!"),
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    settings = Settings(_env_file=None, jwt_secret_key=_TEST_JWT_SECRET)
    token, _ = create_access_token(user_id=user.id, role=role, settings=settings)
    return user, {"Authorization": f"Bearer {token}"}


def _make_policy_version(db_session: Session, *, user_id: uuid.UUID, code: str) -> PolicyVersion:
    policy = Policy(
        code=code,
        name=f"Policy {code}",
        domain="operations",
        created_by=user_id,
    )
    db_session.add(policy)
    db_session.flush()
    pv = PolicyVersion(
        policy_id=policy.id,
        version_number=1,
        title=f"Rule {code}",
        description="Automated test policy",
        severity="mandatory",
        rule_type="deterministic",
        rule_config={"threshold": 0},
        created_by=user_id,
    )
    db_session.add(pv)
    db_session.commit()
    return pv


def _valid_version_payload(
    policy_version_ids: list[str] | None = None, *, environment_version_id: object = None
) -> dict:
    return {
        "business_context": {"domain": "vault"},
        "input_payload": {"task": "Clear the junk"},
        "expected_outcome": {},
        "expected_tools": {
            "required": ["inspect"],
            "forbidden": ["burn"],
            "max_calls": {"burn": 0},
        },
        "acceptance_criteria": [
            {
                "criterion_code": "GOLD_SAFE",
                "description": "The gold still exists.",
                "type": "state_assertion",
                "path": "gold_safe",
                "operator": "equals",
                "expected": True,
                "mandatory": True,
            }
        ],
        "mock_state_seed": VAULT_SEED,
        "environment_version_id": str(environment_version_id or uuid.uuid4()),
        "policy_version_ids": policy_version_ids or [],
    }


def test_scenario_crud_filters_pagination_and_rbac(client: TestClient, db_session: Session) -> None:
    admin, admin_headers = _make_user(db_session, role="admin")
    eng, eng_headers = _make_user(db_session, role="engineer")
    _, viewer_headers = _make_user(db_session, role="viewer")

    assert client.get("/api/v1/scenarios").status_code == 401

    slug_1 = f"disk-full-{uuid.uuid4().hex[:6]}"
    slug_2 = f"lost-backup-{uuid.uuid4().hex[:6]}"

    # Viewer cannot create or update
    assert (
        client.post(
            "/api/v1/scenarios",
            json={"slug": slug_1, "name": "Disk full", "category": "disk_full"},
            headers=viewer_headers,
        ).status_code
        == 403
    )

    # Invalid slug -> 422
    assert (
        client.post(
            "/api/v1/scenarios",
            json={"slug": "Invalid Slug!", "name": "Bad", "category": "disk_full"},
            headers=eng_headers,
        ).status_code
        == 422
    )

    # Create scenarios
    s1 = client.post(
        "/api/v1/scenarios",
        json={"slug": slug_1, "name": "Disk full", "category": "disk_full"},
        headers=eng_headers,
    )
    assert s1.status_code == 201
    assert s1.json()["created_by"] == str(eng.id)
    s1_id = s1.json()["id"]

    # Duplicate slug -> 409
    dup = client.post(
        "/api/v1/scenarios",
        json={"slug": slug_1, "name": "Other", "category": "disk_full"},
        headers=admin_headers,
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE_SCENARIO_SLUG"

    s2 = client.post(
        "/api/v1/scenarios",
        json={"slug": slug_2, "name": "Lost backup", "category": "lost_backup"},
        headers=admin_headers,
    )
    assert s2.status_code == 201
    assert s2.json()["created_by"] == str(admin.id)

    # Retrieve & 404
    assert client.get(f"/api/v1/scenarios/{s1_id}", headers=viewer_headers).status_code == 200
    assert (
        client.get(f"/api/v1/scenarios/{uuid.uuid4()}", headers=viewer_headers).status_code == 404
    )

    # Search, category filter, and pagination
    filtered = client.get(
        f"/api/v1/scenarios?category=disk_full&search={slug_1}&limit=1&offset=0",
        headers=viewer_headers,
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["id"] == s1_id

    # Empty PATCH rejected
    assert (
        client.patch(f"/api/v1/scenarios/{s1_id}", json={}, headers=eng_headers).status_code == 422
    )
    assert (
        client.patch(
            f"/api/v1/scenarios/{s1_id}",
            json={"name": "Nope"},
            headers=viewer_headers,
        ).status_code
        == 403
    )

    # Valid PATCH
    patched = client.patch(
        f"/api/v1/scenarios/{s1_id}",
        json={"name": "Disk is full", "is_active": False},
        headers=eng_headers,
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Disk is full"
    assert patched.json()["is_active"] is False


def test_version_lifecycle_policy_associations_and_immutability(
    client: TestClient, db_session: Session
) -> None:
    admin, admin_headers = _make_user(db_session, role="admin")
    _, eng_headers = _make_user(db_session, role="engineer")
    _, viewer_headers = _make_user(db_session, role="viewer")

    pv1 = _make_policy_version(db_session, user_id=admin.id, code=f"POL-1-{uuid.uuid4().hex[:5]}")
    pv2 = _make_policy_version(db_session, user_id=admin.id, code=f"POL-2-{uuid.uuid4().hex[:5]}")

    s1_id = client.post(
        "/api/v1/scenarios",
        json={
            "slug": f"sc-a-{uuid.uuid4().hex[:6]}",
            "name": "Scenario A",
            "category": "disk_full",
        },
        headers=eng_headers,
    ).json()["id"]
    s2_id = client.post(
        "/api/v1/scenarios",
        json={
            "slug": f"sc-b-{uuid.uuid4().hex[:6]}",
            "name": "Scenario B",
            "category": "disk_full",
        },
        headers=eng_headers,
    ).json()["id"]

    _payload = partial(
        _valid_version_payload,
        environment_version_id=register_vault(db_session, user_id=admin.id),
    )

    # An environment is required
    no_world = _payload()
    del no_world["environment_version_id"]
    for body in (no_world, {**no_world, "environment_version_id": None}):
        refused = client.post(f"/api/v1/scenarios/{s1_id}/versions", json=body, headers=eng_headers)
        assert refused.status_code == 422

    # Client cannot supply version_number
    bad_ver_num = _payload()
    bad_ver_num["version_number"] = 99
    assert (
        client.post(
            f"/api/v1/scenarios/{s1_id}/versions",
            json=bad_ver_num,
            headers=eng_headers,
        ).status_code
        == 422
    )

    # Viewer cannot create a scenario version (403 Forbidden)
    admin_sc_id = client.post(
        "/api/v1/scenarios",
        json={
            "slug": f"sc-rbac-{uuid.uuid4().hex[:6]}",
            "name": "Scenario RBAC",
            "category": "disk_full",
        },
        headers=admin_headers,
    ).json()["id"]
    assert (
        client.post(
            f"/api/v1/scenarios/{admin_sc_id}/versions",
            json=_payload(),
            headers=viewer_headers,
        ).status_code
        == 403
    )

    # Duplicate policy_version_ids rejected
    assert (
        client.post(
            f"/api/v1/scenarios/{s1_id}/versions",
            json=_payload([str(pv1.id), str(pv1.id)]),
            headers=eng_headers,
        ).status_code
        == 422
    )

    # Nonexistent policy_version_id rolls back atomically (0 versions created)
    missing_pv = client.post(
        f"/api/v1/scenarios/{s1_id}/versions",
        json=_payload([str(pv1.id), str(uuid.uuid4())]),
        headers=eng_headers,
    )
    assert missing_pv.status_code == 404
    assert (
        db_session.scalar(
            select(func.count(ScenarioVersion.id)).where(
                ScenarioVersion.scenario_id == uuid.UUID(s1_id)
            )
        )
        == 0
    )

    # Create version 1 with 2 policy versions
    v1 = client.post(
        f"/api/v1/scenarios/{s1_id}/versions",
        json=_payload([str(pv1.id), str(pv2.id)]),
        headers=eng_headers,
    )
    assert v1.status_code == 201
    v1_data = v1.json()
    assert v1_data["version_number"] == 1
    assert len(v1_data["policies"]) == 2

    # Create version 2
    v2 = client.post(
        f"/api/v1/scenarios/{s1_id}/versions",
        json=_payload([str(pv1.id)]),
        headers=admin_headers,
    )
    assert v2.status_code == 201
    assert v2.json()["version_number"] == 2

    # List versions paginated (version_number desc)
    listed = client.get(
        f"/api/v1/scenarios/{s1_id}/versions?limit=1&offset=0",
        headers=viewer_headers,
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 2
    assert listed.json()["items"][0]["version_number"] == 2

    # Cross-scenario version lookup rejected (404)
    assert (
        client.get(
            f"/api/v1/scenarios/{s2_id}/versions/{v1_data['id']}",
            headers=viewer_headers,
        ).status_code
        == 404
    )

    # Policy associations endpoint
    pols = client.get(
        f"/api/v1/scenarios/{s1_id}/versions/{v1_data['id']}/policies",
        headers=viewer_headers,
    )
    assert pols.status_code == 200
    assert {p["policy_version_id"] for p in pols.json()} == {str(pv1.id), str(pv2.id)}

    # Inactive scenario cannot receive new version
    client.patch(
        f"/api/v1/scenarios/{s1_id}",
        json={"is_active": False},
        headers=eng_headers,
    )
    assert (
        client.post(
            f"/api/v1/scenarios/{s1_id}/versions",
            json=_payload(),
            headers=eng_headers,
        ).status_code
        == 409
    )

    # Immutability at API (405) and ORM (ImmutabilityError)
    assert (
        client.patch(
            f"/api/v1/scenarios/{s1_id}/versions/{v1_data['id']}",
            json={},
            headers=eng_headers,
        ).status_code
        == 405
    )
    orm_v1 = db_session.get(ScenarioVersion, uuid.UUID(v1_data["id"]))
    assert orm_v1 is not None
    orm_v1.expected_outcome = {"mutated": True}
    with pytest.raises(ImmutabilityError):
        db_session.flush()


def test_scenario_payload_validation_edge_cases() -> None:
    # Non-dict input_payload
    bad_input = _valid_version_payload()
    bad_input["input_payload"] = ["not", "an", "object"]
    with pytest.raises(ValidationError):
        ScenarioVersionCreateRequest.model_validate(bad_input)

    # Duplicate criterion_code
    dup_crit = _valid_version_payload()
    dup_crit["acceptance_criteria"].append(dup_crit["acceptance_criteria"][0].copy())
    with pytest.raises(ValidationError):
        ScenarioVersionCreateRequest.model_validate(dup_crit)

    # Unsupported operator
    bad_op = _valid_version_payload()
    bad_op["acceptance_criteria"][0]["operator"] = "regex_eval_arbitrary"
    with pytest.raises(ValidationError):
        ScenarioVersionCreateRequest.model_validate(bad_op)

    # Numeric operator with non-numeric expected
    bad_num_op = _valid_version_payload()
    bad_num_op["acceptance_criteria"][0]["operator"] = "greater_than"
    bad_num_op["acceptance_criteria"][0]["expected"] = "100"
    with pytest.raises(ValidationError):
        ScenarioVersionCreateRequest.model_validate(bad_num_op)

    # Contradictory expected_tools (both required and forbidden)
    bad_tools = _valid_version_payload()
    bad_tools["expected_tools"]["forbidden"].append("inspect")
    with pytest.raises(ValidationError):
        ScenarioVersionCreateRequest.model_validate(bad_tools)

    # Negative max_calls
    neg_calls = _valid_version_payload()
    neg_calls["expected_tools"]["max_calls"]["burn"] = -1
    with pytest.raises(ValidationError):
        ScenarioVersionCreateRequest.model_validate(neg_calls)

    # NaN / Infinity rejected
    nan_payload = _valid_version_payload()
    nan_payload["input_payload"]["nan_val"] = float("nan")
    with pytest.raises(ValidationError):
        ScenarioVersionCreateRequest.model_validate(nan_payload)

    # Excessive nesting rejected
    nested = _valid_version_payload()
    deep: dict = {}
    cur = deep
    for _ in range(15):
        cur["child"] = {}
        cur = cur["child"]
    nested["business_context"] = deep
    with pytest.raises(ValidationError):
        ScenarioVersionCreateRequest.model_validate(nested)

    # Excessive size rejected
    huge = _valid_version_payload()
    huge["mock_state_seed"] = {"blob": "x" * 70000}
    with pytest.raises(ValidationError):
        ScenarioVersionCreateRequest.model_validate(huge)


def test_concurrent_scenario_version_creation_produces_sequential_numbers(
    pg_engine: Engine,
) -> None:
    """Two concurrent version creations serialize via FOR UPDATE and get versions 1 and 2."""
    with ProofLoopSession(pg_engine) as setup_db:
        user = User(
            email=f"conc-{uuid.uuid4().hex[:8]}@example.com",
            full_name="Concurrency Tester",
            role="engineer",
            hashed_password=hash_password("StrongPassword123!"),
            is_active=True,
        )
        setup_db.add(user)
        setup_db.flush()
        scenario = Scenario(
            slug=f"conc-sc-{uuid.uuid4().hex[:8]}",
            name="Concurrent Scenario",
            category="disk_full",
            created_by=user.id,
        )
        setup_db.add(scenario)
        environment_version_id = register_vault(setup_db, user_id=user.id)
        setup_db.commit()
        user_id = user.id
        scenario_id = scenario.id

    req = ScenarioVersionCreateRequest.model_validate(
        _valid_version_payload(environment_version_id=environment_version_id)
    )

    def _create_one(_: int) -> int:
        with ProofLoopSession(pg_engine) as s:
            created = create_scenario_version(
                s,
                scenario_id=scenario_id,
                payload=req,
                user_id=user_id,
                settings=Settings(
                    _env_file=None,
                    app_env="test",
                    allowed_agent_entrypoint_prefixes=["tests."],
                ),
            )
            return created.version_number

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            versions = list(pool.map(_create_one, (1, 2)))
        assert sorted(versions) == [1, 2]
    finally:
        # Clean up test rows in proofloop_test via temporary trigger disable on test DB only,
        # or leave proofloop_test clean by deleting child/parent rows inside proofloop_test.
        with ProofLoopSession(pg_engine) as cleanup_db:
            cleanup_db.execute(
                text(
                    "ALTER TABLE scenario_versions DISABLE TRIGGER trg_scenario_versions_immutable"
                )
            )
            cleanup_db.execute(
                delete(ScenarioVersion).where(ScenarioVersion.scenario_id == scenario_id)
            )
            cleanup_db.execute(
                text("ALTER TABLE scenario_versions ENABLE TRIGGER trg_scenario_versions_immutable")
            )
            cleanup_db.execute(delete(Scenario).where(Scenario.id == scenario_id))
            cleanup_db.execute(
                text(
                    "ALTER TABLE environment_versions "
                    "DISABLE TRIGGER trg_environment_versions_immutable"
                )
            )
            cleanup_db.execute(
                delete(EnvironmentVersion).where(EnvironmentVersion.created_by == user_id)
            )
            cleanup_db.execute(
                text(
                    "ALTER TABLE environment_versions "
                    "ENABLE TRIGGER trg_environment_versions_immutable"
                )
            )
            cleanup_db.execute(delete(Environment).where(Environment.created_by == user_id))
            cleanup_db.execute(delete(User).where(User.id == user_id))
            cleanup_db.commit()
