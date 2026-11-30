# Local development environment

FOUND-006 provides a local Docker Compose stack. It is development-only: no live provider access, paid service or production deployment is configured.

## Start

```bash
cp .env.example .env          # optional; compose falls back to localhost dev defaults
docker compose up --build
```

Services:

| Service | URL / purpose |
|---|---|
| API | http://localhost:8000 (OpenAPI at `/openapi.json`; liveness at `/health/live`, readiness at `/health/ready`) |
| Web | http://localhost:5173 |
| PostgreSQL | internal `postgres:5432`, dev database `apex` |
| Redis | internal `redis:6379` |
| Qdrant | http://localhost:6333 |

## Verify

```bash
docker compose config -q
docker compose ps
curl -fsS http://localhost:8000/openapi.json >/dev/null
curl -fsS http://localhost:8000/health/live >/dev/null
curl -fsS http://localhost:8000/health/ready >/dev/null   # 503 while a dependency is down
curl -fsS http://localhost:5173/ >/dev/null
```

`api` waits for PostgreSQL and Redis health checks, and its own healthcheck uses the dependency-free `/health/live`. `/health/ready` probes PostgreSQL and Redis over TCP and Qdrant over HTTP using `HEALTH_CHECK_TIMEOUT_SECONDS` (default 2.0); it returns `{"status": "degraded"}` with HTTP 503 until every check is `up`. Probe details contain host and port only — never URL credentials.

## Stop

```bash
docker compose down
```

Add `-v` only when you intentionally want to discard the local PostgreSQL volume. Any destructive data operation requires explicit approval and a verified backup path.

## Notes

- Images are pinned: Python 3.13.5, Node 26.8.1, PostgreSQL 16.4, Redis 7.4.1 and Qdrant v1.12.5.
- Backend and frontend containers run as non-root users.
- Secrets come from `.env` or environment variables; `.env` is ignored by git and excluded from Docker build contexts.
