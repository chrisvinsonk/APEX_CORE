"""Deterministic fixtures and helpers for Stage 4-5 strategy tests."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from tests.api_support import DRIVER_ID, PROVIDER, SESSION_ID

from apex.data_platform.canonical import (
    Lap,
    PitStop,
    Session,
    canonical_id,
    observed_provenance,
)
from apex.data_platform.canonical import (
    QualityFlag as CanonicalQualityFlag,
)
from apex.data_platform.persistence import InMemoryCanonicalRepository
from apex.strategy_simulator.contracts import (
    HistoricalLapObservation,
    PitStopObservation,
    StrategyScenario,
)
from apex.strategy_simulator.dataset import build_historical_lap_dataset
from apex.strategy_simulator.models import (
    estimate_lap_time_model,
    estimate_tyre_degradation,
)
from apex.strategy_simulator.pit_loss import estimate_pit_loss
from apex.strategy_simulator.simulation import SimulationInputs

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "strategy"
_SCENARIO_PAYLOAD = json.loads((FIXTURES / "scenario.json").read_text(encoding="utf-8"))
CUTOFF_LAP = int(_SCENARIO_PAYLOAD["cutoff_lap"])
CUTOFF_AT = datetime.fromisoformat(
    str(_SCENARIO_PAYLOAD["cutoff_at"]).replace("Z", "+00:00")
)
OBSERVED_REMAINING_S = float(_SCENARIO_PAYLOAD["observed_remaining_s"])


def load_observations() -> tuple[HistoricalLapObservation, ...]:
    payload = json.loads((FIXTURES / "laps.json").read_text(encoding="utf-8"))
    return tuple(HistoricalLapObservation.model_validate(row) for row in payload["laps"])


def load_pit_observations() -> tuple[PitStopObservation, ...]:
    payload = json.loads((FIXTURES / "pit_stops.json").read_text(encoding="utf-8"))
    return tuple(PitStopObservation.model_validate(row) for row in payload["pit_stops"])


def strategy_scenario(**overrides: object) -> StrategyScenario:
    evaluation_keys = {"cutoff_lap", "cutoff_at", "observed_remaining_s"}
    values: dict[str, object] = {
        key: value
        for key, value in _SCENARIO_PAYLOAD.items()
        if key not in evaluation_keys
    }
    values.update(overrides)
    return StrategyScenario.model_validate(values)


def build_strategy_inputs(scenario: StrategyScenario) -> SimulationInputs:
    dataset = build_historical_lap_dataset(
        scenario.session_ref, scenario.driver_id, load_observations()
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
    pit_loss = estimate_pit_loss(load_pit_observations(), scenario)
    return SimulationInputs(lap_model, tyre_model, pit_loss)


def build_strategy_repository() -> InMemoryCanonicalRepository:
    repository = InMemoryCanonicalRepository()
    repository.upsert(
        Session(
            id=SESSION_ID,
            provenance=observed_provenance(
                PROVIDER, "session:9001", datetime.fromisoformat("2026-09-06T14:00:00+00:00")
            ),
            meeting_id="openf1:meeting:1250",
            session_type="race",
        )
    )
    for observation in load_observations():
        key = f"9001:44:{observation.lap_number}"
        flags: tuple[CanonicalQualityFlag, ...] = ()
        if observation.is_pit_lap:
            flags = (CanonicalQualityFlag.MAPPING_WARNING,)
        elif observation.is_out_lap:
            flags = (CanonicalQualityFlag.ESTIMATED_VALUE,)
        repository.upsert(
            Lap(
                id=canonical_id(PROVIDER, "lap", key),
                provenance=observed_provenance(PROVIDER, key, observation.observed_at),
                session_id=SESSION_ID,
                driver_id=DRIVER_ID,
                lap_number=observation.lap_number,
                lap_time_s=observation.lap_time_s,
                compound=observation.compound.value if observation.compound else None,
                tyre_age_laps=observation.tyre_age_laps,
                is_pit_in=observation.is_pit_lap,
                is_pit_out=observation.is_out_lap,
                validity_flags=flags,
            )
        )
    for observation in load_pit_observations():
        key = f"9001:44:pit:{observation.lap_number}"
        repository.upsert(
            PitStop(
                id=canonical_id(PROVIDER, "pit_stop", key),
                provenance=observed_provenance(PROVIDER, key, observation.observed_at),
                session_id=SESSION_ID,
                driver_id=DRIVER_ID,
                lap_number=observation.lap_number,
                stop_duration_s=observation.stationary_duration_s,
                lane_duration_s=observation.lane_duration_s,
                timestamp_utc=observation.observed_at,
            )
        )
    return repository
