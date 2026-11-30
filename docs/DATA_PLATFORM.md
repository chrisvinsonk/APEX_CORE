# Data platform contracts

The data platform lives in `apex.data_platform`. It owns provider adapters, canonical schemas, raw payload retention, mapping, idempotent ingestion, quality reporting and cache/rate-limit controls. Domain modules never import provider SDKs or another module's internal models.

## Provider ports (DATA-001)

- `SessionCatalogPort`: `list_meetings(filters)`, `list_sessions(meeting)`, `list_drivers(session)`.
- `SessionDataPort`: `fetch_laps`, `fetch_telemetry`, `fetch_weather`, `fetch_race_control`, `fetch_pit_and_stints`.
- Every port returns a `FetchResult[T]` with typed items, optional `SourceRef` lineage, warnings and an explicit `partial` flag. Missing upstream values stay `None`; nothing is fabricated.
- Failures are classified as `ProviderTransientError` (retryable), `ProviderPermanentError` (do not retry) or `ProviderValidationError` (quarantine the record).
- Boundary DTOs are frozen Pydantic models with `extra="forbid"`, timezone-aware UTC timestamps and bounded numeric ranges. `SCHEMA_VERSION` is carried on every `SourceRef`.
- Units follow `docs/02_domain/UNITS_AND_SEMANTICS.md` in the blueprint: speed km/h, distance metres, time seconds, temperature Celsius, throttle/brake percentage, lap time seconds as a number.

Adapters are injected into orchestration code, so tests use fake clients and committed fixtures. No live provider access, credential or sponsored feature is required to run the suite.

## Canonical schemas (DATA-004)

`apex.data_platform.canonical` defines versioned Pydantic models for Season, Meeting, Session, Driver, Team, Lap, TelemetrySample, WeatherSample, PitStop, Stint, RaceControlEvent and DataIngestionRun. Every source-backed row has deterministic `id`, `schema_version`, `classification` (`observed`/`normalized`/`derived`/`estimated`/`simulated`), `provenance` (provider, provider key, source timestamp, ingestion run, raw payload ref, mapping version) and `quality_flags`. Units are encoded in field names (seconds, km/h, metres, Celsius, percent). `Metric` is the envelope for later derived values: `value`, `unit`, `method_version`, `source_refs`, `quality_flags` and optional uncertainty. Simulation entities are owned by the strategy stage and are not defined here.

## Canonical mapping and validation (DATA-008)

`apex.data_platform.mapping.CanonicalMapper` maps frozen provider DTOs to versioned canonical entities with deterministic IDs (`<provider>:<entity_type>:<provider-key-or-natural-key>`), observed classification, source provenance and explicit quality flags. Required parent identifiers, out-of-domain values and validation failures are quarantined as typed `MappingIssue` records with sanitized `invalid_fields=<field>` or `missing_identifier` reason codes; no upstream value is invented. Configurable plausibility limits (`ValidationLimits`, injected) flag suspicious values as `out_of_range` while retaining the observed value. Duplicate entity IDs within a mapper are quarantined as `duplicate`, and `map_fetch_result` preserves provider warnings and `partial` flags. Mapped entities are accepted unchanged by `CanonicalRepositoryPort`; a repository contract test verifies idempotent upsert and lineage linkage.

## FastF1 catalog adapter (DATA-002)

`apex.data_platform.fastf1.FastF1CatalogAdapter` implements `SessionCatalogPort` against a narrow `FastF1Client` protocol (`get_events`, `get_sessions`, `get_drivers`). Stable keys use `<year>-<event-slug>` for meetings and `<meeting-key>-<session-slug>` for sessions. Timezone-naive source dates are ignored with a warning rather than assumed to be UTC; missing rows are skipped with warnings and `partial=True`. Client timeouts/connection errors map to `ProviderTransientError`, other failures to `ProviderPermanentError`.

`FastF1SdkClient` is an optional lazy SDK binding. It imports FastF1 only when constructed and raises an actionable `ProviderPermanentError` when the SDK is unavailable. Its live path was not executed here: no live provider access is authorized for this work.

