"""Contract tests for idempotent session ingestion orchestration (DATA-009)."""

from collections.abc import Sequence
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from apex.data_platform.canonical import CanonicalModel, IngestionStatus
from apex.data_platform.ingestion import IngestionRequest, SessionIngestor
from apex.data_platform.persistence import (
    ENTITY_TYPES,
    InMemoryCanonicalRepository,
    InMemoryRawPayloadStore,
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
    ProviderTransientError,
    ProviderWeatherSample,
    SessionCatalogPort,
    SessionDataPort,
    SourceRef,
    TimeRange,
    source_ref,
)
from apex.platform.logging import get_correlation_id

NOW = datetime(2026, 9, 6, 11, 0, tzinfo=UTC)
SESSION_KEY = "2026-italian-grand-prix-race"
MEETING_KEY = "2026-italian-grand-prix"
DRIVER_KEY = "44"
RAW: dict[str, str] = {
    "meetings": '{"meetings":[{"key":"2026-italian-grand-prix"}]}',
    "sessions": '{"sessions":[{"key":"2026-italian-grand-prix-race"}]}',
    "drivers": '{"drivers":[{"driver_number":44}]}',
    "laps": '{"laps":[{"lap_number":1,"lap_time_s":88.45}]}',
    "car_telemetry:44": '{"car_telemetry":[{"speed":310.5}]}',
    "weather": '{"weather":[{"air_temperature":27.5}]}',
    "race_control": '{"race_control":[{"category":"Flag"}]}',
    "pit": '{"pit":[{"lap_number":12}]}',
    "stints": '{"stints":[{"stint_number":1}]}',
}


def _source(key: str) -> SourceRef:
    return source_ref(ProviderName.FASTF1, key, NOW)


def _meeting() -> ProviderMeeting:
    return ProviderMeeting(
        provider=ProviderName.FASTF1,
        key=MEETING_KEY,
        name="Italian Grand Prix",
        circuit="Monza",
        country="Italy",
        start_at=NOW,
        source_ref=_source(MEETING_KEY),
    )


def _session() -> ProviderSession:
    return ProviderSession(
        provider=ProviderName.FASTF1,
        key=SESSION_KEY,
        meeting_key=MEETING_KEY,
        session_type="Race",
        name="Race",
        start_at=NOW,
        source_ref=_source(SESSION_KEY),
    )


def _driver() -> ProviderDriver:
    return ProviderDriver(
        provider=ProviderName.FASTF1,
        key=DRIVER_KEY,
        number=44,
        code="HAM",
        name="Lewis Hamilton",
        team_name="Ferrari",
        source_ref=_source(SESSION_KEY),
    )


def _lap(lap_time_s: float | None = 88.45) -> ProviderLap:
    return ProviderLap(
        provider=ProviderName.FASTF1,
        key=f"d{DRIVER_KEY}-l1",
        session_key=SESSION_KEY,
        driver_key=DRIVER_KEY,
        lap_number=1,
        lap_time_s=lap_time_s,
        sector_times_s=(25.1, 30.2, 33.15) if lap_time_s is not None else None,
        compound="SOFT",
        tyre_age_laps=1,
        source_ref=_source(SESSION_KEY),
    )


def _telemetry() -> ProviderTelemetrySample:
    return ProviderTelemetrySample(
        provider=ProviderName.FASTF1,
        session_key=SESSION_KEY,
        driver_key=DRIVER_KEY,
        timestamp_utc=NOW,
        speed_kph=310.5,
        throttle_pct=100,
        brake_pct=0,
        rpm=12000,
        gear=8,
        drs_state=True,
        x=12.5,
        y=-3.25,
        z=0.5,
        source_ref=_source(SESSION_KEY),
    )


def _weather() -> ProviderWeatherSample:
    return ProviderWeatherSample(
        provider=ProviderName.FASTF1,
        session_key=SESSION_KEY,
        timestamp_utc=NOW,
        air_temp_c=27.5,
        track_temp_c=41.2,
        humidity_pct=54,
        pressure=1013.2,
        wind_speed=2.1,
        wind_direction=180,
        rainfall=False,
        source_ref=_source(SESSION_KEY),
    )


def _race_control() -> ProviderRaceControlEvent:
    return ProviderRaceControlEvent(
        provider=ProviderName.FASTF1,
        session_key=SESSION_KEY,
        timestamp_utc=NOW,
        category="Flag",
        flag="YELLOW",
        message="Yellow flag",
        driver_key=DRIVER_KEY,
        lap_number=1,
        source_ref=_source(SESSION_KEY),
    )


def _pit() -> ProviderPitStop:
    return ProviderPitStop(
        provider=ProviderName.FASTF1,
        session_key=SESSION_KEY,
        driver_key=DRIVER_KEY,
        lap_number=12,
        stop_duration_s=22.4,
        lane_duration_s=24.1,
        timestamp_utc=NOW,
        source_ref=_source(SESSION_KEY),
    )


