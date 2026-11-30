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
