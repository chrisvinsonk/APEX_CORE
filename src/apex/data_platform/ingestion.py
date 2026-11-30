"""Idempotent session ingestion orchestration.

The orchestrator fetches a complete snapshot through provider-neutral ports,
maps it to canonical entities, and only then writes to the repositories. A
provider failure therefore cannot partially overwrite previously ingested
data. Run IDs are derived from the request and raw payloads, so identical
re-ingestion reuses the same identity and produces no new canonical rows or
lineage facts.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeVar, cast

from pydantic import Field

from apex.data_platform.canonical import (
    CanonicalModel,
    DataIngestionRun,
    IngestionStatus,
    TelemetrySample,
    canonical_id,
)
from apex.data_platform.mapping import (
    CanonicalMapper,
    MappingIssue,
    MappingResult,
    ValidationLimits,
    map_fetch_result,
)
from apex.data_platform.persistence import (
    CanonicalRepositoryPort,
    InMemoryRawPayloadStore,
    LineageEntry,
    RawPayload,
    RawPayloadStorePort,
    raw_payload_ref,
)
from apex.data_platform.ports import (
    CatalogFilters,
    FetchResult,
    ProviderDriver,
    ProviderEntityRef,
    ProviderError,
    ProviderLap,
    ProviderMeeting,
    ProviderName,
    ProviderPitStop,
    ProviderRaceControlEvent,
    ProviderSession,
    ProviderStint,
    ProviderTelemetrySample,
    ProviderWeatherSample,
    SessionCatalogPort,
    SessionDataPort,
    StrictModel,
    TimeRange,
)
from apex.platform.logging import bind_correlation_id, get_correlation_id

LOG = logging.getLogger("apex.data_platform.ingestion")
RAW_ENDPOINTS = frozenset(
    {
        "meetings",
        "sessions",
        "drivers",
        "laps",
        "car_telemetry",
        "weather",
        "race_control",
        "pit",
        "stints",
    }
)
T = TypeVar("T", bound=StrictModel)


class IngestionRequest(StrictModel):
    """A provider-neutral request for one historical session ingestion."""

    provider: ProviderName
    session_ref: ProviderEntityRef
    meeting_ref: ProviderEntityRef
    driver_refs: tuple[ProviderEntityRef, ...] = ()
    season_year: int = Field(ge=1950, le=2100)
    filters: CatalogFilters = Field(default_factory=CatalogFilters)
    window: TimeRange = Field(default_factory=TimeRange)
    raw_payloads: dict[str, str] = Field(default_factory=dict)
    correlation_id: str | None = None

    def model_post_init(self, __context: object) -> None:
        for reference in (self.session_ref, self.meeting_ref, *self.driver_refs):
            if reference.provider is not self.provider:
                raise ValueError("all provider references must match request.provider")
        for key, body in self.raw_payloads.items():
            endpoint = key.split(":", 1)[0]
            if endpoint not in RAW_ENDPOINTS:
                raise ValueError(f"raw payload endpoint not allowed: {endpoint}")
            if not body:
                raise ValueError(f"raw payload body is empty: {key}")


class IngestionReport(StrictModel):
    """Result of one orchestrated ingestion attempt."""

    run: DataIngestionRun
    issues: tuple[MappingIssue, ...] = ()
    raw_payload_refs: tuple[str, ...] = ()
    committed: bool = False
    error: str | None = None


@dataclass(frozen=True)
class _Snapshot:
    meetings: FetchResult[ProviderMeeting]
    sessions: FetchResult[ProviderSession]
    drivers: FetchResult[ProviderDriver]
    laps: FetchResult[ProviderLap]
    telemetry: Mapping[str, FetchResult[ProviderTelemetrySample]]
    weather: FetchResult[ProviderWeatherSample]
    race_control: FetchResult[ProviderRaceControlEvent]
    pits: FetchResult[ProviderPitStop]
    stints: FetchResult[ProviderStint]


class SessionIngestor:
    """Coordinate fetch, mapping, retention and idempotent commit."""

    def __init__(
        self,
        catalog: SessionCatalogPort,
        data: SessionDataPort,
        repository: CanonicalRepositoryPort,
        raw_store: RawPayloadStorePort | None = None,
        limits: ValidationLimits | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._catalog = catalog
        self._data = data
        self._repository = repository
        self._raw_store = raw_store if raw_store is not None else InMemoryRawPayloadStore()
        self._limits = limits
        self._clock = clock if clock is not None else lambda: datetime.now(tz=UTC)

    def ingest(self, request: IngestionRequest) -> IngestionReport:
        started_at = self._clock()
        run_id = _run_id(request)
        with bind_correlation_id(request.correlation_id or run_id):
            LOG.info(
                "ingestion_started run_id=%s provider=%s session=%s correlation_id=%s",
                run_id,
                request.provider.value,
                request.session_ref.key,
                get_correlation_id(),
            )
            try:
                snapshot = self._collect(request)
            except ProviderError as exc:
                LOG.warning(
                    "ingestion_provider_failure run_id=%s provider=%s error=%s "
                    "correlation_id=%s",
                    run_id,
                    request.provider.value,
                    type(exc).__name__,
                    get_correlation_id(),
                )
                return IngestionReport(
                    run=_run(
                        request, run_id, started_at, IngestionStatus.FAILED, self._clock()
                    ),
                    error=type(exc).__name__,
                )

            mapper = CanonicalMapper(ingestion_run_id=run_id, limits=self._limits)
            entities, issues, warnings = self._map(request, snapshot, mapper, run_id)
            status = (
                IngestionStatus.PARTIAL
                if warnings or issues or _is_partial(snapshot)
                else IngestionStatus.COMPLETED
            )
            run = _run(request, run_id, started_at, status, self._clock()).model_copy(
                update={
                    "counts": _counts(entities, issues),
                    "warnings": tuple(warnings),
                    "finished_at": self._clock(),
                }
            )

            try:
                raw_refs = self._save_raw(request, run_id, started_at)
                for entity in entities:
                    self._repository.upsert(entity)
                    self._record_lineage(entity, raw_refs, run_id, started_at)
            except Exception as exc:
                LOG.warning(
                    "ingestion_commit_failure run_id=%s error=%s correlation_id=%s",
                    run_id,
                    type(exc).__name__,
                    get_correlation_id(),
                )
                return IngestionReport(
                    run=_run(
                        request, run_id, started_at, IngestionStatus.FAILED, self._clock()
                    ),
                    issues=tuple(issues),
                    error=type(exc).__name__,
                )

            LOG.info(
                "ingestion_committed run_id=%s status=%s entities=%d correlation_id=%s",
                run_id,
                status.value,
                len(entities),
                get_correlation_id(),
            )
            return IngestionReport(
                run=run,
                issues=tuple(issues),
                raw_payload_refs=tuple(sorted(raw_refs.values())),
                committed=True,
            )

    def _collect(self, request: IngestionRequest) -> _Snapshot:
        meetings = self._catalog.list_meetings(request.filters)
        sessions = self._catalog.list_sessions(request.meeting_ref)
        drivers = self._catalog.list_drivers(request.session_ref)
        laps = self._data.fetch_laps(request.session_ref, request.filters)
        weather = self._data.fetch_weather(request.session_ref)
        race_control = self._data.fetch_race_control(request.session_ref)
        pits, stints = self._data.fetch_pit_and_stints(request.session_ref)
        telemetry = {
            driver.key: self._data.fetch_telemetry(
                request.session_ref, driver, request.window
            )
            for driver in request.driver_refs
        }
        return _Snapshot(
            meetings=meetings,
            sessions=sessions,
            drivers=drivers,
            laps=laps,
            telemetry=telemetry,
            weather=weather,
            race_control=race_control,
            pits=pits,
            stints=stints,
        )

    def _map(
        self,
        request: IngestionRequest,
        snapshot: _Snapshot,
        mapper: CanonicalMapper,
        run_id: str,
    ) -> tuple[
        list[CanonicalModel], list[MappingIssue], list[str]
    ]:
        entities: list[CanonicalModel] = []
        issues: list[MappingIssue] = []
        warnings: list[str] = []
        refs = _computed_raw_refs(request, run_id)
        if not request.raw_payloads:
            warnings.append("no raw payloads supplied; lineage cannot be linked")

        def extend(result: MappingResult[Any]) -> None:
            entities.extend(entity for entity in result.items if isinstance(entity, CanonicalModel))
            issues.extend(result.issues)
            warnings.extend(result.warnings)
            for issue in result.issues:
                warnings.append(f"quarantined {issue.entity_type}: {issue.reason_code}")

        season_id = provider_ref(request.provider, f"season:{request.season_year}")
        meeting_id = canonical_id(request.provider, "meeting", request.meeting_ref.key)
        meeting = _select(snapshot.meetings.items, request.meeting_ref.key)
        if meeting is not None:
            extend(
                mapper.map_meeting(
                    _attach(meeting, refs.get("meetings")), season_id
                )
            )
        else:
            warnings.append("meeting not returned by catalog; using provider reference")

        session_id = canonical_id(request.provider, "session", request.session_ref.key)
        session = _select(snapshot.sessions.items, request.session_ref.key)
        if session is not None:
            extend(mapper.map_session(_attach(session, refs.get("sessions")), meeting_id))
        else:
            warnings.append("session not returned by catalog; using provider reference")

        team_ids: dict[str, str] = {}
        driver_ids: dict[str, str] = {}
        for driver in snapshot.drivers.items:
            attached_driver = _attach(driver, refs.get("drivers"))
            if driver.team_name and driver.team_name not in team_ids:
                team_result = mapper.map_team(attached_driver)
                extend(team_result)
                if team_result.items:
                    team_ids[driver.team_name] = team_result.items[0].id
            driver_result = mapper.map_driver(
                attached_driver,
                team_ids.get(driver.team_name) if driver.team_name else None,
            )
            extend(driver_result)
            if driver_result.items:
                driver_ids[driver.key] = driver_result.items[0].id
        if not snapshot.drivers.items:
            warnings.append("catalog returned no drivers; session data keeps provider references")
        for reference in request.driver_refs:
            driver_ids.setdefault(
                reference.key, canonical_id(request.provider, "driver", reference.key)
            )

        def telemetry_mapper(
            driver_key: str,
        ) -> Callable[[ProviderTelemetrySample], MappingResult[TelemetrySample]]:
            def map_item(item: ProviderTelemetrySample) -> MappingResult[TelemetrySample]:
                return mapper.map_telemetry(
                    item, session_id, driver_ids.get(driver_key, "")
                )

            return map_item

        laps = _attach_result(snapshot.laps, refs.get("laps"))
        extend(
            map_fetch_result(
                laps,
                lambda item: mapper.map_lap(
                    item, session_id, driver_ids.get(item.driver_key, "")
                ),
            )
        )

        for driver_key, telemetry_result in snapshot.telemetry.items():
            raw_ref = refs.get(f"car_telemetry:{driver_key}", refs.get("car_telemetry"))
            attached_telemetry = _attach_result(telemetry_result, raw_ref)
            extend(
                map_fetch_result(
                    attached_telemetry,
                    telemetry_mapper(driver_key),
                )
            )

        extend(
            map_fetch_result(
                _attach_result(snapshot.weather, refs.get("weather")),
                lambda item: mapper.map_weather(item, session_id),
            )
        )
        extend(
            map_fetch_result(
                _attach_result(snapshot.race_control, refs.get("race_control")),
                lambda item: mapper.map_race_control(item, session_id),
            )
        )
        extend(
            map_fetch_result(
                _attach_result(snapshot.pits, refs.get("pit")),
                lambda item: mapper.map_pit_stop(
                    item, session_id, driver_ids.get(item.driver_key, "")
                ),
            )
        )
        extend(
            map_fetch_result(
                _attach_result(snapshot.stints, refs.get("stints")),
                lambda item: mapper.map_stint(
                    item, session_id, driver_ids.get(item.driver_key, "")
                ),
            )
        )
        return entities, issues, warnings

    def _save_raw(
        self, request: IngestionRequest, run_id: str, retrieved_at: datetime
    ) -> dict[str, str]:
        return {
            key: self._raw_store.save(_raw_payload(request, key, run_id, retrieved_at))
            for key in sorted(request.raw_payloads)
        }

    def _record_lineage(
        self,
        entity: CanonicalModel,
        raw_refs: Mapping[str, str],
        run_id: str,
        recorded_at: datetime,
    ) -> None:
        provenance = entity.provenance
        raw_ref = provenance.raw_payload_ref or next(iter(raw_refs.values()), None)
        if raw_ref is None:
            LOG.warning(
                "ingestion_lineage_skipped run_id=%s entity=%s", run_id, entity.id
            )
            return
        self._repository.record_lineage(
            LineageEntry(
                entity_type=type(entity).__name__,
                entity_id=entity.id,
                provider=provenance.provider,
                raw_payload_ref=raw_ref,
                ingestion_run_id=run_id,
                mapping_version=provenance.mapping_version,
                recorded_at=recorded_at,
            )
        )


def _run(
    request: IngestionRequest,
    run_id: str,
    started_at: datetime,
    status: IngestionStatus,
    finished_at: datetime,
) -> DataIngestionRun:
    return DataIngestionRun(
        id=run_id,
        provider=request.provider,
        session_ref=request.session_ref.key,
        started_at=started_at,
        finished_at=finished_at,
        status=status,
    )


def _run_id(request: IngestionRequest) -> str:
    fingerprint = json.dumps(
        {
            "provider": request.provider.value,
            "meeting": request.meeting_ref.key,
            "session": request.session_ref.key,
            "drivers": sorted(reference.key for reference in request.driver_refs),
            "season_year": request.season_year,
            "filters": json.loads(request.filters.model_dump_json()),
            "window": json.loads(request.window.model_dump_json()),
            "raw": [[key, body] for key, body in sorted(request.raw_payloads.items())],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
    return f"ing-{digest[:20]}"


def _computed_raw_refs(request: IngestionRequest, run_id: str) -> dict[str, str]:
    retrieved_at = datetime.fromtimestamp(0, tz=UTC)
    return {
        key: raw_payload_ref(_raw_payload(request, key, run_id, retrieved_at))
        for key in request.raw_payloads
    }


def _raw_payload(
    request: IngestionRequest, key: str, run_id: str, retrieved_at: datetime
) -> RawPayload:
    endpoint = key.split(":", 1)[0]
    return RawPayload.create(
        provider=request.provider,
        provider_key=f"{request.session_ref.key}:{key}",
        endpoint=endpoint,
        body=request.raw_payloads[key],
        retrieved_at=retrieved_at,
        ingestion_run_id=run_id,
    )


def _attach(item: T, raw_ref: str | None) -> T:
    if raw_ref is None:
        return item
    source = cast(Any, item).source_ref
    attached = cast(Any, item).model_copy(
        update={
            "source_ref": source.model_copy(update={"raw_payload_ref": raw_ref})
        }
    )
    return cast(T, attached)


def _attach_result(result: FetchResult[T], raw_ref: str | None) -> FetchResult[T]:
    if raw_ref is None:
        return result
    return result.model_copy(
        update={"items": tuple(_attach(item, raw_ref) for item in result.items)}
    )


def _select(items: Sequence[T], key: str) -> T | None:
    return next((item for item in items if getattr(item, "key", None) == key), None)


def _is_partial(snapshot: _Snapshot) -> bool:
    results: list[FetchResult[Any]] = [
        snapshot.meetings,
        snapshot.sessions,
        snapshot.drivers,
        snapshot.laps,
        snapshot.weather,
        snapshot.race_control,
        snapshot.pits,
        snapshot.stints,
        *snapshot.telemetry.values(),
    ]
    return any(result.partial for result in results)


def _counts(entities: Sequence[CanonicalModel], issues: Sequence[MappingIssue]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entity in entities:
        name = type(entity).__name__
        counts[name] = counts.get(name, 0) + 1
    if issues:
        counts["issues"] = len(issues)
    return counts


def provider_ref(provider: ProviderName, key: str) -> str:
    """Stable provider-qualified parent reference."""
    return f"{provider.value}:{key}"
