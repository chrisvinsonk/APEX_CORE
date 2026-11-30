"""Stable, sanitized API error envelope.

The envelope is ``{code, message, details, request_id}`` for every failure.
Validation details contain field paths and error types only — never submitted
values, payload bodies or credentials. Unexpected exceptions are logged by type
with the active correlation ID and returned as a generic internal error.
"""

from __future__ import annotations

import logging
from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException as StarletteHTTPException

from apex.platform.logging import get_correlation_id

LOG = logging.getLogger("apex.platform.api.errors")


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_FOUND = "NOT_FOUND"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    RATE_LIMITED = "RATE_LIMITED"
    DATA_INSUFFICIENT = "DATA_INSUFFICIENT"
    SCHEMA_MISMATCH = "SCHEMA_MISMATCH"
    SIMULATION_FAILED = "SIMULATION_FAILED"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ErrorEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: ErrorCode
    message: str
    details: dict[str, Any] = {}
    request_id: str


ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorEnvelope, "description": "Stable error envelope"},
    404: {"model": ErrorEnvelope, "description": "Resource not found"},
    422: {"model": ErrorEnvelope, "description": "Request validation failed"},
    500: {"model": ErrorEnvelope, "description": "Sanitized internal error"},
}


class ApiError(Exception):
    """An expected failure with a stable public code and status."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details if details is not None else {}


def _request_id(request: Request) -> str:
    return get_correlation_id() or request.headers.get("X-Correlation-ID") or "unknown"


def _response(
    request: Request, code: ErrorCode, message: str, status_code: int, details: dict[str, Any]
) -> JSONResponse:
    envelope = ErrorEnvelope(
        code=code, message=message, details=details, request_id=_request_id(request)
    )
    return JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(mode="json"),
    )


def install_error_handlers(app: FastAPI) -> None:
    """Attach sanitized handlers to one isolated application instance."""

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
        return _response(request, exc.code, exc.message, exc.status_code, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "loc": [str(part) for part in error.get("loc", ())],
                "msg": str(error.get("msg", "")),
                "type": str(error.get("type", "")),
            }
            for error in exc.errors()
        ]
        return _response(
            request,
            ErrorCode.VALIDATION_ERROR,
            "request validation failed",
            422,
            {"errors": errors},
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        not_found = exc.status_code == 404
        code = ErrorCode.NOT_FOUND if not_found else ErrorCode.VALIDATION_ERROR
        message = "requested resource was not found" if not_found else "invalid request"
        return _response(request, code, message, exc.status_code, {})

    @app.exception_handler(Exception)
    async def internal_error_handler(request: Request, exc: Exception) -> JSONResponse:
        LOG.error(
            "unhandled_api_error request_id=%s error=%s",
            _request_id(request),
            type(exc).__name__,
        )
        return _response(
            request,
            ErrorCode.INTERNAL_ERROR,
            "internal server error",
            500,
            {},
        )
