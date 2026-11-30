"""Fixture-backed tests for the OpenF1 catalog adapter (DATA-003)."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

import pytest

from apex.data_platform.openf1 import (
    OpenF1CatalogAdapter,
    OpenF1Client,
    OpenF1HttpClient,
    OpenF1HttpError,
    create_openf1_catalog,
)
from apex.data_platform.ports import (
    CatalogFilters,
    ProviderEntityRef,
    ProviderName,
    ProviderPermanentError,
    ProviderTransientError,
    SessionCatalogPort,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
MEETINGS: list[dict[str, object]] = [
    {
        "meeting_key": 1250,
        "meeting_name": "Italian Grand Prix",
        "location": "Monza",
        "country_name": "Italy",
        "date_start": "2026-09-06T13:00:00Z",
        "date_end": "2026-09-06T15:00:00Z",
    },
    {"meeting_key": 1251, "meeting_name": "Naive Grand Prix", "date_start": "2026-09-13T13:00:00"},
    {"meeting_name": "No key"},
]
SESSIONS: list[dict[str, object]] = [
    {
        "session_key": 9001,
        "meeting_key": 1250,
        "session_name": "Race",
        "session_type": "Race",
        "date_start": "2026-09-06T13:00:00Z",
    },
    {"session_key": 9002, "meeting_key": 9999, "session_type": "Practice"},
    {"session_type": "Qualifying"},
]
DRIVERS: list[dict[str, object]] = [
    {
        "driver_number": 44,
        "name_acronym": "HAM",
        "full_name": "Lewis Hamilton",
        "team_name": "Ferrari",
    },
    {"team_name": "No number"},
]


class FakeOpenF1Client:
    def __init__(
        self,
        meetings: Sequence[dict[str, object]] | None = None,
        sessions: Sequence[dict[str, object]] | None = None,
        drivers: Sequence[dict[str, object]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.meetings = MEETINGS if meetings is None else meetings
        self.sessions = SESSIONS if sessions is None else sessions
        self.drivers = DRIVERS if drivers is None else drivers
        self.error = error
        self.calls: list[tuple[str, Mapping[str, str | int]]] = []

    def get_json(
        self, endpoint: str, params: Mapping[str, str | int]
    ) -> Sequence[dict[str, object]]:
        self.calls.append((endpoint, dict(params)))
        if self.error is not None:
            raise self.error
        return {
            "meetings": self.meetings,
            "sessions": self.sessions,
            "drivers": self.drivers,
        }[endpoint]


def _adapter(client: FakeOpenF1Client | None = None) -> OpenF1CatalogAdapter:
    return OpenF1CatalogAdapter(client or FakeOpenF1Client(), clock=lambda: NOW)


def test_adapter_satisfies_provider_port() -> None:
    assert isinstance(_adapter(), SessionCatalogPort)
    assert isinstance(FakeOpenF1Client(), OpenF1Client)


def test_list_meetings_maps_iso_timestamps_to_utc() -> None:
    result = _adapter().list_meetings(CatalogFilters(season_year=2026))

    assert len(result.items) == 2
    first = result.items[0]
    assert first.provider is ProviderName.OPENF1
    assert first.key == "1250"
    assert first.name == "Italian Grand Prix"
    assert first.start_at == datetime(2026, 9, 6, 13, 0, tzinfo=UTC)
    assert first.end_at == datetime(2026, 9, 6, 15, 0, tzinfo=UTC)
    assert first.source_ref.retrieved_at == NOW
    assert result.partial is True
    assert any("naive timestamp ignored" in warning for warning in result.warnings)
    assert any("without meeting_key" in warning for warning in result.warnings)


def test_list_meetings_passes_year_and_applies_filters_locally() -> None:
    client = FakeOpenF1Client()
    adapter = _adapter(client)

    adapter.list_meetings(
        CatalogFilters(season_year=2026, meeting_name_contains="italian", limit=1)
    )
    assert client.calls[0] == ("meetings", {"year": 2026})

    adapter.list_meetings(CatalogFilters(meeting_name_contains="italian"))
    assert client.calls[1] == ("meetings", {})

    outside = adapter.list_meetings(
        CatalogFilters(season_year=2026, from_date=datetime(2027, 1, 1, tzinfo=UTC))
    )
    assert [item.key for item in outside.items] == ["1251"]


def test_list_sessions_validates_meeting_reference() -> None:
    client = FakeOpenF1Client()
    result = _adapter(client).list_sessions(
        ProviderEntityRef(provider=ProviderName.OPENF1, key="1250")
    )

    assert client.calls[0] == ("sessions", {"meeting_key": 1250})
    assert [item.key for item in result.items] == ["9001"]
    assert result.items[0].meeting_key == "1250"
    assert any("meeting_key mismatch" in warning for warning in result.warnings)
    assert any("without session_key" in warning for warning in result.warnings)

    bad = _adapter(client).list_sessions(
        ProviderEntityRef(provider=ProviderName.OPENF1, key="not-a-number")
    )
    assert bad.items == ()
    assert "unrecognized OpenF1 meeting key" in bad.warnings[0]


def test_list_drivers_maps_provider_ids() -> None:
    client = FakeOpenF1Client()
    result = _adapter(client).list_drivers(
        ProviderEntityRef(provider=ProviderName.OPENF1, key="9001")
    )

    assert client.calls[0] == ("drivers", {"session_key": 9001})
    assert result.items[0].key == "44"
    assert result.items[0].number == 44
    assert result.items[0].code == "HAM"
    assert any("without driver_number" in warning for warning in result.warnings)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (OpenF1HttpError(404), ProviderPermanentError),
        (OpenF1HttpError(503), ProviderTransientError),
        (TimeoutError(), ProviderTransientError),
        (ValueError(), ProviderPermanentError),
    ],
)
def test_http_failures_are_classified(
    error: Exception, expected: type[Exception]
) -> None:
    with pytest.raises(expected):
        _adapter(FakeOpenF1Client(error=error)).list_meetings(CatalogFilters(season_year=2026))


def test_http_client_rejects_insecure_configuration_and_unknown_endpoints() -> None:
    with pytest.raises(ProviderPermanentError, match="https"):
        OpenF1HttpClient(base_url="http://api.openf1.org/v1")

    with pytest.raises(ProviderPermanentError, match="positive"):
        OpenF1HttpClient(timeout=0)

    with pytest.raises(ProviderPermanentError, match="not allowed"):
        OpenF1HttpClient().get_json("admin", {})


def test_factory_injects_client() -> None:
    client = FakeOpenF1Client()
    factory = create_openf1_catalog(client=client, clock=lambda: NOW)
    factory.list_meetings(CatalogFilters(season_year=2026))
    assert client.calls
