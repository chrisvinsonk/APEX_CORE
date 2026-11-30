"""Fixture-backed tests for the OpenF1 telemetry and event adapter (DATA-007)."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

import pytest

from apex.data_platform.openf1 import (
    OpenF1DataClient,
    OpenF1HttpClient,
    OpenF1HttpError,
    OpenF1SessionDataAdapter,
    create_openf1_data,
)
from apex.data_platform.ports import (
    CatalogFilters,
    ProviderEntityRef,
    ProviderName,
    ProviderPermanentError,
    ProviderTransientError,
    SessionDataPort,
    TimeRange,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
SESSION = ProviderEntityRef(provider=ProviderName.OPENF1, key="9001")
DRIVER = ProviderEntityRef(provider=ProviderName.OPENF1, key="44")
LAPS: list[dict[str, object]] = [
    {
        "driver_number": 44,
        "lap_number": 1,
        "lap_duration": 88.45,
        "duration_sector_1": 25.1,
        "duration_sector_2": 30.2,
        "duration_sector_3": 33.15,
        "compound": "SOFT",
        "tyre_age_at_start": 1,
        "is_pit_in_lap": False,
    },
    {"driver_number": 44, "lap_number": 2, "lap_duration": 0},
    {"driver_number": 44},
    {"driver_number": 44, "lap_number": 3, "lap_duration": 89.2, "tyre_age_at_start": -1},
]
TELEMETRY: list[dict[str, object]] = [
    {
        "date": "2026-09-06T11:00:00Z",
        "driver_number": 44,
        "speed": 310.5,
        "throttle": 100,
        "brake": 0,
        "rpm": 12000,
        "n_gear": 8,
        "drs": 1,
        "x": 12.5,
        "y": -3.25,
        "z": 0.5,
    },
    {
        "date": "2026-09-06T11:00:02.500Z",
        "driver_number": 44,
        "speed": 299.0,
        "throttle": 98,
        "drs": 0,
    },
    {"date": "2026-09-06T11:00:03Z", "throttle": 101},
    {"date": "2026-09-06T11:00:04", "speed": 200},
    {"date": "2026-09-06T10:59:00Z", "speed": 200},
]
WEATHER: list[dict[str, object]] = [
    {
        "date": "2026-09-06T11:00:00Z",
        "air_temperature": 27.5,
        "track_temperature": 41.2,
        "humidity": 54,
        "pressure": 1013.2,
        "wind_speed": 2.1,
        "wind_direction": 180,
        "rainfall": False,
    },
    {"date": "not-a-date", "air_temperature": 28.0},
]
RACE_CONTROL: list[dict[str, object]] = [
    {
        "date": "2026-09-06T11:02:00Z",
        "category": "Flag",
        "flag": "YELLOW",
        "message": "Yellow flag in sector 2",
        "driver_number": 44,
        "lap_number": 2,
    },
    {"date": None, "message": "no time"},
]
PITS: list[dict[str, object]] = [
    {
        "driver_number": 44,
        "lap_number": 12,
        "pit_duration": 22.4,
        "date": "2026-09-06T11:12:00Z",
    },
    {"driver_number": 44, "lap_number": 13, "pit_duration": -1},
]
STINTS: list[dict[str, object]] = [
    {
        "driver_number": 44,
        "stint_number": 1,
        "compound": "SOFT",
        "lap_start": 1,
        "lap_end": 12,
        "tyre_age_at_start": 1,
    },
    {"driver_number": 44, "stint_number": 2, "lap_start": 20, "lap_end": 5},
]


class FakeOpenF1DataClient:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, Mapping[str, str | int]]] = []

    def get_json(
        self, endpoint: str, params: Mapping[str, str | int]
    ) -> Sequence[Mapping[str, object]]:
        self.calls.append((endpoint, dict(params)))
        if self.error is not None:
            raise self.error
        return {
            "laps": LAPS,
            "car_telemetry": TELEMETRY,
            "weather": WEATHER,
            "race_control": RACE_CONTROL,
            "pit": PITS,
            "stints": STINTS,
        }[endpoint]


def _adapter(
    client: FakeOpenF1DataClient | None = None, max_samples: int = 10_000
) -> OpenF1SessionDataAdapter:
    return OpenF1SessionDataAdapter(
        client or FakeOpenF1DataClient(), clock=lambda: NOW, max_samples=max_samples
    )


def test_adapter_satisfies_session_data_port() -> None:
    assert isinstance(_adapter(), SessionDataPort)
    assert isinstance(FakeOpenF1DataClient(), OpenF1DataClient)


def test_fetch_laps_maps_openf1_field_names_with_partial_rows() -> None:
    client = FakeOpenF1DataClient()
    result = _adapter(client).fetch_laps(SESSION, CatalogFilters(season_year=2026))

    assert client.calls[0] == ("laps", {"session_key": 9001})
    assert len(result.items) == 2
    first = result.items[0]
    assert first.provider is ProviderName.OPENF1
    assert first.key == "9001-d44-l1"
    assert first.lap_time_s == 88.45
    assert first.sector_times_s == (25.1, 30.2, 33.15)
    assert first.compound == "SOFT"
    assert first.tyre_age_laps == 1
    assert first.is_pit_in is False
    assert first.source_ref.retrieved_at == NOW
    assert result.items[1].lap_time_s is None
    assert result.partial is True
    assert any("invalid_fields=tyre_age_laps" in warning for warning in result.warnings)


def test_fetch_laps_applies_limit_and_invalid_reference() -> None:
    client = FakeOpenF1DataClient()
    adapter = _adapter(client, max_samples=1)

    limited = adapter.fetch_laps(SESSION, CatalogFilters(season_year=2026, limit=1))
    assert len(limited.items) == 1
    assert any("truncated" in warning for warning in limited.warnings)

    bad = ProviderEntityRef(provider=ProviderName.OPENF1, key="not-a-number")
    result = adapter.fetch_laps(bad, CatalogFilters())
    assert result.items == ()
    assert "unrecognized OpenF1 session key" in result.warnings[0]
    assert client.calls == [("laps", {"session_key": 9001})]


def test_fetch_telemetry_maps_native_channels_and_filters_window() -> None:
    client = FakeOpenF1DataClient()
    result = _adapter(client).fetch_telemetry(
        SESSION,
        DRIVER,
        TimeRange(
            start=datetime(2026, 9, 6, 11, 0, tzinfo=UTC),
            end=datetime(2026, 9, 6, 11, 0, 3, tzinfo=UTC),
        ),
    )

    assert client.calls[0] == ("car_telemetry", {"session_key": 9001, "driver_number": 44})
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
    assert result.items[1].drs_state is False
    assert result.partial is True
    assert any("invalid_fields=throttle_pct" in warning for warning in result.warnings)
    assert any("naive timestamp ignored" in warning for warning in result.warnings)


def test_weather_race_control_pit_and_stints_map_explicit_fields() -> None:
    client = FakeOpenF1DataClient()
    adapter = _adapter(client)

    weather = adapter.fetch_weather(SESSION)
    assert client.calls[0] == ("weather", {"session_key": 9001})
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
    assert pits.items[0].timestamp_utc == datetime(2026, 9, 6, 11, 12, tzinfo=UTC)
    assert len(pits.items) == 2
    assert pits.items[1].stop_duration_s is None
    assert stints.items[0].compound == "SOFT"
    assert stints.items[0].start_lap == 1
    assert stints.items[0].end_lap == 12
    assert len(stints.items) == 1
    assert any("end lap precedes start lap" in warning for warning in stints.warnings)


def test_bad_driver_reference_returns_warning_without_call() -> None:
    client = FakeOpenF1DataClient()
    bad = ProviderEntityRef(provider=ProviderName.OPENF1, key="abc")
    result = _adapter(client).fetch_telemetry(SESSION, bad, TimeRange())

    assert result.items == ()
    assert "unrecognized OpenF1 reference" in result.warnings[0]
    assert client.calls == []


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (OpenF1HttpError(404), ProviderPermanentError),
        (OpenF1HttpError(503), ProviderTransientError),
        (TimeoutError(), ProviderTransientError),
        (ValueError(), ProviderPermanentError),
    ],
)
def test_http_failures_are_classified(error: Exception, expected: type[Exception]) -> None:
    with pytest.raises(expected):
        _adapter(FakeOpenF1DataClient(error=error)).fetch_weather(SESSION)


def test_http_client_allows_data_endpoints_but_rejects_unknown() -> None:
    client = OpenF1HttpClient()
    with pytest.raises(ProviderPermanentError, match="not allowed"):
        client.get_json("admin", {})


def test_factory_injects_client_and_validates_cap() -> None:
    with pytest.raises(ValueError, match="max_samples"):
        _adapter(max_samples=0)

    client = FakeOpenF1DataClient()
    created = create_openf1_data(client=client, clock=lambda: NOW)
    created.fetch_weather(SESSION)
    assert client.calls == [("weather", {"session_key": 9001})]


def test_rows_without_timestamp_are_not_fabricated() -> None:
    class NoTimeClient(FakeOpenF1DataClient):
        def get_json(
            self, endpoint: str, params: Mapping[str, str | int]
        ) -> Sequence[Mapping[str, object]]:
            return [{"speed": 300}]

    result = _adapter(NoTimeClient()).fetch_telemetry(SESSION, DRIVER, TimeRange())
    assert result.items == ()
    assert result.partial is True
    assert any("missing or invalid UTC timestamp" in warning for warning in result.warnings)
