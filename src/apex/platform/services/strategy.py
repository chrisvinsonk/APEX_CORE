"""Application service for strategy scenarios, runs, search and backtests.

This is the only layer that translates canonical data-platform rows into the
strategy module's neutral DTOs. All numeric logic stays inside
``apex.strategy_simulator``; the service performs validation, orchestration and
persistence behind ports.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from apex.data_platform.canonical import Lap, PitStop, Session
from apex.data_platform.persistence import CanonicalRepositoryPort
from apex.platform.api.errors import ApiError, ErrorCode
from apex.strategy_simulator.backtest import run_backtest
from apex.strategy_simulator.contracts import (
    STRATEGY_SCHEMA_VERSION,
    BacktestReport,
    Compound,
    HistoricalLapObservation,
    MonteCarloResult,
    PitStopObservation,
    RunMode,
    SearchResult,
    SimulationResult,
    StrategyRunRecord,
    StrategyRunRepositoryPort,
    StrategyScenario,
    StrategyScenarioRepositoryPort,
    stable_hash,
)
from apex.strategy_simulator.dataset import build_historical_lap_dataset
from apex.strategy_simulator.models import estimate_lap_time_model, estimate_tyre_degradation
from apex.strategy_simulator.monte_carlo import run_monte_carlo
from apex.strategy_simulator.persistence import (
    InMemoryStrategyRunRepository,
    InMemoryStrategyScenarioRepository,
)
from apex.strategy_simulator.pit_loss import estimate_pit_loss
from apex.strategy_simulator.scenario import generate_candidates
from apex.strategy_simulator.search import search_candidates
from apex.strategy_simulator.simulation import (
    SimulationInputs,
    model_versions,
    simulate_candidate,
)


class StrategyRunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scenario_id: str = Field(min_length=1, max_length=200)
    mode: RunMode
    candidate_id: str | None = Field(default=None, max_length=200)


class StrategySearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scenario_id: str = Field(min_length=1, max_length=200)


class StrategyBacktestCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scenario_id: str = Field(min_length=1, max_length=200)
    cutoff_lap: int = Field(ge=1)
    cutoff_at: AwareDatetime
    observed_remaining_s: float = Field(gt=0.0, le=100_000.0)


class StrategyApplicationService:
    """Coordinate strategy capabilities without implementing domain maths."""

    def __init__(
        self,
        repository: CanonicalRepositoryPort,
        *,
        scenario_repository: StrategyScenarioRepositoryPort | None = None,
        run_repository: StrategyRunRepositoryPort | None = None,
        max_candidates: int = 50,
    ) -> None:
        self._repository = repository
        self._scenarios = scenario_repository or InMemoryStrategyScenarioRepository()
        self._runs = run_repository or InMemoryStrategyRunRepository()
        self._max_candidates = max_candidates

    def create_scenario(self, scenario: StrategyScenario) -> tuple[str, StrategyScenario]:
        if scenario.max_candidates > self._max_candidates:
            raise _invalid(
                "scenario max_candidates exceeds the configured limit", "max_candidates"
            )
        identifier = self._scenarios.save(scenario)
        return identifier, cast(StrategyScenario, self._scenarios.get(identifier))

    def get_scenario(self, scenario_id: str) -> StrategyScenario | None:
        return self._scenarios.get(scenario_id)

    def create_run(self, request: StrategyRunCreateRequest) -> tuple[str, StrategyRunRecord]:
        scenario = self._require_scenario(request.scenario_id)
        self._require_session(scenario)
        candidates, candidate_warnings = generate_candidates(scenario)
        if not candidates:
            raise _invalid(
                "scenario produced no constraint-valid candidates", "scenario"
            )
        if request.candidate_id is not None:
            selected = tuple(
                candidate
                for candidate in candidates
                if candidate.candidate_id == request.candidate_id
            )
            if not selected:
                raise ApiError(
                    ErrorCode.NOT_FOUND,
                    "strategy candidate not found",
                    404,
                    {"field": "candidate_id"},
                )
            candidates = selected

        inputs, input_warnings = self._inputs(scenario)
        warnings = [*candidate_warnings, *input_warnings]
        versions = model_versions(inputs)

        deterministic_result: SimulationResult | None
        monte_carlo_result: MonteCarloResult | None
        if request.mode is RunMode.DETERMINISTIC:
            run_id = stable_hash(
                {
                    "kind": "strategy_run",
                    "scenario": scenario.snapshot_sha256,
                    "mode": request.mode.value,
                    "seed": scenario.seed,
                    "candidate": candidates[0].candidate_id,
                    "models": versions,
                }
            )
            deterministic_result = simulate_candidate(
                scenario,
                candidates[0],
                inputs,
                run_id=run_id,
                trial_index=0,
            )
            monte_carlo_result = None
        else:
            monte_carlo_result = run_monte_carlo(
                scenario, candidates, inputs, trials=scenario.simulation_count
            )
            run_id = monte_carlo_result.run_id
            deterministic_result = None

        record = StrategyRunRecord(
            run_id=run_id,
            scenario_id=scenario.scenario_id,
            scenario_snapshot_sha256=scenario.snapshot_sha256,
            mode=request.mode,
            seed=scenario.seed,
            model_versions=versions,
            deterministic_result=deterministic_result,
            monte_carlo_result=monte_carlo_result,
            warnings=tuple(dict.fromkeys(warnings)),
            schema_version=STRATEGY_SCHEMA_VERSION,
        )
        stored_id = self._runs.save(record)
        return stored_id, cast(StrategyRunRecord, self._runs.get(stored_id))

    def get_run(self, run_id: str) -> StrategyRunRecord | None:
        return self._runs.get(run_id)

    def search(self, scenario_id: str) -> SearchResult:
        scenario = self._require_scenario(scenario_id)
        self._require_session(scenario)
        inputs, _ = self._inputs(scenario)
        return search_candidates(scenario, inputs)

    def backtest(self, request: StrategyBacktestCreateRequest) -> BacktestReport:
        scenario = self._require_scenario(request.scenario_id)
        self._require_session(scenario)
        dataset = build_historical_lap_dataset(
            scenario.session_ref,
            scenario.driver_id,
            self._observations(scenario),
        )
        try:
            return run_backtest(
                dataset,
                self._pit_observations(scenario),
                scenario,
                cutoff_lap=request.cutoff_lap,
                cutoff_at=request.cutoff_at,
                observed_remaining_s=request.observed_remaining_s,
            )
        except ValueError as exc:
            raise _invalid(str(exc), "backtest") from exc

    def _require_scenario(self, scenario_id: str) -> StrategyScenario:
        scenario = self._scenarios.get(scenario_id)
        if scenario is None:
            raise ApiError(
                ErrorCode.NOT_FOUND,
                "strategy scenario not found",
                404,
                {"scenario_id": scenario_id},
            )
        return scenario

    def _require_session(self, scenario: StrategyScenario) -> None:
        session = self._repository.get("Session", scenario.session_ref)
        if not isinstance(session, Session):
            raise ApiError(
                ErrorCode.NOT_FOUND,
                "canonical session not found",
                404,
                {"session_id": scenario.session_ref},
            )

    def _inputs(
        self, scenario: StrategyScenario
    ) -> tuple[SimulationInputs, tuple[str, ...]]:
        dataset = build_historical_lap_dataset(
            scenario.session_ref,
            scenario.driver_id,
            self._observations(scenario),
        )
        try:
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
            pit_loss = estimate_pit_loss(self._pit_observations(scenario), scenario)
        except ValueError as exc:
            raise _invalid(str(exc), "pit_loss") from exc
        warnings = tuple(
            dict.fromkeys(
                [
                    *dataset.warnings,
                    *lap_model.warnings,
                    *tyre_model.warnings,
                    *pit_loss.warnings,
                ]
            )
        )
        return SimulationInputs(lap_model, tyre_model, pit_loss), warnings

    def _observations(
        self, scenario: StrategyScenario
    ) -> tuple[HistoricalLapObservation, ...]:
        observations: list[HistoricalLapObservation] = []
        for row in cast(Sequence[Lap], self._repository.all("Lap")):
            if (
                row.session_id != scenario.session_ref
                or row.driver_id != scenario.driver_id
            ):
                continue
            observed_at = row.provenance.source_timestamp
            if observed_at is None:
                continue
            flags = {flag.value for flag in row.validity_flags}
            compound = _compound(row.compound)
            observations.append(
                HistoricalLapObservation(
                    lap_number=row.lap_number,
                    lap_time_s=row.lap_time_s,
                    tyre_age_laps=row.tyre_age_laps,
                    compound=compound,
                    is_out_lap=row.is_pit_out or "out_lap" in flags,
                    is_in_lap="in_lap" in flags,
                    is_pit_lap=row.is_pit_in or "pit_lap" in flags,
                    is_safety_car_lap="safety_car_lap" in flags,
                    observed_at=observed_at,
                    source_refs=(row.id,),
                )
            )
        return tuple(observations)

    def _pit_observations(
        self, scenario: StrategyScenario
    ) -> tuple[PitStopObservation, ...]:
        observations: list[PitStopObservation] = []
        for row in cast(Sequence[PitStop], self._repository.all("PitStop")):
            if (
                row.session_id != scenario.session_ref
                or row.driver_id != scenario.driver_id
            ):
                continue
            observed_at = row.timestamp_utc or row.provenance.source_timestamp
            observations.append(
                PitStopObservation(
                    lap_number=row.lap_number,
                    stationary_duration_s=row.stop_duration_s,
                    lane_duration_s=row.lane_duration_s,
                    observed_at=observed_at,
                    source_refs=(row.id,),
                )
            )
        return tuple(observations)


def _compound(value: str | None) -> Compound | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    return Compound(normalized) if normalized in {item.value for item in Compound} else None


def _invalid(message: str, field: str) -> ApiError:
    return ApiError(
        ErrorCode.VALIDATION_ERROR,
        message,
        422,
        {"field": field},
    )
