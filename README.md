# ProofLoop

**AI Agent Decision Assurance Platform** — tests whether AI agents behave correctly, captures observable execution evidence, quantifies simulated financial, operational, and compliance impact, and recommends production release readiness.

> Status: **Phases 0–10 & Docker Deployment** implemented and verified. Includes FastAPI backend, PostgreSQL schema & migrations, deterministic evaluation engine, business impact & aggregation engine, release assessment engine, Next.js web console, and Docker Compose stack. See [AGENTS.md](AGENTS.md) for the architecture charter.

---

## Repository Structure

```text
ProofLoop/
├── AGENTS.md                                       # Architecture & implementation charter
├── README.md                                       # Project overview, setup & walkthrough
├── docker-compose.yml                              # Full stack: Postgres, Backend, Worker, Frontend, Nginx
├── .env.example                                    # Documented environment variables template
├── .gitignore                                      # Git ignore rules (secrets, venvs, caches)
├── nginx/
│   └── nginx.conf                                  # Reverse proxy (/ -> frontend, /api -> backend)
├── docs/
│   ├── architecture/
│   │   ├── database-schema.md                      # Domain schema & immutability triggers
│   │   ├── authentication.md                       # Auth, Argon2id, JWT & RBAC design
│   │   └── impact-and-release-engine.md            # Phases 8-9 impact & release architecture
│   ├── developer-note.md                           # What changed lately, rules to keep, known gaps
│   └── decisions/
│       ├── ADR-0001-foundation-decisions.md        # Approved foundation decisions
│       ├── ADR-0002-queued-trials.md               # Background worker for repeated trials
│       └── ADR-0003-external-agents-and-intelligence.md
├── backend/
│   ├── Dockerfile                                  # Backend container image
│   ├── pyproject.toml                              # Backend dependencies & tool config (uv)
│   ├── uv.lock                                     # Locked Python dependency versions
│   ├── requirements.txt                            # Pinned production requirements (exported from uv.lock)
│   ├── alembic/                                    # Database migrations (head: e3a9b7c41d20)
│   ├── app/                                        # FastAPI app, models, impact engine, services, routes, CLI
│   └── tests/                                      # Unit, integration, concurrency & E2E tests
├── sdk/                                            # Python SDK for agents on your own machine
├── saras_agent/                                    # Sample AI on-call team, tested end to end with ProofLoop
└── frontend/
    ├── Dockerfile                                  # Next.js standalone container image
    ├── package.json                                # Next.js 15, React 19, Tailwind CSS
    └── src/                                        # Web console: agents, tests, environments, runs, settings
```

---

## Prerequisites

- **Docker Desktop** (for containerized full-stack execution via `docker compose`)
- **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)** (for local backend development & tests)
- **PostgreSQL 16+** (for local non-Docker backend development & `proofloop_test` integration suite)
- **Node.js 22+** and **npm** (for local frontend development)

---

## Quick Start with Docker Compose (Recommended)

1. Copy `.env.example` to `.env` and set `JWT_SECRET_KEY` to a random value. Docker Compose refuses to start without it:
   ```powershell
   Copy-Item .env.example .env
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

2. Build and start PostgreSQL, FastAPI backend (runs `alembic upgrade head` automatically), Next.js frontend, and Nginx:
   ```powershell
   docker compose up --build -d
   docker compose ps
   ```

3. Bootstrap the first administrator interactively (never pass passwords as CLI arguments):
   ```powershell
   docker compose exec -it backend uv run --no-sync python -m app.cli.bootstrap_admin
   ```

4. Access the running platform:
   - **Frontend UI (via Nginx):** `http://localhost`
   - **Backend Health:** `http://localhost:8000/health` and `http://localhost:8000/api/v1/health`
   - **Swagger API Docs:** `http://localhost:8000/docs`

---

## First User Journey (In the Web Console)

The console uses short words for the API's terms:

| Console | API |
|---|---|
| Test | Scenario |
| Rule | Acceptance criterion |
| Run | Trial batch |
| Trial | Test run |

1. **Sign in.** An empty project shows the next four steps on the **Overview** page.
2. **Connect your agent** (**Agents → Connect agent**). Give the Python file and the function that runs it. The project must allow local code, and the file's top folder must be listed in `ALLOWED_AGENT_ENTRYPOINT_PREFIXES`.
3. **Add an environment** (**Environments → Add environment**). This is a Python class that pretends to be the systems your agent works on. Every test needs one. The page shows an example.
4. **Write a test** (**Tests → New test**). Choose an environment, the task and the starting state. Then add rules for what must be true afterwards. ProofLoop reads the available tools from the environment's code.
5. **Run it** (**Runs → New run**). Choose the agent version, the tests and the number of trials. The worker must be running.
6. **Read the result.** The run page shows the verdict, how often each rule was broken, and a log of each trial. The log marks the action that broke a rule.
7. **Change the agent and compare.** Add a version, run the same tests, then use **Compare** at the bottom of a run page.
8. **Decide about the release.** The agent's page can save a release report over all of its tests.

Members, API keys and projects are under **Settings**.

---

## Agents That Run Elsewhere

| Connection | How it works |
|---|---|
| Web address | ProofLoop calls your agent once per step |
| SDK | Your machine asks ProofLoop for waiting trials and runs them |
| Recording | You upload or export what the agent did |

Details, including the request format and OpenTelemetry setup: [docs/architecture/external-agents-and-intelligence.md](docs/architecture/external-agents-and-intelligence.md).

