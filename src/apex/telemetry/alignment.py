"""Telemetry time and distance alignment (TEL-002).

A common grid is built only where both laps have observed support. The grid is
limited to the overlap of the two sample ranges, so extrapolation is impossible
by construction. Raw samples are never mutated.
"""

from __future__ import annotations

import math
from datetime import datetime

from pydantic import AwareDatetime, Field

from apex.telemetry.contracts import (
    TELEMETRY_METHOD_VERSION,
    AlignmentGrid,
    AlignmentMode,
    SampleRow,
    StrictTelemetryModel,
)

ALIGNMENT_METHOD_VERSION = TELEMETRY_METHOD_VERSION


class AlignmentConfig(StrictTelemetryModel):
    mode: AlignmentMode = AlignmentMode.ELAPSED_TIME
    resolution: float = Field(default=1.0, gt=0)
    max_grid_points: int = Field(default=10_000, ge=2, le=100_000)
    coordinate_field: str | None = None
    coordinate_range: tuple[float, float] | None = None

    def model_post_init(self, __context: object) -> None:
        if self.coordinate_range is not None:
            low, high = self.coordinate_range
            if high <= low:
                raise ValueError("coordinate_range high must exceed low")


def build_grid(
    reference: tuple[SampleRow, ...],
    comparison: tuple[SampleRow, ...],
    config: AlignmentConfig | None = None,
) -> AlignmentGrid:
    """Return a deterministic shared grid; an empty grid means no valid overlap."""
    settings = config if config is not None else AlignmentConfig()
    warnings: list[str] = []
    if not reference or not comparison:
        return _empty_grid(
            settings,
            reference[0].timestamp_utc if reference else None,
            comparison[0].timestamp_utc if comparison else None,
            warnings,
        )

    ref_points, ref_origin, ref_warnings = _coordinates(reference, settings, "reference")
    cmp_points, cmp_origin, cmp_warnings = _coordinates(comparison, settings, "comparison")
    warnings.extend(ref_warnings)
    warnings.extend(cmp_warnings)
    if not ref_points or not cmp_points:
        return _empty_grid(settings, ref_origin, cmp_origin, warnings)

    start = max(min(ref_points), min(cmp_points))
    end = min(max(ref_points), max(cmp_points))
    if end < start:
        warnings.append("no overlapping sample range; grid is empty")
        return _empty_grid(settings, ref_origin, cmp_origin, warnings)

    first = math.ceil(round(start / settings.resolution, 9)) * settings.resolution
    count = int(math.floor(round((end - first) / settings.resolution, 9))) + 1
    if count < 1:
        warnings.append("resolution too coarse for overlapping range; grid is empty")
        return _empty_grid(settings, ref_origin, cmp_origin, warnings)
    if count > settings.max_grid_points:
        warnings.append(
            f"grid truncated from {count} to {settings.max_grid_points} points"
        )
        count = settings.max_grid_points
    coordinates = tuple(round(first + index * settings.resolution, 9) for index in range(count))
    return AlignmentGrid(
        mode=settings.mode,
        resolution=settings.resolution,
        coordinates=coordinates,
        coordinate_field=settings.coordinate_field,
        origin_reference=ref_origin,
        origin_comparison=cmp_origin,
        method_version=ALIGNMENT_METHOD_VERSION,
        warnings=tuple(warnings),
    )


def _coordinates(
    samples: tuple[SampleRow, ...], config: AlignmentConfig, label: str
) -> tuple[tuple[float, ...], AwareDatetime, tuple[str, ...]]:
    ordered = tuple(sorted(samples, key=lambda sample: sample.timestamp_utc))
    origin = ordered[0].timestamp_utc
    if config.mode is AlignmentMode.ELAPSED_TIME:
        points = tuple(
            round((sample.timestamp_utc - origin).total_seconds(), 9) for sample in ordered
        )
        return points, origin, ()
    if config.mode is AlignmentMode.LAP_DISTANCE:
        distances: list[float] = []
        for sample in ordered:
            if sample.distance_m is None:
                return (), origin, (f"{label}: distance_m missing; cannot build distance grid",)
            distances.append(sample.distance_m)
        return tuple(distances), origin, ()
    if config.coordinate_field is None or config.coordinate_range is None:
        return (), origin, (
            f"{label}: track coordinate calibration not supplied; grid is empty",
        )
    low, high = config.coordinate_range
    calibrated: list[float] = []
    for sample in ordered:
        raw = getattr(sample, config.coordinate_field, None)
        if not isinstance(raw, int | float):
            return (), origin, (f"{label}: calibrated coordinate channel missing",)
        if low <= float(raw) <= high:
            calibrated.append(float(raw))
    return tuple(calibrated), origin, ()


def _empty_grid(
    config: AlignmentConfig,
    reference_origin: datetime | None,
    comparison_origin: datetime | None,
    warnings: list[str],
) -> AlignmentGrid:
    return AlignmentGrid(
        mode=config.mode,
        resolution=config.resolution,
        coordinates=(),
        coordinate_field=config.coordinate_field,
        origin_reference=reference_origin,
        origin_comparison=comparison_origin,
        method_version=ALIGNMENT_METHOD_VERSION,
        warnings=tuple(warnings),
    )
