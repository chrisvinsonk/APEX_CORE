# Operations and release readiness

This document covers Stage 6 OPS capabilities. All controls are local/development-capable unless explicitly marked otherwise. No production deployment, live credentials, or paid services are required or claimed.

## Metrics and tracing (OPS-001)

- In-process metrics registry (`apex.platform.observability.MetricsRegistry`) records HTTP request counts, status classes, request durations, and structured span records with correlation IDs.
- `/api/v1/ops/metrics` returns a sanitized metrics snapshot (`counters`, `durations`) with no secrets, payload bodies, or high-cardinality user identifiers.
- Correlation IDs continue to flow through `X-Correlation-ID` and structured JSON logs.

## Authentication and authorization (OPS-002)

- Disabled by default (`AUTH_ENABLED=false`).
- When enabled, requests require `Authorization: Bearer <AUTH_API_TOKEN>`. Mutating requests require `AUTH_ROLE` of `editor` or `admin`; `viewer` is read-only.
- Public paths remain available: `/health/live`, `/health/ready`, `/openapi.json`, docs.
- This is a deterministic local boundary, not a hosted identity provider.

## Rate limits and simulation quotas (OPS-003)

- Disabled by default (`RATE_LIMIT_ENABLED=false`).
- Process-local sliding window limits: `RATE_LIMIT_REQUESTS_PER_WINDOW`/`RATE_LIMIT_WINDOW_SECONDS`.
- Strategy POST endpoints have a separate simulation quota: `SIMULATION_QUOTA_PER_WINDOW`/`SIMULATION_QUOTA_WINDOW_SECONDS`.
- Exceeded limits return stable `429 RATE_LIMITED` envelope with `retry_after_seconds`.

## Backup and restore (OPS-004)

Scripts in `scripts/ops/`:

- `backup_local.sh` - copies local dev state (SQLite/file-backed artifacts if present, docs artifacts, `.env.example`, compose/config files) into `backups/<timestamp>/` and writes `manifest.json`.
- `restore_local.sh <backup_dir>` - restores files listed in manifest after confirmation prompt; refuses missing manifests.

The scripts are for local/dev file artifacts. PostgreSQL/Qdrant production backup/restore is documented as a procedure; no live database is claimed.

## Production-like deployment (OPS-005)

`docker-compose.prodlike.yml` provides a local production-like stack behind Caddy reverse proxy (`deploy/Caddyfile`) with:

- API service (no `--reload`, explicit env, healthcheck)
- Web static build served by Caddy
- Postgres/Redis/Qdrant with volumes and healthchecks
- Resource limits and restart policies
- TLS is documented as a deployment concern; local prodlike defaults to HTTP on localhost for deterministic smoke tests.

Smoke test: `scripts/ops/prodlike_smoke.sh` (requires Docker; not run in CI by default).

## Security and release gates (OPS-006)

`scripts/ops/security_gate.sh` runs local checks:

- `ruff`, `mypy`, `pytest`, frontend lint/typecheck/test/build
- OpenAPI drift check
- `git diff --check`
- optional dependency audit commands if tools installed (`pip-audit`, `npm audit --omit=dev`) and records skip reason when unavailable.

CI adds a security-gate job that runs the same deterministic checks where available and uploads artifacts.

## Performance baseline and SLO candidates (OPS-007)

`scripts/run_performance_baseline.py` executes deterministic local API/strategy workflow timings against fixture data using TestClient (no network/provider). It writes `docs/performance_baseline.json` with:

- hardware/runtime context (Python, platform, CPU count)
- dataset/context notes (fixture-backed, in-memory repos)
- measured p50/p95/min/max timings
- candidate SLOs clearly marked as provisional local-development baselines, not production guarantees.

## Release readiness and rollback (OPS-008)

- `docs/RELEASE_READINESS.md` contains checklist, smoke commands, known limitations, rollback procedure, and evidence template.
- Rollback drill is documented as: redeploy previous immutable image/tag, restore latest verified backup if data migration occurred, run smoke tests. No production rollout is claimed.
