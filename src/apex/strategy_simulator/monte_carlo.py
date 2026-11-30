"""Seeded Monte Carlo runner with common random numbers.

Every candidate in a comparison sees the same trial modifiers. This reduces
pairwise variance and makes the win probability a property of the documented
model, not of independent random streams.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

from apex.strategy_simulator.contracts import (
    STRATEGY_SCHEMA_VERSION,
    MonteCarloResult,
    NeutralizationWindow,
    ObservationKind,
    RaceControlState,
    RaceState,
    StrategyCandidate,
    StrategyScenario,
    stable_hash,
)
from apex.strategy_simulator.simulation import (
    SimulationInputs,
    TrialModifiers,
    model_versions,
    simulate_candidate,
)
from apex.strategy_simulator.stats import linear_slope, summarize_distribution


@dataclass(frozen=True, slots=True)
class TrialDraw:
    """The sampled state used by every candidate in one Monte Carlo trial."""

    modifiers: TrialModifiers
    pace_delta_s: float
    pit_loss_delta_s: float
    degradation_multiplier: float
    weather_multiplier_jitter: float
    neutralization_active: bool


def sample_trial(scenario: StrategyScenario, rng: random.Random) -> TrialDraw:
    """Draw one trial from documented, configurable distributions."""
    pace_delta = rng.gauss(0.0, scenario.pace_sigma_s)
    degradation = max(0.0, rng.gauss(1.0, scenario.degradation_sigma_pct))
    pit_delta = rng.gauss(0.0, scenario.pit_loss_sigma_s)
    weather_jitter = min(
        2.0,
        max(0.5, rng.gauss(1.0, scenario.weather_pace_sigma_pct)),
    )

    draw = rng.random()
    state: RaceControlState | None = None
    pit_multiplier = 1.0
    if draw < scenario.safety_car_probability:
        state = RaceControlState.SAFETY_CAR
        pit_multiplier = scenario.safety_car_pit_loss_multiplier
    elif draw < scenario.safety_car_probability + scenario.vsc_probability:
        state = RaceControlState.VSC
        pit_multiplier = scenario.vsc_pit_loss_multiplier

    windows = tuple(scenario.neutralization_windows)
    active = False
    if state is not None:
        duration_low, duration_high = scenario.neutralization_duration_laps
        duration_high = min(duration_high, scenario.race_length_laps)
        if duration_low <= duration_high:
            duration = rng.randint(duration_low, duration_high)
            start = rng.randint(1, scenario.race_length_laps - duration + 1)
            jitter = rng.uniform(
                1.0 - scenario.neutralization_pit_loss_jitter_pct,
                1.0 + scenario.neutralization_pit_loss_jitter_pct,
            )
            multiplier = min(2.0, max(0.01, pit_multiplier * jitter))
            sampled = NeutralizationWindow(
                start_lap=start,
                end_lap=start + duration - 1,
                state=state,
                pit_loss_multiplier=multiplier,
            )
            if not _overlaps(sampled, windows):
                windows = (*windows, sampled)
                active = True

    multipliers = {
        compound.value: max(0.0, rng.gauss(1.0, scenario.degradation_sigma_pct))
        for compound in scenario.available_compounds
    }
    modifiers = TrialModifiers(
        pace_delta_s=pace_delta,
        degradation_multipliers=multipliers,
        pit_loss_delta_s=pit_delta,
        weather_multiplier_jitter=weather_jitter,
        neutralization_windows=windows,
    )
    return TrialDraw(
        modifiers=modifiers,
        pace_delta_s=pace_delta,
        pit_loss_delta_s=pit_delta,
        degradation_multiplier=degradation,
        weather_multiplier_jitter=weather_jitter,
        neutralization_active=active,
    )


def run_monte_carlo(
    scenario: StrategyScenario,
    candidates: Sequence[StrategyCandidate],
    inputs: SimulationInputs,
    *,
    trials: int | None = None,
    run_id: str | None = None,
    start_state: RaceState | None = None,
) -> MonteCarloResult:
    """Run seeded trials and return distributions, win rates and sensitivity."""
    if not candidates:
        raise ValueError("Monte Carlo requires at least one strategy candidate")
    trial_count = scenario.simulation_count if trials is None else trials
    if trial_count < 1:
        raise ValueError("trial_count must be at least 1")

    identifier = run_id or stable_hash(
        {
            "kind": "monte_carlo",
            "scenario": scenario.snapshot_sha256,
            "seed": scenario.seed,
            "trials": trial_count,
            "candidates": [candidate.candidate_id for candidate in candidates],
            "start_lap": start_state.lap if start_state is not None else 1,
        }
    )
    rng = random.Random(scenario.seed)
    draws = [sample_trial(scenario, rng) for _ in range(trial_count)]

    times: dict[str, list[float]] = {
        candidate.candidate_id: [] for candidate in candidates
    }
    for trial_index, draw in enumerate(draws):
        for candidate in candidates:
            result = simulate_candidate(
                scenario,
                candidate,
                inputs,
                run_id=f"{identifier}:{trial_index}",
                trial_index=trial_index,
                start_state=start_state,
                modifiers=draw.modifiers,
                strict_candidate=start_state is None,
            )
            times[candidate.candidate_id].append(result.total_time_s)

    distributions = {
        identifier_: summarize_distribution(values)
        for identifier_, values in times.items()
    }
    pairwise: dict[str, float] = {}
    for index, first in enumerate(candidates):
        for second in candidates[index + 1 :]:
            first_times = times[first.candidate_id]
            second_times = times[second.candidate_id]
            wins = sum(
                1.0 if left < right else 0.5 if left == right else 0.0
                for left, right in zip(first_times, second_times, strict=False)
            )
            pairwise[f"{first.candidate_id}_vs_{second.candidate_id}"] = round(
                wins / trial_count, 6
            )

    sensitivity: dict[str, dict[str, float]] = {}
    first_compound = sorted(
        compound.value for compound in scenario.available_compounds
    )[0]
    for candidate in candidates:
        values = times[candidate.candidate_id]
        sensitivity[candidate.candidate_id] = {
            "pace_sensitivity_s_per_s": round(
                linear_slope([draw.pace_delta_s for draw in draws], values), 6
            ),
            "pit_loss_sensitivity_s_per_s": round(
                linear_slope([draw.pit_loss_delta_s for draw in draws], values), 6
            ),
            "degradation_sensitivity_s_per_unit": round(
                linear_slope(
                    [
                        draw.modifiers.degradation_multipliers.get(first_compound, 1.0)
                        for draw in draws
                    ],
                    values,
                ),
                6,
            ),
            "weather_sensitivity_s_per_unit": round(
                linear_slope([draw.weather_multiplier_jitter for draw in draws], values),
                6,
            ),
            "neutralization_sensitivity_s_per_active": round(
                linear_slope(
                    [1.0 if draw.neutralization_active else 0.0 for draw in draws],
                    values,
                ),
                6,
            ),
        }

    warnings = [
        "COMMON_RANDOM_NUMBERS_USED_FOR_PAIRWISE_COMPARISONS",
        "NO_LIVE_PROVIDER_OR_MODEL_CALLED",
    ]
    warnings.extend(inputs.lap_time_model.warnings)
    warnings.extend(inputs.tyre_model.warnings)
    warnings.extend(inputs.pit_loss.warnings)
    return MonteCarloResult(
        run_id=identifier,
        scenario_id=scenario.scenario_id,
        scenario_snapshot_sha256=scenario.snapshot_sha256,
        seed=scenario.seed,
        trials=trial_count,
        candidate_distributions=distributions,
        trial_total_times_s={
            identifier_: tuple(values) for identifier_, values in times.items()
        },
        pairwise_win_probability=pairwise,
        sensitivity_s=sensitivity,
        warnings=tuple(dict.fromkeys(warnings)),
        model_versions=model_versions(inputs),
        observation_kind=ObservationKind.SIMULATED,
        schema_version=STRATEGY_SCHEMA_VERSION,
    )


def _overlaps(
    candidate: NeutralizationWindow, windows: Sequence[NeutralizationWindow]
) -> bool:
    return any(
        candidate.start_lap <= window.end_lap and window.start_lap <= candidate.end_lap
        for window in windows
    )
