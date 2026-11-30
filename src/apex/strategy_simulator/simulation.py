"""Deterministic race-state transitions and stint/pit simulation.

All numeric conclusions are pure functions of typed inputs. A pit planned for
lap ``L`` is executed before lap ``L`` is run: the tyre is changed, total pit
loss is added, and lap ``L`` is then driven on the new tyre. Simultaneous
events use the explicit order in ``EVENT_ORDER``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from apex.strategy_simulator.contracts import (
    BACKTEST_MODEL_VERSION,
    MONTE_CARLO_MODEL_VERSION,
    RACE_STATE_MODEL_VERSION,
    SEARCH_MODEL_VERSION,
    SIMULATION_MODEL_VERSION,
    Compound,
    EventType,
    LapTimeModel,
    NeutralizationWindow,
    PitLossModel,
    RaceControlState,
    RaceEvent,
    RaceState,
    RunMode,
    SimulationResult,
    StrategyCandidate,
    StrategyScenario,
    TyreDegradationModel,
    WeatherCondition,
    event_sort_key,
    stable_hash,
)
from apex.strategy_simulator.scenario import validate_candidate

TOLERANCE_S = 1e-6


class SimulationInvariantError(ValueError):
    """Raised when a transition or completed run violates a state invariant."""


@dataclass(frozen=True, slots=True)
class SimulationInputs:
    """Estimates and assumptions required by the deterministic engine."""

    lap_time_model: LapTimeModel
    tyre_model: TyreDegradationModel
    pit_loss: PitLossModel


@dataclass(frozen=True, slots=True)
class TrialModifiers:
    """Per-trial sampled modifiers shared by candidates under common random numbers."""

    pace_delta_s: float = 0.0
    degradation_multipliers: Mapping[str, float] = field(default_factory=dict)
    pit_loss_delta_s: float = 0.0
    weather_multiplier_jitter: float = 1.0
    neutralization_windows: tuple[NeutralizationWindow, ...] = ()


def model_versions(inputs: SimulationInputs) -> dict[str, str]:
    """Return the exact method versions attached to every run."""
    return {
        "race_state": RACE_STATE_MODEL_VERSION,
        "lap_time": inputs.lap_time_model.method_version,
        "tyre_degradation": inputs.tyre_model.method_version,
        "pit_loss": inputs.pit_loss.definition_version,
        "simulation": SIMULATION_MODEL_VERSION,
        "monte_carlo": MONTE_CARLO_MODEL_VERSION,
        "search": SEARCH_MODEL_VERSION,
        "backtest": BACKTEST_MODEL_VERSION,
    }


def initial_state(scenario: StrategyScenario) -> RaceState:
    """Create the immutable lap-one state for a scenario."""
    return RaceState(
        lap=1,
        total_laps=scenario.race_length_laps,
        elapsed_s=0.0,
        driver_id=scenario.driver_id,
        compound=scenario.initial_compound,
        tyre_age_laps=0,
        pit_stops=0,
        in_pit=False,
        position=scenario.starting_position,
        grid_size=scenario.grid_size,
        race_control=RaceControlState.GREEN,
        weather=scenario.weather_condition,
    )


def apply_event(state: RaceState, event: RaceEvent) -> RaceState:
    """Apply one typed event deterministically and return the next state."""
    detail = _parse_detail(event.detail)
    if event.event_type is EventType.WEATHER_CHANGE:
        raw = detail.get("condition")
        if raw not in {item.value for item in WeatherCondition}:
            raise ValueError("weather_change event requires a known condition")
        return state.model_copy(update={"weather": WeatherCondition(raw)})
    if event.event_type is EventType.RACE_CONTROL_START:
        raw = detail.get("race_control")
        if raw not in {
            RaceControlState.SAFETY_CAR.value,
            RaceControlState.VSC.value,
        }:
            raise ValueError("race_control_start requires safety_car or vsc")
        return state.model_copy(update={"race_control": RaceControlState(raw)})
    if event.event_type is EventType.RACE_CONTROL_END:
        return state.model_copy(update={"race_control": RaceControlState.GREEN})
    if event.event_type is EventType.PIT_ENTRY:
        return state.model_copy(update={"in_pit": True})
    if event.event_type is EventType.PIT_STOP:
        if not state.in_pit:
            raise ValueError("pit_stop requires a preceding pit_entry")
        raw = detail.get("compound")
        if raw not in {item.value for item in Compound}:
            raise ValueError("pit_stop event requires a known compound")
        return state.model_copy(
            update={
                "compound": Compound(raw),
                "tyre_age_laps": 0,
                "pit_stops": state.pit_stops + 1,
            }
        )
    if event.event_type is EventType.PIT_EXIT:
        return state.model_copy(update={"in_pit": False})
    if event.event_type is EventType.LAP_COMPLETED:
        next_lap = state.lap + 1
        if next_lap > state.total_laps + 1:
            raise ValueError("lap_completed would exceed the race distance")
        return state.model_copy(
            update={"lap": next_lap, "tyre_age_laps": state.tyre_age_laps + 1}
        )
    raise ValueError(f"unsupported event type: {event.event_type}")


def simulate_candidate(
    scenario: StrategyScenario,
    candidate: StrategyCandidate,
    inputs: SimulationInputs,
    *,
    run_id: str,
    trial_index: int = 0,
    start_state: RaceState | None = None,
    modifiers: TrialModifiers | None = None,
    strict_candidate: bool = True,
) -> SimulationResult:
    """Simulate one candidate and verify all state invariants."""
    if strict_candidate:
        validate_candidate(scenario, candidate)

    state = start_state or initial_state(scenario)
    if state.total_laps != scenario.race_length_laps:
        raise ValueError("start_state.total_laps does not match the scenario")
    if state.driver_id != scenario.driver_id:
        raise ValueError("start_state.driver_id does not match the scenario")
    if state.lap > scenario.race_length_laps + 1:
        raise ValueError("start_state.lap is beyond the race distance")
    if state.lap < 1:
        raise ValueError("start_state.lap must be at least 1")

    active_modifiers = modifiers or TrialModifiers()
    planned = {stop.lap: stop.compound for stop in candidate.stops}
    if strict_candidate and any(lap < state.lap for lap in planned):
        raise ValueError("candidate contains a pit stop before the start lap")

    events: list[RaceEvent] = []
    lap_times: list[float] = []
    pit_losses: list[float] = []
    warnings = list(inputs.lap_time_model.warnings)
    warnings.extend(inputs.tyre_model.warnings)
    warnings.extend(inputs.pit_loss.warnings)
    warnings.extend(scenario.assumptions)

    for lap in range(state.lap, scenario.race_length_laps + 1):
        state = state.model_copy(update={"lap": lap})
        control, control_window = _race_control_at(scenario, lap, active_modifiers)
        if control is not state.race_control:
            event_type = (
                EventType.RACE_CONTROL_END
                if control is RaceControlState.GREEN
                else EventType.RACE_CONTROL_START
            )
            detail = (
                ""
                if event_type is EventType.RACE_CONTROL_END
                else f"race_control={control.value}"
            )
            state = _record_and_apply(events, state, run_id, lap, event_type, detail)

        condition = _weather_at(scenario, lap)
        if condition is not state.weather:
            state = _record_and_apply(
                events,
                state,
                run_id,
                lap,
                EventType.WEATHER_CHANGE,
                f"condition={condition.value}",
            )

        if lap in planned:
            state = _record_and_apply(events, state, run_id, lap, EventType.PIT_ENTRY, "")
            loss = _pit_loss_for_lap(
                inputs.pit_loss, scenario, control, control_window, active_modifiers
            )
            pit_losses.append(loss)
            state = state.model_copy(update={"elapsed_s": state.elapsed_s + loss})
            compound = planned[lap]
            state = _record_and_apply(
                events,
                state,
                run_id,
                lap,
                EventType.PIT_STOP,
                f"compound={compound.value}",
            )
            state = _record_and_apply(events, state, run_id, lap, EventType.PIT_EXIT, "")

        lap_time = _lap_time(
            state, scenario, inputs, condition, control, active_modifiers
        )
        state = state.model_copy(update={"elapsed_s": state.elapsed_s + lap_time})
        lap_times.append(lap_time)
        state = _record_and_apply(
            events,
            state,
            run_id,
            lap,
            EventType.LAP_COMPLETED,
            f"lap_time_s={lap_time:.6f}",
        )

    result = SimulationResult(
        run_id=run_id,
        scenario_id=scenario.scenario_id,
        scenario_snapshot_sha256=scenario.snapshot_sha256,
        candidate_id=candidate.candidate_id,
        mode=_simulation_mode(active_modifiers),
        seed=scenario.seed,
        trial_index=trial_index,
        final_state=state,
        total_time_s=round(state.elapsed_s, 6),
        lap_times_s=tuple(round(value, 6) for value in lap_times),
        events=tuple(sorted(events, key=event_sort_key)),
        warnings=tuple(dict.fromkeys(warnings)),
        model_versions=model_versions(inputs),
        invariants_passed=True,
    )
    _assert_invariants(result, state, candidate, lap_times, pit_losses)
    return result


def _simulation_mode(modifiers: TrialModifiers) -> RunMode:
    if (
        modifiers.pace_delta_s != 0.0
        or modifiers.pit_loss_delta_s != 0.0
        or modifiers.neutralization_windows
        or modifiers.degradation_multipliers
        or modifiers.weather_multiplier_jitter != 1.0
    ):
        return RunMode.MONTE_CARLO
    return RunMode.DETERMINISTIC


def _record_and_apply(
    events: list[RaceEvent],
    state: RaceState,
    run_id: str,
    lap: int,
    event_type: EventType,
    detail: str,
) -> RaceState:
    event = RaceEvent(
        event_id=stable_hash(
            {
                "run_id": run_id,
                "lap": lap,
                "type": event_type.value,
                "detail": detail,
            }
        ),
        event_type=event_type,
        lap=lap,
        detail=detail,
    )
    events.append(event)
    return apply_event(state, event)


def _lap_time(
    state: RaceState,
    scenario: StrategyScenario,
    inputs: SimulationInputs,
    condition: WeatherCondition,
    control: RaceControlState,
    modifiers: TrialModifiers,
) -> float:
    compound = state.compound.value
    base = inputs.lap_time_model.base_pace_s + modifiers.pace_delta_s
    offset = inputs.lap_time_model.compound_offsets_s.get(
        compound, scenario.compound_offsets_s.get(compound, 0.0)
    )
    slope = inputs.tyre_model.slopes_s_per_lap.get(
        compound, scenario.tyre_slopes_s_per_lap.get(compound, 0.0)
    )
    degradation_multiplier = modifiers.degradation_multipliers.get(compound, 1.0)
    evolution = inputs.lap_time_model.track_evolution_s_per_lap * (state.lap - 1)
    traffic = (
        scenario.traffic.time_loss_s
        if scenario.traffic is not None
        and state.position <= scenario.traffic.close_position_threshold
        else 0.0
    )
    weather = (
        scenario.weather_pace_multipliers[condition.value]
        * modifiers.weather_multiplier_jitter
    )
    if control is RaceControlState.SAFETY_CAR:
        control_multiplier = scenario.safety_car_pace_multiplier
    elif control is RaceControlState.VSC:
        control_multiplier = scenario.vsc_pace_multiplier
    else:
        control_multiplier = 1.0
    value = (
        base + offset + slope * state.tyre_age_laps * degradation_multiplier + evolution + traffic
    ) * weather * control_multiplier
    if value <= 0.0:
        raise SimulationInvariantError("computed lap time must be positive")
    return value


def _pit_loss_for_lap(
    pit_loss: PitLossModel,
    scenario: StrategyScenario,
    control: RaceControlState,
    window: NeutralizationWindow | None,
    modifiers: TrialModifiers,
) -> float:
    multiplier = window.pit_loss_multiplier if window is not None else 1.0
    total = pit_loss.total_s + modifiers.pit_loss_delta_s
    value = total * multiplier
    if value <= 0.0:
        raise SimulationInvariantError("computed pit loss must be positive")
    return value


def _race_control_at(
    scenario: StrategyScenario, lap: int, modifiers: TrialModifiers
) -> tuple[RaceControlState, NeutralizationWindow | None]:
    windows = tuple(sorted(modifiers.neutralization_windows, key=_window_key))
    if not windows:
        windows = tuple(sorted(scenario.neutralization_windows, key=_window_key))
    for window in windows:
        if window.start_lap <= lap <= window.end_lap:
            return window.state, window
    return RaceControlState.GREEN, None


def _weather_at(scenario: StrategyScenario, lap: int) -> WeatherCondition:
    for window in sorted(scenario.weather_windows, key=lambda row: (row.start_lap, row.end_lap)):
        if window.start_lap <= lap <= window.end_lap:
            return window.condition
    return scenario.weather_condition


def _window_key(window: NeutralizationWindow) -> tuple[int, int, str]:
    return window.start_lap, window.end_lap, window.state.value


def _parse_detail(detail: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for part in detail.split(","):
        if "=" in part:
            key, value = part.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def _assert_invariants(
    result: SimulationResult,
    state: RaceState,
    candidate: StrategyCandidate,
    lap_times: Sequence[float],
    pit_losses: Sequence[float],
) -> None:
    if result.final_state.lap != result.final_state.total_laps + 1:
        raise SimulationInvariantError("final state must be one lap beyond race distance")
    if state.in_pit:
        raise SimulationInvariantError("race must finish outside the pit lane")
    if state.tyre_age_laps < 0:
        raise SimulationInvariantError("tyre age must never be negative")
    expected_laps = result.final_state.total_laps - (state.lap - len(lap_times)) + 1
    if len(lap_times) != expected_laps:
        raise SimulationInvariantError("lap accounting does not match race distance")
    if any(value <= 0.0 for value in lap_times):
        raise SimulationInvariantError("all lap times must be positive")
    accounted = sum(lap_times) + sum(pit_losses)
    if abs(accounted - state.elapsed_s) > TOLERANCE_S:
        raise SimulationInvariantError("elapsed time does not match lap and pit totals")
    if result.final_state.pit_stops < len(candidate.stops):
        raise SimulationInvariantError("pit stop count is lower than the candidate plan")
