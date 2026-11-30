# Phase 1 API contracts

All routes use the `/api/v1` prefix, JSON request/response bodies and timezone-aware UTC ISO-8601 timestamps. The generated schema is checked in as [openapi.json](openapi.json) and verified in CI by `python scripts/export_openapi.py` followed by `git diff --exit-code -- docs/openapi.json`.

## Error envelope

Every failure returns `{code, message, details, request_id}`. Codes are listed in `ErrorCode` (`VALIDATION_ERROR`, `NOT_FOUND`, `SOURCE_UNAVAILABLE`, `DATA_INSUFFICIENT`, etc.); `request_id` is the active correlation ID from `X-Correlation-ID`. Validation `details` contain field paths, messages and error types only — never submitted values, raw payloads or credentials.

## Catalog (API-001)

- `GET /api/v1/seasons?limit=&offset=` — paginated canonical seasons.
- `GET /api/v1/meetings?season=&limit=&offset=` — `season` is a four-digit year; unknown years return an empty page.
- `GET /api/v1/sessions?meeting_id=&limit=&offset=` — sessions for one canonical meeting; an unknown meeting returns `NOT_FOUND`.

Responses are `Page[T]` with `items`, `total`, `limit` and `offset`; item schemas are the versioned canonical models with `schema_version` and provenance. Queries are read-only and performed by `CatalogService` over an injected `CanonicalRepositoryPort`.

## Ingestion jobs (API-002)

- `POST /api/v1/ingestions` — requires an `Idempotency-Key` header; returns `202 Accepted` with a queued `IngestionJob`.
- `GET /api/v1/ingestions/{job_id}` — returns the current job record.

`IngestionJob` records `job_id`, `status`, `provider`, `session_ref`, `created_at`, `started_at`, `finished_at`, `input_hash`, `correlation_id`, `actor`, `retry_count`, `counts`, `warnings` and a sanitized `error` type. States follow the blueprint: `queued`, `running`, `succeeded`, `partial`, `failed`, `cancelled`. Replaying the same key and body reuses the job; a failed job can be retried and records the increment. Job execution calls the injected `IngestorPort` with structured logs bound to the correlation ID. The default application has no ingestor and returns `SOURCE_UNAVAILABLE`, so no live provider is contacted accidentally.

The in-memory job registry is local-development only; ADR-004 (PostgreSQL system of record) remains Proposed.

## Telemetry comparisons (API-003)

- `POST /api/v1/telemetry/comparisons` — validates canonical session/lap references, builds a deterministic comparison and returns `201 Created` with `comparison_id` and a `Location` header.
- `GET /api/v1/telemetry/comparisons/{comparison_id}` — returns the stored result.

The request supplies `session_id`, optional `driver_id`, lap numbers and lap-keyed sample windows (`SampleRow` DTOs). Canonical Stage 1 telemetry has no `lap_number`, so assigning samples to laps here would fabricate data; the API accepts explicit windows instead. Optional `comparability`, `alignment`, `interpolation` and `corner_config` policies are injected and versioned.

`ComparisonResult` includes `status` (`completed`, `partial`, `insufficient`, `rejected`), `AlignmentGrid` (mode, resolution, coordinate field), per-channel `ChannelTrace` values, units, method, validity masks and coverage, `LapDeltaReport` with `Metric` envelopes, corner observations and warnings. The delta convention is `comparison - reference`. Rejected laps and empty grids return a typed result with no metrics; they are not HTTP errors. Identical requests produce the same `comparison_id` and result.

See [TELEMETRY.md](TELEMETRY.md) for units, alignment and quality semantics.

## Local use

```python
from apex.platform.app import create_app

app = create_app()  # inject ApiDependencies(repository=..., ingestor=...) for real adapters
```

No provider credentials, LLM secrets or live subscriptions are required by the test suite.
