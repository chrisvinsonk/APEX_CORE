"""Deterministic Stage 4-5 strategy evaluation artifact.

The evaluation uses checked-in fixture observations and a fixed scenario. It
records observed model outputs only; it does not claim live accuracy, latency,
token cost or human usefulness.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pydantic import Field

from apex.strategy_simulator.backtest import run_backtest
from apex.strategy_simulator.contracts import (
    STRATEGY_SCHEMA_VERSION,
    BacktestReport,
    StrategyScenario,
    StrictStrategyModel,
)
from apex.strategy_simulator.dataset import build_historical_lap_dataset
from apex.strategy_simulator.models import estimate_lap_time_model, estimate_tyre_degradation
from apex.strategy_simulator.monte_carlo import run_monte_carlo
from apex.strategy_simulator.pit_loss import estimate_pit_loss
from apex.strategy_simulator.scenario import generate_candidates
from apex.strategy_simulator.simulation import SimulationInputs, model_versions, simulate_candidate

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures" / "strategy"
SCENARIO_PATH = FIXTURES / "scenario.json"
LAPS_PATH = FIXTURES / "laps.json"
PIT_STOPS_PATH = FIXTURES / "pit_stops.json"
RESULTS_PATH = FIXTURES / "evaluation_results.json"


class StrategyEvaluationCase(StrictStrategyModel):
    case_id: str = Field(min_length=1)
    passed: bool
    details: dict[str, object]


class StrategyEvaluationReport(StrictStrategyModel):
    schema_version: str = STRATEGY_SCHEMA_VERSION
    dataset_sha256: str = Field(min_length=64, max_length=64)
    model_versions: dict[str, str]
    summary: dict[str, int]
    cases: tuple[StrategyEvaluationCase, ...]
    backtest: BacktestReport


def run_evaluation() -> StrategyEvaluationReport:
    raw_scenario = json.loads(SCENARIO_PATH.read_text(encoding="utf-8"))
    raw_laps = json.loads(LAPS_PATH.read_text(encoding="utf-8"))
    raw_pits = json.loads(PIT_STOPS_PATH.read_text(encoding="utf-8"))
    dataset_sha = hashlib.sha256(
        json.dumps(
            {"scenario": raw_scenario, "laps": raw_laps, "pit_stops": raw_pits},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()

    scenario_values = {
        key: value
        for key, value in raw_scenario.items()
        if key not in {"cutoff_lap", "cutoff_at", "observed_remaining_s"}
    }
    scenario = StrategyScenario.model_validate(scenario_values)
    observations = tuple(raw_laps["laps"])
    pits = tuple(raw_pits["pit_stops"])

    from apex.strategy_simulator.contracts import HistoricalLapObservation, PitStopObservation

    obs_models = tuple(HistoricalLapObservation.model_validate(row) for row in observations)
    pit_models = tuple(PitStopObservation.model_validate(row) for row in pits)
    dataset = build_historical_lap_dataset(
        scenario.session_ref, scenario.driver_id, obs_models
    )
    lap_model = estimate_lap_time_model(
        dataset,
        fallback_base_pace_s=scenario.base_pace_s,
        fallback_compound_offsets_s=scenario.compound_offsets_s,
        fallback_track_evolution_s_per_lap=scenario.track_evolution_s_per_lap,
        fallback_tyre_slopes_s_per_lap=scenario.tyre_slopes_s_per_lap,
    )
    tyre_model = estimate_tyre_degradation(
        dataset,
        lap_model,
        required_compounds=scenario.available_compounds,
        fallback_slopes_s_per_lap=scenario.tyre_slopes_s_per_lap,
    )
    pit_loss = estimate_pit_loss(pit_models, scenario)
    inputs = SimulationInputs(lap_model, tyre_model, pit_loss)

    candidates, _ = generate_candidates(scenario)
    deterministic = simulate_candidate(scenario, candidates[0], inputs, run_id="eval-det")
    deterministic_repeat = simulate_candidate(
        scenario, candidates[0], inputs, run_id="eval-det"
    )
    monte_carlo = run_monte_carlo(scenario, candidates[:2], inputs, trials=8)
    backtest = run_backtest(
        dataset,
        pit_models,
        scenario,
        cutoff_lap=int(raw_scenario["cutoff_lap"]),
        cutoff_at=__import__("datetime").datetime.fromisoformat(
            str(raw_scenario["cutoff_at"]).replace("Z", "+00:00")
        ),
        observed_remaining_s=float(raw_scenario["observed_remaining_s"]),
    )

    cases = (
        StrategyEvaluationCase(
            case_id="deterministic_reproducibility",
            passed=deterministic.model_dump(mode="json")
            == deterministic_repeat.model_dump(mode="json"),
            details={"total_time_s": deterministic.total_time_s},
        ),
        StrategyEvaluationCase(
            case_id="state_invariants",
            passed=deterministic.invariants_passed
            and deterministic.final_state.lap == scenario.race_length_laps + 1,
            details={"final_lap": deterministic.final_state.lap},
        ),
        StrategyEvaluationCase(
            case_id="monte_carlo_distributions",
            passed=all(
                dist.count == 8
                and dist.ci_low_s <= dist.mean_s <= dist.ci_high_s
                for dist in monte_carlo.candidate_distributions.values()
            ),
            details={"candidate_count": len(monte_carlo.candidate_distributions)},
        ),
        StrategyEvaluationCase(
            case_id="backtest_leakage_guard",
            passed=backtest.leakage_passed and backtest.max_input_lap == 6,
            details={"max_input_lap": backtest.max_input_lap},
        ),
        StrategyEvaluationCase(
            case_id="backtest_baselines_present",
            passed={"fixed_1_stop", "fixed_2_stop", "naive_constant_degradation"}
            <= {baseline.name for baseline in backtest.baselines},
            details={"baselines": [b.name for b in backtest.baselines]},
        ),
    )
    passed = sum(1 for case in cases if case.passed)
    return StrategyEvaluationReport(
        dataset_sha256=dataset_sha,
        model_versions=model_versions(inputs),
        summary={"cases": len(cases), "passed": passed, "failed": len(cases) - passed},
        cases=cases,
        backtest=backtest,
    )
