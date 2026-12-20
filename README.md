# ProofLoop

**AI Agent Decision Assurance Platform** — tests whether AI agents behave correctly, captures execution evidence, quantifies simulated business impact, and recommends release readiness.

> Status: **Phase 7 (Deterministic Agent Evaluation Engine)** implemented. Business impact calculation, release assessment, version comparison, and frontend UI are not yet implemented. See [AGENTS.md](AGENTS.md) for the full architecture charter and roadmap.

## Repository Structure

```text
ProofLoop/
├── AGENTS.md                                       # Architecture & implementation charter
├── README.md                                       # Project overview and setup instructions
├── .gitignore                                      # Git ignore rules (secrets, venvs, caches)
├── .env.example                                    # Documented environment variables template
├── docs/
│   └── decisions/
│       └── ADR-0001-foundation-decisions.md        # Approved Phase 0/1 architectural decisions
└── backend/
    ├── pyproject.toml                              # Backend dependencies & tool config (uv)
    ├── uv.lock                                     # Locked Python dependency versions
    └── .venv/                                      # Local Python 3.12 virtualenv (gitignored)
```

> **Frontend:** The Next.js + TypeScript scaffold is intentionally **deferred until Phase 12** (after backend API contracts are established).

## Prerequisites

- **Python 3.12+**
- **[uv](https://docs.astral.sh/uv/)** (Python package & environment manager)
- **Git**
- **PostgreSQL** (required for live database readiness checks in Phase 1 and migrations in Phase 2; verify local availability independently before assuming it is running)
- **Node.js 20+** (deferred until Phase 12)

## Local Setup

1. Clone or open the repository:
   ```powershell
   cd ProofLoop
   ```

2. Copy the environment template (never commit `.env`) and generate a local `JWT_SECRET_KEY`:
   ```powershell
   Copy-Item .env.example .env
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

3. Set up the backend Python 3.12 virtual environment and install locked dependencies:
   ```powershell
   cd backend
   uv sync --python 3.12
   ```

## Development Commands

From `backend/`:

```powershell
# Lint check (once Phase 1 source files exist)
uv run ruff check .

# Format check
uv run ruff format --check .

# Run tests (DB integration tests require a separate `proofloop_test` database)
uv run pytest

# Apply Alembic migrations to the configured DATABASE_URL
uv run alembic upgrade head
```

See [docs/architecture/database-schema.md](docs/architecture/database-schema.md) for the Phase 2 domain schema and immutability safeguards.

### Run the Backend API (Phase 1)

From `backend/`:

```powershell
uv run uvicorn app.main:app --reload
```

Available endpoints:
- `GET /health` — application liveness check (`200 OK`)
- `GET /api/v1/health` — dependency readiness check (`200 OK` when DB is reachable, `503 Service Unavailable` when unconfigured or unreachable)
- `POST /api/v1/auth/register` — public user registration (`viewer` role)
- `POST /api/v1/auth/login` — JSON login returning a 15-minute JWT access token
- `GET /api/v1/auth/me` — current authenticated user profile (`HTTPBearer`)
- `PATCH /api/v1/admin/users/{user_id}/role` — admin-only role update
- `PATCH /api/v1/admin/users/{user_id}/status` — admin-only user activation/deactivation
- `POST /api/v1/agents`, `GET /api/v1/agents`, `GET/PATCH /api/v1/agents/{agent_id}` — Agent Registry
- `POST/GET /api/v1/agents/{agent_id}/versions`, `GET /api/v1/agents/{agent_id}/versions/{version_id}` — immutable `AgentVersion` registry (`custom_python`, `langgraph`)
- `POST/GET /api/v1/scenarios`, `GET/PATCH /api/v1/scenarios/{scenario_id}` — Scenario Management
- `POST/GET /api/v1/scenarios/{scenario_id}/versions`, `GET /api/v1/scenarios/{scenario_id}/versions/{version_id}/policies` — immutable `ScenarioVersion` & `PolicyVersion` associations
- `POST/GET /api/v1/runs`, `GET /api/v1/runs/{run_id}`, `GET /api/v1/runs/{run_id}/events` — Controlled Agent Execution & traces
- `POST /api/v1/evaluations`, `GET /api/v1/evaluations/{evaluation_id}`, `GET .../results`, `GET .../evidence` — Deterministic Evaluation Engine
- `GET /docs` — Swagger UI
- `GET /openapi.json` — OpenAPI schema

Bootstrap the first administrator interactively (never pass passwords as CLI args):

```powershell
cd backend
uv run python -m app.cli.bootstrap_admin
```

See [docs/architecture/authentication.md](docs/architecture/authentication.md) for the Phase 3 security design and Swagger demo steps.

## Architecture Decisions

Recorded in [docs/decisions/ADR-0001-foundation-decisions.md](docs/decisions/ADR-0001-foundation-decisions.md).
