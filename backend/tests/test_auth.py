"""PostgreSQL integration tests for Phase 3 auth, RBAC, bootstrap, and concurrency."""

import os
import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, delete, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import create_access_token, hash_password
from app.database.session import ProofLoopSession, get_db
from app.main import create_app
from app.models.user import User
from app.services.auth_service import bootstrap_first_admin, update_user_role

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"
_TEST_JWT_SECRET = "integration-test-jwt-secret-key-minimum-32-chars"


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
    )
    app = create_app(settings)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client


def _make_user(
    db_session: Session,
    *,
    role: str = "viewer",
    is_active: bool = True,
    password: str = "StrongPass123!",
) -> User:
    user = User(
        email=f"u-{uuid.uuid4().hex[:8]}@example.com",
        full_name="Test User",
        role=role,
        hashed_password=hash_password(password),
        is_active=is_active,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def test_register_defaults_to_viewer_and_rejects_role_escalation(
    client: TestClient, db_session: Session
) -> None:
    email = f"Alice.{uuid.uuid4().hex[:6]}@Example.COM"
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": "  Alice Reviewer  ", "password": "MyPassword123!"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["email"] == email.lower()
    assert data["full_name"] == "Alice Reviewer"
    assert data["role"] == "viewer"
    assert "hashed_password" not in data

    # Attempting to supply a role must be rejected
    esc = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"esc-{uuid.uuid4().hex[:6]}@example.com",
            "full_name": "Mallory",
            "password": "MyPassword123!",
            "role": "admin",
        },
    )
    assert esc.status_code == 422

    # Duplicate registration (case-insensitive) -> 409
    dup = client.post(
        "/api/v1/auth/register",
        json={"email": email.lower(), "full_name": "Alice 2", "password": "MyPassword123!"},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"


def test_login_and_me_flow(client: TestClient, db_session: Session) -> None:
    user = _make_user(db_session, role="engineer", password="EngineerPass123!")

    bad_pw = client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": "WrongPassword!"},
    )
    assert bad_pw.status_code == 401
    assert bad_pw.headers.get("www-authenticate") == "Bearer"
    assert bad_pw.json()["error"]["code"] == "INVALID_CREDENTIALS"

    unknown = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "WrongPassword!"},
    )
    assert unknown.status_code == 401
    assert unknown.json()["error"]["message"] == bad_pw.json()["error"]["message"]

    ok = client.post(
        "/api/v1/auth/login",
        json={"email": user.email.upper(), "password": "EngineerPass123!"},
    )
    assert ok.status_code == 200
    token_data = ok.json()
    assert token_data["token_type"] == "bearer"
    assert token_data["expires_in"] == 900

    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token_data['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["id"] == str(user.id)
    assert me.json()["role"] == "engineer"


def test_missing_or_invalid_bearer_and_inactive_user(
    client: TestClient, db_session: Session
) -> None:
    missing = client.get("/api/v1/auth/me")
    assert missing.status_code == 401
    assert missing.headers.get("www-authenticate") == "Bearer"

    bad = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid.jwt.token"})
    assert bad.status_code == 401
    assert bad.headers.get("www-authenticate") == "Bearer"

    user = _make_user(db_session, role="viewer", password="ViewerPass123!")
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": "ViewerPass123!"},
    )
    token = login_resp.json()["access_token"]

    # Deactivate user in DB; existing token must be rejected immediately
    user.is_active = False
    db_session.commit()

    me_inactive = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_inactive.status_code == 403
    assert me_inactive.json()["error"]["code"] == "USER_INACTIVE"


