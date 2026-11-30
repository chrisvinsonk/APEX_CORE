"""Stage 5 Monte Carlo, search and backtest tests."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from tests.strategy_support import (
    CUTOFF_AT,
    CUTOFF_LAP,
    OBSERVED_REMAINING_S,
    build_strategy_inputs,
    load_observations,
    load_pit_observations,
    strategy_scenario,
)

from apex.strategy_simulator.backtest import run_backtest
from apex.strategy_simulator.contracts import (
    HistoricalLapObservation,
    ObservationKind,
)
from apex.strategy_simulator.dataset import build_historical_lap_dataset
from apex.strategy_simulator.monte_carlo import run_monte_carlo
from apex.strategy_simulator.scenario import generate_candidates
from apex.strategy_simulator.search import search_candidates


def test_monte_carlo_is_seeded_and_returns_distributions() -> None:
    scenario = strategy_scenario(simulation_count=12)
    inputs = build_strategy_inputs(scenario)
    candidates, _ = generate_candidates(scenario)

    first = run_monte_carlo(scenario, candidates[:2], inputs)
    second = run_monte_carlo(scenario, candidates[:2], inputs)

    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert first.observation_kind is ObservationKind.SIMULATED
    assert set(first.candidate_distributions) == {c.candidate_id for c in candidates[:2]}
    for distribution in first.candidate_distributions.values():
        assert distribution.count == 12
        assert distribution.ci_low_s <= distribution.mean_s <= distribution.ci_high_s


def test_monte_carlo_pairwise_probability_uses_common_random_numbers() -> None:
    scenario = strategy_scenario(simulation_count=10)
    inputs = build_strategy_inputs(scenario)
    candidates, _ = generate_candidates(scenario)
    result = run_monte_carlo(scenario, candidates[:2], inputs)

    assert "COMMON_RANDOM_NUMBERS_USED_FOR_PAIRWISE_COMPARISONS" in result.warnings
    if len(candidates) >= 2:
        assert result.pairwise_win_probability
        assert all(
            0.0 <= value <= 1.0 for value in result.pairwise_win_probability.values()
        )


def test_search_ranks_candidates_and_exposes_claim_boundary() -> None:
    scenario = strategy_scenario()
    inputs = build_strategy_inputs(scenario)
    result = search_candidates(scenario, inputs)

    assert result.candidates_evaluated == len(result.scores)
    assert [score.rank for score in result.scores] == list(range(1, len(result.scores) + 1))
    assert "generated candidate space" in result.claim_boundary
    assert result.observation_kind is ObservationKind.COUNTERFACTUAL


def test_backtest_uses_cutoff_and_reports_baselines() -> None:
    scenario = strategy_scenario()
    dataset = build_historical_lap_dataset(
        scenario.session_ref, scenario.driver_id, load_observations()
    )
    report = run_backtest(
        dataset,
        load_pit_observations(),
        scenario,
        cutoff_lap=CUTOFF_LAP,
        cutoff_at=CUTOFF_AT,
        observed_remaining_s=OBSERVED_REMAINING_S,
    )

    assert report.leakage_passed
    assert report.max_input_lap == CUTOFF_LAP
    assert report.selected_prediction is not None
    names = {baseline.name for baseline in report.baselines}
    assert {"fixed_1_stop", "fixed_2_stop", "naive_constant_degradation"} <= names
    assert any(baseline.uses_future_information for baseline in report.baselines)
    assert any("HINDSIGHT_NOT_DEPLOYABLE" in w for b in report.baselines for w in b.warnings)
    assert "HISTORICAL_OUTCOME_IS_NOT_A_COUNTERFACTUAL" in report.warnings


def test_backtest_blocks_future_leakage() -> None:
    scenario = strategy_scenario()
    future = HistoricalLapObservation(
        lap_number=6,
        lap_time_s=91.0,
        tyre_age_laps=5,
        compound="soft",
        observed_at=datetime(2026, 9, 6, 14, 30, tzinfo=UTC),
        source_refs=("leak:6",),
    )
    dataset = build_historical_lap_dataset(
        scenario.session_ref, scenario.driver_id, (*load_observations(), future)
    )
    with pytest.raises(ValueError, match="future-dated"):
        run_backtest(
            dataset,
            load_pit_observations(),
            scenario,
            cutoff_lap=CUTOFF_LAP,
            cutoff_at=CUTOFF_AT,
            observed_remaining_s=OBSERVED_REMAINING_S,
        )
