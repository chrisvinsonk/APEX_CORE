"""Provider-neutral ports and boundary DTOs for the APEX data platform.

Nothing in this module imports a provider SDK or another domain module. Provider
details stay inside adapters, and every value crossing a port is a validated
Pydantic model carrying source lineage and an explicit schema version.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import Any, Generic, Protocol, TypeVar, runtime_checkable

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl

SCHEMA_VERSION = "1.0.0"

T = TypeVar("T")


class ProviderName(StrEnum):
    FASTF1 = "fastf1"
    OPENF1 = "openf1"


class DataClassification(StrEnum):
    OBSERVED = "observed"
    NORMALIZED = "normalized"
    DERIVED = "derived"
    ESTIMATED = "estimated"
    SIMULATED = "simulated"


class ProviderError(Exception):
    """Base class for all provider boundary failures."""


class ProviderTransientError(ProviderError):
    """Retryable failure such as a timeout or 5xx response."""


class ProviderPermanentError(ProviderError):
    """Non-retryable failure such as an invalid request or 4xx response."""


class ProviderValidationError(ProviderPermanentError):
    """Upstream payload failed validation; the record must be quarantined."""


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceRef(StrictModel):
    """Lineage for a single provider response."""

    provider: ProviderName
    provider_key: str = Field(min_length=1)
    source_url: HttpUrl | None = None
    retrieved_at: AwareDatetime
    raw_payload_ref: str | None = None
    mapping_version: str = SCHEMA_VERSION


class ProviderEntityRef(StrictModel):
    """Stable provider-qualified identity used for cross-port references."""

    provider: ProviderName
    key: str = Field(min_length=1)


class CatalogFilters(StrictModel):
    """Provider-neutral session catalog query."""

    season_year: int | None = Field(default=None, ge=1950, le=2100)
    meeting_name_contains: str | None = None
    from_date: AwareDatetime | None = None
    to_date: AwareDatetime | None = None
    limit: int = Field(default=100, ge=1, le=1000)


class TimeRange(StrictModel):
    """Optional inclusive time bounds; all timestamps are timezone-aware UTC."""

    start: AwareDatetime | None = None
    end: AwareDatetime | None = None

    def model_post_init(self, __context: Any) -> None:
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError("TimeRange.start must not be after TimeRange.end")


class FetchResult(StrictModel, Generic[T]):
    """Provider response with explicit completeness information."""

    items: Sequence[T] = ()
    source_ref: SourceRef | None = None
    warnings: tuple[str, ...] = ()
    partial: bool = False


class ProviderMeeting(StrictModel):
    provider: ProviderName
    key: str = Field(min_length=1)
    name: str
    circuit: str | None = None
    country: str | None = None
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    source_ref: SourceRef


class ProviderSession(StrictModel):
    provider: ProviderName
    key: str = Field(min_length=1)
    meeting_key: str = Field(min_length=1)
    session_type: str = Field(min_length=1)
    name: str | None = None
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    source_ref: SourceRef


class ProviderDriver(StrictModel):
    provider: ProviderName
    key: str = Field(min_length=1)
    number: int | None = Field(default=None, ge=0)
    code: str | None = None
    name: str | None = None
    team_name: str | None = None
    source_ref: SourceRef


class ProviderLap(StrictModel):
    provider: ProviderName
    key: str = Field(min_length=1)
    session_key: str = Field(min_length=1)
    driver_key: str = Field(min_length=1)
    lap_number: int = Field(ge=1)
    lap_time_s: float | None = Field(default=None, gt=0.0)
    sector_times_s: tuple[float | None, float | None, float | None] | None = None
    compound: str | None = None
    tyre_age_laps: int | None = Field(default=None, ge=0)
    is_pit_in: bool = False
    is_pit_out: bool = False
    source_ref: SourceRef


class ProviderTelemetrySample(StrictModel):
    provider: ProviderName
    session_key: str = Field(min_length=1)
    driver_key: str = Field(min_length=1)
    timestamp_utc: AwareDatetime
    speed_kph: float | None = Field(default=None, ge=0.0)
    throttle_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    brake_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    rpm: float | None = Field(default=None, ge=0.0)
    gear: int | None = Field(default=None, ge=-1, le=20)
    drs_state: bool | None = None
    x: float | None = None
    y: float | None = None
    z: float | None = None
    source_ref: SourceRef


class ProviderWeatherSample(StrictModel):
    provider: ProviderName
    session_key: str = Field(min_length=1)
    timestamp_utc: AwareDatetime
    air_temp_c: float | None = None
    track_temp_c: float | None = None
    humidity_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    pressure: float | None = None
    wind_speed: float | None = Field(default=None, ge=0.0)
    wind_direction: float | None = None
    rainfall: bool | None = None
    source_ref: SourceRef


class ProviderPitStop(StrictModel):
    provider: ProviderName
    session_key: str = Field(min_length=1)
    driver_key: str = Field(min_length=1)
    lap_number: int = Field(ge=1)
    stop_duration_s: float | None = Field(default=None, gt=0.0)
    lane_duration_s: float | None = Field(default=None, gt=0.0)
    timestamp_utc: AwareDatetime | None = None
    source_ref: SourceRef


class ProviderStint(StrictModel):
    provider: ProviderName
    session_key: str = Field(min_length=1)
    driver_key: str = Field(min_length=1)
    stint_number: int = Field(ge=1)
    compound: str | None = None
    start_lap: int = Field(ge=1)
    end_lap: int = Field(ge=1)
    tyre_age_start: int | None = Field(default=None, ge=0)
    source_ref: SourceRef


class ProviderRaceControlEvent(StrictModel):
    provider: ProviderName
    session_key: str = Field(min_length=1)
    timestamp_utc: AwareDatetime
    category: str | None = None
    flag: str | None = None
    message: str | None = None
    driver_key: str | None = None
    lap_number: int | None = Field(default=None, ge=1)
    source_ref: SourceRef


@runtime_checkable
class SessionCatalogPort(Protocol):
    """Discover meetings and sessions without knowing a provider SDK."""

    def list_meetings(self, filters: CatalogFilters) -> FetchResult[ProviderMeeting]:
        ...

    def list_sessions(self, meeting: ProviderEntityRef) -> FetchResult[ProviderSession]:
        ...

    def list_drivers(self, session: ProviderEntityRef) -> FetchResult[ProviderDriver]:
        ...


@runtime_checkable
class SessionDataPort(Protocol):
    """Fetch session-scoped data. Missing channels stay ``None``."""

    def fetch_laps(
        self, session: ProviderEntityRef, filters: CatalogFilters
    ) -> FetchResult[ProviderLap]:
        ...

    def fetch_telemetry(
        self, session: ProviderEntityRef, driver: ProviderEntityRef, window: TimeRange
    ) -> FetchResult[ProviderTelemetrySample]:
        ...

    def fetch_weather(self, session: ProviderEntityRef) -> FetchResult[ProviderWeatherSample]:
        ...

    def fetch_race_control(
        self, session: ProviderEntityRef
    ) -> FetchResult[ProviderRaceControlEvent]:
        ...

    def fetch_pit_and_stints(
        self, session: ProviderEntityRef
    ) -> tuple[FetchResult[ProviderPitStop], FetchResult[ProviderStint]]:
        ...


def source_ref(
    provider: ProviderName,
    key: str,
    retrieved_at: datetime,
    source_url: HttpUrl | None = None,
    raw_payload_ref: str | None = None,
) -> SourceRef:
    """Construct a lineage record with the active mapping schema version."""
    return SourceRef(
        provider=provider,
        provider_key=key,
        source_url=source_url,
        retrieved_at=retrieved_at,
        raw_payload_ref=raw_payload_ref,
        mapping_version=SCHEMA_VERSION,
    )
