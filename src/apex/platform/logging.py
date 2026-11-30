"""Structured logging and correlation-ID propagation."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from apex.platform.config import Settings, get_settings

CORRELATION_ID_HEADER = "X-Correlation-ID"
_CORRELATION_ID: ContextVar[str | None] = ContextVar("apex_correlation_id", default=None)
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def get_correlation_id() -> str | None:
    """Return the correlation ID bound to the current context, if any."""
    return _CORRELATION_ID.get()


def sanitize_correlation_id(value: str | None) -> str:
    """Accept a bounded, safe caller-supplied ID or generate a new one."""
    if value is not None and _SAFE_ID.fullmatch(value):
        return value
    return uuid4().hex


@contextmanager
def bind_correlation_id(value: str) -> Iterator[None]:
    """Bind a correlation ID for background work and restore the prior value."""
    token = _CORRELATION_ID.set(sanitize_correlation_id(value))
    try:
        yield
    finally:
        _CORRELATION_ID.reset(token)


class JsonFormatter(logging.Formatter):
    """Render log records as single-line JSON with UTC timestamps."""

    EXTRA_FIELDS = ("correlation_id", "http_method", "http_path", "status_code", "duration_ms")

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", None),
        }
        for field in self.EXTRA_FIELDS:
            if field != "correlation_id" and hasattr(record, field):
                payload[field] = getattr(record, field)
        return json.dumps(payload, separators=(",", ":"))


def configure_logging(settings: Settings | None = None) -> None:
    """Install the process-wide JSON log handler using validated settings."""
    effective = settings if settings is not None else get_settings()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(
        level=effective.log_level.value,
        handlers=[handler],
        force=True,
    )


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """Attach a sanitized correlation ID to each request and its logs."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        correlation_id = sanitize_correlation_id(request.headers.get(CORRELATION_ID_HEADER))
        token = _CORRELATION_ID.set(correlation_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            response.headers[CORRELATION_ID_HEADER] = correlation_id
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            logging.getLogger("apex.http").debug(
                "http_request_completed",
                extra={
                    "correlation_id": correlation_id,
                    "http_method": request.method,
                    "http_path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": duration_ms,
                },
            )
            return response
        finally:
            _CORRELATION_ID.reset(token)
