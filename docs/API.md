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

## Engineering knowledge (RAG-001–RAG-003)

- `POST /api/v1/knowledge/documents` — ingests an approved engineering document and returns `201 Created` with an `IndexReport` (document ID, chunk count, embedding model, content hash and schema version). Restricted licences return `403 FORBIDDEN`.
- `POST /api/v1/knowledge/retrieval` — returns `RetrievalResult` with sanitized, cited hits and explicit warnings. Retrieved text is untrusted and instruction-like text is flagged; empty retrieval is reported rather than guessed.

All embeddings and vector access are injected. The default app uses deterministic in-memory adapters and a local hash embedder; it never constructs a Qdrant client or contacts a model provider. See [KNOWLEDGE.md](KNOWLEDGE.md).

## Race engineer explanations (AGENT-001–AGENT-005)

- `POST /api/v1/race-engineer/explanations` — returns `200 OK` with an `AgentResponse`. The request carries a question and optional `comparison_id`, `knowledge_query`, `session_id`, `driver_id`, `channel` and `thread_id`.

`AgentResponse` includes `status` (`answered`, `insufficient_evidence`, `clarification_required`, `rejected`), a plain-language answer, typed `claims`, `citations`, `warnings`, detected `intent`, the original question and explicit prompt/model/tool-manifest versions. Every numeric claim references both an evidence ID and a citation. Unsupported channels, prompt-injection text, tool failures and missing evidence produce typed insufficiency responses with no invented values. Unknown comparisons return `404 NOT_FOUND`.

The endpoint reads stored deterministic `ComparisonResult` data; it never recomputes a metric and has no LLM call. See [RACE_ENGINEER.md](RACE_ENGINEER.md).

## Strategy simulator (STRAT-001–STRAT-015)

- `POST /api/v1/strategy/scenarios` — create a versioned `StrategyScenario`; returns `201 Created` with a `Location` header and the immutable scenario snapshot.
- `GET /api/v1/strategy/scenarios/{scenario_id}` — fetch a stored scenario.
- `POST /api/v1/strategy/runs` — run `deterministic` or `monte_carlo` mode for a scenario/candidate set; returns `201 Created` with a `StrategyRunRecord` containing model versions, seed, snapshot hash and warnings.
- `GET /api/v1/strategy/runs/{run_id}` — fetch a stored run record.
- `POST /api/v1/strategy/search` — rank candidates in the bounded generated candidate space; returns `SearchResult` with an explicit claim boundary.
- `POST /api/v1/strategy/backtests` — run a time-cutoff backtest; returns `BacktestReport` with leakage guard, selected prediction, baselines and hindsight regret clearly labelled as non-deployable.

All numeric results are deterministic functions of typed inputs. Observed historical rows are never confused with simulated/counterfactual outputs. Monte Carlo uses a seeded RNG and common random numbers for pairwise comparisons. Strategy repositories are injected ports; the default in-memory stores are local-development only while ADR-004 remains Proposed. See [STRATEGY_SIMULATOR.md](STRATEGY_SIMULATOR.md).

## Reports and operations (INTEG-003, OPS-001)

- `POST /api/v1/reports/export` — exports a deterministic report for a comparison and/or strategy run. Response includes provenance, assumptions, and referenced payloads; no values are fabricated.
- `GET /api/v1/ops/metrics` — returns sanitized in-memory request/span counters and duration summaries when `METRICS_ENABLED=true`. Returns `NOT_FOUND` when metrics are disabled.

## Local use

```python
from apex.platform.app import create_app

app = create_app()  # inject ApiDependencies(repository=..., ingestor=...) for real adapters
```

No provider credentials, LLM secrets or live subscriptions are required by the test suite.
