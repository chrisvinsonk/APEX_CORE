# Contributing to APEX_CORE

## Task lifecycle

1. Read `../APEX_IMPLEMENTATION_BLUEPRINT/README.md`, `AGENT_EXECUTION_LIFECYCLE.md`, `PROJECT_STATE.md`, the selected task and its referenced ADRs.
2. Select exactly one task whose dependencies are `done` with recorded evidence.
3. Inspect the repository, plan the bounded change, then implement only that task.
4. Run the task's verification commands, inspect the diff and record evidence in the task file and `PROJECT_STATE.md`.
5. Regenerate `../APEX_IMPLEMENTATION_BLUEPRINT/ROADMAP.md` with `python3 scripts/render_roadmap.py`.

Never mark a task `done` to make a dependent task ready. Never claim a benchmark, deployment or data result that was not observed.

## Branches and commits

- Default branch: `main`.
- Branch naming: `feature/<TASK-ID>-<short-slug>`, e.g. `feature/FOUND-002-backend-package`.
- Commit subject: `<TASK-ID>: <imperative summary>`, e.g. `FOUND-001: initialize repository conventions`.
- One task per branch/change set. No unrelated refactors. Local-only repository for now: no remote is configured and none may be added without explicit approval.

## Secrets and data

- Never commit credentials, API keys, cookies, private URLs, `.env` files or personal data.
- Copy environment templates from `.env.example`; keep real values in the environment or a secret store.
- External provider access is disabled by default. Tests use fixtures; do not trigger live sessions or paid APIs.
- If a secret is exposed, rotate it immediately and report it; do not only delete the file.

## Code standards

- Python: type hints, Pydantic boundary models, deterministic business logic, structured logging and pytest.
- Frontend: TypeScript strict mode, typed API client, accessible controls and explicit loading/empty/error states.
- All timestamps are UTC; units, provenance and observed/derived/estimated/simulated labels are explicit in public contracts.
- Contract, architecture and scope changes require the blueprint change-control process and an ADR where applicable.

## Verification commands

Commands grow as Stage 0 tasks land:

- Backend: `python3 -m ruff check .`, `python3 -m mypy src`, `python3 -m pytest -q tests`.
- Frontend: `npm run lint`, `npm run typecheck`, `npm run build`, `npm test -- --run`.
- Infrastructure: `docker compose config -q` after FOUND-006.
- Always: `git status --short --branch`, `git diff --check`, and a scan for secrets and unrelated files.

## Recovery

Stage 0 changes are local git commits. Roll back an unverified change with a new revert commit; do not rewrite shared history. Destructive database operations and production deployment require explicit approval and a tested backup/restore path.
