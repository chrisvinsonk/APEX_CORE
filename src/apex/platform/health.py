"""Liveness and readiness endpoints for the APEX API."""

from __future__ import annotations

import socket
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal, cast
from urllib.parse import SplitResult, urlsplit
from urllib.request import urlopen

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from apex import __version__
from apex.platform.config import APP_NAME, Settings

Probe = Callable[[Settings], list["DependencyCheck"]]
HTTP_SCHEMES = frozenset({"http", "https"})


class DependencyStatus(StrEnum):
    UP = "up"
    DOWN = "down"


class ReadinessStatus(StrEnum):
    READY = "ready"
    DEGRADED = "degraded"


class DependencyCheck(BaseModel):
    name: str
    status: DependencyStatus
    detail: str | None = None


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str
    version: str
    timestamp: datetime


class ReadinessResponse(BaseModel):
    status: ReadinessStatus
    service: str
    version: str
    checked_at: datetime
    dependencies: list[DependencyCheck]


def _probe_netloc(parts: SplitResult, default_port: int) -> str:
    """Return a credential-free ``host:port`` description for a probe target."""
    host = parts.hostname or "localhost"
    try:
        port = parts.port or default_port
    except ValueError:
        port = default_port
    return f"{host}:{port}"


def _tcp_check(name: str, url: str, default_port: int, timeout: float) -> DependencyCheck:
    endpoint = _probe_netloc(urlsplit(url), default_port)
    host, _, port_text = endpoint.rpartition(":")
    try:
        with socket.create_connection((host, int(port_text)), timeout=timeout):
            return DependencyCheck(name=name, status=DependencyStatus.UP, detail=endpoint)
    except (OSError, ValueError) as exc:
        return DependencyCheck(
            name=name,
            status=DependencyStatus.DOWN,
            detail=f"{endpoint} unreachable ({type(exc).__name__})",
        )


def _http_check(name: str, url: str, path: str, timeout: float) -> DependencyCheck:
    parts = urlsplit(url)
    endpoint = _probe_netloc(parts, 80 if parts.scheme == "http" else 443)
    if parts.scheme not in HTTP_SCHEMES:
        return DependencyCheck(
            name=name,
            status=DependencyStatus.DOWN,
            detail=f"unsupported scheme ({parts.scheme})",
        )
    target = f"{parts.scheme}://{endpoint}{path}"
    try:
        with urlopen(target, timeout=timeout) as response:  # noqa: S310 - scheme validated above
            code = int(response.status)
        status = DependencyStatus.UP if code < 400 else DependencyStatus.DOWN
        return DependencyCheck(name=name, status=status, detail=f"HTTP {code}")
    except OSError as exc:
        return DependencyCheck(
            name=name,
            status=DependencyStatus.DOWN,
            detail=f"{endpoint} unreachable ({type(exc).__name__})",
        )


def default_probe(settings: Settings) -> list[DependencyCheck]:
    """Probe the development dependencies declared in validated settings."""
    timeout = settings.health_check_timeout_seconds
    return [
        _tcp_check("postgres", settings.database_url, 5432, timeout),
        _tcp_check("redis", settings.redis_url, 6379, timeout),
        _http_check("qdrant", settings.qdrant_url, "/readyz", timeout),
    ]


def create_health_router(probe: Probe = default_probe) -> APIRouter:
    """Build the health router with an injectable dependency probe.

    Liveness is dependency-free so a failing backend dependency never causes a
    container restart loop. Readiness probes declared dependencies and returns
    503 with a ``degraded`` status until every check reports ``up``. Timeouts
    come from validated settings, and probe details never include URLs with
    embedded credentials.
    """
    router = APIRouter(prefix="/health", tags=["health"])

    @router.get("/live", response_model=LivenessResponse)
    def liveness() -> LivenessResponse:
        return LivenessResponse(
            service=APP_NAME,
            version=__version__,
            timestamp=datetime.now(UTC),
        )

    @router.get("/ready", response_model=ReadinessResponse)
    def readiness(request: Request, response: Response) -> ReadinessResponse:
        settings = cast(Settings, request.app.state.settings)
        checks = probe(settings)
        status = (
            ReadinessStatus.READY
            if all(check.status is DependencyStatus.UP for check in checks)
            else ReadinessStatus.DEGRADED
        )
        if status is ReadinessStatus.DEGRADED:
            response.status_code = 503
        return ReadinessResponse(
            status=status,
            service=APP_NAME,
            version=__version__,
            checked_at=datetime.now(UTC),
            dependencies=checks,
        )

    return router
