"""Channel interpolation and gap masking (TEL-003).

Continuous channels are interpolated linearly on the shared grid; discrete
channels are held by nearest/previous sample and never interpolated. No value is
produced outside the observed sample range, and gaps wider than the configured
limit are masked rather than bridged.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import AwareDatetime, Field

from apex.telemetry.contracts import (
    DISCRETE_CHANNELS,
    KNOWN_CHANNELS,
    TELEMETRY_METHOD_VERSION,
    AlignmentGrid,
    AlignmentMode,
    ChannelTrace,
    InterpolationMethod,
    SampleRow,
    StrictTelemetryModel,
    TelemetryQualityFlag,
)

INTERPOLATION_METHOD_VERSION = TELEMETRY_METHOD_VERSION
CHANNEL_UNITS: dict[str, str] = {
    "speed_kph": "kph",
    "throttle_pct": "percent",
    "brake_pct": "percent",
    "rpm": "rpm",
    "gear": "gear",
    "drs_state": "state(0/1)",
    "distance_m": "metres",
    "x": "source_frame",
    "y": "source_frame",
    "z": "source_frame",
}


class InterpolationPolicy(StrictTelemetryModel):
    max_gap_s: float = Field(default=2.0, gt=0)
    continuous_method: InterpolationMethod = InterpolationMethod.LINEAR
    discrete_method: InterpolationMethod = InterpolationMethod.NEAREST
    min_samples: int = Field(default=2, ge=2)


def interpolate_channel(
    samples: tuple[SampleRow, ...],
    grid: AlignmentGrid,
    channel: str,
    policy: InterpolationPolicy | None = None,
) -> ChannelTrace:
    """Project one channel onto ``grid`` with an explicit validity mask."""
    if channel not in KNOWN_CHANNELS:
        raise ValueError(f"unknown telemetry channel: {channel}")
    rules = policy if policy is not None else InterpolationPolicy()
    discrete = channel in DISCRETE_CHANNELS
    method = rules.discrete_method if discrete else rules.continuous_method
    unit = CHANNEL_UNITS[channel]
    warnings: list[str] = []

    ordered = tuple(sorted(samples, key=lambda sample: sample.timestamp_utc))
    origin = ordered[0].timestamp_utc
    points = tuple(sample_coordinate(sample, grid, origin) for sample in ordered)
    values = tuple(_numeric(getattr(sample, channel, None)) for sample in ordered)
    observed: tuple[tuple[float, float, datetime], ...] = tuple(
        (point, value, sample.timestamp_utc)
        for point, value, sample in zip(points, values, ordered, strict=True)
        if point is not None and value is not None
    )
    if not observed or len(observed) < rules.min_samples:
        warnings.append(
            f"{channel}: insufficient observed samples "
            f"({len(observed)} < {rules.min_samples})"
        )
        return ChannelTrace(
            channel=channel,
            unit=unit,
            method=InterpolationMethod.NONE,
            values=tuple(None for _ in grid.coordinates),
            valid=tuple(False for _ in grid.coordinates),
            coverage_pct=0.0,
            gap_count=0,
            discrete=discrete,
            warnings=tuple(warnings),
        )

    max_source_gap = max(
        (
            (later[2] - earlier[2]).total_seconds()
            for earlier, later in zip(observed, observed[1:], strict=False)
        ),
        default=0.0,
    )
    output: list[float | None] = []
    valid: list[bool] = []
    gap_count = 0
    suppressed = 0
    missing_endpoint = 0
    for coordinate in grid.coordinates:
        value, reason = _value_at(coordinate, observed, rules, method, discrete)
        if reason == "gap":
            gap_count += 1
        elif reason == "outside":
            suppressed += 1
        elif reason == "missing":
            missing_endpoint += 1
        output.append(value)
        valid.append(value is not None)

    if gap_count:
        warnings.append(f"{channel}: {gap_count} grid point(s) masked by source gaps")
    if suppressed:
        warnings.append(
            f"{channel}: {suppressed} grid point(s) suppressed (no extrapolation)"
        )
    if missing_endpoint:
        warnings.append(f"{channel}: {missing_endpoint} grid point(s) lack channel data")
    if max_source_gap > rules.max_gap_s:
        warnings.append(
            f"{channel}: source gap {round(max_source_gap, 3)}s exceeds "
            f"limit {rules.max_gap_s}s"
        )

    coverage = 100.0 * sum(valid) / len(valid) if valid else 0.0
    return ChannelTrace(
        channel=channel,
        unit=unit,
        method=method,
        values=tuple(output),
        valid=tuple(valid),
        coverage_pct=round(coverage, 6),
        max_source_gap=round(max_source_gap, 6),
        gap_count=gap_count,
        discrete=discrete,
        warnings=tuple(warnings),
    )


def sample_coordinate(
    sample: SampleRow, grid: AlignmentGrid, origin: AwareDatetime
) -> float | None:
    """Coordinate of ``sample`` relative to its own series origin."""
    if grid.mode is AlignmentMode.ELAPSED_TIME:
        return round((sample.timestamp_utc - origin).total_seconds(), 9)
    if grid.mode is AlignmentMode.LAP_DISTANCE:
        return float(sample.distance_m) if sample.distance_m is not None else None
    field_name = grid.coordinate_field
    if field_name is None:
        return None
    value = getattr(sample, field_name, None)
    return float(value) if value is not None else None


def _numeric(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None if value is None else float(value)
    if isinstance(value, int | float):
        return float(value)
    return None


def _value_at(
    coordinate: float,
    observed: tuple[tuple[float, float, datetime], ...],
    policy: InterpolationPolicy,
    method: InterpolationMethod,
    discrete: bool,
) -> tuple[float | None, str | None]:
    first_point = observed[0][0]
    last_point = observed[-1][0]
    if coordinate < first_point or coordinate > last_point:
        return None, "outside"
    if coordinate == first_point:
        return observed[0][1], None
    if coordinate == last_point:
        return observed[-1][1], None

    index = 0
    while index < len(observed) - 2 and observed[index + 1][0] < coordinate:
        index += 1
    if observed[index + 1][0] == coordinate:
        return observed[index + 1][1], None
    earlier, later = observed[index], observed[index + 1]
    span = later[0] - earlier[0]
    if span <= 0:
        return later[1], None
    gap_s = (later[2] - earlier[2]).total_seconds()
    if gap_s > policy.max_gap_s:
        return None, "gap"
    if discrete:
        if method is InterpolationMethod.PREVIOUS:
            return earlier[1], None
        closer = earlier if abs(coordinate - earlier[0]) <= abs(later[0] - coordinate) else later
        return closer[1], None
    if method is InterpolationMethod.NEAREST:
        closer = earlier if abs(coordinate - earlier[0]) <= abs(later[0] - coordinate) else later
        return closer[1], None
    if method is InterpolationMethod.PREVIOUS:
        return earlier[1], None
    ratio = (coordinate - earlier[0]) / span
    return round(earlier[1] + ratio * (later[1] - earlier[1]), 6), None


FLAG_BY_REASON = {
    "gap": TelemetryQualityFlag.GAP_MASKED,
    "outside": TelemetryQualityFlag.EXTRAPOLATION_SUPPRESSED,
    "missing": TelemetryQualityFlag.MISSING_CHANNEL,
}
