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
| API | http://localhost:8000 (OpenAPI at `/openapi.json`; dedicated health endpoints arrive in FOUND-008) |
| Web | http://localhost:5173 |
| PostgreSQL | internal `postgres:5432`, dev database `apex` |
| Redis | internal `redis:6379` |
| Qdrant | http://localhost:6333 |

## Verify

```bash
docker compose config -q
docker compose ps
curl -fsS http://localhost:8000/openapi.json >/dev/null
curl -fsS http://localhost:5173/ >/dev/null
```

`api` waits for PostgreSQL and Redis health checks. The API healthcheck currently uses `/openapi.json` because FOUND-008 has not added `/health/live` and `/health/ready` yet.

## Stop

```bash
docker compose down
```

Add `-v` only when you intentionally want to discard the local PostgreSQL volume. Any destructive data operation requires explicit approval and a verified backup path.

## Notes

- Images are pinned: Python 3.13.5, Node 26.8.1, PostgreSQL 16.4, Redis 7.4.1 and Qdrant v1.12.5.
- Backend and frontend containers run as non-root users.
- Secrets come from `.env` or environment variables; `.env` is ignored by git and excluded from Docker build contexts.
