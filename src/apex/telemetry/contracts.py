"""Versioned, provider-neutral contracts for telemetry analytics.

This package deliberately owns its DTOs: ADR-001 keeps domain packages from
importing each other's internals, and the API layer translates canonical data
platform rows into these inputs. Field names encode units. Missing observations
stay ``None`` and are flagged; no derived value is emitted without observed
source references.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

TELEMETRY_METHOD_VERSION = "1.0.0"

CONTINUOUS_CHANNELS: tuple[str, ...] = (
    "speed_kph",
    "throttle_pct",
    "brake_pct",
    "rpm",
    "distance_m",
    "x",
    "y",
    "z",
)
DISCRETE_CHANNELS: tuple[str, ...] = ("gear", "drs_state")
KNOWN_CHANNELS: frozenset[str] = frozenset((*CONTINUOUS_CHANNELS, *DISCRETE_CHANNELS))


class TelemetryQualityFlag(StrEnum):
    MISSING_CHANNEL = "missing_channel"
    GAP_MASKED = "gap_masked"
    EXTRAPOLATION_SUPPRESSED = "extrapolation_suppressed"
    OUTSIDE_RANGE = "outside_range"
    SHORT_SERIES = "short_series"
    DISCRETE_CHANNEL = "discrete_channel"
    INFERRED = "inferred"
    INSUFFICIENT_BASELINE = "insufficient_baseline"
    INCOMPLETE_SEGMENT = "incomplete_segment"
    SESSION_MISMATCH = "session_mismatch"
    CONFIG_MISMATCH = "config_mismatch"
    PIT_LAP = "pit_lap"
    INVALID_LAP = "invalid_lap"


class AlignmentMode(StrEnum):
    ELAPSED_TIME = "elapsed_time"
    LAP_DISTANCE = "lap_distance"
    TRACK_COORDINATE = "track_coordinate"


class InterpolationMethod(StrEnum):
    LINEAR = "linear"
    NEAREST = "nearest"
    PREVIOUS = "previous"
    NONE = "none"


class CornerSource(StrEnum):
    CALIBRATED = "calibrated"
    INFERRED = "inferred"


class StrictTelemetryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Metric(StrictTelemetryModel):
    """Every derived numeric value carries its contract metadata."""

    value: float | None = None
    unit: str = Field(min_length=1)
    method_version: str = Field(min_length=1, default=TELEMETRY_METHOD_VERSION)
    source_refs: tuple[str, ...] = Field(min_length=1)
    quality_flags: tuple[TelemetryQualityFlag, ...] = ()
    uncertainty: tuple[float, float] | None = None

    def model_post_init(self, __context: object) -> None:
        if self.uncertainty is not None and self.uncertainty[0] > self.uncertainty[1]:
            raise ValueError("Metric.uncertainty lower bound must not exceed upper bound")


class SampleRow(StrictTelemetryModel):
    """One observed telemetry sample with explicit, optional channels."""

    timestamp_utc: AwareDatetime
    source_ref: str = Field(min_length=1)
    speed_kph: float | None = Field(default=None, ge=0.0)
    throttle_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    brake_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    rpm: float | None = Field(default=None, ge=0.0)
    gear: int | None = Field(default=None, ge=-1, le=20)
    drs_state: bool | None = None
    distance_m: float | None = Field(default=None, ge=0.0)
    x: float | None = None
    y: float | None = None
    z: float | None = None


class LapRow(StrictTelemetryModel):
    """One observed lap supplied for selection or comparison."""

    lap_number: int = Field(ge=1)
    source_ref: str = Field(min_length=1)
    session_ref: str = Field(min_length=1)
    config_ref: str = Field(min_length=1)
    lap_time_s: float | None = Field(default=None, gt=0.0)
    sector1_s: float | None = Field(default=None, gt=0.0)
    sector2_s: float | None = Field(default=None, gt=0.0)
    sector3_s: float | None = Field(default=None, gt=0.0)
    compound: str | None = None
    is_pit_in: bool = False
    is_pit_out: bool = False
    validity_flags: tuple[str, ...] = ()


class AlignmentGrid(StrictTelemetryModel):
    """The common coordinate system shared by two laps."""

    mode: AlignmentMode
    resolution: float = Field(gt=0)
    coordinates: tuple[float, ...]
    coordinate_field: str | None = None
    origin_reference: AwareDatetime | None = None
    origin_comparison: AwareDatetime | None = None
    method_version: str = TELEMETRY_METHOD_VERSION
    warnings: tuple[str, ...] = ()


class ChannelTrace(StrictTelemetryModel):
    """Values on an alignment grid with an explicit validity mask."""

    channel: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    method: InterpolationMethod
    values: tuple[float | None, ...]
    valid: tuple[bool, ...]
    coverage_pct: float = Field(ge=0.0, le=100.0)
    max_source_gap: float | None = Field(default=None, ge=0.0)
    gap_count: int = Field(ge=0)
    discrete: bool = False
    warnings: tuple[str, ...] = ()

    def model_post_init(self, __context: object) -> None:
        if len(self.values) != len(self.valid):
            raise ValueError("ChannelTrace values and valid mask must have equal length")


class CornerDefinition(StrictTelemetryModel):
    """A versioned segment boundary supplied by configuration, never hardcoded."""

    corner_id: str = Field(min_length=1)
    name: str | None = None
    entry: float = Field(ge=0.0)
    exit: float = Field(gt=0.0)
    source: CornerSource
    config_version: str = Field(min_length=1)

    def model_post_init(self, __context: object) -> None:
        if self.exit <= self.entry:
            raise ValueError("CornerDefinition.exit must be greater than entry")


class CornerConfiguration(StrictTelemetryModel):
    circuit_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    mode: AlignmentMode
    corners: tuple[CornerDefinition, ...]

    def model_post_init(self, __context: object) -> None:
        ids = [corner.corner_id for corner in self.corners]
        if len(ids) != len(set(ids)):
            raise ValueError("corner ids must be unique")
        ordered = sorted(self.corners, key=lambda corner: (corner.entry, corner.exit))
        if any(a.exit > b.entry for a, b in zip(ordered, ordered[1:], strict=False)):
            raise ValueError("corner segments must not overlap")


class CornerSegment(StrictTelemetryModel):
    corner_id: str = Field(min_length=1)
    source: CornerSource
    config_version: str = Field(min_length=1)
    indices: tuple[int, ...]
    coordinates: tuple[float, ...]
    warnings: tuple[str, ...] = ()