def test_rbac_role_and_status_endpoints_use_authoritative_db_role(
    client: TestClient, db_session: Session
) -> None:
    admin = _make_user(db_session, role="admin")
    target = _make_user(db_session, role="viewer")
    settings = Settings(_env_file=None, jwt_secret_key=_TEST_JWT_SECRET)

    # Token claims 'admin' but DB has 'viewer' -> must be rejected (403)
    forged_claim_token, _ = create_access_token(user_id=target.id, role="admin", settings=settings)
    forbidden = client.patch(
        f"/api/v1/admin/users/{target.id}/role",
        json={"role": "engineer"},
        headers={"Authorization": f"Bearer {forged_claim_token}"},
    )
    assert forbidden.status_code == 403

    admin_token, _ = create_access_token(user_id=admin.id, role="admin", settings=settings)
    promoted = client.patch(
        f"/api/v1/admin/users/{target.id}/role",
        json={"role": "engineer"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert promoted.status_code == 200
    assert promoted.json()["role"] == "engineer"

    deactivated = client.patch(
        f"/api/v1/admin/users/{target.id}/status",
        json={"is_active": False},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["is_active"] is False

    # Last active admin cannot be demoted or deactivated
    demote_last = client.patch(
        f"/api/v1/admin/users/{admin.id}/role",
        json={"role": "viewer"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert demote_last.status_code == 409
    assert demote_last.json()["error"]["code"] == "LAST_ADMIN_PROTECTED"

    deactivate_last = client.patch(
        f"/api/v1/admin/users/{admin.id}/status",
        json={"is_active": False},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert deactivate_last.status_code == 409
    assert deactivate_last.json()["error"]["code"] == "LAST_ADMIN_PROTECTED"


def test_bootstrap_first_admin_and_refuse_duplicate(db_session: Session) -> None:
    admin = bootstrap_first_admin(
        db_session,
        email=f"Admin-{uuid.uuid4().hex[:6]}@Example.com",
        full_name="Initial Admin",
        password="AdminSecretPassword1!",
    )
    assert admin.role == "admin"
    assert admin.is_active is True

    with pytest.raises(AppError) as exc_info:
        bootstrap_first_admin(
            db_session,
            email=f"admin2-{uuid.uuid4().hex[:6]}@example.com",
            full_name="Second Admin",
            password="AdminSecretPassword2!",
        )
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "ADMIN_ALREADY_EXISTS"


def test_concurrent_last_admin_demotion_is_serialized_and_blocked(pg_engine: Engine) -> None:
    """Two concurrent transactions cannot demote the last two admins to zero."""
    admin_ids: list[uuid.UUID] = []
    with ProofLoopSession(pg_engine) as setup_db:
        a1 = User(
            email=f"c1-{uuid.uuid4().hex[:8]}@example.com",
            full_name="Concurrent Admin 1",
            role="admin",
            hashed_password=hash_password("AdminPass123!"),
            is_active=True,
        )
        a2 = User(
            email=f"c2-{uuid.uuid4().hex[:8]}@example.com",
            full_name="Concurrent Admin 2",
            role="admin",
            hashed_password=hash_password("AdminPass123!"),
            is_active=True,
        )
        setup_db.add_all([a1, a2])
        setup_db.commit()
        admin_ids = [a1.id, a2.id]

    def _attempt_demote(target_id: uuid.UUID) -> str:
        with ProofLoopSession(pg_engine) as s:
            try:
                update_user_role(s, user_id=target_id, new_role="viewer")
            except AppError as exc:
                return exc.code
            return "demoted"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_attempt_demote, admin_ids))

        assert sorted(results) == ["LAST_ADMIN_PROTECTED", "demoted"]
    finally:
        with ProofLoopSession(pg_engine) as cleanup_db:
            cleanup_db.execute(delete(User).where(User.id.in_(admin_ids)))
            cleanup_db.commit()


def test_concurrent_bootstrap_creates_at_most_one_admin(pg_engine: Engine) -> None:
    """Two simultaneous bootstrap calls cannot create multiple initial admins."""
    created_emails: list[str] = []

    def _attempt_bootstrap(idx: int) -> str:
        email = f"boot-{idx}-{uuid.uuid4().hex[:8]}@example.com"
        created_emails.append(email)
        with ProofLoopSession(pg_engine) as s:
            try:
                bootstrap_first_admin(
                    s,
                    email=email,
                    full_name=f"Bootstrap Admin {idx}",
                    password="AdminSecretPassword1!",
                )
            except AppError as exc:
                return exc.code
            return "created"

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_attempt_bootstrap, (1, 2)))

        assert sorted(results) == ["ADMIN_ALREADY_EXISTS", "created"]
    finally:
        with ProofLoopSession(pg_engine) as cleanup_db:
            cleanup_db.execute(delete(User).where(User.email.in_(created_emails)))
            cleanup_db.commit()


def test_openapi_declares_http_bearer_security_scheme(client: TestClient) -> None:
    openapi = client.get("/openapi.json").json()
    schemes = openapi["components"]["securitySchemes"]
    assert "HTTPBearer" in schemes
    assert schemes["HTTPBearer"]["type"] == "http"
    assert schemes["HTTPBearer"]["scheme"] == "bearer"
