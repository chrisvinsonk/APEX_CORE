"""Historical backtesting with strict time-based prediction cutoffs.

Only observations at or before the cutoff are used to refit models and build
the starting state. The observed remaining race time is an evaluation target,
never an input to the prediction.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from apex.strategy_simulator.contracts import (
    STRATEGY_SCHEMA_VERSION,
    BacktestBaseline,
    BacktestReport,
    HistoricalLapDataset,
    HistoricalLapObservation,
    ObservationKind,
    PitStopObservation,
    RaceControlState,
    RaceState,
    StrategyCandidate,
    StrategyScenario,
    stable_hash,
)
from apex.strategy_simulator.dataset import build_historical_lap_dataset
from apex.strategy_simulator.models import estimate_lap_time_model, estimate_tyre_degradation
from apex.strategy_simulator.monte_carlo import run_monte_carlo
from apex.strategy_simulator.pit_loss import estimate_pit_loss
from apex.strategy_simulator.scenario import candidate_id, generate_candidates
from apex.strategy_simulator.simulation import (
    SimulationInputs,
    model_versions,
    simulate_candidate,
)


def run_backtest(
    dataset: HistoricalLapDataset,
    pit_observations: Sequence[PitStopObservation],
    scenario: StrategyScenario,
    *,
    cutoff_lap: int,
    cutoff_at: datetime,
    observed_remaining_s: float,
) -> BacktestReport:
    """Evaluate predictions using only evidence available at ``cutoff_at``."""
    if not 1 <= cutoff_lap < scenario.race_length_laps:
        raise ValueError("cutoff_lap must be inside the race distance")
    if observed_remaining_s <= 0.0:
        raise ValueError("observed_remaining_s must be positive")

    fit_rows = tuple(
        row
        for row in dataset.observations
        if row.lap_number <= cutoff_lap and row.observed_at <= cutoff_at
    )
    blocked_rows = tuple(
        row
        for row in dataset.observations
        if row.lap_number <= cutoff_lap and row.observed_at > cutoff_at
    )
    fit_pits = tuple(
        row
        for row in pit_observations
        if row.lap_number <= cutoff_lap
        and (row.observed_at is None or row.observed_at <= cutoff_at)
    )
    max_input_lap = max((row.lap_number for row in fit_rows), default=None)
    leakage_passed = not blocked_rows and all(
        row.observed_at <= cutoff_at for row in fit_rows
    )
    if not leakage_passed:
        raise ValueError("future-dated observations were supplied to the backtest cutoff")

    fit_dataset = build_historical_lap_dataset(
        scenario.session_ref, scenario.driver_id, fit_rows
    )
    warnings = [
        "PREDICTION_USED_ONLY_CUTOFF_EVIDENCE",
        "HISTORICAL_OUTCOME_IS_NOT_A_COUNTERFACTUAL",
        "RANK_CORRELATION_NOT_AVAILABLE_WITHOUT_MULTIPLE_OBSERVED_CANDIDATES",
    ]
    warnings.extend(fit_dataset.warnings)
    if not fit_rows:
        warnings.append("NO_FIT_OBSERVATIONS_AT_CUTOFF")
    if blocked_rows:
        warnings.append("FUTURE_DATED_ROWS_BLOCKED")

    lap_model = estimate_lap_time_model(
        fit_dataset,
        fallback_base_pace_s=scenario.base_pace_s,
        fallback_compound_offsets_s=scenario.compound_offsets_s,
        fallback_track_evolution_s_per_lap=scenario.track_evolution_s_per_lap,
        fallback_tyre_slopes_s_per_lap=scenario.tyre_slopes_s_per_lap,
    )
    tyre_model = estimate_tyre_degradation(
        fit_dataset,
        lap_model,
        required_compounds=scenario.available_compounds,
        fallback_slopes_s_per_lap=scenario.tyre_slopes_s_per_lap,
    )
    pit_loss = estimate_pit_loss(fit_pits, scenario)
    inputs = SimulationInputs(
        lap_time_model=lap_model, tyre_model=tyre_model, pit_loss=pit_loss
    )

    start_state = _start_state(fit_rows, scenario, cutoff_lap, warnings)
    candidates = _remaining_candidates(scenario, cutoff_lap)
    if not candidates:
        raise ValueError("no valid candidates remain after the backtest cutoff")

    monte_carlo = run_monte_carlo(
        scenario,
        candidates,
        inputs,
        start_state=start_state,
        run_id=stable_hash(
            {
                "kind": "backtest",
                "scenario": scenario.snapshot_sha256,
                "cutoff_lap": cutoff_lap,
                "fit_dataset": fit_dataset.dataset_sha256,
            }
        ),
    )
    distributions = monte_carlo.candidate_distributions
    ranked = sorted(
        distributions.items(), key=lambda item: (item[1].mean_s, item[0])
    )
    selected_id, selected_distribution = ranked[0]
    selected_candidate = next(
        candidate for candidate in candidates if candidate.candidate_id == selected_id
    )
    baselines = _baselines(
        scenario,
        candidates,
        selected_candidate,
        inputs,
        start_state,
        observed_remaining_s,
    )

    absolute_error = abs(selected_distribution.mean_s - observed_remaining_s)
    interval_covered = (
        selected_distribution.ci_low_s
        <= observed_remaining_s
        <= selected_distribution.ci_high_s
    )
    best_hindsight = min(item.mean_s for item in distributions.values())
    hindsight_regret = max(0.0, selected_distribution.mean_s - best_hindsight)

    return BacktestReport(
        scenario_id=scenario.scenario_id,
        cutoff_lap=cutoff_lap,
        fit_dataset_sha256=fit_dataset.dataset_sha256,
        max_input_lap=max_input_lap,
        leakage_passed=leakage_passed,
        observed_remaining_s=round(observed_remaining_s, 6),
        selected_prediction=selected_distribution,
        baselines=baselines,
        mae_s=round(absolute_error, 6),
        interval_covered=interval_covered,
        rank_correlation=None,
        hindsight_regret_s=round(hindsight_regret, 6),
        warnings=tuple(dict.fromkeys(warnings)),
        model_versions=model_versions(inputs),
        observation_kind=ObservationKind.ESTIMATED,
        schema_version=STRATEGY_SCHEMA_VERSION,
    )


def _start_state(
    fit_rows: Sequence[HistoricalLapObservation],
    scenario: StrategyScenario,
    cutoff_lap: int,
    warnings: list[str],
) -> RaceState:
    latest = max(
        fit_rows,
        key=lambda row: (row.lap_number, row.observed_at),
        default=None,
    )
    compound = (
        latest.compound if latest is not None and latest.compound is not None
        else scenario.initial_compound
    )
    tyre_age = (
        latest.tyre_age_laps
        if latest is not None and latest.tyre_age_laps is not None
        else 0
    )
    if latest is None:
        warnings.append("START_STATE_USED_SCENARIO_ASSUMPTIONS")
    elif latest.compound is None or latest.tyre_age_laps is None:
        warnings.append("START_STATE_PARTIAL_ASSUMPTION")
    return RaceState(
        lap=cutoff_lap + 1,
        total_laps=scenario.race_length_laps,
        elapsed_s=0.0,
        driver_id=scenario.driver_id,
        compound=compound,
        tyre_age_laps=tyre_age,
        pit_stops=0,
        in_pit=False,
        position=scenario.starting_position,
        grid_size=scenario.grid_size,
        race_control=RaceControlState.GREEN,
        weather=scenario.weather_condition,
    )


def _remaining_candidates(
    scenario: StrategyScenario, cutoff_lap: int
) -> tuple[StrategyCandidate, ...]:
    generated, _ = generate_candidates(scenario)
    by_id: dict[str, StrategyCandidate] = {}
    for candidate in generated:
        future_stops = tuple(stop for stop in candidate.stops if stop.lap > cutoff_lap)
        identifier = candidate_id(scenario.scenario_id, future_stops)
        by_id[identifier] = StrategyCandidate(
            candidate_id=identifier,
            label=candidate.label + " (remaining)",
            stops=future_stops,
        )
    return tuple(by_id[identifier] for identifier in sorted(by_id))


def _baselines(
    scenario: StrategyScenario,
    candidates: Sequence[StrategyCandidate],
    selected_candidate: StrategyCandidate,
    inputs: SimulationInputs,
    start_state: RaceState,
    observed_remaining_s: float,
) -> tuple[BacktestBaseline, ...]:
    baselines: list[BacktestBaseline] = []
    for stop_count in (1, 2):
        chosen = next(
            (item for item in candidates if len(item.stops) == stop_count), None
        )
        baselines.append(
            _baseline_result(
                scenario,
                f"fixed_{stop_count}_stop",
                chosen,
                inputs,
                start_state,
                observed_remaining_s,
            )
        )

    naive_inputs = SimulationInputs(
        lap_time_model=inputs.lap_time_model,
        tyre_model=inputs.tyre_model.model_copy(
            update={"slopes_s_per_lap": {key: 0.0 for key in inputs.tyre_model.slopes_s_per_lap}}
        ),
        pit_loss=inputs.pit_loss,
    )
    baselines.append(
        _baseline_result(
            scenario,
            "naive_constant_degradation",
            selected_candidate,
            naive_inputs,
            start_state,
            observed_remaining_s,
            extra_warnings=("CONSTANT_DEGRADATION_IS_A_BASELINE_ONLY",),
        )
    )
    baselines.append(
        BacktestBaseline(
            name="historical_replay_hindsight",
            predicted_remaining_s=round(observed_remaining_s, 6),
            observed_remaining_s=round(observed_remaining_s, 6),
            absolute_error_s=0.0,
            uses_future_information=True,
            warnings=("HINDSIGHT_NOT_DEPLOYABLE",),
        )
    )
    return tuple(baselines)


def _baseline_result(
    scenario: StrategyScenario,
    name: str,
    candidate: StrategyCandidate | None,
    inputs: SimulationInputs,
    start_state: RaceState,
    observed_remaining_s: float,
    *,
    extra_warnings: Sequence[str] = (),
) -> BacktestBaseline:
    if candidate is None:
        return BacktestBaseline(
            name=name,
            predicted_remaining_s=None,
            observed_remaining_s=round(observed_remaining_s, 6),
            absolute_error_s=None,
            warnings=(*extra_warnings, "BASELINE_CANDIDATE_NOT_AVAILABLE"),
        )
    result = simulate_candidate(
        scenario,
        candidate,
        inputs,
        run_id=stable_hash({"kind": "baseline", "name": name, "candidate": candidate.candidate_id}),
        start_state=start_state,
        strict_candidate=False,
    )
    error = abs(result.total_time_s - observed_remaining_s)
    return BacktestBaseline(
        name=name,
        predicted_remaining_s=result.total_time_s,
        observed_remaining_s=round(observed_remaining_s, 6),
        absolute_error_s=round(error, 6),
        warnings=tuple(extra_warnings),
    )
