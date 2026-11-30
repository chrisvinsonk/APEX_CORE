# Release Readiness and Rollback (OPS-008)

This checklist is for local/production-like readiness evidence only. It does not claim a production deployment, live traffic, or real-user validation.

## Checklist

- [ ] `python3 -m ruff check .`
- [ ] `python3 -m mypy src`
- [ ] `python3 -m pytest tests --tb=short -p no:warnings`
- [ ] `npm --prefix web run lint`
- [ ] `npm --prefix web run typecheck`
- [ ] `npm --prefix web test`
- [ ] `npm --prefix web run build`
- [ ] `python3 scripts/export_openapi.py && git diff --exit-code -- docs/openapi.json`
- [ ] `python3 scripts/run_performance_baseline.py` (fixture-backed, local)
- [ ] `git diff --check`
- [ ] Backup procedure reviewed (`scripts/ops/backup_local.sh`)
- [ ] Restore procedure reviewed (`scripts/ops/restore_local.sh`)
- [ ] Security gate reviewed (`scripts/ops/security_gate.sh`)

## Smoke tests (local/prodlike)

```bash
docker compose -f docker-compose.prodlike.yml config -q
docker compose -f docker-compose.prodlike.yml up --build -d
curl -fsS http://localhost:8080/health/live
curl -fsS http://localhost:8080/health/ready || true
curl -fsS http://localhost:8080/api/v1/seasons
docker compose -f docker-compose.prodlike.yml down -v
```

## Known limitations

- Default persistence is in-memory/local-development unless injected/file-backed adapters are configured.
- ADR-004 (PostgreSQL system of record) remains Proposed.
- Auth/rate limiting are process-local controls, not a hosted IAM/distributed quota system.
- Performance baseline is fixture-backed TestClient data, not production SLO commitment.
- No live provider/LLM/Qdrant credentials are configured or required.

## Rollback procedure

1. Identify last known good immutable image/tag (commit SHA).
2. Stop rollout; redeploy previous image/tag via compose/k8s manifest.
3. If schema/data migration occurred, restore latest verified backup before reopening writes.
4. Run smoke tests (`/health/live`, `/health/ready`, key read endpoint, frontend load).
5. Record incident, affected version, rollback version, and evidence in `PROJECT_STATE.md`.

## Release evidence template

- Commit: `<sha>`
- Date: `<utc>`
- Commands: `<exact commands>`
- Results: `<pass/fail counts>`
- Artifacts: `docs/openapi.json`, `docs/performance_baseline.json`
- Rollback target: `<previous sha/tag>`
