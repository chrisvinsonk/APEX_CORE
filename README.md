# APEX_CORE

Phase 1 implementation repository for APEX: the AI Race Engineer and the F1 Race Strategy Simulator.

This repository holds code and configuration only. The normative specification, architecture principles, ADRs, roadmap and task definitions live in `../APEX_IMPLEMENTATION_BLUEPRINT/`.

## Repository naming

Every created repository MUST follow the `APEX_*` convention. This repository is named `APEX_CORE`.

## Pinned toolchain

- Python 3.13.5 (see `.python-version`); backend package and pinned dependencies are in `pyproject.toml`.
- Node 26.8.1 and npm 11.19.0 (see `.nvmrc`); the React/TypeScript workspace is in `web/`.
- Git default branch: `main`.

## Planned modular-monolith layout

```text
src/apex/
  platform/          # config, API, jobs, observability, health, persistence infrastructure
  data_platform/     # provider adapters, canonical mapping, ingestion, lineage
  telemetry/         # alignment, segmentation, metrics, comparison
  race_engineer/     # engineering use cases, tools, evidence, agent graph
  strategy_simulator/# race state, models, scenarios, Monte Carlo
  knowledge/         # document ingestion, chunking, retrieval, citations
web/                 # React + TypeScript workspace
tests/               # backend unit/contract tests
docs/                # implementation notes and local development guides
```

Domain modules must not import each other's internals. Cross-boundary calls use application interfaces and versioned DTOs.

## Backend package

The backend uses a `src/` layout with pinned runtime and development dependencies in `pyproject.toml`. From the repository root:

```bash
python3 -m pip install -e '.[dev]'
python3 -m ruff check .
python3 -m mypy src
python3 -m pytest tests
```

`apex.platform.app.create_app()` builds the FastAPI application; module-level `app` is the ASGI entrypoint. Health, catalog, ingestion-job, telemetry-comparison, knowledge and race-engineer routers are wired through injectable application services. No provider, vector-service or LLM client is constructed by default. See [docs/API.md](docs/API.md) for endpoints, the error envelope and the checked-in OpenAPI artifact.

## Data platform

Provider-neutral ports, DTOs and ingestion components live in `src/apex/data_platform/`. See [docs/DATA_PLATFORM.md](docs/DATA_PLATFORM.md) for the contracts, units and fixture-backed test policy. Telemetry alignment, metrics and comparison contracts are in [docs/TELEMETRY.md](docs/TELEMETRY.md). Engineering ingestion and retrieval are in [docs/KNOWLEDGE.md](docs/KNOWLEDGE.md); the deterministic LangGraph evidence workflow is in [docs/RACE_ENGINEER.md](docs/RACE_ENGINEER.md). Provider SDKs are never imported by domain modules, and no live provider access is used by the test suite.

## Configuration

Copy `.env.example` to `.env` for local development; never commit real credentials. Settings are validated by `apex.platform.config.Settings` and cached behind `get_settings()`. LLM access is disabled by default, and live provider access requires explicit opt-in. Use `Settings.safe_dict()` before logging configuration: it masks API keys and URL passwords.

## Logging

Request logs are JSON lines with UTC timestamps, level, logger, message and correlation ID. `CorrelationIdMiddleware` accepts a bounded `X-Correlation-ID` header or generates one, echoes it on the response, and binds it for downstream handlers and background work via `bind_correlation_id()`. Logs record only method, path, status and duration — never request bodies, query strings or credential material.

## Health endpoints

`GET /health/live` is dependency-free and reports `status: ok`, service name, version and a UTC timestamp; it is safe for container liveness probes. `GET /health/ready` probes PostgreSQL and Redis over TCP and Qdrant over HTTP, using `HEALTH_CHECK_TIMEOUT_SECONDS` (default 2.0) from validated settings. It returns `{"status": "ready"}` with HTTP 200 when all checks are `up`, or `{"status": "degraded"}` with HTTP 503 otherwise. Probe details expose host and port only — never URL credentials. Responses are typed Pydantic models; the probe is injectable via `create_health_router(probe)` for deterministic tests.

## Frontend scaffold

The workspace lives in `web/` with React 19, TypeScript strict mode, Vite 8 and Vitest. From the repository root:

```bash
cd web
npm install
npm run lint
npm run typecheck
npm test
npm run build
```

Versions are pinned in `web/package.json` and `web/package-lock.json`. The scaffold renders an accessible application shell only; no API client, routing or domain UI is wired yet.

## Local Docker Compose stack

The development stack (API, web, PostgreSQL, Redis and Qdrant) is defined in `docker-compose.yml`. Start it with `docker compose up --build`; see [docs/LOCAL_DEVELOPMENT.md](docs/LOCAL_DEVELOPMENT.md) for verification and teardown commands. The API container's healthcheck uses `/health/live`.

## CI

`.github/workflows/ci.yml` runs on pushes to `main` and on pull requests: backend ruff/mypy/pytest plus `docker compose config -q`, and frontend lint/typecheck/Vitest/production build. Actions are pinned by commit SHA and runtime versions come from `.python-version` and `.nvmrc`. No secrets or external provider credentials are required.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for task lifecycle, branch/commit conventions, secrets policy and verification commands.

## Status

Stage 0 (foundation), Stage 1 (data platform), Stage 2 (telemetry and API) and Stage 3 (knowledge and race engineer) are complete with recorded evidence in the blueprint. Stage 4-5 strategy simulator implementation is in progress in this workspace and will only be marked done in the blueprint after the full gate and commit evidence are recorded. The generated dashboard in `../APEX_IMPLEMENTATION_BLUEPRINT/ROADMAP.md` is the authoritative status source; no task is `done` until its acceptance evidence is recorded.
