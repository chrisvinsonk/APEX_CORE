"""Stage 4-5 strategy API contract and dependency tests."""

from __future__ import annotations

from fastapi.testclient import TestClient
from tests.strategy_support import (
    CUTOFF_AT,
    CUTOFF_LAP,
    OBSERVED_REMAINING_S,
    build_strategy_repository,
    strategy_scenario,
)

from apex.platform.app import create_app
from apex.platform.dependencies import ApiDependencies
from apex.strategy_simulator.contracts import StrategyScenario


def _client() -> TestClient:
    return TestClient(create_app(ApiDependencies(repository=build_strategy_repository())))


def _create_scenario(client: TestClient) -> StrategyScenario:
    response = client.post(
        "/api/v1/strategy/scenarios",
        json=strategy_scenario().model_dump(mode="json"),
    )
    assert response.status_code == 201
    return StrategyScenario.model_validate(response.json())


def test_strategy_scenario_create_get_and_invalid_payload() -> None:
    client = _client()
    created = client.post(
        "/api/v1/strategy/scenarios",
        json=strategy_scenario().model_dump(mode="json"),
    )
    assert created.status_code == 201
    scenario_id = created.json()["scenario_id"]

    fetched = client.get(f"/api/v1/strategy/scenarios/{scenario_id}")
    assert fetched.status_code == 200
    assert fetched.json()["scenario_id"] == scenario_id

    invalid_payload = strategy_scenario().model_dump(mode="json")
    invalid_payload["starting_position"] = 99
    invalid = client.post("/api/v1/strategy/scenarios", json=invalid_payload)
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "VALIDATION_ERROR"


def test_strategy_run_persists_deterministic_and_monte_carlo_results() -> None:
    client = _client()
    scenario = _create_scenario(client)

    deterministic = client.post(
        "/api/v1/strategy/runs",
        json={"scenario_id": scenario.scenario_id, "mode": "deterministic"},
    )
    assert deterministic.status_code == 201
    deterministic_payload = deterministic.json()
    assert deterministic_payload["deterministic_result"]["invariants_passed"] is True
    run_id = deterministic_payload["run_id"]

    got = client.get(f"/api/v1/strategy/runs/{run_id}")
    assert got.status_code == 200
    assert got.json() == deterministic_payload

    monte_carlo = client.post(
        "/api/v1/strategy/runs",
        json={"scenario_id": scenario.scenario_id, "mode": "monte_carlo"},
    )
    assert monte_carlo.status_code == 201
    assert monte_carlo.json()["monte_carlo_result"]["trials"] == scenario.simulation_count


def test_strategy_search_and_backtest_endpoints() -> None:
    client = _client()
    scenario = _create_scenario(client)

    search = client.post("/api/v1/strategy/search", json={"scenario_id": scenario.scenario_id})
    assert search.status_code == 200
    payload = search.json()
    assert payload["candidates_evaluated"] >= 1
    assert payload["scores"][0]["rank"] == 1

    backtest = client.post(
        "/api/v1/strategy/backtests",
        json={
            "scenario_id": scenario.scenario_id,
            "cutoff_lap": CUTOFF_LAP,
            "cutoff_at": CUTOFF_AT.isoformat().replace("+00:00", "Z"),
            "observed_remaining_s": OBSERVED_REMAINING_S,
        },
    )
    assert backtest.status_code == 200
    assert backtest.json()["leakage_passed"] is True
    assert backtest.json()["selected_prediction"] is not None


def test_strategy_endpoints_return_typed_not_found() -> None:
    client = _client()

    missing_scenario = client.get("/api/v1/strategy/scenarios/missing")
    missing_run = client.get("/api/v1/strategy/runs/missing")
    missing_create = client.post(
        "/api/v1/strategy/runs",
        json={"scenario_id": "missing", "mode": "deterministic"},
    )

    for response in (missing_scenario, missing_run, missing_create):
        assert response.status_code == 404
        assert response.json()["code"] == "NOT_FOUND"
        assert set(response.json()) == {"code", "message", "details", "request_id"}
