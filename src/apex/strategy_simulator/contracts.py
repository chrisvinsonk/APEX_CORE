"""Versioned contracts for the deterministic strategy simulator.

The module owns its DTOs and does not import other domain packages. Historical
rows are translated by the application layer; everything produced here is
explicitly classified as observed, estimated, simulated, counterfactual or
hindsight. No numeric conclusion is produced by an LLM.
"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from typing import Protocol, runtime_checkable

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

STRATEGY_SCHEMA_VERSION = "1.0.0"
RACE_STATE_MODEL_VERSION = "race-state-v1.0.0"
LAP_TIME_MODEL_VERSION = "lap-time-linear-v1.0.0"
TYRE_MODEL_VERSION = "tyre-degradation-linear-v1.0.0"
PIT_LOSS_MODEL_VERSION = "pit-loss-total-v1.0.0"
SCENARIO_SCHEMA_VERSION = "1.0.0"
SIMULATION_MODEL_VERSION = "stint-simulation-v1.0.0"
MONTE_CARLO_MODEL_VERSION = "monte-carlo-v1.0.0"
SEARCH_MODEL_VERSION = "grid-search-v1.0.0"
BACKTEST_MODEL_VERSION = "time-cutoff-backtest-v1.0.0"


class StrictStrategyModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ObservationKind(StrEnum):
    OBSERVED = "observed"
    ESTIMATED = "estimated"
    SIMULATED = "simulated"
    COUNTERFACTUAL = "counterfactual"
    HINDSIGHT = "hindsight"


class Compound(StrEnum):
    SOFT = "soft"
    MEDIUM = "medium"
    HARD = "hard"
    INTERMEDIATE = "intermediate"
    WET = "wet"


class WeatherCondition(StrEnum):
    DRY = "dry"
    DAMP = "damp"
    WET = "wet"


class RaceControlState(StrEnum):
    GREEN = "green"
    SAFETY_CAR = "safety_car"
    VSC = "vsc"


class EventType(StrEnum):
    WEATHER_CHANGE = "weather_change"
    RACE_CONTROL_START = "race_control_start"
    RACE_CONTROL_END = "race_control_end"
    PIT_ENTRY = "pit_entry"
    PIT_STOP = "pit_stop"
    PIT_EXIT = "pit_exit"
    LAP_COMPLETED = "lap_completed"


# Simultaneous events are applied in this order so replays are deterministic.
EVENT_ORDER: tuple[EventType, ...] = (
    EventType.WEATHER_CHANGE,
    EventType.RACE_CONTROL_END,
    EventType.RACE_CONTROL_START,
    EventType.PIT_ENTRY,
    EventType.PIT_STOP,
    EventType.PIT_EXIT,
    EventType.LAP_COMPLETED,
)


class RunMode(StrEnum):
    DETERMINISTIC = "deterministic"
    MONTE_CARLO = "monte_carlo"


class QualityFlag(StrEnum):
    OUT_LAP = "out_lap"
    IN_LAP = "in_lap"
    PIT_LAP = "pit_lap"
    SAFETY_CAR_LAP = "safety_car_lap"
    INVALID_LAP = "invalid_lap"
    OUTLIER = "outlier"
    MISSING_LAP_TIME = "missing_lap_time"
    MISSING_TYRE_AGE = "missing_tyre_age"
    ASSUMPTION_ONLY = "assumption_only"
    FUTURE_LEAKAGE_BLOCKED = "future_leakage_blocked"


class HistoricalLapObservation(StrictStrategyModel):
    """One observed lap supplied by the application layer, never simulated."""

    lap_number: int = Field(ge=1, le=500)
    lap_time_s: float | None = Field(default=None, gt=0.0)
    tyre_age_laps: int | None = Field(default=None, ge=0)
    compound: Compound | None = None
    is_out_lap: bool = False
    is_in_lap: bool = False
    is_pit_lap: bool = False
    is_safety_car_lap: bool = False
    observed_at: AwareDatetime
    source_refs: tuple[str, ...] = Field(default_factory=tuple, min_length=1)


class DatasetExclusion(StrictStrategyModel):
    lap_number: int
    reasons: tuple[QualityFlag, ...] = Field(min_length=1)
    source_refs: tuple[str, ...] = ()


class HistoricalLapDataset(StrictStrategyModel):
    session_ref: str = Field(min_length=1, max_length=500)
    driver_id: str = Field(min_length=1, max_length=500)
    observations: tuple[HistoricalLapObservation, ...] = ()
    exclusions: tuple[DatasetExclusion, ...] = ()
    warnings: tuple[str, ...] = ()
    dataset_sha256: str = Field(min_length=64, max_length=64)
    observation_kind: ObservationKind = ObservationKind.OBSERVED
    schema_version: str = STRATEGY_SCHEMA_VERSION

    @property
    def clean_observations(self) -> tuple[HistoricalLapObservation, ...]:
        return self.observations


class LapTimeModel(StrictStrategyModel):
    base_pace_s: float = Field(gt=0.0)
    compound_offsets_s: dict[str, float] = Field(default_factory=dict)
    track_evolution_s_per_lap: float = 0.0
    observation_count: int = Field(ge=0)
    base_pace_uncertainty_s: tuple[float, float]
    warnings: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    method_version: str = LAP_TIME_MODEL_VERSION
    observation_kind: ObservationKind = ObservationKind.ESTIMATED
    source_refs: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_uncertainty(self) -> LapTimeModel:
        low, high = self.base_pace_uncertainty_s
        if low > high:
            raise ValueError("base_pace_uncertainty_s lower bound must not exceed upper bound")
        if not low <= self.base_pace_s <= high:
            raise ValueError("base_pace_s must lie inside its uncertainty interval")
        return self


class TyreDegradationModel(StrictStrategyModel):
    slopes_s_per_lap: dict[str, float] = Field(default_factory=dict)
    uncertainties_s_per_lap: dict[str, tuple[float, float]] = Field(default_factory=dict)
    sample_counts: dict[str, int] = Field(default_factory=dict)
    assumption_based_compounds: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    method_version: str = TYRE_MODEL_VERSION
    observation_kind: ObservationKind = ObservationKind.ESTIMATED
    source_refs: tuple[str, ...] = ()


class PitStopObservation(StrictStrategyModel):
    lap_number: int = Field(ge=1)
    stationary_duration_s: float | None = Field(default=None, gt=0.0)
    lane_duration_s: float | None = Field(default=None, gt=0.0)
    observed_at: AwareDatetime | None = None
    source_refs: tuple[str, ...] = Field(default_factory=tuple, min_length=1)


class PitLossModel(StrictStrategyModel):
    definition: str = "total_loss = stationary_duration + lane_transit_duration"
    definition_version: str = PIT_LOSS_MODEL_VERSION
    stationary_s: float = Field(gt=0.0)
    lane_transit_s: float = Field(gt=0.0)
    total_s: float = Field(gt=0.0)
    uncertainty_s: tuple[float, float]
    sample_count: int = Field(ge=0)
    assumption_based: bool = False
    warnings: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_total(self) -> PitLossModel:
        if abs(self.total_s - (self.stationary_s + self.lane_transit_s)) > 1e-9:
            raise ValueError("total_s must equal stationary_s plus lane_transit_s")
        if self.uncertainty_s[0] > self.uncertainty_s[1]:
            raise ValueError("uncertainty_s lower bound must not exceed upper bound")
        return self


class NeutralizationWindow(StrictStrategyModel):
    start_lap: int = Field(ge=1)
    end_lap: int = Field(ge=1)
    state: RaceControlState = RaceControlState.SAFETY_CAR
    pit_loss_multiplier: float = Field(default=1.0, gt=0.0, le=2.0)

    @model_validator(mode="after")
    def validate_window(self) -> NeutralizationWindow:
        if self.end_lap < self.start_lap:
            raise ValueError("NeutralizationWindow.end_lap must not precede start_lap")
        if self.state is RaceControlState.GREEN:
            raise ValueError("NeutralizationWindow cannot be GREEN")
        return self


class WeatherWindow(StrictStrategyModel):
    start_lap: int = Field(ge=1)
    end_lap: int = Field(ge=1)
    condition: WeatherCondition

    @model_validator(mode="after")
    def validate_window(self) -> WeatherWindow:
        if self.end_lap < self.start_lap:
            raise ValueError("WeatherWindow.end_lap must not precede start_lap")
        return self


class TrafficProxy(StrictStrategyModel):
    close_position_threshold: int = Field(ge=1, le=50)
    time_loss_s: float = Field(ge=0.0, le=30.0)


class PitWindow(StrictStrategyModel):
    start_lap: int = Field(ge=1)
    end_lap: int = Field(ge=1)
    compound: Compound

    @model_validator(mode="after")
    def validate_window(self) -> PitWindow:
        if self.end_lap < self.start_lap:
            raise ValueError("PitWindow.end_lap must not precede start_lap")
        return self


class StrategyScenario(StrictStrategyModel):
    scenario_id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    session_ref: str = Field(min_length=1, max_length=500)
    driver_id: str = Field(min_length=1, max_length=500)
    race_length_laps: int = Field(ge=1, le=200)
    starting_position: int = Field(ge=1, le=50)
    grid_size: int = Field(ge=1, le=50)
    initial_compound: Compound = Compound.MEDIUM
    available_compounds: tuple[Compound, ...] = Field(min_length=1)
    min_stint_laps: int = Field(ge=1, le=100)
    max_stint_laps: int = Field(ge=1, le=100)
    allowed_stop_counts: tuple[int, ...] = Field(default_factory=lambda: (0, 1, 2))
    base_pace_s: float = Field(gt=0.0, le=600.0)
    compound_offsets_s: dict[str, float] = Field(default_factory=dict)
    track_evolution_s_per_lap: float = Field(default=-0.02, ge=-1.0, le=1.0)
    tyre_slopes_s_per_lap: dict[str, float] = Field(default_factory=dict)
    pit_loss_stationary_s: float | None = Field(default=None, gt=0.0, le=120.0)
    pit_loss_lane_s: float | None = Field(default=None, gt=0.0, le=120.0)
    pit_loss_override_s: float | None = Field(default=None, gt=0.0, le=120.0)
    pit_windows: tuple[PitWindow, ...] = ()
    neutralization_windows: tuple[NeutralizationWindow, ...] = ()
    weather_condition: WeatherCondition = WeatherCondition.DRY
    weather_windows: tuple[WeatherWindow, ...] = ()
    weather_pace_multipliers: dict[str, float] = Field(
        default_factory=lambda: {"dry": 1.0, "damp": 1.05, "wet": 1.12}
    )
    safety_car_pace_multiplier: float = Field(default=0.72, gt=0.0, le=1.0)
    vsc_pace_multiplier: float = Field(default=0.88, gt=0.0, le=1.0)
    safety_car_pit_loss_multiplier: float = Field(default=0.5, gt=0.0, le=2.0)
    vsc_pit_loss_multiplier: float = Field(default=0.75, gt=0.0, le=2.0)
    safety_car_probability: float = Field(default=0.1, ge=0.0, le=1.0)
    vsc_probability: float = Field(default=0.1, ge=0.0, le=1.0)
    neutralization_duration_laps: tuple[int, int] = Field(default=(1, 3))
    neutralization_pit_loss_jitter_pct: float = Field(default=0.1, ge=0.0, le=0.5)
    traffic: TrafficProxy | None = None
    pace_sigma_s: float = Field(default=0.15, ge=0.0, le=10.0)
    degradation_sigma_pct: float = Field(default=0.15, ge=0.0, le=1.0)
    pit_loss_sigma_s: float = Field(default=0.4, ge=0.0, le=10.0)
    weather_pace_sigma_pct: float = Field(default=0.05, ge=0.0, le=0.5)
    seed: int = Field(ge=0, le=2**31 - 1)
    simulation_count: int = Field(default=200, ge=1, le=2000)
    max_candidates: int = Field(default=50, ge=1, le=500)
    model_versions: dict[str, str] = Field(default_factory=dict)
    assumptions: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()
    schema_version: str = SCENARIO_SCHEMA_VERSION

    @model_validator(mode="after")
    def validate_scenario(self) -> StrategyScenario:
        if self.starting_position > self.grid_size:
            raise ValueError("starting_position must not exceed grid_size")
        if self.max_stint_laps < self.min_stint_laps:
            raise ValueError("max_stint_laps must not precede min_stint_laps")
        windows: tuple[PitWindow | NeutralizationWindow | WeatherWindow, ...] = (
            *self.pit_windows,
            *self.neutralization_windows,
            *self.weather_windows,
        )
        for window in windows:
            if window.start_lap > self.race_length_laps:
                raise ValueError("window start_lap exceeds race_length_laps")
            if window.end_lap > self.race_length_laps:
                raise ValueError("window end_lap exceeds race_length_laps")
        for window in self.neutralization_windows:
            if not 0.0 < window.pit_loss_multiplier <= 2.0:
                raise ValueError("pit_loss_multiplier must be in (0, 2]")
        if self.neutralization_duration_laps[0] < 1:
            raise ValueError("neutralization duration lower bound must be at least 1")
        if self.neutralization_duration_laps[0] > self.neutralization_duration_laps[1]:
            raise ValueError("neutralization duration range is inverted")
        if self.safety_car_probability + self.vsc_probability > 1.0:
            raise ValueError("safety car and VSC probabilities must sum to at most 1.0")
        if self.weather_condition.value not in self.weather_pace_multipliers:
            raise ValueError("weather_pace_multipliers must include the initial condition")
        for condition in WeatherCondition:
            multiplier = self.weather_pace_multipliers.get(condition.value)
            if multiplier is None or not 0.5 <= multiplier <= 2.0:
                raise ValueError("all weather pace multipliers must be in [0.5, 2.0]")
        if any(count < 0 or count > 10 for count in self.allowed_stop_counts):
            raise ValueError("allowed_stop_counts values must be in [0, 10]")
        if not self.allowed_stop_counts:
            raise ValueError("allowed_stop_counts must not be empty")
        if self.pit_loss_override_s is not None and self.pit_loss_stationary_s is None:
            raise ValueError(
                "pit_loss_override_s requires pit_loss_stationary_s so the total can be "
                "decomposed without inventing a stationary duration"
            )
        if (
            self.pit_loss_stationary_s is not None
            and self.pit_loss_override_s is not None
            and self.pit_loss_stationary_s >= self.pit_loss_override_s
        ):
            raise ValueError("pit_loss_stationary_s must be smaller than pit_loss_override_s")
        return self

    @property
    def snapshot_sha256(self) -> str:
        return stable_hash(self.model_dump(mode="json"))


class PitStopPlan(StrictStrategyModel):
    lap: int = Field(ge=1)
    compound: Compound


class StrategyCandidate(StrictStrategyModel):
    candidate_id: str = Field(min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=200)
    stops: tuple[PitStopPlan, ...] = ()


class RaceEvent(StrictStrategyModel):
    event_id: str = Field(min_length=1, max_length=200)
    event_type: EventType
    lap: int = Field(ge=1)
    detail: str = Field(default="", max_length=300)


class RaceState(StrictStrategyModel):
    lap: int = Field(ge=1)
    total_laps: int = Field(ge=1)
    elapsed_s: float = Field(ge=0.0)
    driver_id: str = Field(min_length=1)
    compound: Compound
    tyre_age_laps: int = Field(ge=0)
    pit_stops: int = Field(ge=0)
    in_pit: bool = False
    position: int = Field(ge=1)
    grid_size: int = Field(ge=1)
    race_control: RaceControlState = RaceControlState.GREEN
    weather: WeatherCondition = WeatherCondition.DRY

    @model_validator(mode="after")
    def validate_state(self) -> RaceState:
        if self.lap > self.total_laps + 1:
            raise ValueError("RaceState.lap must not exceed total_laps + 1")
        if self.position > self.grid_size:
            raise ValueError("RaceState.position must not exceed grid_size")
        return self


class DistributionSummary(StrictStrategyModel):
    count: int = Field(ge=1)
    mean_s: float
    median_s: float
    stdev_s: float = Field(ge=0.0)
    min_s: float
    max_s: float
    p05_s: float
    p25_s: float
    p75_s: float
    p95_s: float
    ci_low_s: float
    ci_high_s: float

    @model_validator(mode="after")
    def validate_order(self) -> DistributionSummary:
        values = (
            self.min_s,
            self.p05_s,
            self.p25_s,
            self.median_s,
            self.p75_s,
            self.p95_s,
            self.max_s,
        )
        if any(left > right for left, right in zip(values, values[1:], strict=False)):
            raise ValueError("distribution percentiles are not ordered")
        if self.ci_low_s > self.ci_high_s:
            raise ValueError("ci_low_s must not exceed ci_high_s")
        return self


class SimulationResult(StrictStrategyModel):
    run_id: str = Field(min_length=1, max_length=200)
    scenario_id: str = Field(min_length=1, max_length=200)
    scenario_snapshot_sha256: str = Field(min_length=64, max_length=64)
    candidate_id: str = Field(min_length=1, max_length=200)
    mode: RunMode
    seed: int = Field(ge=0)
    trial_index: int = Field(ge=0)
    final_state: RaceState
    total_time_s: float = Field(gt=0.0)
    lap_times_s: tuple[float, ...] = ()
    events: tuple[RaceEvent, ...] = ()
    warnings: tuple[str, ...] = ()
    model_versions: dict[str, str] = Field(default_factory=dict)
    observation_kind: ObservationKind = ObservationKind.SIMULATED
    invariants_passed: bool = True
    schema_version: str = STRATEGY_SCHEMA_VERSION


class MonteCarloResult(StrictStrategyModel):
    run_id: str = Field(min_length=1, max_length=200)
    scenario_id: str = Field(min_length=1, max_length=200)
    scenario_snapshot_sha256: str = Field(min_length=64, max_length=64)
    seed: int = Field(ge=0)
    trials: int = Field(ge=1)
    candidate_distributions: dict[str, DistributionSummary] = Field(default_factory=dict)
    trial_total_times_s: dict[str, tuple[float, ...]] = Field(default_factory=dict)
    pairwise_win_probability: dict[str, float] = Field(default_factory=dict)
    sensitivity_s: dict[str, dict[str, float]] = Field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    model_versions: dict[str, str] = Field(default_factory=dict)
    observation_kind: ObservationKind = ObservationKind.SIMULATED
    schema_version: str = STRATEGY_SCHEMA_VERSION

    @model_validator(mode="after")
    def validate_probabilities(self) -> MonteCarloResult:
        if any(not 0.0 <= value <= 1.0 for value in self.pairwise_win_probability.values()):
            raise ValueError("pairwise_win_probability values must be in [0, 1]")
        return self


class CandidateScore(StrictStrategyModel):
    candidate: StrategyCandidate
    total_time_s: float = Field(gt=0.0)
    rank: int = Field(ge=1)
    warnings: tuple[str, ...] = ()


class SearchResult(StrictStrategyModel):
    scenario_id: str = Field(min_length=1)
    scenario_snapshot_sha256: str = Field(min_length=64, max_length=64)
    seed: int = Field(ge=0)
    candidates_evaluated: int = Field(ge=0)
    scores: tuple[CandidateScore, ...] = ()
    warnings: tuple[str, ...] = ()
    claim_boundary: str = "ranking is valid only inside the generated candidate space"
    model_versions: dict[str, str] = Field(default_factory=dict)
    observation_kind: ObservationKind = ObservationKind.COUNTERFACTUAL
    schema_version: str = STRATEGY_SCHEMA_VERSION


class BacktestBaseline(StrictStrategyModel):
    name: str = Field(min_length=1)
    predicted_remaining_s: float | None = None
    observed_remaining_s: float | None = None
    absolute_error_s: float | None = None
    uses_future_information: bool = False
    warnings: tuple[str, ...] = ()


class BacktestReport(StrictStrategyModel):
    scenario_id: str = Field(min_length=1)
    cutoff_lap: int = Field(ge=1)
    fit_dataset_sha256: str = Field(min_length=64, max_length=64)
    max_input_lap: int | None = None
    leakage_passed: bool
    observed_remaining_s: float = Field(gt=0.0)
    selected_prediction: DistributionSummary | None = None
    baselines: tuple[BacktestBaseline, ...] = ()
    mae_s: float | None = Field(default=None, ge=0.0)
    interval_covered: bool | None = None
    rank_correlation: float | None = None
    hindsight_regret_s: float | None = Field(default=None, ge=0.0)
    warnings: tuple[str, ...] = ()
    model_versions: dict[str, str] = Field(default_factory=dict)
    observation_kind: ObservationKind = ObservationKind.OBSERVED
    schema_version: str = STRATEGY_SCHEMA_VERSION


class StrategyRunRecord(StrictStrategyModel):
    run_id: str = Field(min_length=1, max_length=200)
    scenario_id: str = Field(min_length=1, max_length=200)
    scenario_snapshot_sha256: str = Field(min_length=64, max_length=64)
    mode: RunMode
    seed: int = Field(ge=0)
    model_versions: dict[str, str] = Field(default_factory=dict)
    deterministic_result: SimulationResult | None = None
    monte_carlo_result: MonteCarloResult | None = None
    warnings: tuple[str, ...] = ()
    schema_version: str = STRATEGY_SCHEMA_VERSION

    @model_validator(mode="after")
    def validate_result(self) -> StrategyRunRecord:
        selected = self.deterministic_result or self.monte_carlo_result
        if selected is None:
            raise ValueError("a run record requires one typed result")
        if self.mode is RunMode.DETERMINISTIC and self.deterministic_result is None:
            raise ValueError("deterministic mode requires a deterministic result")
        if self.mode is RunMode.MONTE_CARLO and self.monte_carlo_result is None:
            raise ValueError("monte_carlo mode requires a Monte Carlo result")
        return self


@runtime_checkable
class StrategyScenarioRepositoryPort(Protocol):
    def save(self, scenario: StrategyScenario) -> str:
        ...

    def get(self, scenario_id: str) -> StrategyScenario | None:
        ...


@runtime_checkable
class StrategyRunRepositoryPort(Protocol):
    def save(self, record: StrategyRunRecord) -> str:
        ...

    def get(self, run_id: str) -> StrategyRunRecord | None:
        ...

    def list_for_scenario(self, scenario_id: str) -> tuple[StrategyRunRecord, ...]:
        ...


def stable_hash(payload: object) -> str:
    """Return a stable SHA-256 of a JSON-serializable payload."""
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def event_sort_key(event: RaceEvent) -> tuple[int, int, str]:
    order = {event_type: index for index, event_type in enumerate(EVENT_ORDER)}
    return event.lap, order[event.event_type], event.event_id
