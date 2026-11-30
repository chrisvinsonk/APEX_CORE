"""Stage 4 deterministic strategy simulator tests."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from tests.strategy_support import (
    build_strategy_inputs,
    load_observations,
    load_pit_observations,
    strategy_scenario,
)

from apex.strategy_simulator.contracts import (
    EventType,
    PitStopObservation,
    QualityFlag,
    RaceEvent,
    WeatherWindow,
)
from apex.strategy_simulator.dataset import build_historical_lap_dataset
from apex.strategy_simulator.pit_loss import estimate_pit_loss
from apex.strategy_simulator.scenario import generate_candidates
from apex.strategy_simulator.simulation import apply_event, simulate_candidate


def test_dataset_builder_excludes_confounded_laps_with_reasons() -> None:
    dataset = build_historical_lap_dataset("session", "driver", load_observations())
    reasons = {flag for row in dataset.exclusions for flag in row.reasons}

    assert QualityFlag.OUT_LAP in reasons
    assert QualityFlag.PIT_LAP in reasons
    assert QualityFlag.MISSING_TYRE_AGE in reasons
    assert QualityFlag.OUTLIER in reasons
    assert all(row.lap_time_s is not None for row in dataset.clean_observations)


def test_lap_time_model_estimate_is_within_uncertainty_interval() -> None:
    scenario = strategy_scenario()
    inputs = build_strategy_inputs(scenario)
    model = inputs.lap_time_model

    assert model.observation_count > 0
    low, high = model.base_pace_uncertainty_s
    assert low <= model.base_pace_s <= high
    assert "FUEL_TRAFFIC_DAMAGE_NOT_OBSERVED" not in model.warnings


def test_tyre_degradation_labels_assumption_and_controlled_estimate() -> None:
    scenario = strategy_scenario()
    inputs = build_strategy_inputs(scenario)
    tyre = inputs.tyre_model

    assert "FUEL_TRAFFIC_DAMAGE_NOT_OBSERVED" in tyre.warnings
    assert tyre.sample_counts["soft"] >= 2
    assert any(slope >= 0.0 for slope in tyre.slopes_s_per_lap.values())
    assert "soft" in tyre.slopes_s_per_lap


def test_pit_loss_definition_distinguishes_stationary_and_lane_duration() -> None:
    scenario = strategy_scenario()
    pit = estimate_pit_loss(load_pit_observations(), scenario)

    assert pit.definition == "total_loss = stationary_duration + lane_transit_duration"
    assert pit.total_s == pytest.approx(pit.stationary_s + pit.lane_transit_s)

    with pytest.raises(ValueError, match="not identifiable"):
        estimate_pit_loss(
            (
                PitStopObservation(
                    lap_number=7,
                    stationary_duration_s=2.2,
                    lane_duration_s=None,
                    observed_at=datetime(2026, 9, 6, 14, 7, tzinfo=UTC),
                    source_refs=("pit-only",),
                ),
            ),
            strategy_scenario(pit_loss_stationary_s=None, pit_loss_lane_s=None),
        )


def test_scenario_validation_rejects_impossible_values() -> None:
    with pytest.raises(ValueError, match="starting_position"):
        strategy_scenario(starting_position=30, grid_size=20)
    with pytest.raises(ValueError, match="max_stint_laps"):
        strategy_scenario(max_stint_laps=1, min_stint_laps=2)
    with pytest.raises(ValueError, match="safety car and VSC probabilities"):
        strategy_scenario(safety_car_probability=0.7, vsc_probability=0.4)


def test_deterministic_simulation_reproduces_fixed_scenario_and_seed() -> None:
    scenario = strategy_scenario()
    inputs = build_strategy_inputs(scenario)
    candidates, _ = generate_candidates(scenario)

    first = simulate_candidate(scenario, candidates[0], inputs, run_id="run-1")
    second = simulate_candidate(scenario, candidates[0], inputs, run_id="run-1")

    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert first.observation_kind.value == "simulated"
    assert first.final_state.lap == scenario.race_length_laps + 1


def test_race_state_transition_enforces_invariants() -> None:
    scenario = strategy_scenario()
    inputs = build_strategy_inputs(scenario)
    candidate = generate_candidates(scenario)[0][0]
    result = simulate_candidate(scenario, candidate, inputs, run_id="invariant")

    assert result.invariants_passed
    assert result.final_state.tyre_age_laps >= 0
    assert result.final_state.lap == scenario.race_length_laps + 1
    assert all(time > 0.0 for time in result.lap_times_s)

    with pytest.raises(ValueError):
        apply_event(
            result.final_state.model_copy(update={"in_pit": False}),
            RaceEvent(
                event_id="bad-pit-stop",
                event_type=EventType.PIT_STOP,
                lap=1,
                detail="compound=soft",
            ),
        )


def test_weather_and_traffic_modifiers_change_deterministic_output() -> None:
    base = strategy_scenario()
    inputs = build_strategy_inputs(base)
    candidate = generate_candidates(base)[0][0]
    base_result = simulate_candidate(base, candidate, inputs, run_id="base")

    wet = strategy_scenario(
        weather_windows=(WeatherWindow(start_lap=1, end_lap=12, condition="wet"),),
        traffic={"close_position_threshold": 5, "time_loss_s": 0.4},
        scenario_id="strat-fixture-weather",
    )
    wet_result = simulate_candidate(wet, candidate, inputs, run_id="wet")

    assert wet_result.total_time_s > base_result.total_time_s
    assert wet_result.total_time_s != base_result.total_time_s


def test_neutralization_events_are_visible_in_event_log() -> None:
    scenario = strategy_scenario(
        neutralization_windows=(
            {"start_lap": 3, "end_lap": 4, "state": "safety_car", "pit_loss_multiplier": 0.8},
        ),
        scenario_id="strat-fixture-sc",
    )
    inputs = build_strategy_inputs(scenario)
    candidate = generate_candidates(scenario)[0][0]
    result = simulate_candidate(scenario, candidate, inputs, run_id="sc")

    event_types = {event.event_type for event in result.events}
    assert EventType.RACE_CONTROL_START in event_types
    assert any(event.detail == "race_control=safety_car" for event in result.events)


def test_historical_dataset_is_not_a_simulated_counterfactual() -> None:
    dataset = build_historical_lap_dataset("session", "driver", load_observations())
    scenario = strategy_scenario()
    inputs = build_strategy_inputs(scenario)
    candidate = generate_candidates(scenario)[0][0]
    result = simulate_candidate(scenario, candidate, inputs, run_id="kind-check")

    assert dataset.observation_kind.value == "observed"
    assert result.observation_kind.value == "simulated"
    assert result.observation_kind is not dataset.observation_kind
