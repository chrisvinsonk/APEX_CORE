"""Transparent baseline lap-time and tyre-degradation estimators.

The estimates are robust medians and median pairwise slopes. They are
explicitly labelled as estimates: fuel, traffic, damage, setup and team orders
are not observed here, so residuals are never called pure tyre degradation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from statistics import median

from apex.strategy_simulator.contracts import (
    LAP_TIME_MODEL_VERSION,
    TYRE_MODEL_VERSION,
    Compound,
    HistoricalLapDataset,
    LapTimeModel,
    TyreDegradationModel,
)
from apex.strategy_simulator.stats import quantile, theil_sen_slope


def estimate_lap_time_model(
    dataset: HistoricalLapDataset,
    *,
    fallback_base_pace_s: float,
    fallback_compound_offsets_s: Mapping[str, float] | None = None,
    fallback_track_evolution_s_per_lap: float = 0.0,
    fallback_tyre_slopes_s_per_lap: Mapping[str, float] | None = None,
) -> LapTimeModel:
    """Estimate a baseline pace with compound and track-evolution controls."""
    if fallback_base_pace_s <= 0.0:
        raise ValueError("fallback_base_pace_s must be positive")

    warnings = list(dataset.warnings)
    assumptions: list[str] = []
    observations = dataset.clean_observations
    offsets = dict(fallback_compound_offsets_s or {})
    slopes = dict(fallback_tyre_slopes_s_per_lap or {})
    source_refs = tuple(
        dict.fromkeys(ref for row in dataset.observations for ref in row.source_refs)
    )

    if not observations:
        warnings.append("LAP_TIME_MODEL_USED_FALLBACK")
        assumptions.append("base pace is a configured scenario assumption")
        low = round(fallback_base_pace_s - 0.5, 6)
        high = round(fallback_base_pace_s + 0.5, 6)
        return LapTimeModel(
            base_pace_s=fallback_base_pace_s,
            compound_offsets_s=offsets,
            track_evolution_s_per_lap=fallback_track_evolution_s_per_lap,
            observation_count=0,
            base_pace_uncertainty_s=(max(0.001, low), high),
            warnings=tuple(dict.fromkeys(warnings)),
            assumptions=tuple(assumptions),
            source_refs=source_refs,
            method_version=LAP_TIME_MODEL_VERSION,
        )

    first_lap = min(row.lap_number for row in observations)
    per_compound: dict[str, list[float]] = {}
    for row in observations:
        if row.compound is not None:
            per_compound.setdefault(row.compound.value, []).append(row.lap_time_s or 0.0)

    all_times = [row.lap_time_s or 0.0 for row in observations]
    global_median = median(all_times)
    for compound, times in sorted(per_compound.items()):
        offsets.setdefault(compound, round(median(times) - global_median, 6))

    adjusted_times: list[float] = []
    for row in observations:
        lap_time = row.lap_time_s or 0.0
        compound = row.compound.value if row.compound is not None else ""
        adjusted = lap_time - offsets.get(compound, 0.0)
        adjusted -= fallback_track_evolution_s_per_lap * (row.lap_number - first_lap)
        adjusted -= slopes.get(compound, 0.0) * (row.tyre_age_laps or 0)
        adjusted_times.append(adjusted)

    base_pace = median(adjusted_times)
    if base_pace <= 0.0:
        warnings.append("LAP_TIME_MODEL_USED_FALLBACK")
        base_pace = fallback_base_pace_s
        assumptions.append("estimated base pace was non-positive; scenario fallback applied")
    spread = median([abs(value - base_pace) for value in adjusted_times])
    margin = max(0.25, 2.0 * spread)
    return LapTimeModel(
        base_pace_s=round(base_pace, 6),
        compound_offsets_s={key: round(value, 6) for key, value in offsets.items()},
        track_evolution_s_per_lap=fallback_track_evolution_s_per_lap,
        observation_count=len(observations),
        base_pace_uncertainty_s=(
            round(max(0.001, base_pace - margin), 6),
            round(base_pace + margin, 6),
        ),
        warnings=tuple(dict.fromkeys(warnings)),
        assumptions=tuple(assumptions),
        source_refs=source_refs,
        method_version=LAP_TIME_MODEL_VERSION,
    )


def estimate_tyre_degradation(
    dataset: HistoricalLapDataset,
    lap_time_model: LapTimeModel,
    *,
    required_compounds: Sequence[Compound] = (),
    fallback_slopes_s_per_lap: Mapping[str, float] | None = None,
) -> TyreDegradationModel:
    """Estimate compound-specific linear degradation with robust pair slopes."""
    warnings = ["FUEL_TRAFFIC_DAMAGE_NOT_OBSERVED"]
    warnings.extend(dataset.warnings)
    fallbacks = dict(fallback_slopes_s_per_lap or {})
    source_refs = tuple(
        dict.fromkeys(ref for row in dataset.observations for ref in row.source_refs)
    )
    observations = dataset.clean_observations
    first_lap = min((row.lap_number for row in observations), default=1)

    adjusted_by_compound: dict[str, list[tuple[float, float]]] = {}
    for row in observations:
        if row.compound is None or row.tyre_age_laps is None or row.lap_time_s is None:
            continue
        compound = row.compound.value
        adjusted = row.lap_time_s
        adjusted -= lap_time_model.base_pace_s
        adjusted -= lap_time_model.compound_offsets_s.get(compound, 0.0)
        adjusted -= lap_time_model.track_evolution_s_per_lap * (row.lap_number - first_lap)
        adjusted_by_compound.setdefault(compound, []).append(
            (float(row.tyre_age_laps), adjusted)
        )

    compounds = sorted(
        {
            *(compound.value for compound in required_compounds),
            *adjusted_by_compound.keys(),
            *fallbacks.keys(),
        }
    )
    slopes: dict[str, float] = {}
    uncertainties: dict[str, tuple[float, float]] = {}
    sample_counts: dict[str, int] = {}
    assumption_based: list[str] = []

    for compound in compounds:
        points = adjusted_by_compound.get(compound, [])
        sample_counts[compound] = len(points)
        pair_slopes: list[float] = []
        for index, (age0, value0) in enumerate(points):
            for age1, value1 in points[index + 1 :]:
                if age1 != age0:
                    pair_slopes.append((value1 - value0) / (age1 - age0))
        slope = theil_sen_slope(points)
        if slope is None:
            estimated = fallbacks.get(compound, 0.0)
            assumption_based.append(compound)
            uncertainties[compound] = (0.0, 0.0)
            warnings.append(f"TYRE_SLOPE_ASSUMED:{compound}")
        else:
            estimated = max(0.0, slope)
            if estimated != slope:
                warnings.append(f"NEGATIVE_TYRE_SLOPE_CLAMPED:{compound}")
            lower = max(0.0, quantile(pair_slopes, 0.05))
            upper = max(lower, quantile(pair_slopes, 0.95))
            uncertainties[compound] = (round(lower, 6), round(upper, 6))
        slopes[compound] = round(estimated, 6)

    if not any(adjusted_by_compound.values()):
        warnings.append("TYRE_MODEL_USED_FALLBACK")

    return TyreDegradationModel(
        slopes_s_per_lap=slopes,
        uncertainties_s_per_lap=uncertainties,
        sample_counts=sample_counts,
        assumption_based_compounds=tuple(sorted(set(assumption_based))),
        warnings=tuple(dict.fromkeys(warnings)),
        source_refs=source_refs,
        method_version=TYRE_MODEL_VERSION,
    )
