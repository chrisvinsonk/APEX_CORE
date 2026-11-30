"""Lap, sector and aligned-channel delta metrics (TEL-004).

Sign convention is fixed everywhere in Phase 1: ``delta = comparison -
reference``. A positive time delta therefore means the comparison lap is slower.
Metrics are omitted, never zero-filled, when their inputs are not observed.
"""

from __future__ import annotations

from apex.telemetry.contracts import (
    TELEMETRY_METHOD_VERSION,
    ChannelTrace,
    LapRow,
    Metric,
    StrictTelemetryModel,
)

METRICS_METHOD_VERSION = TELEMETRY_METHOD_VERSION
DELTA_CONVENTION = "delta = comparison - reference; positive time delta means comparison is slower"


class LapDeltaReport(StrictTelemetryModel):
    session_ref: str
    reference_lap_number: int
    comparison_lap_number: int
    lap_time_delta_s: Metric | None = None
    sector_deltas_s: dict[str, Metric] = {}
    speed_delta_kph: Metric | None = None
    telemetry_coverage_pct: Metric | None = None
    sample_gap_max_s: Metric | None = None
    warnings: tuple[str, ...] = ()
    method_version: str = METRICS_METHOD_VERSION


def compute_lap_deltas(
    reference: LapRow,
    comparison: LapRow,
    traces: dict[str, tuple[ChannelTrace, ChannelTrace]] | None = None,
) -> LapDeltaReport:
    """Compute documented deltas from two comparable laps."""
    warnings: list[str] = []
    if reference.session_ref != comparison.session_ref:
        warnings.append("laps belong to different sessions; deltas are not comparable")
    if reference.config_ref != comparison.config_ref:
        warnings.append("laps use different session configurations; deltas are not comparable")

    sources = (reference.source_ref, comparison.source_ref)
    lap_delta = _difference(reference.lap_time_s, comparison.lap_time_s, sources)
    if lap_delta is None:
        warnings.append("lap_time_s missing on one or both laps; delta omitted")

    sectors: dict[str, Metric] = {}
    for name, attribute in (
        ("sector1", "sector1_s"),
        ("sector2", "sector2_s"),
        ("sector3", "sector3_s"),
    ):
        metric = _difference(
            getattr(reference, attribute),
            getattr(comparison, attribute),
            sources,
        )
        if metric is None:
            warnings.append(f"{attribute} missing on one or both laps; delta omitted")
        else:
            sectors[name] = metric

    speed_delta: Metric | None = None
    coverage: Metric | None = None
    gap: Metric | None = None
    if traces:
        speed_delta = _trace_delta(traces, sources, warnings)
        coverage_values = [
            reference_trace.coverage_pct
            for reference_trace, comparison_trace in traces.values()
        ] + [
            comparison_trace.coverage_pct
            for reference_trace, comparison_trace in traces.values()
        ]
        if coverage_values:
            coverage = Metric(
                value=round(min(coverage_values), 6),
                unit="percent",
                source_refs=sources,
            )
        gaps = [
            trace.max_source_gap
            for pair in traces.values()
            for trace in pair
            if trace.max_source_gap is not None
        ]
        if gaps:
            gap = Metric(
                value=round(max(gaps), 6),
                unit="s",
                source_refs=sources,
            )

    return LapDeltaReport(
        session_ref=reference.session_ref,
        reference_lap_number=reference.lap_number,
        comparison_lap_number=comparison.lap_number,
        lap_time_delta_s=lap_delta,
        sector_deltas_s=sectors,
        speed_delta_kph=speed_delta,
        telemetry_coverage_pct=coverage,
        sample_gap_max_s=gap,
        warnings=tuple(warnings),
    )


def _difference(
    reference: float | None,
    comparison: float | None,
    sources: tuple[str, ...],
) -> Metric | None:
    if reference is None or comparison is None:
        return None
    return Metric(
        value=round(comparison - reference, 6),
        unit="s",
        source_refs=sources,
    )


def _trace_delta(
    traces: dict[str, tuple[ChannelTrace, ChannelTrace]],
    sources: tuple[str, ...],
    warnings: list[str],
) -> Metric | None:
    pair = traces.get("speed_kph")
    if pair is None:
        warnings.append("speed channel not supplied; speed delta omitted")
        return None
    reference_trace, comparison_trace = pair
    if reference_trace.discrete or comparison_trace.discrete:
        warnings.append("speed channel is discrete; delta omitted")
        return None
    differences = [
        round(comparison - reference, 6)
        for reference, comparison in zip(
            reference_trace.values, comparison_trace.values, strict=True
        )
        if reference is not None and comparison is not None
    ]
    if not differences:
        warnings.append("no jointly valid speed samples; speed delta omitted")
        return None
    return Metric(
        value=round(sum(differences) / len(differences), 6),
        unit="kph",
        source_refs=sources,
    )
