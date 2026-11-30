"""Corner performance metrics (TEL-006).

All values are descriptive observations on a configured segment. Missing
channels produce an omitted metric and a warning; no value is inferred. The time
delta convention matches TEL-004: ``comparison - reference``.
"""

from __future__ import annotations

from pydantic import Field

from apex.telemetry.contracts import (
    CornerSegment,
    CornerSource,
    Metric,
    SampleRow,
    StrictTelemetryModel,
)


class CornerMetricConfig(StrictTelemetryModel):
    brake_threshold_pct: float = Field(default=50.0, ge=0.0, le=100.0)
    throttle_threshold_pct: float = Field(default=50.0, ge=0.0, le=100.0)
    min_sustained_samples: int = Field(default=2, ge=1)


class CornerPerformance(StrictTelemetryModel):
    corner_id: str
    source: CornerSource
    config_version: str
    entry_speed_kph: Metric | None = None
    min_speed_kph: Metric | None = None
    exit_speed_kph: Metric | None = None
    braking_onset_s: Metric | None = None
    throttle_pickup_s: Metric | None = None
    corner_time_s: Metric | None = None
    time_delta_s: Metric | None = None
    speed_delta_at_exit_kph: Metric | None = None
    warnings: tuple[str, ...] = ()


def compute_corner_performance(
    segment: CornerSegment,
    samples: tuple[SampleRow, ...],
    reference_segment: CornerSegment | None = None,
    reference_samples: tuple[SampleRow, ...] = (),
    config: CornerMetricConfig | None = None,
) -> CornerPerformance:
    """Compute descriptive corner metrics for one configured segment."""
    rules = config if config is not None else CornerMetricConfig()
    warnings = list(segment.warnings)
    window = tuple(samples[index] for index in segment.indices if index < len(samples))
    if not window:
        warnings.append("segment contains no samples; all metrics omitted")
        return CornerPerformance(
            corner_id=segment.corner_id,
            source=segment.source,
            config_version=segment.config_version,
            warnings=tuple(warnings),
        )

    sources = tuple(dict.fromkeys(sample.source_ref for sample in window))
    speeds = tuple(sample.speed_kph for sample in window)
    valid_speeds = tuple(speed for speed in speeds if speed is not None)
    if len(valid_speeds) != len(speeds):
        warnings.append("speed channel incomplete within segment")

    origin = window[0].timestamp_utc
    elapsed = tuple(round((sample.timestamp_utc - origin).total_seconds(), 6) for sample in window)

    entry_speed = _speed_metric(valid_speeds[0], sources) if valid_speeds else None
    exit_speed = _speed_metric(valid_speeds[-1], sources) if valid_speeds else None
    min_speed = _speed_metric(min(valid_speeds), sources) if valid_speeds else None
    if not valid_speeds:
        warnings.append("speed channel missing; speed metrics omitted")

    braking = _first_sustained(
        tuple(sample.brake_pct for sample in window),
        elapsed,
        rules.brake_threshold_pct,
        rules.min_sustained_samples,
        sources,
    )
    throttle = _first_sustained(
        tuple(sample.throttle_pct for sample in window),
        elapsed,
        rules.throttle_threshold_pct,
        rules.min_sustained_samples,
        sources,
    )
    if braking is None:
        warnings.append("no sustained brake activation observed")
    if throttle is None:
        warnings.append("no sustained throttle pickup observed")

    corner_time_metric: Metric | None = None
    if len(window) >= 2:
        corner_time_metric = Metric(
            value=round(elapsed[-1] - elapsed[0], 6),
            unit="s",
            source_refs=sources,
        )
    else:
        warnings.append("fewer than two samples; corner time omitted")

    time_delta: Metric | None = None
    exit_delta: Metric | None = None
    if reference_segment is not None and reference_samples:
        reference_window = tuple(
            reference_samples[index]
            for index in reference_segment.indices
            if index < len(reference_samples)
        )
        if reference_window:
            reference_elapsed = tuple(
                round((sample.timestamp_utc - reference_window[0].timestamp_utc).total_seconds(), 6)
                for sample in reference_window
            )
            reference_time = reference_elapsed[-1] - reference_elapsed[0]
            if corner_time_metric is not None and corner_time_metric.value is not None:
                time_delta = Metric(
                    value=round(corner_time_metric.value - reference_time, 6),
                    unit="s",
                    source_refs=sources,
                )
            reference_speeds = tuple(
                sample.speed_kph for sample in reference_window if sample.speed_kph is not None
            )
            if valid_speeds and reference_speeds:
                exit_delta = Metric(
                    value=round(valid_speeds[-1] - reference_speeds[-1], 6),
                    unit="kph",
                    source_refs=sources,
                )
            else:
                warnings.append("exit speed delta omitted: channel missing")
        else:
            warnings.append("reference segment empty; deltas omitted")

    return CornerPerformance(
        corner_id=segment.corner_id,
        source=segment.source,
        config_version=segment.config_version,
        entry_speed_kph=entry_speed,
        min_speed_kph=min_speed,
        exit_speed_kph=exit_speed,
        braking_onset_s=braking,
        throttle_pickup_s=throttle,
        corner_time_s=corner_time_metric,
        time_delta_s=time_delta,
        speed_delta_at_exit_kph=exit_delta,
        warnings=tuple(warnings),
    )


def _speed_metric(value: float, sources: tuple[str, ...]) -> Metric:
    return Metric(value=round(value, 6), unit="kph", source_refs=sources)


def _first_sustained(
    values: tuple[float | None, ...],
    elapsed: tuple[float, ...],
    threshold: float,
    sustained: int,
    sources: tuple[str, ...],
) -> Metric | None:
    for index in range(len(values) - sustained + 1):
        window = values[index : index + sustained]
        if all(value is not None and value >= threshold for value in window):
            return Metric(
                value=elapsed[index],
                unit="s",
                source_refs=sources,
            )
    return None