### FastF1 session data (DATA-006)

`FastF1SessionDataAdapter` implements `SessionDataPort` against a `FastF1DataClient` protocol (`get_laps`, `get_telemetry`, `get_weather`, `get_race_control`, `get_pit_and_stints`). Session keys use `<year>-<event-slug>-<session-slug>`. Durations are seconds (pandas `Timedelta` values are converted via `total_seconds()`), speeds km/h, temperatures Celsius, throttle/brake percent; coordinates stay in the source frame and are not labelled metres. SDK relative `Time` values become UTC only when the session exposes a timezone-aware start; otherwise a `ProviderValidationError` is raised instead of guessing. Missing/invalid rows become `None` with warnings/`partial=True`, and out-of-range DTO values are skipped with an `invalid_fields=<field>` reason code. `max_samples` (injected, default 10,000) is a local safety cap, not a provider limit. `FastF1SdkDataClient` is optional and lazy; its live path was not executed here.

## OpenF1 catalog adapter (DATA-003)

`apex.data_platform.openf1.OpenF1CatalogAdapter` implements `SessionCatalogPort` against an `OpenF1Client` JSON protocol. Meeting/session/driver keys are the provider's numeric IDs as strings. Queries are limited to the `meetings`, `sessions` and `drivers` endpoints; name and date filters are applied locally so no undocumented query parameters are assumed. ISO timestamps with offsets are converted to UTC; naive timestamps are ignored with a warning. 4xx responses are permanent errors, 5xx/timeouts are transient errors. `OpenF1HttpClient` is historical/free-only, requires HTTPS, uses a bounded timeout and does not handle credentials or sponsored live access.

### OpenF1 session data (DATA-007)

`OpenF1SessionDataAdapter` implements `SessionDataPort` against the same JSON protocol. Allowed historical endpoints are `laps`, `car_telemetry`, `weather`, `race_control`, `pit` and `stints`; the HTTP client rejects anything else. Native OpenF1 field names are mapped to the provider DTOs with fallbacks (`lap_duration`/`lap_time_s`, `speed`/`speed_kph`, `n_gear`/`gear`, `date`/`timestamp_utc`, `lap_start`/`start_lap`, etc.). Timestamps must be timezone-aware ISO values; naive/unparseable/missing dates are ignored with warnings and never treated as UTC. Speeds km/h, durations seconds, temperatures Celsius, throttle/brake percent; pressure keeps the source-defined unit and coordinates stay in the source frame. `drs` is converted to a boolean from its numeric state, and invalid DTO ranges are skipped with an `invalid_fields=<field>` reason code. `max_samples` (injected, default 10,000) is a local safety cap, not a provider rate limit. Live/sponsored access is not implemented.

## Raw persistence and lineage (DATA-005)

`apex.data_platform.persistence` provides `RawPayloadStorePort` and `CanonicalRepositoryPort` with in-memory implementations for tests and file-backed implementations for local development while ADR-004 (PostgreSQL system of record) remains Proposed. Raw provider bodies are retained verbatim and addressed by a SHA-256 content hash (`<provider>/<hash>.json`); `RawPayload.create` computes the hash, and load validates it so tampered or truncated files are rejected with a warning rather than silently used. Provider keys are indexed for lookup, writes are atomic via temporary-file replacement, and path traversal in load refs is refused.

Canonical rows are upserted by `(entity_type, id)`: an unchanged entity returns `False` (no write), so re-ingestion is idempotent. `LineageEntry` links an entity to a provider, raw payload reference, ingestion run and mapping version; repeated facts are deduplicated, while a new run or mapping version records a distinct fact. Corrupt store files are logged and skipped on reload; no value is inferred. The local root is injected as a `Path` and resolved from `APEX_DATA_DIR` (default `.apex/data`) by `data_root_from_env`; no credentials or provider limits are hardcoded.

## Idempotent ingestion orchestration (DATA-009)

