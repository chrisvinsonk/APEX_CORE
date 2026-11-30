"""Deterministic lap comparison orchestration (TEL-008).

The use case composes the smaller telemetry capabilities without a clock,
network call or provider SDK. Every result carries method versions, units,
alignment metadata, quality warnings and explicit validity masks. Nothing is
fabricated: rejected laps and empty grids stop the pipeline with a typed status.
"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum

from pydantic import Field

from apex.telemetry.alignment import AlignmentConfig, build_grid
from apex.telemetry.comparability import ComparabilityPolicy, select_comparable_laps
from apex.telemetry.contracts import (
    TELEMETRY_METHOD_VERSION,
    AlignmentGrid,
    ChannelTrace,
    CornerConfiguration,
    LapRow,
    SampleRow,
    StrictTelemetryModel,
)
from apex.telemetry.corner_metrics import (
    CornerMetricConfig,
    CornerPerformance,
    compute_corner_performance,
)
from apex.telemetry.corners import segment_lap
from apex.telemetry.interpolation import InterpolationPolicy, interpolate_channel
from apex.telemetry.metrics import LapDeltaReport, compute_lap_deltas

COMPARISON_METHOD_VERSION = TELEMETRY_METHOD_VERSION
DEFAULT_CHANNELS: tuple[str, ...] = ("speed_kph", "throttle_pct", "brake_pct", "gear")


class ComparisonStatus(StrEnum):
    COMPLETED = "completed"
    PARTIAL = "partial"
    INSUFFICIENT = "insufficient"
    REJECTED = "rejected"


class ComparisonRequest(StrictTelemetryModel):
    """Frozen, provider-neutral input for one two-lap comparison."""

    session_ref: str = Field(min_length=1)
    config_ref: str = Field(min_length=1)
    laps: tuple[LapRow, ...] = Field(min_length=1)
    samples: dict[int, tuple[SampleRow, ...]] = Field(min_length=1)
    reference_lap_number: int = Field(ge=1)
    comparison_lap_number: int = Field(ge=1)
    channels: tuple[str, ...] = DEFAULT_CHANNELS
    comparability: ComparabilityPolicy = Field(default_factory=ComparabilityPolicy)
    alignment: AlignmentConfig = Field(default_factory=AlignmentConfig)
    interpolation: InterpolationPolicy = Field(default_factory=InterpolationPolicy)
    corner_config: CornerConfiguration | None = None
    corner_metrics: CornerMetricConfig = Field(default_factory=CornerMetricConfig)

    def model_post_init(self, __context: object) -> None:
        if self.reference_lap_number == self.comparison_lap_number:
            raise ValueError("reference and comparison lap numbers must differ")
        if not self.channels:
            raise ValueError("at least one channel is required")
        if self.reference_lap_number not in self.samples:
            raise ValueError("reference lap has no supplied samples")
        if self.comparison_lap_number not in self.samples:
            raise ValueError("comparison lap has no supplied samples")


class ComparisonResult(StrictTelemetryModel):
    """Versioned comparison output with observable quality information."""

    status: ComparisonStatus
    session_ref: str
    config_ref: str
    reference_lap_number: int
    comparison_lap_number: int
    grid: AlignmentGrid
    traces: dict[str, tuple[ChannelTrace, ChannelTrace]] = {}
    deltas: LapDeltaReport | None = None
    corners: tuple[CornerPerformance, ...] = ()
    warnings: tuple[str, ...] = ()
    method_version: str = COMPARISON_METHOD_VERSION

    @property
    def is_usable(self) -> bool:
        return self.status in (ComparisonStatus.COMPLETED, ComparisonStatus.PARTIAL)


def build_comparison(request: ComparisonRequest) -> ComparisonResult:
    """Run the full comparison pipeline in a fixed, reproducible order."""
    selection = select_comparable_laps(
        request.laps, request.reference_lap_number, request.comparability
    )
    reference = selection.reference
    comparison = next(
        (lap for lap in selection.comparable if lap.lap_number == request.comparison_lap_number),
        None,
    )
    if reference is None or comparison is None:
        early_warnings = tuple(selection.warnings) + (
            "comparison lap was rejected or not found; no metrics calculated",
        )
        return _empty_result(request, ComparisonStatus.REJECTED, early_warnings)

    reference_samples = request.samples[request.reference_lap_number]
    comparison_samples = request.samples[request.comparison_lap_number]
    grid = build_grid(reference_samples, comparison_samples, request.alignment)
    if not grid.coordinates:
        return _empty_result(
            request,
            ComparisonStatus.INSUFFICIENT,
            tuple(grid.warnings) or ("alignment grid is empty; no metrics calculated",),
        )

    traces: dict[str, tuple[ChannelTrace, ChannelTrace]] = {}
    warnings: list[str] = list(grid.warnings)
    for channel in request.channels:
        reference_trace = interpolate_channel(
            reference_samples, grid, channel, request.interpolation
        )
        comparison_trace = interpolate_channel(
            comparison_samples, grid, channel, request.interpolation
        )
        traces[channel] = (reference_trace, comparison_trace)
        warnings.extend(f"reference {warning}" for warning in reference_trace.warnings)
        warnings.extend(f"comparison {warning}" for warning in comparison_trace.warnings)

    deltas = compute_lap_deltas(reference, comparison, traces)
    warnings.extend(deltas.warnings)

    corners: list[CornerPerformance] = []
    if request.corner_config is not None:
        reference_segments = segment_lap(reference_samples, grid, request.corner_config)
        comparison_segments = segment_lap(comparison_samples, grid, request.corner_config)
        for reference_segment, comparison_segment in zip(
            reference_segments, comparison_segments, strict=True
        ):
            performance = compute_corner_performance(
                comparison_segment,
                comparison_samples,
                reference_segment,
                reference_samples,
                request.corner_metrics,
            )
            corners.append(performance)
            warnings.extend(
                f"{comparison_segment.corner_id}: {warning}" for warning in performance.warnings
            )

    incomplete = any(
        not trace.valid or trace.coverage_pct < 100.0
        for pair in traces.values()
        for trace in pair
    )
    status = ComparisonStatus.PARTIAL if incomplete else ComparisonStatus.COMPLETED
    return ComparisonResult(
        status=status,
        session_ref=request.session_ref,
        config_ref=request.config_ref,
        reference_lap_number=reference.lap_number,
        comparison_lap_number=comparison.lap_number,
        grid=grid,
        traces=traces,
        deltas=deltas,
        corners=tuple(corners),
        warnings=tuple(warnings),
    )


def comparison_id(request: ComparisonRequest) -> str:
    """Stable identity of a request; identical requests reuse one comparison."""
    fingerprint = json.dumps(
        request.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    )
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
    return f"cmp-{digest[:20]}"



def _empty_result(
    request: ComparisonRequest, status: ComparisonStatus, warnings: tuple[str, ...]
) -> ComparisonResult:
    return ComparisonResult(
        status=status,
        session_ref=request.session_ref,
        config_ref=request.config_ref,
        reference_lap_number=request.reference_lap_number,
        comparison_lap_number=request.comparison_lap_number,
        grid=AlignmentGrid(
            mode=request.alignment.mode,
            resolution=request.alignment.resolution,
            coordinates=(),
            coordinate_field=request.alignment.coordinate_field,
            method_version=COMPARISON_METHOD_VERSION,
        ),
        warnings=warnings,
    )
