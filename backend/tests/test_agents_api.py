"""PostgreSQL integration tests for Phase 4 Agent Registry API and RBAC."""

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
from app.models.base import ImmutabilityError
from app.models.user import User

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"
_TEST_JWT_SECRET = "agent-registry-integration-test-secret-32-chars"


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
        allowed_agent_entrypoint_prefixes=["tests.sample_agents"],
    )
    app = create_app(settings)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client


def _auth_headers(db_session: Session, *, role: str) -> dict[str, str]:
    user = User(
        email=f"u-{role}-{uuid.uuid4().hex[:8]}@example.com",
        full_name=f"Test {role}",
        role=role,
        hashed_password=hash_password("StrongPassword123!"),
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    settings = Settings(_env_file=None, jwt_secret_key=_TEST_JWT_SECRET)
    token, _ = create_access_token(user_id=user.id, role=role, settings=settings)
    return {"Authorization": f"Bearer {token}"}


def test_agent_crud_duplicate_slug_and_rbac(client: TestClient, db_session: Session) -> None:
    eng_headers = _auth_headers(db_session, role="engineer")
    viewer_headers = _auth_headers(db_session, role="viewer")
    stakeholder_headers = _auth_headers(db_session, role="stakeholder")

    # Unauthenticated rejected
    assert client.get("/api/v1/agents").status_code == 401

    slug = f"invoice-agent-{uuid.uuid4().hex[:6]}"
    # Viewer & stakeholder cannot create agents
    assert (
        client.post(
            "/api/v1/agents",
            json={"slug": slug, "name": "Invoice Agent", "domain": "invoice_processing"},
            headers=viewer_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/agents",
            json={"slug": slug, "name": "Invoice Agent", "domain": "invoice_processing"},
            headers=stakeholder_headers,
        ).status_code
        == 403
    )

    # Engineer creates agent
    created = client.post(
        "/api/v1/agents",
        json={
            "slug": slug,
            "name": "Invoice Agent",
            "domain": "invoice_processing",
            "description": "Simulated invoice approval agent",
        },
        headers=eng_headers,
    )
    assert created.status_code == 201
    agent_id = created.json()["id"]

    # Duplicate slug -> 409
    dup = client.post(
        "/api/v1/agents",
        json={"slug": slug, "name": "Dup", "domain": "invoice_processing"},
        headers=eng_headers,
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE_AGENT_SLUG"

    # Viewer and stakeholder can read
    assert client.get(f"/api/v1/agents/{agent_id}", headers=viewer_headers).status_code == 200
    assert len(client.get("/api/v1/agents", headers=stakeholder_headers).json()) >= 1

    # Engineer updates mutable metadata; slug cannot be modified
    patched = client.patch(
        f"/api/v1/agents/{agent_id}",
        json={"name": "Invoice Agent v2", "is_active": False},
        headers=eng_headers,
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Invoice Agent v2"
    assert patched.json()["is_active"] is False


def test_agent_version_creation_provenance_scoping_and_immutability(
    client: TestClient, db_session: Session
) -> None:
    eng_headers = _auth_headers(db_session, role="engineer")
    viewer_headers = _auth_headers(db_session, role="viewer")

    a1 = client.post(
        "/api/v1/agents",
        json={
            "slug": f"agent-a-{uuid.uuid4().hex[:6]}",
            "name": "Agent A",
            "domain": "invoice_processing",
        },
        headers=eng_headers,
    ).json()
    a2 = client.post(
        "/api/v1/agents",
        json={
            "slug": f"agent-b-{uuid.uuid4().hex[:6]}",
            "name": "Agent B",
            "domain": "invoice_processing",
        },
        headers=eng_headers,
    ).json()

    # Invalid adapter type ('langchain') rejected
    bad_adapter = client.post(
        f"/api/v1/agents/{a1['id']}/versions",
        json={
            "version_label": "v1.0.0",
            "adapter_type": "langchain",
            "entrypoint": "tests.sample_agents:custom_invoice_agent",
        },
        headers=eng_headers,
    )
    assert bad_adapter.status_code == 422

    # Unapproved entrypoint rejected
    bad_entry = client.post(
        f"/api/v1/agents/{a1['id']}/versions",
        json={
            "version_label": "v1.0.0",
            "adapter_type": "custom_python",
            "entrypoint": "os:system",
        },
        headers=eng_headers,
    )
    assert bad_entry.status_code == 422
    assert bad_entry.json()["error"]["code"] == "INVALID_ENTRYPOINT"

    # Valid version with absent provenance preserved as NULL & secret redacted
    ver = client.post(
        f"/api/v1/agents/{a1['id']}/versions",
        json={
            "version_label": "v1.0.0",
            "adapter_type": "langgraph",
            "entrypoint": "tests.sample_agents:build_langgraph_invoice_agent",
            "config_snapshot": {"temperature": 0.0, "api_key": "should-redact"},
        },
        headers=eng_headers,
    )
    assert ver.status_code == 201
    v_data = ver.json()
    assert v_data["source_revision"] is None
    assert v_data["artifact_digest"] is None
    assert v_data["prompt_hash"] is None
    assert v_data["config_snapshot"]["api_key"] == "[REDACTED]"

    # Duplicate version label -> 409
    dup_ver = client.post(
        f"/api/v1/agents/{a1['id']}/versions",
        json={
            "version_label": "v1.0.0",
            "adapter_type": "langgraph",
            "entrypoint": "tests.sample_agents:build_langgraph_invoice_agent",
        },
        headers=eng_headers,
    )
    assert dup_ver.status_code == 409

    # Cross-agent version lookup must return 404
    cross = client.get(
        f"/api/v1/agents/{a2['id']}/versions/{v_data['id']}",
        headers=viewer_headers,
    )
    assert cross.status_code == 404

    # No PATCH/DELETE routes exist for immutable versions (405)
    assert (
        client.patch(
            f"/api/v1/agents/{a1['id']}/versions/{v_data['id']}",
            json={"version_label": "mutated"},
            headers=eng_headers,
        ).status_code
        == 405
    )

    # Direct ORM mutation blocked by ImmutabilityError
    from app.models.agent import AgentVersion

    orm_ver = db_session.get(AgentVersion, uuid.UUID(v_data["id"]))
    assert orm_ver is not None
    orm_ver.entrypoint = "tests.sample_agents:other"
    with pytest.raises(ImmutabilityError):
        db_session.flush()
