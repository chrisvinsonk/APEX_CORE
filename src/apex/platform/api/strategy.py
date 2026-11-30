"""Versioned strategy simulator endpoints (STRAT-015)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from apex.platform.api.errors import ERROR_RESPONSES, ApiError, ErrorCode
from apex.platform.services.strategy import (
    StrategyApplicationService,
    StrategyBacktestCreateRequest,
    StrategyRunCreateRequest,
    StrategySearchRequest,
)
from apex.strategy_simulator.contracts import (
    BacktestReport,
    SearchResult,
    StrategyRunRecord,
    StrategyScenario,
)


def create_strategy_router(service: StrategyApplicationService | None) -> APIRouter:
    """Build strategy routes with an injectable application service."""
    router = APIRouter(prefix="/api/v1", tags=["strategy"])

    @router.post(
        "/strategy/scenarios",
        response_model=StrategyScenario,
        status_code=status.HTTP_201_CREATED,
        responses=ERROR_RESPONSES,
    )
    def create_scenario(
        payload: StrategyScenario, request: Request, response: Response
    ) -> StrategyScenario:
        identifier, scenario = _service(request, service).create_scenario(payload)
        response.headers["Location"] = f"/api/v1/strategy/scenarios/{identifier}"
        return scenario

    @router.get(
        "/strategy/scenarios/{scenario_id}",
        response_model=StrategyScenario,
        responses=ERROR_RESPONSES,
    )
    def get_scenario(scenario_id: str, request: Request) -> StrategyScenario:
        scenario = _service(request, service).get_scenario(scenario_id)
        if scenario is None:
            raise ApiError(
                ErrorCode.NOT_FOUND,
                "strategy scenario not found",
                404,
                {"scenario_id": scenario_id},
            )
        return scenario

    @router.post(
        "/strategy/runs",
        response_model=StrategyRunRecord,
        status_code=status.HTTP_201_CREATED,
        responses=ERROR_RESPONSES,
    )
    def create_run(
        payload: StrategyRunCreateRequest, request: Request, response: Response
    ) -> StrategyRunRecord:
        identifier, record = _service(request, service).create_run(payload)
        response.headers["Location"] = f"/api/v1/strategy/runs/{identifier}"
        return record

    @router.get(
        "/strategy/runs/{run_id}",
        response_model=StrategyRunRecord,
        responses=ERROR_RESPONSES,
    )
    def get_run(run_id: str, request: Request) -> StrategyRunRecord:
        record = _service(request, service).get_run(run_id)
        if record is None:
            raise ApiError(
                ErrorCode.NOT_FOUND,
                "strategy run not found",
                404,
                {"run_id": run_id},
            )
        return record

    @router.post(
        "/strategy/search",
        response_model=SearchResult,
        responses=ERROR_RESPONSES,
    )
    def search(payload: StrategySearchRequest, request: Request) -> SearchResult:
        return _service(request, service).search(payload.scenario_id)

    @router.post(
        "/strategy/backtests",
        response_model=BacktestReport,
        responses=ERROR_RESPONSES,
    )
    def backtest(payload: StrategyBacktestCreateRequest, request: Request) -> BacktestReport:
        return _service(request, service).backtest(payload)

    return router


def _service(
    request: Request, fallback: StrategyApplicationService | None
) -> StrategyApplicationService:
    service = getattr(request.app.state, "strategy_service", fallback)
    if service is None:
        raise ApiError(
            ErrorCode.SOURCE_UNAVAILABLE,
            "strategy simulator is not configured for this application instance",
            503,
        )
    return service