`apex.data_platform.ingestion.SessionIngestor` coordinates `SessionCatalogPort`, `SessionDataPort`, `CanonicalMapper`, `RawPayloadStorePort` and `CanonicalRepositoryPort`. It fetches a complete provider snapshot first, maps it to canonical entities, and only then writes raw payloads, entities and lineage. A provider failure therefore leaves previously ingested data untouched; the returned `IngestionReport` has `status=FAILED`, `committed=False` and a sanitized error type. The run ID is derived from the request (provider references, season, filters, time window and raw payload bodies), so identical re-ingestion reuses the same identity, produces no new canonical rows or lineage facts, and yields the same deterministic report.

`IngestionRequest` requires provider-consistent references and allowlisted raw payload keys (`<endpoint>` or `<endpoint>:<driver>`); verbatim bodies are retained through the existing SHA-256 raw store. Missing catalog entities, absent raw payloads, upstream warnings, missing channels and quarantined mapping issues make the report `PARTIAL` and are listed in `run.warnings`/`issues`; no value is inferred. Correlation IDs are bound for the whole attempt and included in structured logs. Repository writes are idempotent by canonical ID, but the file-backed store remains local-development only and is not a cross-file transaction; a repository failure is reported as `FAILED` without claiming a complete commit.

## Coverage and quality reports (DATA-010)

`apex.data_platform.quality.QualityReporter` builds `SessionQualityReport` from canonical rows and optional `IngestionReport` values; it never creates or mutates entities. `CoverageExpectation` supplies the session ID, provider, driver IDs, reportable entity types and optional telemetry thresholds (`min_telemetry_samples`, `max_telemetry_gap_s`) as configuration rather than upstream claims. Entity and per-driver counts are observed counts; absent types and driver/type pairs are listed in `missing_entity_types` and `missing_driver_entities` with `partial=True`. Quality flags (including `missing_channel`, `out_of_range`, `timestamp_gap` and `sparse_samples`), quarantined issue reason codes and ingestion warnings are aggregated without payload values. Derived gap values come only from observed UTC timestamps, and the report carries a generated-at UTC timestamp from an injected clock.

## Provider cache and rate-limit controls (DATA-011)

`apex.data_platform.controls.ProviderGateway` wraps any provider call with an optional TTL/LRU cache, a rolling-window rate limiter and bounded retry for `ProviderTransientError` only. `GuardedSessionCatalog` and `GuardedSessionData` apply the controls to the existing ports, so both FastF1 and OpenF1 adapters can be wrapped without changing their implementations. All policies (`ProviderControlPolicy`, `RetryPolicy`, `RateLimitPolicy`) are injected; defaults disable caching and rate limiting and do not encode any upstream limit. Backoff is deterministic exponential with an operator-supplied cap, and clocks/sleepers are injected so tests never wait. Permanent and validation errors are never retried. Logs include provider, operation, attempt count, wait time and correlation ID, but never payload values or credentials.

## Fixture-backed ingestion integration tests (DATA-012)

`tests/test_ingestion_integration.py` is the executable Stage 1 data exit gate. Checked-in OpenF1 responses under `tests/fixtures/openf1/` are served by a fake JSON client to the **real** `OpenF1CatalogAdapter` and `OpenF1SessionDataAdapter`, which are wired into `SessionIngestor` with `FileSystemCanonicalRepository` and `FileSystemRawPayloadStore` rooted in a pytest temporary directory. No live provider is contacted, and clocks are injected. The suite asserts: (1) a historical session ingests end-to-end into a complete canonical graph with verbatim raw files and lineage, and produces a complete quality report; (2) re-ingestion through fresh repository instances reuses the run ID and adds no canonical rows, lineage facts or raw files; (3) partial fixtures yield `PARTIAL` with explicit skip/missing-channel/unparseable-timestamp warnings and no fabricated values; (4) a transient provider failure after a successful ingest leaves all canonical rows and lineage unchanged; (5) empty provider responses are reported explicitly without inferred rows; and (6) correlation IDs are bound in logs while payload values are not logged. These are test artifacts only; no benchmark or accuracy claim is made.
