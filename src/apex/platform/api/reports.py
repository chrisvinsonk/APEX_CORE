"""Report export endpoints (INTEG-003)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from apex.platform.api.errors import ERROR_RESPONSES, ApiError, ErrorCode
from apex.platform.services.comparisons import ComparisonService
from apex.platform.services.race_engineer import RaceEngineerApplicationService
from apex.platform.services.strategy import StrategyApplicationService


class ReportExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comparison_id: str | None = None
    strategy_run_id: str | None = None
    include_assumptions: bool = True


class ReportExport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_id: str
    generated_at: datetime
    schema_version: str = "1.0.0"
    provenance: dict[str, Any]
    assumptions: list[str]
    comparison: dict[str, Any] | None = None
    strategy_run: dict[str, Any] | None = None


def create_report_router(
    comparisons: ComparisonService | None,
    race_engineer: RaceEngineerApplicationService | None,
    strategy: StrategyApplicationService | None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["reports"])

    @router.post("/reports/export", response_model=ReportExport, responses=ERROR_RESPONSES)
    def export_report(payload: ReportExportRequest, request: Request) -> ReportExport:
        comp_service = comparisons or getattr(request.app.state, "comparison_service", None)
        strat_service = strategy or getattr(request.app.state, "strategy_service", None)
        if comp_service is None or strat_service is None:
            raise ApiError(
                ErrorCode.INTERNAL_ERROR, "report dependencies unavailable", 500, {}
            )
        if not payload.comparison_id and not payload.strategy_run_id:
            raise ApiError(
                ErrorCode.VALIDATION_ERROR,
                "comparison_id or strategy_run_id is required",
                422,
                {},
            )

        comparison_payload = None
        assumptions: list[str] = []
        if payload.comparison_id:
            result = comp_service.get(payload.comparison_id)
            if result is None:
                raise ApiError(ErrorCode.NOT_FOUND, "comparison not found", 404, {})
            comparison_payload = result.model_dump(mode="json")
            assumptions.extend(
                [
                    "Telemetry comparison is deterministic and computed from supplied samples.",
                    "Delta convention is comparison - reference.",
                    "Missing/invalid samples are masked; no extrapolation is fabricated.",
                ]
            )

        strategy_payload = None
        if payload.strategy_run_id:
            run = strat_service.get_run(payload.strategy_run_id)
            if run is None:
                raise ApiError(ErrorCode.NOT_FOUND, "strategy run not found", 404, {})
            strategy_payload = run.model_dump(mode="json")
            assumptions.extend(
                [
                    "Strategy outputs are simulated/counterfactual where labeled; "
                    "observed data is not altered.",
                    "Monte Carlo results are seeded and distributional; "
                    "no point estimate is claimed as certainty.",
                    "Model versions and seeds in payload identify reproducibility context.",
                ]
            )

        generated_at = datetime.now(UTC)
        seed = (payload.comparison_id, payload.strategy_run_id, generated_at.isoformat())
        report_id = f"rpt-{abs(hash(seed)) % 10**12:012d}"
        provenance = {
            "generated_by": "apex-platform",
            "correlation_id": request.headers.get("X-Correlation-ID"),
            "inputs": {
                "comparison_id": payload.comparison_id,
                "strategy_run_id": payload.strategy_run_id,
            },
        }
        return ReportExport(
            report_id=report_id,
            generated_at=generated_at,
            provenance=provenance,
            assumptions=assumptions if payload.include_assumptions else [],
            comparison=comparison_payload,
            strategy_run=strategy_payload,
        )

    return router