A model is optional. With one configured, ProofLoop can judge wording, explain failures, suggest tests and summarize reports. Set `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` in `.env`.

---

## Local Development Setup (Without Docker)

1. Copy `.env.example` to `.env` (never commit `.env`) and generate `JWT_SECRET_KEY`:
   ```powershell
   Copy-Item .env.example .env
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

2. Install backend dependencies (using `uv`, or `pip install -r backend/requirements.txt`):
   ```powershell
   cd backend
   uv sync --python 3.12
   uv run alembic upgrade head
   uv run uvicorn app.main:app --reload --port 8000
   ```

3. In a second terminal, start the worker from `backend/`. It does the runs that people start in the web console:
   ```powershell
   uv run python -m app.cli.worker
   ```

4. Install and start the frontend (from `frontend/`):
   ```powershell
   npm install
   npm run dev
   ```

### Verification Commands

From `backend/`:
```powershell
uv run ruff check .
uv run ruff format --check .
uv run alembic check
uv run pytest -v
```

From `frontend/`:
```powershell
npm run typecheck
npm run lint
npm run build
```

---

## Implemented API Surface

- **Agents elsewhere:** `POST /api/v1/agent-link/claim`, `POST /api/v1/agent-link/runs/{run_id}/tools/{tool}`, `POST .../complete`, `POST /api/v1/traces`, `POST /api/v1/ingest/traces`, `POST /api/v1/ingest/otlp/v1/traces`
- **Model-assisted:** `GET /api/v1/intelligence/status`, `POST/GET /api/v1/knowledge`, `GET /api/v1/knowledge/search`, `POST/GET /api/v1/runs/{run_id}/analysis`, `POST /api/v1/test-drafts`, `GET /api/v1/trial-batches/{batch_id}/report`, `POST/GET /api/v1/release-assessments/{id}/decisions`
- **Health:** `GET /health`, `GET /api/v1/health`
- **Auth & Admin:** `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `GET /api/v1/auth/me`, `PATCH /api/v1/admin/users/{user_id}/role`, `PATCH /api/v1/admin/users/{user_id}/status`
- **Projects (chosen with the `X-Project-ID` header):** `POST/GET /api/v1/projects`, `POST/GET /api/v1/project/members`, `DELETE /api/v1/project/members/{user_id}`, `POST/GET /api/v1/project/api-keys`, `DELETE /api/v1/project/api-keys/{key_id}`
- **Agent Registry:** `POST/GET /api/v1/agents`, `GET/PATCH /api/v1/agents/{agent_id}`, `POST/GET /api/v1/agents/{agent_id}/versions`, `GET /api/v1/agents/{agent_id}/versions/{version_id}`
- **Scenarios:** `POST/GET /api/v1/scenarios`, `GET/PATCH /api/v1/scenarios/{scenario_id}`, `POST/GET /api/v1/scenarios/{scenario_id}/versions`, `GET /api/v1/scenarios/{scenario_id}/versions/{version_id}/policies`
- **Environments:** `POST/GET /api/v1/environments`, `POST /api/v1/environments/{environment_id}/versions`
- **Trial Batches (run by `python -m app.cli.worker`):** `POST/GET /api/v1/trial-batches`, `GET /api/v1/trial-batches/{batch_id}`, `POST /api/v1/trial-batches/{batch_id}/stop`
- **Execution & Traces:** `POST/GET /api/v1/runs`, `GET /api/v1/runs/{run_id}`, `GET /api/v1/runs/{run_id}/events`
- **Evaluations:** `POST/GET /api/v1/evaluations`, `GET /api/v1/evaluations/{evaluation_id}`, `GET .../results`, `GET .../evidence`
- **Business Impact & Aggregation:** `POST /api/v1/impacts/evaluations/{evaluation_id}/calculate`, `GET /api/v1/impacts/runs/{test_run_id}`, `GET /api/v1/impacts/{impact_id}`, `GET /api/v1/impacts/groups/{impact_group_id}/history`, `POST /api/v1/impacts/{impact_id}/recalculate`, `GET/POST .../transactions/{transaction_key}/summary(/rebuild)`, `GET/POST .../evaluations/{evaluation_id}/summary(/rebuild)`, `GET .../summary/history`
- **Release Assessments:** `POST/GET /api/v1/release-assessments`, `GET /api/v1/release-assessments/compare`, `GET /api/v1/release-assessments/agent-versions/{agent_version_id}/history`, `GET /api/v1/release-assessments/{assessment_id}`, `GET /api/v1/release-assessments/{assessment_id}/evidence`

---

## Known Limitations & Security Boundary

- **Trusted Local Execution Only:** The MVP `custom_python` and `langgraph` adapters execute trusted local agent code in-process with `ToolProxy` and entrypoint prefix allowlists. They are **not** an OS/container security sandbox against malicious Python code.
- **Pretend worlds only:** An agent under test uses the tools of a registered environment. Nothing real changes, as long as the environment's own code touches nothing real.
- **Human Release Authority:** ProofLoop generates evidence-backed recommendations (`ready`, `ready_with_conditions`, `not_recommended`, `insufficient_evidence`). Humans retain final release authority; no automatic deployment occurs.

## Architecture Decisions

Recorded in [docs/decisions/ADR-0001-foundation-decisions.md](docs/decisions/ADR-0001-foundation-decisions.md), [docs/decisions/ADR-0002-queued-trials.md](docs/decisions/ADR-0002-queued-trials.md) and [docs/architecture/impact-and-release-engine.md](docs/architecture/impact-and-release-engine.md).
