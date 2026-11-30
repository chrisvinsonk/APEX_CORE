"""Fixture-backed telemetry comparison integration tests (TEL-008).

The real DTOs and real comparison use case are exercised against checked-in
reference artifacts. No provider, network, clock or LLM is involved.
"""

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from apex.telemetry.comparability import select_comparable_laps
from apex.telemetry.comparison import (
    ComparisonRequest,
    ComparisonStatus,
    build_comparison,
    comparison_id,
)
from apex.telemetry.contracts import (
    AlignmentGrid,
    AlignmentMode,
    CornerConfiguration,
    CornerDefinition,
    CornerSource,
    LapRow,
    SampleRow,
)
from apex.telemetry.interpolation import (
    InterpolationPolicy,
    interpolate_channel,
)
from apex.telemetry.metrics import DELTA_CONVENTION

FIXTURES = Path(__file__).parent / "fixtures" / "telemetry"
SESSION = "openf1:session:9001"
CONFIG = "monza-2026-v1"
T0 = datetime(2026, 9, 6, 14, 0, tzinfo=UTC)


def _rows(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _corner_config() -> CornerConfiguration:
    return CornerConfiguration(
        circuit_id="monza",
        version=CONFIG,
        mode=AlignmentMode.ELAPSED_TIME,
        corners=(
            CornerDefinition(
                corner_id="t1",
                entry=1.0,
                exit=3.0,
                source=CornerSource.CALIBRATED,
                config_version=CONFIG,
            ),
        ),
    )


def _request(samples: Mapping[int, tuple[SampleRow, ...]] | None = None) -> ComparisonRequest:
    laps = tuple(LapRow.model_validate(row) for row in _rows("laps.json"))
    loaded = _rows("samples.json")
    resolved = samples if samples is not None else {
        int(lap): tuple(SampleRow.model_validate(row) for row in rows)
        for lap, rows in loaded.items()
    }
    return ComparisonRequest(
        session_ref=SESSION,
        config_ref=CONFIG,
        laps=laps,
        samples=resolved,
        reference_lap_number=12,
        comparison_lap_number=13,
        corner_config=_corner_config(),
        interpolation=InterpolationPolicy(max_gap_s=1.5),
    )


def test_fixture_comparison_matches_expected_reference_values() -> None:
    expected = _rows("expected.json")
    request = _request()

    result = build_comparison(request)

    assert result.status is ComparisonStatus.COMPLETED
    assert result.session_ref == SESSION
    assert result.config_ref == CONFIG
    assert result.grid.mode.value == expected["grid"]["mode"]
    assert result.grid.resolution == expected["grid"]["resolution"]
    assert list(result.grid.coordinates) == expected["grid"]["coordinates"]
    assert list(result.traces["speed_kph"][0].values) == expected["reference_speeds_kph"]
    assert list(result.traces["speed_kph"][1].values) == expected["comparison_speeds_kph"]
    assert result.deltas is not None
    assert result.deltas.lap_time_delta_s is not None
    assert result.deltas.lap_time_delta_s.value == expected["deltas"]["lap_time_s"]
    for name, value in expected["deltas"].items():
        if name in result.deltas.sector_deltas_s:
            assert result.deltas.sector_deltas_s[name].value == value
        elif name == "speed_kph" and result.deltas.speed_delta_kph is not None:
            assert result.deltas.speed_delta_kph.value == value
            assert result.deltas.speed_delta_kph.unit == "kph"
        elif name == "coverage_pct" and result.deltas.telemetry_coverage_pct is not None:
            assert result.deltas.telemetry_coverage_pct.value == value
            assert result.deltas.telemetry_coverage_pct.unit == "percent"
        elif name == "sample_gap_max_s" and result.deltas.sample_gap_max_s is not None:
            assert result.deltas.sample_gap_max_s.value == value
            assert result.deltas.sample_gap_max_s.unit == "s"
    assert result.deltas.method_version == "1.0.0"

    assert len(result.corners) == 1
    corner = result.corners[0]
    expected_corner = expected["corner"]
    assert corner.corner_id == expected_corner["corner_id"]
    assert corner.source.value == expected_corner["source"]
    assert corner.config_version == expected_corner["config_version"]
    assert corner.entry_speed_kph is not None
    assert corner.entry_speed_kph.value == expected_corner["entry_speed_kph"]
    assert corner.min_speed_kph is not None
    assert corner.min_speed_kph.value == expected_corner["min_speed_kph"]
    assert corner.exit_speed_kph is not None
    assert corner.exit_speed_kph.value == expected_corner["exit_speed_kph"]
    assert corner.braking_onset_s is not None
    assert corner.braking_onset_s.value == expected_corner["braking_onset_s"]
    assert corner.throttle_pickup_s is None
    assert corner.corner_time_s is not None
    assert corner.corner_time_s.value == expected_corner["corner_time_s"]
    assert corner.time_delta_s is not None
    assert corner.time_delta_s.value == expected_corner["time_delta_s"]
    assert corner.speed_delta_at_exit_kph is not None
    assert corner.speed_delta_at_exit_kph.value == expected_corner["speed_delta_at_exit_kph"]

    rejected = _rows("expected.json")["rejected_lap"]
    selection = select_comparable_laps(
        request.laps, request.reference_lap_number, request.comparability
    )
    pit_decisions = [
        decision
        for decision in selection.rejected
        if decision.lap.lap_number == rejected["lap_number"]
    ]
    assert len(pit_decisions) == 1
    assert rejected["reason"] in pit_decisions[0].reasons
    assert "comparison - reference" in DELTA_CONVENTION


def test_comparison_is_deterministic_and_stably_identified() -> None:
    request = _request()

    first = build_comparison(request)
    second = build_comparison(request)

    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert comparison_id(request) == comparison_id(request)
    assert comparison_id(request).startswith("cmp-")


def test_partial_fixture_masks_source_gap_and_reports_coverage() -> None:
    loaded = _rows("samples.json")
    samples = {
        int(lap): tuple(SampleRow.model_validate(row) for row in rows)
        for lap, rows in loaded.items()
    }
    samples[13] = tuple(
        sample
        for sample in samples[13]
        if sample.timestamp_utc != T0 + timedelta(minutes=1, seconds=4)
    )

    result = build_comparison(_request(samples))

    assert result.status is ComparisonStatus.PARTIAL
    reference_trace, comparison_trace = result.traces["speed_kph"]
    assert comparison_trace.values[4] is None
    assert comparison_trace.valid[4] is False
    assert comparison_trace.coverage_pct < 100.0
    assert comparison_trace.gap_count >= 1
    assert any("masked by source gaps" in warning for warning in result.warnings)
    assert result.deltas is not None
    assert result.deltas.speed_delta_kph is not None
    assert result.deltas.speed_delta_kph.value is not None
    assert result.deltas.telemetry_coverage_pct is not None
    assert result.deltas.telemetry_coverage_pct.value == min(
        reference_trace.coverage_pct, comparison_trace.coverage_pct
    )


def test_short_lap_stops_at_overlap_without_extrapolation() -> None:
    loaded = _rows("samples.json")
    samples = {
        int(lap): tuple(SampleRow.model_validate(row) for row in rows)
        for lap, rows in loaded.items()
    }
    samples[13] = samples[13][:3]

    result = build_comparison(_request(samples))

    assert result.grid.coordinates == (0.0, 1.0, 2.0)
    assert all(
        value is None or index <= 2
        for index, value in enumerate(result.traces["speed_kph"][1].values)
    )
    assert result.status is ComparisonStatus.COMPLETED

    extended_grid = AlignmentGrid(
        mode=AlignmentMode.ELAPSED_TIME,
        resolution=1.0,
        coordinates=(0.0, 1.0, 2.0, 6.0),
        origin_reference=samples[13][0].timestamp_utc,
    )
    trace = interpolate_channel(
        samples[13], extended_grid, "speed_kph", InterpolationPolicy(max_gap_s=2.0)
    )
    assert trace.values[3] is None
    assert trace.valid[3] is False
    assert any("suppressed (no extrapolation)" in warning for warning in trace.warnings)


def test_empty_and_rejected_comparisons_return_explicit_status() -> None:
    empty_request = _request(samples={12: (), 13: ()})
    empty = build_comparison(empty_request)

    assert empty.status is ComparisonStatus.INSUFFICIENT
    assert empty.deltas is None
    assert empty.corners == ()
    assert empty.warnings

    request = _request()
    without_pit_samples = request.model_dump()
    without_pit_samples["comparison_lap_number"] = 14
    with pytest.raises(ValidationError, match="no supplied samples"):
        ComparisonRequest.model_validate(without_pit_samples)

    with_pit_samples = request.model_dump()
    with_pit_samples["samples"][14] = with_pit_samples["samples"][12]
    with_pit_samples["comparison_lap_number"] = 14
    rejected = build_comparison(ComparisonRequest.model_validate(with_pit_samples))

    assert rejected.status is ComparisonStatus.REJECTED
    assert rejected.deltas is None
    assert rejected.traces == {}
    assert any("rejected" in warning for warning in rejected.warnings)


def test_invalid_fixture_sample_is_rejected_at_boundary() -> None:
    raw = _rows("samples.json")["12"][0]
    invalid = dict(raw)
    invalid["speed_kph"] = -1.0
    with pytest.raises(ValidationError):
        SampleRow.model_validate(invalid)