def _stint(start_lap: int = 1, end_lap: int = 12) -> ProviderStint:
    return ProviderStint(
        provider=ProviderName.FASTF1,
        session_key=SESSION_KEY,
        driver_key=DRIVER_KEY,
        stint_number=1,
        compound="SOFT",
        start_lap=start_lap,
        end_lap=end_lap,
        tyre_age_start=1,
        source_ref=_source(SESSION_KEY),
    )


class FakeCatalog:
    def __init__(self, error: ProviderError | None = None) -> None:
        self.error = error
        self.correlation_ids: list[str | None] = []

    def _check(self) -> None:
        self.correlation_ids.append(get_correlation_id())
        if self.error is not None:
            raise self.error

    def list_meetings(self, filters: CatalogFilters) -> FetchResult[ProviderMeeting]:
        self._check()
        return FetchResult(items=(_meeting(),), source_ref=_source("meetings"))

    def list_sessions(self, meeting: ProviderEntityRef) -> FetchResult[ProviderSession]:
        self._check()
        return FetchResult(items=(_session(),), source_ref=_source("sessions"))

    def list_drivers(self, session: ProviderEntityRef) -> FetchResult[ProviderDriver]:
        self._check()
        return FetchResult(items=(_driver(),), source_ref=_source("drivers"))


class FakeData:
    def __init__(self, error: ProviderError | None = None) -> None:
        self.error = error
        self.correlation_ids: list[str | None] = []
        self.laps: tuple[ProviderLap, ...] = (_lap(),)
        self.stints: tuple[ProviderStint, ...] = (_stint(),)
        self.laps_warnings: tuple[str, ...] = ()
        self.laps_partial = False

    def _check(self) -> None:
        self.correlation_ids.append(get_correlation_id())
        if self.error is not None:
            raise self.error

    def fetch_laps(
        self, session: ProviderEntityRef, filters: CatalogFilters
    ) -> FetchResult[ProviderLap]:
        self._check()
        return FetchResult(
            items=self.laps,
            source_ref=_source("laps"),
            warnings=self.laps_warnings,
            partial=self.laps_partial,
        )

    def fetch_telemetry(
        self, session: ProviderEntityRef, driver: ProviderEntityRef, window: TimeRange
    ) -> FetchResult[ProviderTelemetrySample]:
        self._check()
        return FetchResult(items=(_telemetry(),), source_ref=_source("car_telemetry"))

    def fetch_weather(self, session: ProviderEntityRef) -> FetchResult[ProviderWeatherSample]:
        self._check()
        return FetchResult(items=(_weather(),), source_ref=_source("weather"))

    def fetch_race_control(
        self, session: ProviderEntityRef
    ) -> FetchResult[ProviderRaceControlEvent]:
        self._check()
        return FetchResult(items=(_race_control(),), source_ref=_source("race_control"))

    def fetch_pit_and_stints(
        self, session: ProviderEntityRef
    ) -> tuple[FetchResult[ProviderPitStop], FetchResult[ProviderStint]]:
        self._check()
        return (
            FetchResult(items=(_pit(),), source_ref=_source("pit")),
            FetchResult(items=self.stints, source_ref=_source("stints")),
        )


class FailingRepository(InMemoryCanonicalRepository):
    def upsert(self, entity: CanonicalModel) -> bool:
        raise RuntimeError("storage unavailable")


def _request(
    raw_payloads: dict[str, str] | None = None,
    correlation_id: str | None = None,
) -> IngestionRequest:
    return IngestionRequest(
        provider=ProviderName.FASTF1,
        session_ref=ProviderEntityRef(provider=ProviderName.FASTF1, key=SESSION_KEY),
        meeting_ref=ProviderEntityRef(provider=ProviderName.FASTF1, key=MEETING_KEY),
        driver_refs=(
            ProviderEntityRef(provider=ProviderName.FASTF1, key=DRIVER_KEY),
        ),
        season_year=2026,
        raw_payloads=RAW if raw_payloads is None else raw_payloads,
        correlation_id=correlation_id,
    )


def _ingestor(
    catalog: FakeCatalog | None = None,
    data: FakeData | None = None,
    repository: InMemoryCanonicalRepository | None = None,
    raw_store: InMemoryRawPayloadStore | None = None,
) -> SessionIngestor:
    return SessionIngestor(
        catalog or FakeCatalog(),
        data or FakeData(),
        repository or InMemoryCanonicalRepository(),
        raw_store or InMemoryRawPayloadStore(),
        clock=lambda: NOW,
    )


def _snapshot(repository: InMemoryCanonicalRepository) -> dict[str, Sequence[CanonicalModel]]:
    return {name: repository.all(name) for name in ENTITY_TYPES}


def test_fakes_satisfy_declared_ports() -> None:
    assert isinstance(FakeCatalog(), SessionCatalogPort)
    assert isinstance(FakeData(), SessionDataPort)


