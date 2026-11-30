"""Deterministic unit tests for telemetry analytics (TEL-001–TEL-007)."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from apex.telemetry.alignment import AlignmentConfig, build_grid
from apex.telemetry.anomalies import (
    AnomalyReport,
    BaselineConfig,
    build_baseline,
    detect_anomalies,
)
from apex.telemetry.comparability import (
    ComparabilityPolicy,
    select_comparable_laps,
)
from apex.telemetry.contracts import (
    AlignmentMode,
    CornerConfiguration,
    CornerDefinition,
    CornerSegment,
    CornerSource,
    InterpolationMethod,
    LapRow,
    SampleRow,
)
from apex.telemetry.corner_metrics import (
    CornerMetricConfig,
    compute_corner_performance,
)
from apex.telemetry.corners import (
    InferenceConfig,
    infer_corners_from_speed,
    segment_lap,
)
from apex.telemetry.interpolation import (
    InterpolationPolicy,
    interpolate_channel,
)
from apex.telemetry.metrics import compute_lap_deltas

T0 = datetime(2026, 9, 6, 14, 0, tzinfo=UTC)
SESSION = "openf1:session:9001"
CONFIG = "monza-2026-v1"


def _sample(
    offset: float,
    speed: float | None,
    *,
    brake: float | None = 0.0,
    throttle: float | None = 100.0,
    gear: int | None = 8,
    distance: float | None = None,
    ref: str = "ref",
) -> SampleRow:
    return SampleRow(
        timestamp_utc=T0 + timedelta(seconds=offset),
        source_ref=ref,
        speed_kph=speed,
        brake_pct=brake,
        throttle_pct=throttle,
        gear=gear,
        distance_m=distance,
    )


def _baseline_samples() -> tuple[SampleRow, ...]:
    return tuple(
        _sample(index, 100.0 + index, brake=10.0 + index, distance=float(index) * 10)
        for index in range(6)
    )


def _lap(number: int, time: float | None = 90.0, **overrides: object) -> LapRow:
    values: dict[str, object] = {
        "lap_number": number,
        "source_ref": f"lap-{number}",
        "session_ref": SESSION,
        "config_ref": CONFIG,
        "lap_time_s": time,
        "sector1_s": 25.0,
        "sector2_s": 30.0,
        "sector3_s": 35.0,
        "compound": "SOFT",
    }
    values.update(overrides)
    return LapRow.model_validate(values)


# TEL-001


def test_comparability_accepts_clean_laps_and_rejects_explicit_reasons() -> None:
    laps = (
        _lap(1),
        _lap(2, 91.0, is_pit_in=True),
        _lap(3, 92.0, config_ref="other-config"),
        _lap(4, 93.0, validity_flags=("out_of_range",)),
        _lap(5, 94.0),
    )

    selection = select_comparable_laps(laps, 1)

    assert selection.reference is not None
    assert [lap.lap_number for lap in selection.comparable] == [5]
    reasons = {decision.lap.lap_number: decision.reasons for decision in selection.rejected}
    assert reasons[2] == ("pit lap",)
    assert reasons[3] == ("config mismatch",)
    assert reasons[4] == ("invalid lap:out_of_range",)
    assert "3 lap(s) rejected" in selection.warnings[0]


def test_comparability_with_pit_laps_allowed_and_missing_reference() -> None:
    laps = (_lap(1, is_pit_in=True), _lap(2, 91.0, is_pit_in=True))

    allowed = select_comparable_laps(laps, 1, ComparabilityPolicy(allow_pit_laps=True))
    assert [lap.lap_number for lap in allowed.comparable] == [2]

    missing = select_comparable_laps(laps, 99)
    assert missing.reference is None
    assert missing.comparable == ()
    assert "reference lap 99 not found" in missing.warnings[0]

    empty = select_comparable_laps((), 1)
    assert empty.warnings == ("no laps supplied; nothing selected",)


# TEL-002


def test_elapsed_grid_uses_overlap_only_and_never_extrapolates() -> None:
    reference = _baseline_samples()
    comparison = tuple(
        _sample(index + 0.5, 110.0 + index, ref="cmp") for index in range(6)
    )

    grid = build_grid(reference, comparison, AlignmentConfig(resolution=1.0))

    assert grid.mode is AlignmentMode.ELAPSED_TIME
    assert grid.coordinates == (0.0, 1.0, 2.0, 3.0, 4.0, 5.0)
    assert grid.origin_reference == reference[0].timestamp_utc
    assert grid.origin_comparison == comparison[0].timestamp_utc


def test_grid_reports_missing_distance_calibration_and_no_overlap() -> None:
    without_distance = tuple(_sample(index, 100.0) for index in range(6))
    no_distance = build_grid(
        without_distance,
        without_distance,
        AlignmentConfig(mode=AlignmentMode.LAP_DISTANCE),
    )
    assert no_distance.coordinates == ()
    assert "distance_m missing" in no_distance.warnings[0]

    uncalibrated = build_grid(
        _baseline_samples(),
        _baseline_samples(),
        AlignmentConfig(mode=AlignmentMode.TRACK_COORDINATE),
    )
    assert "calibration not supplied" in uncalibrated.warnings[0]

    no_overlap = build_grid(
        (_sample(0, 100, distance=0.0), _sample(1, 110, distance=1.0)),
        (_sample(10, 100, distance=10.0), _sample(11, 110, distance=11.0)),
        AlignmentConfig(mode=AlignmentMode.LAP_DISTANCE),
    )
    assert no_overlap.coordinates == ()
    assert any("no overlapping sample range" in warning for warning in no_overlap.warnings)

    empty = build_grid((), ())
    assert empty.coordinates == ()


def test_grid_truncates_to_injected_limit() -> None:
    samples = tuple(_sample(index, 100.0) for index in range(20))
    grid = build_grid(samples, samples, AlignmentConfig(resolution=0.1, max_grid_points=5))

    assert len(grid.coordinates) == 5
    assert any("truncated" in warning for warning in grid.warnings)


# TEL-003


def test_linear_interpolation_masks_gaps_and_suppresses_extrapolation() -> None:
    samples = (
        _sample(0, 100.0),
        _sample(1, 200.0),
        _sample(4, 500.0),
        _sample(5, 600.0),
    )
    grid = build_grid(samples, samples, AlignmentConfig(resolution=1.0))

    trace = interpolate_channel(
        samples, grid, "speed_kph", InterpolationPolicy(max_gap_s=1.5)
    )

    assert trace.method is InterpolationMethod.LINEAR
    assert trace.values[:2] == (100.0, 200.0)
    assert trace.values[2] is None
    assert trace.gap_count >= 1
    assert trace.coverage_pct < 100.0
    assert any("masked by source gaps" in warning for warning in trace.warnings)


def test_discrete_channels_are_held_not_interpolated() -> None:
    samples = (
        _sample(0, 100.0, gear=6),
        _sample(1, 100.0, gear=7),
        _sample(2, 100.0, gear=8),
    )
    grid = build_grid(samples, samples, AlignmentConfig(resolution=1.0))

    trace = interpolate_channel(
        samples, grid, "gear", InterpolationPolicy(discrete_method=InterpolationMethod.PREVIOUS)
    )

    assert trace.discrete is True
    assert trace.method is InterpolationMethod.PREVIOUS
    assert trace.values == (6.0, 7.0, 8.0)


def test_missing_channel_and_insufficient_series_are_explicit() -> None:
    samples = (_sample(0, None), _sample(1, None))
    grid = build_grid(samples, samples)

    trace = interpolate_channel(samples, grid, "speed_kph")

    assert trace.method is InterpolationMethod.NONE
    assert set(trace.values) == {None}
    assert any("insufficient observed samples" in warning for warning in trace.warnings)

    with pytest.raises(ValueError, match="unknown telemetry channel"):
        interpolate_channel(samples, grid, "lap_time_s")


# TEL-004


def test_lap_and_sector_deltas_use_documented_sign_and_omit_missing() -> None:
    report = compute_lap_deltas(_lap(1, 90.0), _lap(2, 91.0, sector2_s=None))

    assert report.lap_time_delta_s is not None
    assert report.lap_time_delta_s.value == 1.0
    assert report.lap_time_delta_s.unit == "s"
    assert report.lap_time_delta_s.source_refs == ("lap-1", "lap-2")
    assert set(report.sector_deltas_s) == {"sector1", "sector3"}
    assert any("sector2_s missing" in warning for warning in report.warnings)

    faster = compute_lap_deltas(_lap(1, 90.0), _lap(2, 89.0))
    assert faster.lap_time_delta_s is not None
    assert faster.lap_time_delta_s.value == -1.0


def test_trace_deltas_carry_units_coverage_and_flags() -> None:
    reference = tuple(_sample(index, 100.0 + index * 10) for index in range(4))
    comparison = tuple(_sample(index, 105.0 + index * 10, ref="cmp") for index in range(4))
    grid = build_grid(reference, comparison)
    traces = {
        "speed_kph": (
            interpolate_channel(reference, grid, "speed_kph"),
            interpolate_channel(comparison, grid, "speed_kph"),
        )
    }

    report = compute_lap_deltas(_lap(1), _lap(2), traces)

    assert report.speed_delta_kph is not None
    assert report.speed_delta_kph.value == 5.0
    assert report.speed_delta_kph.unit == "kph"
    assert report.telemetry_coverage_pct is not None
    assert report.telemetry_coverage_pct.value == 100.0
    assert report.sample_gap_max_s is not None
    assert report.sample_gap_max_s.unit == "s"


# TEL-005


def test_calibrated_segmentation_uses_injected_configuration() -> None:
    config = CornerConfiguration(
        circuit_id="monza",
        version="v1",
        mode=AlignmentMode.ELAPSED_TIME,
        corners=(
            CornerDefinition(
                corner_id="t1", entry=0.0, exit=2.0, source=CornerSource.CALIBRATED,
                config_version="v1",
            ),
        ),
    )
    samples = tuple(_sample(index, 100.0, distance=float(index) * 10) for index in range(4))
    grid = build_grid(samples, samples)

    segments = segment_lap(samples, grid, config)

    assert len(segments) == 1
    assert segments[0].source is CornerSource.CALIBRATED
    assert segments[0].indices == (0, 1, 2)
    assert segments[0].config_version == "v1"


def test_inferred_corners_are_labelled_and_empty_without_speed() -> None:
    samples = tuple(
        _sample(index, 100.0 if index in (0, 1, 3, 4) else 200.0) for index in range(5)
    )
    grid = build_grid(samples, samples)

    inferred = infer_corners_from_speed(
        samples, grid, InferenceConfig(speed_ratio=0.6, min_segment_samples=2)
    )

    assert inferred.circuit_id == "uncalibrated"
    assert len(inferred.corners) == 2
    assert all(corner.source is CornerSource.INFERRED for corner in inferred.corners)

    empty = infer_corners_from_speed(
        (_sample(0, None), _sample(1, None)), grid, InferenceConfig(min_segment_samples=2)
    )
    assert empty.corners == ()

    with pytest.raises(ValidationError):
        CornerDefinition(
            corner_id="bad", entry=5.0, exit=5.0, source=CornerSource.CALIBRATED,
            config_version="v1",
        )


# TEL-006


def test_corner_metrics_report_observations_and_comparison_deltas() -> None:
    reference = (
        _sample(0, 200.0, brake=80.0, throttle=0.0, ref="r1"),
        _sample(1, 120.0, brake=80.0, throttle=0.0, ref="r2"),
        _sample(2, 130.0, brake=0.0, throttle=80.0, ref="r3"),
        _sample(3, 130.0, brake=0.0, throttle=80.0, ref="r4"),
    )
    comparison = (
        _sample(0, 210.0, brake=80.0, throttle=0.0, ref="c1"),
        _sample(1, 115.0, brake=80.0, throttle=0.0, ref="c2"),
        _sample(2, 140.0, brake=0.0, throttle=80.0, ref="c3"),
        _sample(3, 140.0, brake=0.0, throttle=80.0, ref="c4"),
    )
    reference_segment = corner_segment(reference, (0, 1, 2, 3))
    comparison_segment = corner_segment(comparison, (0, 1, 2, 3))

    result = compute_corner_performance(
        comparison_segment, comparison, reference_segment, reference, CornerMetricConfig()
    )

    assert result.entry_speed_kph is not None
    assert result.entry_speed_kph.value == 210.0
    assert result.min_speed_kph is not None
    assert result.min_speed_kph.value == 115.0
    assert result.exit_speed_kph is not None
    assert result.exit_speed_kph.value == 140.0
    assert result.braking_onset_s is not None
    assert result.braking_onset_s.value == 0.0
    assert result.throttle_pickup_s is not None
    assert result.throttle_pickup_s.value == 2.0
    assert result.time_delta_s is not None
    assert result.time_delta_s.value == 0.0
    assert result.speed_delta_at_exit_kph is not None
    assert result.speed_delta_at_exit_kph.value == 10.0


def test_corner_metrics_omit_missing_channels() -> None:
    samples = (_sample(0, None, brake=None, throttle=None),)
    segment = corner_segment(samples, (0,))

    result = compute_corner_performance(segment, samples)

    assert result.entry_speed_kph is None
    assert result.corner_time_s is None
    assert any("fewer than two samples" in warning for warning in result.warnings)
    assert any("speed channel missing" in warning for warning in result.warnings)


def corner_segment(samples: tuple[SampleRow, ...], indices: tuple[int, ...]) -> CornerSegment:
    return CornerSegment(
        corner_id="t1",
        source=CornerSource.CALIBRATED,
        config_version="v1",
        indices=indices,
        coordinates=tuple(float(index) for index in indices),
    )


# TEL-007


def test_baseline_detects_outliers_without_modifying_samples() -> None:
    samples = _baseline_samples()
    rules = BaselineConfig(min_samples=4, channels=("speed_kph",))
    baseline = build_baseline(samples, rules)

    assert len(baseline) == 1
    assert baseline[0].channel == "speed_kph"
    assert baseline[0].sample_count == 6

    probe = samples + (_sample(6, 1000.0),)
    report = detect_anomalies(probe, baseline, rules)

    assert isinstance(report, AnomalyReport)
    assert len(report.anomalies) == 1
    assert report.anomalies[0].value == 1000.0
    assert probe[-1].speed_kph == 1000.0


def test_insufficient_baseline_returns_warning_and_no_detections() -> None:
    samples = (_sample(0, 100.0), _sample(1, 200.0))
    rules = BaselineConfig(min_samples=5, channels=("speed_kph",))
    baseline = build_baseline(samples, rules)

    report = detect_anomalies(samples, baseline, rules)

    assert baseline == ()
    assert report.anomalies == ()
    assert "no baseline for: speed_kph" in report.warnings[0]
