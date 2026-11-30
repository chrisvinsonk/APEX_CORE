"""Fixture-backed tests for the FastF1 catalog adapter (DATA-002)."""

import builtins
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest

from apex.data_platform.fastf1 import (
    FastF1CatalogAdapter,
    FastF1Client,
    FastF1SdkClient,
    create_fastf1_catalog,
)
from apex.data_platform.ports import (
    CatalogFilters,
    ProviderEntityRef,
    ProviderError,
    ProviderName,
    ProviderPermanentError,
    ProviderTransientError,
    SessionCatalogPort,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
EVENTS: list[dict[str, object]] = [
    {
        "key": "italian-grand-prix",
        "name": "Italian Grand Prix",
        "country": "Italy",
        "circuit": "Monza",
        "start_at": "2026-09-06T13:00:00+02:00",
    },
    {"key": "bad-row"},
    {
        "name": "Naive Grand Prix",
        "start_at": "2026-09-13T13:00:00",
    },
]
SESSIONS: list[dict[str, object]] = [
    {
        "key": "race",
        "name": "Race",
        "type": "Race",
        "start_at": "2026-09-06T13:00:00+02:00",
    },
    {"key": "bad-session"},
]
DRIVERS: list[dict[str, object]] = [
    {"key": "44", "number": 44, "code": "HAM", "name": "Lewis Hamilton", "team_name": "Ferrari"},
    {"number": 7},
]


class FakeFastF1Client:
    def __init__(
        self,
        events: Sequence[dict[str, object]] | None = None,
        sessions: Sequence[dict[str, object]] | None = None,
        drivers: Sequence[dict[str, object]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.events = EVENTS if events is None else events
        self.sessions = SESSIONS if sessions is None else sessions
        self.drivers = DRIVERS if drivers is None else drivers
        self.error = error
        self.calls: list[tuple[object, ...]] = []

    def get_events(self, year: int) -> Sequence[dict[str, object]]:
        self.calls.append(("events", year))
        if self.error is not None:
            raise self.error
        return self.events

    def get_sessions(self, year: int, event_slug: str) -> Sequence[dict[str, object]]:
        self.calls.append(("sessions", year, event_slug))
        if self.error is not None:
            raise self.error
        return self.sessions

    def get_drivers(
        self, year: int, event_slug: str, session_slug: str
    ) -> Sequence[dict[str, object]]:
        self.calls.append(("drivers", year, event_slug, session_slug))
        if self.error is not None:
            raise self.error
        return self.drivers


def _adapter(client: FakeFastF1Client | None = None) -> FastF1CatalogAdapter:
    return FastF1CatalogAdapter(client or FakeFastF1Client(), clock=lambda: NOW)


def test_adapter_satisfies_provider_port() -> None:
    assert isinstance(_adapter(), SessionCatalogPort)
    assert isinstance(FakeFastF1Client(), FastF1Client)


def test_list_meetings_maps_typed_dtos_and_utc_lineage() -> None:
    result = _adapter().list_meetings(CatalogFilters(season_year=2026))

    assert len(result.items) == 2
    first = result.items[0]
    assert first.provider is ProviderName.FASTF1
    assert first.key == "2026-italian-grand-prix"
    assert first.name == "Italian Grand Prix"
    assert first.circuit == "Monza"
    assert first.start_at == datetime(2026, 9, 6, 11, 0, tzinfo=UTC)
    assert first.source_ref.retrieved_at == NOW
    assert first.source_ref.mapping_version == result.items[1].source_ref.mapping_version
    assert result.partial is True
    assert any("naive timestamp ignored" in warning for warning in result.warnings)
    assert any("missing name" in warning for warning in result.warnings)


def test_list_meetings_honors_name_window_limit_and_missing_year() -> None:
    client = FakeFastF1Client()
    adapter = _adapter(client)

    no_year = adapter.list_meetings(CatalogFilters())
    assert no_year.items == ()
    assert "requires season_year" in no_year.warnings[0]
    assert client.calls == []

    named = adapter.list_meetings(CatalogFilters(season_year=2026, meeting_name_contains="italian"))
    assert [item.key for item in named.items] == ["2026-italian-grand-prix"]

    limited = adapter.list_meetings(CatalogFilters(season_year=2026, limit=1))
    assert len(limited.items) == 1

    outside = adapter.list_meetings(
        CatalogFilters(season_year=2026, from_date=datetime(2027, 1, 1, tzinfo=UTC))
    )
    assert [item.key for item in outside.items] == ["2026-naive-grand-prix"]
    assert any("before from_date" in warning for warning in outside.warnings)


def test_list_sessions_and_drivers_use_stable_keys() -> None:
    client = FakeFastF1Client()
    adapter = _adapter(client)

    sessions = adapter.list_sessions(
        ProviderEntityRef(provider=ProviderName.FASTF1, key="2026-italian-grand-prix")
    )
    assert client.calls[-1] == ("sessions", 2026, "italian-grand-prix")
    assert [item.key for item in sessions.items] == ["2026-italian-grand-prix-race"]
    assert sessions.items[0].meeting_key == "2026-italian-grand-prix"

    drivers = adapter.list_drivers(
        ProviderEntityRef(provider=ProviderName.FASTF1, key="2026-italian-grand-prix-race")
    )
    assert client.calls[-1] == ("drivers", 2026, "italian-grand-prix", "race")
    assert drivers.items[0].number == 44
    assert drivers.items[0].code == "HAM"
    assert drivers.partial is True


def test_malformed_keys_return_warnings_without_calls() -> None:
    client = FakeFastF1Client()
    adapter = _adapter(client)

    assert adapter.list_sessions(
        ProviderEntityRef(provider=ProviderName.FASTF1, key="garbage")
    ).warnings
    assert adapter.list_drivers(
        ProviderEntityRef(provider=ProviderName.FASTF1, key="garbage")
    ).warnings
    assert client.calls == []


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TimeoutError("slow"), ProviderTransientError),
        (ConnectionError("offline"), ProviderTransientError),
        (ValueError("bad request"), ProviderPermanentError),
    ],
)
def test_provider_errors_are_classified(
    error: Exception, expected: type[ProviderError]
) -> None:
    adapter = _adapter(FakeFastF1Client(error=error))

    with pytest.raises(expected):
        adapter.list_meetings(CatalogFilters(season_year=2026))


def test_factory_injects_client_or_reports_missing_sdk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = FakeFastF1Client()
    assert create_fastf1_catalog(client=client, clock=lambda: NOW)._client is client

    real_import = builtins.__import__

    def no_fastf1(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "fastf1":
            raise ImportError("not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_fastf1)
    with pytest.raises(ProviderPermanentError, match="not installed"):
        FastF1SdkClient()