def test_happy_path_commits_complete_canonical_graph_and_is_idempotent() -> None:
    catalog = FakeCatalog()
    data = FakeData()
    repository = InMemoryCanonicalRepository()
    raw_store = InMemoryRawPayloadStore()
    ingestor = _ingestor(catalog, data, repository, raw_store)
    request = _request(correlation_id="ing-test")

    first = ingestor.ingest(request)

    assert first.committed is True
    assert first.run.status is IngestionStatus.COMPLETED
    assert first.run.warnings == ()
    assert first.issues == ()
    assert first.run.counts == {
        "Meeting": 1,
        "Session": 1,
        "Team": 1,
        "Driver": 1,
        "Lap": 1,
        "TelemetrySample": 1,
        "WeatherSample": 1,
        "RaceControlEvent": 1,
        "PitStop": 1,
        "Stint": 1,
    }
    assert len(first.raw_payload_refs) == len(RAW)
    assert all(
        identifier == "ing-test"
        for identifier in (*catalog.correlation_ids, *data.correlation_ids)
    )
    lap_id = repository.all("Lap")[0].id
    assert len(repository.lineage_for(lap_id)) == 1

    before = _snapshot(repository)
    lineage_before = repository.lineage_for(lap_id)
    second = ingestor.ingest(request)

    assert second.run.id == first.run.id
    assert second.run.counts == first.run.counts
    assert second.raw_payload_refs == first.raw_payload_refs
    assert _snapshot(repository) == before
    assert repository.lineage_for(lap_id) == lineage_before


def test_partial_provider_results_are_surfaced_explicitly() -> None:
    data = FakeData()
    data.laps = (_lap(lap_time_s=None),)
    data.laps_warnings = ("upstream partial",)
    data.laps_partial = True

    report = _ingestor(data=data).ingest(_request())

    assert report.run.status is IngestionStatus.PARTIAL
    assert "upstream partial" in report.run.warnings
    assert any("missing channel: lap_time_s" in warning for warning in report.run.warnings)
    assert report.run.counts["Lap"] == 1


def test_invalid_canonical_entity_is_quarantined_without_writing_it() -> None:
    data = FakeData()
    data.stints = (_stint(start_lap=20, end_lap=5),)
    repository = InMemoryCanonicalRepository()

    report = _ingestor(data=data, repository=repository).ingest(_request())

    assert report.run.status is IngestionStatus.PARTIAL
    assert any(issue.entity_type == "Stint" for issue in report.issues)
    assert repository.all("Stint") == ()
    assert report.run.counts.get("issues") == 1


def test_provider_failure_does_not_corrupt_previously_ingested_data() -> None:
    repository = InMemoryCanonicalRepository()
    raw_store = InMemoryRawPayloadStore()
    data = FakeData()
    ingestor = _ingestor(data=data, repository=repository, raw_store=raw_store)
    request = _request()

    first = ingestor.ingest(request)
    before = _snapshot(repository)
    lap_id = repository.all("Lap")[0].id
    lineage_before = repository.lineage_for(lap_id)

    data.error = ProviderTransientError("provider unavailable")
    failed = ingestor.ingest(request)

    assert failed.run.status is IngestionStatus.FAILED
    assert failed.error == "ProviderTransientError"
    assert failed.committed is False
    assert failed.raw_payload_refs == ()
    assert failed.run.id == first.run.id
    assert _snapshot(repository) == before
    assert repository.lineage_for(lap_id) == lineage_before


def test_missing_raw_payloads_are_reported_as_partial() -> None:
    report = _ingestor().ingest(_request(raw_payloads={}))

    assert report.run.status is IngestionStatus.PARTIAL
    assert any("no raw payloads" in warning for warning in report.run.warnings)
    assert report.raw_payload_refs == ()


def test_commit_failure_is_reported_without_claiming_success() -> None:
    report = _ingestor(repository=FailingRepository()).ingest(_request())

    assert report.run.status is IngestionStatus.FAILED
    assert report.error == "RuntimeError"
    assert report.committed is False


def test_request_rejects_provider_mismatch_and_unknown_raw_endpoint() -> None:
    base = _request()
    mismatched = dict(base.model_dump())
    mismatched["meeting_ref"] = {
        "provider": ProviderName.OPENF1,
        "key": MEETING_KEY,
    }

    with pytest.raises(ValidationError):
        IngestionRequest.model_validate(mismatched)

    with pytest.raises(ValidationError, match="not allowed"):
        _request(raw_payloads={"admin": "{}"})


def test_ingestor_accepts_injected_clock() -> None:
    ingestor = SessionIngestor(
        FakeCatalog(),
        FakeData(),
        InMemoryCanonicalRepository(),
        InMemoryRawPayloadStore(),
        clock=lambda: NOW,
    )

    report = ingestor.ingest(_request())

    assert report.run.started_at == NOW
