# Telemetry contracts and comparison pipeline

The telemetry package (`apex.telemetry`) owns alignment, interpolation, lap/corner metrics, anomaly baselines and deterministic comparison output. It is provider-neutral: the API layer translates canonical data-platform rows into these DTOs, and domain modules never import each other's internals (ADR-001).

## Contracts (TEL-001–TEL-008)

- `contracts.py` defines frozen, `extra="forbid"` DTOs and `Metric` — `value`, `unit`, `method_version`, `source_refs`, `quality_flags`, optional uncertainty. Every channel field encodes its unit: `speed_kph`, `throttle_pct`, `brake_pct`, `distance_m`, `lap_time_s`. Timestamps are timezone-aware UTC. Coordinates (`x`, `y`, `z`) stay in the provider frame and are never described as lateral track position.
- `comparability.py` selects laps under an injected `ComparabilityPolicy` (pit laps, invalid laps, session/config/compound mismatch and missing lap times are rejected with reason codes). No lap is silently dropped.
- `alignment.py` builds a shared grid in elapsed-time, lap-distance or calibrated track-coordinate mode. Elapsed time is measured from each lap's own first sample, so shifted absolute timestamps align. The grid is restricted to the overlap of both sample ranges; resolution and maximum point count are injected.
- `interpolation.py` projects channels onto the grid. Continuous channels are linear by default; discrete channels (`gear`, `drs_state`) use nearest/previous and are never interpolated. Every trace carries a validity mask, coverage percentage, largest source gap and gap count. Gaps above `max_gap_s` are masked; values outside observed support are suppressed rather than extrapolated. Raw samples are never modified.
- `metrics.py` computes lap, sector and speed deltas with one convention: **`delta = comparison - reference`**, so a positive time delta means the comparison lap is slower. Missing inputs omit the metric and add a warning; no zero-fill.
- `corners.py` uses injected, versioned `CornerConfiguration` boundaries. If none is supplied, `infer_corners_from_speed` may label speed-minima segments as `inferred`; it never labels them calibrated.
- `corner_metrics.py` produces descriptive entry/minimum/exit speeds, sustained brake onset, throttle pickup and segment time/delta. Onset and pickup times are seconds relative to the first sample of the segment. Thresholds and sustained-sample counts are injected. These are observations, not causal claims.
- `anomalies.py` computes a robust median/MAD baseline from observed samples. Fewer than `min_samples` yields no baseline and an explicit warning; anomaly scores are descriptive, not fault diagnoses.
- `comparison.py` composes the above into `ComparisonResult` with status `completed`, `partial`, `insufficient` or `rejected`. A rejected lap or empty grid stops the pipeline before metrics.

## Units and quality

All derived values carry units and a method version (`TELEMETRY_METHOD_VERSION`, currently `1.0.0`). `TelemetryQualityFlag` records missing channels, masked gaps, suppressed extrapolation, inferred segments, session/config mismatch and pit laps. `AlignmentGrid` records its mode, resolution and coordinate field; `ChannelTrace` records interpolation method and coverage. Warnings are returned to callers and surfaced by the API; they are never logged in place of data.

## Fixture-backed reference tests (TEL-008)

`tests/fixtures/telemetry/` contains checked-in laps, per-lap samples and expected values with timestamps in UTC and units in field names. `tests/test_telemetry_integration.py` runs the real comparison pipeline against those fixtures and asserts exact expected deltas, coverage, warning behaviour, rejection of pit laps, determinism and validation failures. No live provider, LLM, benchmark timing or accuracy claim is involved.

## Local use

```python
from apex.telemetry.comparison import build_comparison, comparison_id

result = build_comparison(request)
identifier = comparison_id(request)  # stable for identical inputs
```

The API layer exposes this through `POST /api/v1/telemetry/comparisons` and `GET /api/v1/telemetry/comparisons/{comparison_id}`; see [API.md](API.md).
