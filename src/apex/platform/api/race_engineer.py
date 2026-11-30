"""Evidence-grounded race engineer endpoint (AGENT-001–AGENT-005)."""

from __future__ import annotations

from fastapi import APIRouter, Request, status

from apex.platform.api.errors import ERROR_RESPONSES, ApiError, ErrorCode
from apex.platform.logging import get_correlation_id
from apex.platform.services.race_engineer import (
    ExplanationRequest,
    RaceEngineerApplicationService,
)
from apex.race_engineer.contracts import AgentResponse


def create_race_engineer_router(
    service: RaceEngineerApplicationService | None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["race-engineer"])

    @router.post(
        "/race-engineer/explanations",
        response_model=AgentResponse,
        status_code=status.HTTP_200_OK,
        responses=ERROR_RESPONSES,
    )
    def explain(payload: ExplanationRequest, request: Request) -> AgentResponse:
        engineer = _service(request, service)
        return engineer.explain(
            payload, correlation_id=get_correlation_id() or request.headers.get("X-Correlation-ID")
        )

    return router


def _service(
    request: Request, fallback: RaceEngineerApplicationService | None
) -> RaceEngineerApplicationService:
    service = getattr(request.app.state, "race_engineer_service", fallback)
    if service is None:
        raise ApiError(
            ErrorCode.MODEL_UNAVAILABLE,
            "race engineer is not configured for this application instance",
            503,
        )
    return service
