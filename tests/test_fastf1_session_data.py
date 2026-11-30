"""Fixture-backed tests for the FastF1 lap and telemetry adapter (DATA-006)."""

import builtins
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import pytest

from apex.data_platform.fastf1 import (
    FastF1DataClient,
    FastF1SdkDataClient,
    FastF1SessionDataAdapter,
    create_fastf1_data,
)
from apex.data_platform.ports import (
    CatalogFilters,
    ProviderEntityRef,
    ProviderError,
    ProviderName,
    ProviderPermanentError,
    ProviderTransientError,
    ProviderValidationError,
    SessionDataPort,
    TimeRange,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
SESSION = ProviderEntityRef(provider=ProviderName.FASTF1, key="2026-italian-grand-prix-race")
DRIVER = ProviderEntityRef(provider=ProviderName.FASTF1, key="44")
LAPS: list[dict[str, object]] = [
    {
        "driver_number": 44,
        "lap_number": 1,
        "lap_time_s": 88.45,
        "sector_times_s": [25.1, 30.2, 33.15],
        "compound": "SOFT",
        "tyre_age_laps": 1,
        "is_pit_in": False,
        "is_pit_out": True,
    },
    {"driver_number": 44, "lap_number": 2, "lap_time_s": 0},
    {"driver_number": 44},
    {"driver_number": 44, "lap_number": 3, "lap_time_s": 89.2, "tyre_age_laps": -1},
]
TELEMETRY: list[dict[str, object]] = [
    {
        "timestamp_utc": "2026-09-06T11:00:00Z",
        "speed_kph": 310.5,
        "throttle_pct": 100,
        "brake_pct": 0,
        "rpm": 12000,
        "gear": 8,
        "drs_state": True,
        "x": 12.5,
        "y": -3.25,
        "z": 0.5,
    },
    {
        "time_s": 2.5,
        "session_start_utc": "2026-09-06T11:00:00Z",
        "speed_kph": 299.0,
        "throttle_pct": 98,
    },
    {"timestamp_utc": "2026-09-06T11:00:03Z", "throttle_pct": 101},
    {"timestamp_utc": "2026-09-06T11:00:04"},
    {"timestamp_utc": "2026-09-06T10:59:00Z", "speed_kph": 200},
]
WEATHER: list[dict[str, object]] = [
    {
        "timestamp_utc": "2026-09-06T11:00:00Z",
        "air_temp_c": 27.5,
        "track_temp_c": 41.2,
        "humidity_pct": 54,
        "pressure": 1013.2,
        "wind_speed": 2.1,
        "wind_direction": 180,
        "rainfall": False,
    },
    {"timestamp_utc": "not-a-date", "air_temp_c": 28.0},
]
RACE_CONTROL: list[dict[str, object]] = [
    {
        "timestamp_utc": "2026-09-06T11:02:00Z",
        "category": "Flag",
        "flag": "YELLOW",
        "message": "Yellow flag in sector 2",
        "driver_number": 44,
        "lap_number": 2,
    },
    {"timestamp_utc": None, "message": "no time"},
]
PITS: list[dict[str, object]] = [
    {
        "driver_number": 44,
        "lap_number": 12,
        "stop_duration_s": 22.4,
        "lane_duration_s": 24.1,
        "timestamp_utc": "2026-09-06T11:12:00Z",
    },
    {"driver_number": 44, "lap_number": 13, "stop_duration_s": -1},
]
STINTS: list[dict[str, object]] = [
    {"driver_number": 44, "stint_number": 1, "compound": "SOFT", "start_lap": 1, "end_lap": 12},
    {"driver_number": 44, "stint_number": 2, "start_lap": 20, "end_lap": 5},
]


class FakeFastF1DataClient:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def _check(self) -> None:
        if self.error is not None:
            raise self.error

    def get_laps(
        self, year: int, event_slug: str, session_slug: str
    ) -> Sequence[dict[str, object]]:
        self.calls.append(("laps", (year, event_slug, session_slug)))
        self._check()
        return LAPS

    def get_telemetry(
        self, year: int, event_slug: str, session_slug: str, driver_key: str
    ) -> Sequence[dict[str, object]]:
        self.calls.append(("telemetry", (year, event_slug, session_slug, driver_key)))
        self._check()
        return TELEMETRY

    def get_weather(
        self, year: int, event_slug: str, session_slug: str
    ) -> Sequence[dict[str, object]]:
        self.calls.append(("weather", (year, event_slug, session_slug)))
        self._check()
        return WEATHER

    def get_race_control(
        self, year: int, event_slug: str, session_slug: str
    ) -> Sequence[dict[str, object]]:
        self.calls.append(("race_control", (year, event_slug, session_slug)))
        self._check()
        return RACE_CONTROL

    def get_pit_and_stints(
        self, year: int, event_slug: str, session_slug: str
    ) -> tuple[Sequence[dict[str, object]], Sequence[dict[str, object]]]:
        self.calls.append(("pit_and_stints", (year, event_slug, session_slug)))
        self._check()
        return PITS, STINTS


def _adapter(
    client: FakeFastF1DataClient | None = None, max_samples: int = 10_000
) -> FastF1SessionDataAdapter:
    return FastF1SessionDataAdapter(
        client or FakeFastF1DataClient(), clock=lambda: NOW, max_samples=max_samples
    )


def test_adapter_satisfies_session_data_port() -> None:
    assert isinstance(_adapter(), SessionDataPort)
    assert isinstance(FakeFastF1DataClient(), FastF1DataClient)


def test_fetch_laps_maps_units_provenance_and_partial_rows() -> None:
    client = FakeFastF1DataClient()
    result = _adapter(client).fetch_laps(SESSION, CatalogFilters(season_year=2026))

    assert client.calls[0] == ("laps", (2026, "italian-grand-prix", "race"))
    assert len(result.items) == 2
    first = result.items[0]
    assert first.provider is ProviderName.FASTF1
    assert first.key == "2026-italian-grand-prix-race-d44-l1"
    assert first.session_key == SESSION.key
    assert first.driver_key == "44"
    assert first.lap_time_s == 88.45
    assert first.sector_times_s == (25.1, 30.2, 33.15)
    assert first.compound == "SOFT"
    assert first.tyre_age_laps == 1
    assert first.is_pit_out is True
    assert first.source_ref.retrieved_at == NOW
    assert result.items[1].lap_time_s is None
    assert result.partial is True
    assert any("missing driver or lap number" in warning for warning in result.warnings)
    assert any("invalid_fields=tyre_age_laps" in warning for warning in result.warnings)


def test_fetch_laps_applies_season_check_and_limit() -> None:
    client = FakeFastF1DataClient()
    adapter = _adapter(client, max_samples=1)

    wrong = adapter.fetch_laps(SESSION, CatalogFilters(season_year=2025))
    assert wrong.items == ()
    assert "outside season 2025" in wrong.warnings[0]
    assert client.calls == []

    limited = adapter.fetch_laps(SESSION, CatalogFilters(season_year=2026, limit=1))
    assert len(limited.items) == 1
    assert any("truncated" in warning for warning in limited.warnings)


def test_fetch_telemetry_converts_relative_time_and_filters_window() -> None:
    client = FakeFastF1DataClient()
    result = _adapter(client).fetch_telemetry(
        SESSION,
        DRIVER,
        TimeRange(
            start=datetime(2026, 9, 6, 11, 0, tzinfo=UTC),
            end=datetime(2026, 9, 6, 11, 0, 3, tzinfo=UTC),
        ),
    )

    assert client.calls[0] == ("telemetry", (2026, "italian-grand-prix", "race", "44"))
    assert len(result.items) == 2
    first = result.items[0]
    assert first.timestamp_utc == datetime(2026, 9, 6, 11, 0, tzinfo=UTC)
    assert first.speed_kph == 310.5
    assert first.throttle_pct == 100
    assert first.brake_pct == 0
    assert first.rpm == 12000
    assert first.gear == 8
    assert first.drs_state is True
    assert first.x == 12.5
    assert result.items[1].timestamp_utc == datetime(2026, 9, 6, 11, 0, 2, 500000, tzinfo=UTC)
    assert result.items[1].speed_kph == 299.0
    assert result.partial is True
    assert any("invalid_fields=throttle_pct" in warning for warning in result.warnings)
    assert any("naive timestamp ignored" in warning for warning in result.warnings)


def test_fetch_weather_race_control_pit_and_stints_map_explicit_fields() -> None:
    client = FakeFastF1DataClient()
    adapter = _adapter(client)

    weather = adapter.fetch_weather(SESSION)
    assert weather.items[0].air_temp_c == 27.5
    assert weather.items[0].track_temp_c == 41.2
    assert weather.items[0].pressure == 1013.2  # source-defined unit retained
    assert weather.items[0].rainfall is False
    assert weather.partial is True

    events = adapter.fetch_race_control(SESSION)
    assert events.items[0].category == "Flag"
    assert events.items[0].flag == "YELLOW"
    assert events.items[0].driver_key == "44"
    assert events.items[0].lap_number == 2
    assert events.partial is True

    pits, stints = adapter.fetch_pit_and_stints(SESSION)
    assert pits.items[0].stop_duration_s == 22.4
    assert pits.items[0].lane_duration_s == 24.1
    assert pits.items[0].timestamp_utc == datetime(2026, 9, 6, 11, 12, tzinfo=UTC)
    assert len(pits.items) == 2
    assert pits.items[1].stop_duration_s is None
    assert any("missing or invalid UTC timestamp" in warning for warning in pits.warnings)
    assert stints.items[0].compound == "SOFT"
    assert stints.items[0].start_lap == 1
    assert stints.items[0].end_lap == 12
    assert len(stints.items) == 1
    assert any("end lap precedes start lap" in warning for warning in stints.warnings)


def test_invalid_session_key_returns_warning_without_client_calls() -> None:
    client = FakeFastF1DataClient()
    adapter = _adapter(client)
    bad = ProviderEntityRef(provider=ProviderName.FASTF1, key="garbage")

    assert adapter.fetch_laps(bad, CatalogFilters()).warnings
    assert adapter.fetch_telemetry(bad, DRIVER, TimeRange()).warnings
    assert adapter.fetch_weather(bad).warnings
    assert adapter.fetch_race_control(bad).warnings
    assert all(result.warnings for result in adapter.fetch_pit_and_stints(bad))
    assert client.calls == []


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TimeoutError("slow"), ProviderTransientError),
        (ConnectionError("offline"), ProviderTransientError),
        (ValueError("bad request"), ProviderPermanentError),
        (ProviderValidationError("bad payload"), ProviderValidationError),
    ],
)
def test_provider_failures_are_classified(error: Exception, expected: type[ProviderError]) -> None:
    adapter = _adapter(FakeFastF1DataClient(error=error))

    with pytest.raises(expected):
        adapter.fetch_laps(SESSION, CatalogFilters(season_year=2026))


def test_sdk_data_client_reports_missing_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def no_fastf1(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "fastf1":
            raise ImportError("not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_fastf1)
    with pytest.raises(ProviderPermanentError, match="not installed"):
        FastF1SdkDataClient()


def test_factory_rejects_bad_cap_and_injects_client() -> None:
    with pytest.raises(ValueError, match="max_samples"):
        _adapter(max_samples=0)

    client = FakeFastF1DataClient()
    created = create_fastf1_data(client=client, clock=lambda: NOW)
    created.fetch_weather(SESSION)
    assert client.calls == [("weather", (2026, "italian-grand-prix", "race"))]


def test_rows_without_absolute_or_relative_time_are_not_fabricated() -> None:
    class NoTimeClient(FakeFastF1DataClient):
        def get_telemetry(
            self, year: int, event_slug: str, session_slug: str, driver_key: str
        ) -> Sequence[Mapping[str, object]]:
            return [{"speed_kph": 300}]

    result = _adapter(NoTimeClient()).fetch_telemetry(SESSION, DRIVER, TimeRange())
    assert result.items == ()
    assert result.partial is True
