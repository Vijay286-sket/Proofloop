# ProofLoop Authentication & Authorization (Phase 3)

## Overview

Phase 3 implements an MVP authentication and four-role RBAC layer:
- **Password hashing:** Argon2id (`argon2-cffi`, `Type.ID`).
- **Access tokens:** PyJWT `HS256` with a **15-minute** lifetime (`sub`, `role`, `iat`, `exp`).
- **Bearer auth & Swagger:** FastAPI `HTTPBearer` (`Authorization: Bearer <token>`), allowing direct JWT pasting in `/docs` Authorize alongside JSON `POST /api/v1/auth/login`.
- **Authoritative DB checks:** Every protected request loads `User` from PostgreSQL by `sub` UUID, verifies `is_active`, and authorizes against the current database `role` (never trusting the JWT `role` claim alone).
- **Concurrency-safe last-admin protection:** `update_user_role` and `update_user_status` lock active administrator rows (`SELECT ... WHERE role = 'admin' AND is_active = true ORDER BY id FOR UPDATE`) before demoting or deactivating an admin.

## Endpoints

- `POST /api/v1/auth/register` — Public registration; always assigns `viewer`, rejects supplied `role` (`422`), normalizes email, returns `409` on duplicate email.
- `POST /api/v1/auth/login` — JSON login; returns `401 INVALID_CREDENTIALS` with `WWW-Authenticate: Bearer` on unknown email or wrong password (with dummy Argon2id verification on missing email).
- `GET /api/v1/auth/me` — Returns current authenticated `UserResponse` (`401` if missing/invalid/expired token, `403 USER_INACTIVE` if deactivated).
- `PATCH /api/v1/admin/users/{user_id}/role` — Admin-only (`require_roles("admin")`); updates user role, blocks demoting the last active admin (`409 LAST_ADMIN_PROTECTED`).
- `PATCH /api/v1/admin/users/{user_id}/status` — Admin-only (`require_roles("admin")`); activates/deactivates user, blocks deactivating the last active admin (`409 LAST_ADMIN_PROTECTED`).

## First-Admin Bootstrap CLI

```powershell
cd backend
uv run python -m app.cli.bootstrap_admin
```

Prompts interactively via `getpass` (no `--password` CLI flag) and refuses to run if an administrator already exists.

## Swagger Demonstration Sequence

1. Run `uv run python -m app.cli.bootstrap_admin` to create the initial `admin`.
2. Call `POST /api/v1/auth/register` to create a `viewer` account.
3. Call `POST /api/v1/auth/login`, copy `access_token`, click **Authorize** in `/docs`, and paste the JWT.
4. Call `GET /api/v1/auth/me` (`200 OK`).
5. Call `PATCH /api/v1/admin/users/{user_id}/role` as `viewer` (`403 FORBIDDEN`).
6. Login as `admin`, re-authorize, promote the user via `PATCH /api/v1/admin/users/{user_id}/role` (`200 OK`), and test deactivation via `PATCH /api/v1/admin/users/{user_id}/status`.

## MVP Limitations (Before Production)

- No refresh tokens or token revocation list (relies on 15-minute expiry + per-request DB `is_active` check).
- No login rate limiting or account lockout.
- No email verification or password reset flow.
- Single symmetric `HS256` key (no KMS or asymmetric JWKS rotation).
