"""Versioned canonical domain schemas for the APEX data platform.

Field names encode units (seconds, km/h, metres, Celsius, percent). Every
source-backed row carries provenance and a data classification; missing source
values stay ``None``. Simulation entities belong to the strategy stage and are
deliberately not defined here.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from apex.data_platform.ports import DataClassification, ProviderName

CANONICAL_SCHEMA_VERSION = "1.0.0"


class SessionStatus(StrEnum):
    SCHEDULED = "scheduled"
    STARTED = "started"
    FINISHED = "finished"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class IngestionStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class QualityFlag(StrEnum):
    MISSING_CHANNEL = "missing_channel"
    SPARSE_SAMPLES = "sparse_samples"
    TIMESTAMP_GAP = "timestamp_gap"
    DUPLICATE = "duplicate"
    OUT_OF_RANGE = "out_of_range"
    SOURCE_CONFLICT = "source_conflict"
    ESTIMATED_VALUE = "estimated_value"
    MAPPING_WARNING = "mapping_warning"


class Provenance(BaseModel):
    """Source lineage for a normalized or observed canonical row."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ProviderName
    provider_key: str = Field(min_length=1)
    provider_entity_id: str | None = None
    source_timestamp: AwareDatetime | None = None
    ingestion_run_id: str | None = None
    raw_payload_ref: str | None = None
    mapping_version: str = CANONICAL_SCHEMA_VERSION


class CanonicalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    schema_version: str = CANONICAL_SCHEMA_VERSION
    classification: DataClassification = DataClassification.NORMALIZED
    provenance: Provenance
    quality_flags: tuple[QualityFlag, ...] = ()


class Season(CanonicalModel):
    year: int = Field(ge=1950, le=2100)


class Meeting(CanonicalModel):
    season_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    circuit: str | None = None
    country: str | None = None
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    provider_refs: tuple[str, ...] = ()


class Session(CanonicalModel):
    meeting_id: str = Field(min_length=1)
    session_type: str = Field(min_length=1)
    name: str | None = None
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    status: SessionStatus = SessionStatus.UNKNOWN
    provider_refs: tuple[str, ...] = ()


class Team(CanonicalModel):
    name: str = Field(min_length=1)
    color: str | None = None


class Driver(CanonicalModel):
    number: int | None = Field(default=None, ge=0)
    code: str | None = None
    name: str | None = None
    team_id: str | None = None
    season_validity: tuple[int, ...] = ()


class Lap(CanonicalModel):
    session_id: str = Field(min_length=1)
    driver_id: str = Field(min_length=1)
    lap_number: int = Field(ge=1)
    lap_time_s: float | None = Field(default=None, gt=0.0)
    sector1_s: float | None = Field(default=None, gt=0.0)
    sector2_s: float | None = Field(default=None, gt=0.0)
    sector3_s: float | None = Field(default=None, gt=0.0)
    compound: str | None = None
    tyre_age_laps: int | None = Field(default=None, ge=0)
    is_pit_in: bool = False
    is_pit_out: bool = False
    validity_flags: tuple[QualityFlag, ...] = ()


class TelemetrySample(CanonicalModel):
    session_id: str = Field(min_length=1)
    driver_id: str = Field(min_length=1)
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


class WeatherSample(CanonicalModel):
    session_id: str = Field(min_length=1)
    timestamp_utc: AwareDatetime
    air_temp_c: float | None = None
    track_temp_c: float | None = None
    humidity_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    pressure: float | None = None
    wind_speed: float | None = Field(default=None, ge=0.0)
    wind_direction: float | None = None
    rainfall: bool | None = None


class PitStop(CanonicalModel):
    session_id: str = Field(min_length=1)
    driver_id: str = Field(min_length=1)
    lap_number: int = Field(ge=1)
    stop_duration_s: float | None = Field(default=None, gt=0.0)
    lane_duration_s: float | None = Field(default=None, gt=0.0)
    timestamp_utc: AwareDatetime | None = None


class Stint(CanonicalModel):
    session_id: str = Field(min_length=1)
    driver_id: str = Field(min_length=1)
    stint_number: int = Field(ge=1)
    compound: str | None = None
    start_lap: int = Field(ge=1)
    end_lap: int = Field(ge=1)
    tyre_age_start: int | None = Field(default=None, ge=0)

    def model_post_init(self, __context: Any) -> None:
        if self.end_lap < self.start_lap:
            raise ValueError("Stint.end_lap must not precede start_lap")


class RaceControlEvent(CanonicalModel):
    session_id: str = Field(min_length=1)
    timestamp_utc: AwareDatetime
    category: str | None = None
    flag: str | None = None
    message: str | None = None
    driver_id: str | None = None
    lap_number: int | None = Field(default=None, ge=1)


class DataIngestionRun(BaseModel):
    """Execution record for one provider/session ingestion attempt."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    provider: ProviderName
    session_ref: str = Field(min_length=1)
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    status: IngestionStatus
    counts: dict[str, int] = Field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    schema_version: str = CANONICAL_SCHEMA_VERSION


class Metric(BaseModel):
    """Typed metric envelope required for every derived numeric value."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    value: float | None = None
    unit: str = Field(min_length=1)
    method_version: str = Field(min_length=1)
    source_refs: tuple[str, ...] = Field(min_length=1)
    quality_flags: tuple[QualityFlag, ...] = ()
    uncertainty: tuple[float, float] | None = None

    def model_post_init(self, __context: Any) -> None:
        if self.uncertainty is not None and self.uncertainty[0] > self.uncertainty[1]:
            raise ValueError("Metric.uncertainty lower bound must not exceed upper bound")


def canonical_id(provider: ProviderName, entity_type: str, provider_key: str) -> str:
    """Build a deterministic canonical ID from a stable provider key."""
    return f"{provider.value}:{entity_type}:{provider_key}"


def observed_provenance(
    provider: ProviderName,
    provider_key: str,
    source_timestamp: AwareDatetime | None = None,
    raw_payload_ref: str | None = None,
) -> Provenance:
    """Create provenance for an observed source-backed row."""
    return Provenance(
        provider=provider,
        provider_key=provider_key,
        provider_entity_id=provider_key,
        source_timestamp=source_timestamp,
        raw_payload_ref=raw_payload_ref,
    )
