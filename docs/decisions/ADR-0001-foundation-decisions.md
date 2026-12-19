# ADR-0001: Phase 0 & Phase 1 Foundation Decisions

- **Decision ID:** ADR-0001
- **Title:** Initial Repository, Tooling, Database Access, Health, and Error Contract Decisions
- **Status:** Accepted
- **Date:** 2026-12-19

## Context

`AGENTS.md` defines a sequential implementation roadmap (Phase 0 through Phase 13) but leaves several concrete tooling and Phase 1 contract decisions open: Python packaging workflow, frontend scaffolding timing, Git default branch, sync vs. async database access, health-endpoint semantics, and error response format.

## Options Considered

1. **Python packaging:** `pip` + `requirements.txt` vs. `uv` + `pyproject.toml` / `uv.lock`.
2. **Frontend scaffolding:** Scaffold Next.js during Phase 0 vs. defer until Phase 12 (when backend API contracts exist).
3. **Database driver mode:** Synchronous SQLAlchemy 2.x + `psycopg` v3 vs. asynchronous SQLAlchemy + `asyncpg` / `psycopg` async.
4. **Health endpoints:** Single combined endpoint returning HTTP 200 vs. split liveness (`/health`) and readiness (`/api/v1/health`) with HTTP 503 when not ready.
5. **Error envelope:** FastAPI default `{ "detail": ... }` vs. a uniform structured envelope.

## Decision

1. **Phase separation:** Complete and verify Phase 0 before starting Phase 1.
2. **Frontend deferral:** Defer Next.js scaffolding until Phase 12; do not create an empty `frontend/` application or install frontend dependencies in Phase 0.
3. **Python dependency management:** Use `uv` with `backend/pyproject.toml` and `backend/uv.lock` as the single source of truth (no duplicate `requirements.txt`). Set `package = false` under `[tool.uv]` until packaging is needed.
4. **Git default branch:** `main`.
5. **Database access:** Synchronous SQLAlchemy 2.x with `psycopg[binary]` v3 for the initial implementation.
6. **Phase 1 health endpoints:**
   - `GET /health` — application liveness.
   - `GET /api/v1/health` — dependency readiness; returns HTTP `503` when readiness requirements are not satisfied.
7. **Standard error response envelope:**
   ```json
   {
     "error": {
       "code": "ERROR_CODE",
       "message": "Human-readable message",
       "request_id": "request-id",
       "details": null
     }
   }
   ```
8. **PostgreSQL verification:** Do not assume PostgreSQL is running; verify local availability independently before claiming live database connectivity.

## Reasoning

- `uv` provides deterministic locking (`uv.lock`), fast environment setup, and standard `pyproject.toml` configuration without duplicate manifests.
- Deferring frontend scaffolding respects `AGENTS.md` §9 (avoid empty/speculative placeholders) and §8 Phase 12 (build UI against established backend contracts).
- Synchronous SQLAlchemy 2.x + `psycopg` v3 simplifies debugging, session lifecycle management, and Alembic compatibility for a modular monolith MVP.
- Separating liveness from readiness prevents falsely reporting degraded dependencies as healthy and aligns with standard deployment probe semantics.
- A uniform error envelope gives both engineering and frontend consumers a predictable contract with request correlation (`request_id`).

## Trade-offs

- **Deferred `frontend/`:** `AGENTS.md` Phase 0 mentions a frontend foundation; deferring it keeps Phase 0 clean, at the cost of postponing UI setup to Phase 12.
- **Sync SQLAlchemy:** Under high concurrent I/O workloads, sync database calls consume FastAPI threadpool workers. Acceptable for MVP scope; revisit if load requirements justify async.
- **Single `uv.lock`:** Contributors must install `uv` (or export requirements temporarily if a CI/host environment lacks `uv`).

## Consequences

- Phase 0 contains no application source code (`backend/app/` and `backend/tests/` start in Phase 1).
- Phase 1 dependencies (`fastapi`, `uvicorn[standard]`, `pydantic`, `pydantic-settings`, `sqlalchemy`, `psycopg[binary]`) and dev tools (`pytest`, `httpx`, `ruff`) are declared once in `backend/pyproject.toml` and locked in `backend/uv.lock`.
- `README.md` documents `uv` commands instead of `pip install -r requirements.txt`.

## Revisit Conditions

- Revisit sync vs. async SQLAlchemy if measured concurrency bottlenecks appear.
- Revisit `frontend/` scaffolding if UI work is approved prior to Phase 12.
- Revisit `package = false` if the backend needs to be distributed as an installable Python wheel.
