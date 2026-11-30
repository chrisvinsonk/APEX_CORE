"""Pit-loss estimation with an explicit, non-overlapping definition.

``total_loss = stationary_duration + lane_transit_duration``. A stationary
duration alone is never promoted to a total pit loss. When observed lane time
is unavailable, the estimator requires a configured scenario assumption or a
total override with a defensible stationary component.
"""

from __future__ import annotations

from collections.abc import Sequence
from statistics import median

from apex.strategy_simulator.contracts import (
    PIT_LOSS_MODEL_VERSION,
    PitLossModel,
    PitStopObservation,
    StrategyScenario,
)
from apex.strategy_simulator.stats import quantile


def estimate_pit_loss(
    observations: Sequence[PitStopObservation], scenario: StrategyScenario
) -> PitLossModel:
    """Estimate total pit loss from complete observations or explicit assumptions."""
    complete = [
        observation
        for observation in observations
        if observation.stationary_duration_s is not None
        and observation.lane_duration_s is not None
    ]
    stationary_samples = [
        observation.stationary_duration_s
        for observation in observations
        if observation.stationary_duration_s is not None
    ]
    warnings: list[str] = []
    source_refs = tuple(
        dict.fromkeys(ref for row in observations for ref in row.source_refs)
    )

    if scenario.pit_loss_override_s is not None:
        if scenario.pit_loss_stationary_s is not None:
            stationary = scenario.pit_loss_stationary_s
        elif stationary_samples:
            stationary = median(stationary_samples)
            warnings.append("OVERRIDE_STATIONARY_FROM_OBSERVATION")
        else:
            raise ValueError(
                "pit_loss_override_s requires a stationary duration from the scenario "
                "or an observation"
            )
        if scenario.pit_loss_lane_s is not None:
            lane = scenario.pit_loss_lane_s
        else:
            lane = scenario.pit_loss_override_s - stationary
            warnings.append("OVERRIDE_LANE_DERIVED_FROM_DEFINITION")
        total = scenario.pit_loss_override_s
        if lane <= 0.0 or abs(total - (stationary + lane)) > 1e-9:
            raise ValueError("pit_loss_override_s is inconsistent with its components")
    elif complete:
        stationary = median([row.stationary_duration_s or 0.0 for row in complete])
        lane = median([row.lane_duration_s or 0.0 for row in complete])
        total = stationary + lane
    elif (
        scenario.pit_loss_stationary_s is not None
        and scenario.pit_loss_lane_s is not None
    ):
        stationary = scenario.pit_loss_stationary_s
        lane = scenario.pit_loss_lane_s
        total = stationary + lane
        warnings.append("PIT_LOSS_ASSUMED")
    else:
        raise ValueError(
            "total pit loss is not identifiable: provide complete stationary and lane "
            "observations, both scenario components, or a total override with a "
            "stationary component"
        )

    if complete:
        total_samples = [
            (row.stationary_duration_s or 0.0) + (row.lane_duration_s or 0.0)
            for row in complete
        ]
        uncertainty = (
            round(max(0.001, quantile(total_samples, 0.05)), 6),
            round(quantile(total_samples, 0.95), 6),
        )
    else:
        margin = scenario.pit_loss_sigma_s
        uncertainty = (
            round(max(0.001, total - margin), 6),
            round(total + margin, 6),
        )
        warnings.append("PIT_LOSS_UNCERTAINTY_ASSUMED")

    return PitLossModel(
        definition="total_loss = stationary_duration + lane_transit_duration",
        definition_version=PIT_LOSS_MODEL_VERSION,
        stationary_s=round(stationary, 6),
        lane_transit_s=round(lane, 6),
        total_s=round(total, 6),
        uncertainty_s=uncertainty,
        sample_count=len(complete),
        assumption_based=not complete,
        warnings=tuple(dict.fromkeys(warnings)),
        source_refs=source_refs,
    )
