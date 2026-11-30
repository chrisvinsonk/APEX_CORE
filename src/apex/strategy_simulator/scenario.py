"""Versioned strategy scenario validation and deterministic candidate search.

Candidate generation is a bounded grid over stop laps and compounds. It never
claims global optimality: results are valid only within the generated space.
"""

from __future__ import annotations

from itertools import combinations, product

from apex.strategy_simulator.contracts import (
    Compound,
    PitStopPlan,
    StrategyCandidate,
    StrategyScenario,
    stable_hash,
)


def validate_candidate(scenario: StrategyScenario, candidate: StrategyCandidate) -> None:
    """Raise ``ValueError`` when a candidate violates scenario constraints."""
    stop_count = len(candidate.stops)
    if stop_count not in scenario.allowed_stop_counts:
        raise ValueError(f"stop count {stop_count} is not allowed by the scenario")
    if stop_count > scenario.max_stint_laps:
        raise ValueError("stop count exceeds the configured maximum")

    laps = [stop.lap for stop in candidate.stops]
    if laps != sorted(laps) or len(set(laps)) != len(laps):
        raise ValueError("pit stop laps must be strictly increasing")
    for stop in candidate.stops:
        if not 1 <= stop.lap <= scenario.race_length_laps:
            raise ValueError("pit stop lap is outside the race distance")
        if stop.compound not in scenario.available_compounds:
            raise ValueError("pit stop compound is not available in the scenario")

    previous_lap = 1
    for stop in candidate.stops:
        stint = stop.lap - previous_lap
        if not scenario.min_stint_laps <= stint <= scenario.max_stint_laps:
            raise ValueError(f"stint of {stint} laps is outside the allowed range")
        previous_lap = stop.lap
    final_stint = scenario.race_length_laps - previous_lap + 1
    if not scenario.min_stint_laps <= final_stint <= scenario.max_stint_laps:
        raise ValueError("final stint is outside the allowed range")


def candidate_id(scenario_id: str, stops: tuple[PitStopPlan, ...]) -> str:
    """Return a stable identity for a candidate within one scenario."""
    return stable_hash(
        {
            "scenario_id": scenario_id,
            "stops": [{"lap": stop.lap, "compound": stop.compound.value} for stop in stops],
        }
    )


def generate_candidates(
    scenario: StrategyScenario,
) -> tuple[tuple[StrategyCandidate, ...], tuple[str, ...]]:
    """Generate a deterministic, constraint-valid candidate set."""
    warnings: list[str] = []
    candidates: list[StrategyCandidate] = []
    seen: set[str] = set()
    available = tuple(sorted(scenario.available_compounds, key=lambda item: item.value))

    def add(stops: tuple[PitStopPlan, ...]) -> bool:
        if len(candidates) >= scenario.max_candidates:
            return False
        identifier = candidate_id(scenario.scenario_id, stops)
        if identifier in seen:
            return True
        candidate = StrategyCandidate(
            candidate_id=identifier,
            label=_label(scenario, stops),
            stops=stops,
        )
        try:
            validate_candidate(scenario, candidate)
        except ValueError:
            return True
        seen.add(identifier)
        candidates.append(candidate)
        return True

    for stop_count in sorted(set(scenario.allowed_stop_counts)):
        if stop_count == 0:
            add(())
            continue

        lap_options: dict[int, tuple[Compound, ...]] = {}
        for lap in _eligible_laps(scenario):
            if scenario.pit_windows:
                compounds = tuple(
                    sorted(
                        {
                            window.compound
                            for window in scenario.pit_windows
                            if window.start_lap <= lap <= window.end_lap
                            and window.compound in available
                        },
                        key=lambda item: item.value,
                    )
                )
                if compounds:
                    lap_options[lap] = compounds
            else:
                lap_options[lap] = available

        truncated = False
        for laps in combinations(sorted(lap_options), stop_count):
            for compounds in product(*(lap_options[lap] for lap in laps)):
                stops = tuple(
                    PitStopPlan(lap=lap, compound=compound)
                    for lap, compound in zip(laps, compounds, strict=False)
                )
                if not add(stops):
                    truncated = True
                    break
            if truncated:
                break
        if truncated:
            warnings.append(f"CANDIDATE_LIMIT_REACHED_AT_STOP_COUNT_{stop_count}")
            break

    if not candidates:
        warnings.append("NO_VALID_CANDIDATES")
    return tuple(candidates), tuple(warnings)


def _eligible_laps(scenario: StrategyScenario) -> range:
    first = scenario.min_stint_laps + 1
    last = scenario.race_length_laps - scenario.min_stint_laps + 1
    if last < first:
        return range(0)
    return range(first, last + 1)


def _label(scenario: StrategyScenario, stops: tuple[PitStopPlan, ...]) -> str:
    if not stops:
        return f"0-stop {scenario.initial_compound.value}"
    parts = [f"lap {stop.lap} {stop.compound.value}" for stop in stops]
    return f"{len(stops)}-stop " + ", ".join(parts)
