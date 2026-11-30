"""Corner configuration and lap segmentation (TEL-005).

Calibrated corner boundaries are injected as versioned configuration. When no
calibration exists, speed minima may be used to infer candidate segments, but
those segments are explicitly labelled ``inferred``. Location coordinates are
never interpreted as lateral track position.
"""

from __future__ import annotations

from pydantic import Field

from apex.telemetry.contracts import (
    AlignmentGrid,
    CornerConfiguration,
    CornerDefinition,
    CornerSegment,
    CornerSource,
    SampleRow,
    StrictTelemetryModel,
)
from apex.telemetry.interpolation import sample_coordinate


class InferenceConfig(StrictTelemetryModel):
    speed_ratio: float = Field(default=0.9, gt=0.0, lt=1.0)
    min_segment_samples: int = Field(default=3, ge=2)
    config_version: str = Field(min_length=1, default="inferred-1.0.0")


def segment_lap(
    samples: tuple[SampleRow, ...], grid: AlignmentGrid, config: CornerConfiguration
) -> tuple[CornerSegment, ...]:
    """Slice one lap into configured corner windows on the grid's coordinate."""
    if not samples:
        return ()
    origin = min(sample.timestamp_utc for sample in samples)
    points = tuple(
        (sample, sample_coordinate(sample, grid, origin)) for sample in samples
    )
    segments: list[CornerSegment] = []
    for corner in config.corners:
        selected = [
            (index, point)
            for index, (_, point) in enumerate(points)
            if point is not None and corner.entry <= point <= corner.exit
        ]
        warnings: list[str] = []
        if len(selected) < 2:
            warnings.append(f"{corner.corner_id}: fewer than two samples in segment")
        segments.append(
            CornerSegment(
                corner_id=corner.corner_id,
                source=corner.source,
                config_version=config.version,
                indices=tuple(index for index, _ in selected),
                coordinates=tuple(round(point, 6) for _, point in selected),
                warnings=tuple(warnings),
            )
        )
    return tuple(segments)


def infer_corners_from_speed(
    samples: tuple[SampleRow, ...], grid: AlignmentGrid, config: InferenceConfig | None = None
) -> CornerConfiguration:
    """Derive candidate corner windows from speed minima; label them inferred."""
    rules = config if config is not None else InferenceConfig()
    ordered = tuple(sorted(samples, key=lambda sample: sample.timestamp_utc))
    speeds: list[float] = []
    for sample in ordered:
        if sample.speed_kph is None:
            return CornerConfiguration(
                circuit_id="uncalibrated",
                version=rules.config_version,
                mode=grid.mode,
                corners=(),
            )
        speeds.append(sample.speed_kph)
    if not speeds:
        return CornerConfiguration(
            circuit_id="uncalibrated",
            version=rules.config_version,
            mode=grid.mode,
            corners=(),
        )
    maximum = max(speeds)
    threshold = maximum * rules.speed_ratio
    origin = ordered[0].timestamp_utc
    candidates: list[tuple[float, float]] = []
    run: list[float] = []
    for sample in ordered:
        speed = sample.speed_kph
        point = sample_coordinate(sample, grid, origin)
        if speed is not None and speed <= threshold and point is not None:
            run.append(point)
        elif run:
            if len(run) >= rules.min_segment_samples:
                candidates.append((min(run), max(run)))
            run = []
    if len(run) >= rules.min_segment_samples:
        candidates.append((min(run), max(run)))

    corners = tuple(
        CornerDefinition(
            corner_id=f"inferred-{index + 1}",
            name=f"Inferred segment {index + 1}",
            entry=entry,
            exit=exit if exit > entry else entry + grid.resolution,
            source=CornerSource.INFERRED,
            config_version=rules.config_version,
        )
        for index, (entry, exit) in enumerate(candidates)
    )
    return CornerConfiguration(
        circuit_id="uncalibrated",
        version=rules.config_version,
        mode=grid.mode,
        corners=corners,
    )
