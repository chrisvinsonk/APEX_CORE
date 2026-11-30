"""Contract tests for provider-neutral data platform ports (DATA-001)."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from apex.data_platform.ports import (
    SCHEMA_VERSION,
    CatalogFilters,
    DataClassification,
    FetchResult,
    ProviderEntityRef,
    ProviderError,
    ProviderName,
    ProviderPermanentError,
    ProviderTelemetrySample,
    ProviderTransientError,
    ProviderValidationError,
    SessionCatalogPort,
    SessionDataPort,
    SourceRef,
    TimeRange,
    source_ref,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _source() -> SourceRef:
    return source_ref(ProviderName.FASTF1, "session-1", NOW)


def test_source_ref_requires_timezone_aware_timestamp() -> None:
    with pytest.raises(ValidationError):
        SourceRef(
            provider=ProviderName.FASTF1,
            provider_key="session-1",
            retrieved_at=datetime(2026, 11, 30, 12, 0),
        )

    assert _source().mapping_version == SCHEMA_VERSION


def test_source_ref_rejects_unknown_provider_and_empty_key() -> None:
    with pytest.raises(ValidationError):
        SourceRef(provider="unknown", provider_key="x", retrieved_at=NOW)  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        SourceRef(provider=ProviderName.OPENF1, provider_key="", retrieved_at=NOW)


def test_catalog_filters_are_bounded() -> None:
    assert CatalogFilters().limit == 100

    for bad_limit in (0, 1001):
        with pytest.raises(ValidationError):
            CatalogFilters(limit=bad_limit)

    with pytest.raises(ValidationError):
        CatalogFilters(season_year=1949)


def test_time_range_rejects_reversed_bounds() -> None:
    assert TimeRange(start=NOW, end=NOW).end == NOW

    with pytest.raises(ValidationError, match="start must not be after"):
        TimeRange(start=NOW, end=datetime(2026, 11, 29, tzinfo=UTC))


def test_telemetry_sample_validates_source_semantics() -> None:
    sample = ProviderTelemetrySample(
        provider=ProviderName.OPENF1,
        session_key="session-1",
        driver_key="driver-1",
        timestamp_utc=NOW,
        speed_kph=310.5,
        throttle_pct=100,
        source_ref=_source(),
    )
    assert sample.brake_pct is None
    assert sample.throttle_pct == 100

    with pytest.raises(ValidationError):
        ProviderTelemetrySample(
            provider=ProviderName.OPENF1,
            session_key="session-1",
            driver_key="driver-1",
            timestamp_utc=NOW,
            throttle_pct=101,
            source_ref=_source(),
        )


def test_fetch_result_is_typed_immutable_and_carries_partial_state() -> None:
    result = FetchResult[ProviderEntityRef](
        items=(ProviderEntityRef(provider=ProviderName.FASTF1, key="a"),),
        warnings=("missing channel",),
        partial=True,
    )
    assert result.items[0].key == "a"
    assert result.partial is True
    assert result.warnings == ("missing channel",)

    with pytest.raises(ValidationError):
        FetchResult[ProviderEntityRef](items=(object(),))  # type: ignore[list-item]


def test_provider_error_hierarchy_separates_retryable_and_validation_failures() -> None:
    transient = ProviderTransientError("timeout")
    permanent = ProviderPermanentError("404")
    validation = ProviderValidationError("bad payload")

    assert isinstance(transient, ProviderError)
    assert not isinstance(transient, ProviderPermanentError)
    assert isinstance(validation, ProviderPermanentError)
    assert not isinstance(permanent, ProviderTransientError)


def test_fake_adapters_satisfy_ports_without_provider_sdks() -> None:
    class FakeCatalog:
        def list_meetings(self, filters: CatalogFilters) -> FetchResult[object]:
            return FetchResult()

        def list_sessions(self, meeting: ProviderEntityRef) -> FetchResult[object]:
            return FetchResult()

        def list_drivers(self, session: ProviderEntityRef) -> FetchResult[object]:
            return FetchResult()

    class FakeData:
        def fetch_laps(
            self, session: ProviderEntityRef, filters: CatalogFilters
        ) -> FetchResult[object]:
            return FetchResult()

        def fetch_telemetry(
            self, session: ProviderEntityRef, driver: ProviderEntityRef, window: TimeRange
        ) -> FetchResult[object]:
            return FetchResult()

        def fetch_weather(self, session: ProviderEntityRef) -> FetchResult[object]:
            return FetchResult()

        def fetch_race_control(self, session: ProviderEntityRef) -> FetchResult[object]:
            return FetchResult()

        def fetch_pit_and_stints(
            self, session: ProviderEntityRef
        ) -> tuple[FetchResult[object], FetchResult[object]]:
            return FetchResult(), FetchResult()

    assert isinstance(FakeCatalog(), SessionCatalogPort)
    assert isinstance(FakeData(), SessionDataPort)


def test_classification_values_match_blueprint_vocabulary() -> None:
    assert {item.value for item in DataClassification} == {
        "observed",
        "normalized",
        "derived",
        "estimated",
        "simulated",
    }
