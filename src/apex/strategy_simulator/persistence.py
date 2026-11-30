"""In-memory strategy repositories behind explicit ports.

These stores are local-development only while ADR-004 (PostgreSQL system of
record) remains Proposed. They hold immutable contract objects and never
perform external I/O.
"""

from __future__ import annotations

from apex.strategy_simulator.contracts import StrategyRunRecord, StrategyScenario


class InMemoryStrategyScenarioRepository:
    """Deterministically keyed scenario store for local use and tests."""

    def __init__(self) -> None:
        self._scenarios: dict[str, StrategyScenario] = {}

    def save(self, scenario: StrategyScenario) -> str:
        identifier = scenario.scenario_id
        stored = self._scenarios.get(identifier)
        if stored is not None:
            if stored.snapshot_sha256 != scenario.snapshot_sha256:
                raise ValueError("scenario_id already exists with a different snapshot")
            return identifier
        self._scenarios[identifier] = scenario
        return identifier

    def get(self, scenario_id: str) -> StrategyScenario | None:
        return self._scenarios.get(scenario_id)


class InMemoryStrategyRunRepository:
    """Deterministically keyed run store with scenario-scoped reads."""

    def __init__(self) -> None:
        self._runs: dict[str, StrategyRunRecord] = {}

    @staticmethod
    def identity(record: StrategyRunRecord) -> str:
        return record.run_id

    def save(self, record: StrategyRunRecord) -> str:
        identifier = self.identity(record)
        self._runs.setdefault(identifier, record)
        return identifier

    def get(self, run_id: str) -> StrategyRunRecord | None:
        return self._runs.get(run_id)

    def list_for_scenario(self, scenario_id: str) -> tuple[StrategyRunRecord, ...]:
        return tuple(
            record
            for record in self._runs.values()
            if record.scenario_id == scenario_id
        )
