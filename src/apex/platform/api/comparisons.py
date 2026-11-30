"""Telemetry comparison endpoints (API-003)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, ConfigDict

from apex.platform.api.errors import ERROR_RESPONSES, ApiError, ErrorCode
from apex.platform.services.comparisons import ComparisonCreateRequest, ComparisonService
from apex.telemetry.comparison import ComparisonResult


class ComparisonResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comparison_id: str
    result: ComparisonResult


def create_comparison_router(service: ComparisonService | None) -> APIRouter:
    """Build comparison routes with an injectable application service."""
    router = APIRouter(prefix="/api/v1", tags=["telemetry"])

    @router.post(
        "/telemetry/comparisons",
        response_model=ComparisonResponse,
        status_code=status.HTTP_201_CREATED,
        responses=ERROR_RESPONSES,
    )
    def create_comparison(
        payload: ComparisonCreateRequest, request: Request, response: Response
    ) -> ComparisonResponse:
        comparisons = _service(request, service)
        identifier, result = comparisons.create(payload)
        response.headers["Location"] = f"/api/v1/telemetry/comparisons/{identifier}"
        return ComparisonResponse(comparison_id=identifier, result=result)

    @router.get(
        "/telemetry/comparisons/{comparison_id}",
        response_model=ComparisonResponse,
        responses=ERROR_RESPONSES,
    )
    def get_comparison(comparison_id: str, request: Request) -> ComparisonResponse:
        comparisons = _service(request, service)
        result = comparisons.get(comparison_id)
        if result is None:
            raise ApiError(
                ErrorCode.NOT_FOUND,
                "comparison not found",
                404,
                {"comparison_id": comparison_id},
            )
        return ComparisonResponse(comparison_id=comparison_id, result=result)

    return router


def _service(
    request: Request, fallback: ComparisonService | None
) -> ComparisonService:
    service = getattr(request.app.state, "comparison_service", fallback)
    if service is None:
        raise ApiError(
            ErrorCode.SOURCE_UNAVAILABLE,
            "telemetry comparisons are not configured for this application instance",
            503,
        )
    return service
