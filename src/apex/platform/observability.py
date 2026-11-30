"""Lightweight in-process metrics and trace instrumentation (OPS-001).

Metrics are deterministic counters/histograms kept in memory for local
development and tests. Tracing is represented as structured span records with
correlation IDs; no external exporter is required by default. No secrets,
credentials, raw payloads or high-cardinality user identifiers are recorded.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Lock
from typing import Any

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from apex.platform.logging import get_correlation_id


@dataclass(frozen=True, slots=True)
class SpanRecord:
    name: str
    correlation_id: str | None
    duration_ms: float
    status: str
    attributes: dict[str, str]


@dataclass(slots=True)
class MetricsSnapshot:
    counters: dict[str, int]
    durations_ms: dict[str, list[float]]


@dataclass
class MetricsRegistry:
    """Thread-safe in-memory metrics for API and domain boundaries."""

    _lock: Lock = field(default_factory=Lock, repr=False)
    counters: Counter[str] = field(default_factory=Counter)
    durations_ms: dict[str, list[float]] = field(
        default_factory=lambda: defaultdict(list)
    )
    spans: list[SpanRecord] = field(default_factory=list)

    def increment(self, name: str, value: int = 1, **labels: str) -> None:
        key = _metric_key(name, labels)
        with self._lock:
            self.counters[key] += value

    def observe(self, name: str, duration_ms: float, **labels: str) -> None:
        key = _metric_key(name, labels)
        with self._lock:
            self.durations_ms[key].append(duration_ms)

    def record_span(self, span: SpanRecord) -> None:
        with self._lock:
            self.spans.append(span)

    def snapshot(self) -> MetricsSnapshot:
        with self._lock:
            return MetricsSnapshot(
                counters=dict(self.counters),
                durations_ms={k: list(v) for k, v in self.durations_ms.items()},
            )

    def reset(self) -> None:
        with self._lock:
            self.counters.clear()
            self.durations_ms.clear()
            self.spans.clear()


def _metric_key(name: str, labels: dict[str, str]) -> str:
    if not labels:
        return name
    rendered = ",".join(f"{k}={labels[k]}" for k in sorted(labels))
    return f"{name}|{rendered}"


@contextmanager
def trace_span(
    registry: MetricsRegistry,
    name: str,
    **attributes: str,
) -> Iterator[None]:
    started = time.perf_counter()
    status = "ok"
    try:
        yield
    except Exception:
        status = "error"
        raise
    finally:
        duration_ms = round((time.perf_counter() - started) * 1000, 3)
        registry.observe(f"{name}.duration_ms", duration_ms)
        registry.increment(f"{name}.count", status=status)
        registry.record_span(
            SpanRecord(
                name=name,
                correlation_id=get_correlation_id(),
                duration_ms=duration_ms,
                status=status,
                attributes=dict(attributes),
            )
        )


class MetricsMiddleware(BaseHTTPMiddleware):
    """Record request count, latency and status class per route template."""

    def __init__(self, app: Any, registry: MetricsRegistry) -> None:
        super().__init__(app)
        self.registry = registry

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 3)
            route = request.scope.get("route")
            path_template = getattr(route, "path", request.url.path)
            method = request.method
            status_class = f"{status_code // 100}xx"
            self.registry.increment(
                "http.requests",
                method=method,
                path=path_template,
                status=status_class,
            )
            self.registry.observe(
                "http.request.duration_ms",
                duration_ms,
                method=method,
                path=path_template,
            )
            self.registry.record_span(
                SpanRecord(
                    name="http.request",
                    correlation_id=get_correlation_id(),
                    duration_ms=duration_ms,
                    status="ok" if status_code < 500 else "error",
                    attributes={
                        "method": method,
                        "path": path_template,
                        "status_code": str(status_code),
                    },
                )
            )


def metrics_payload(registry: MetricsRegistry) -> dict[str, object]:
    snapshot = registry.snapshot()
    durations: dict[str, dict[str, float]] = {}
    for key, values in snapshot.durations_ms.items():
        if not values:
            continue
        ordered = sorted(values)
        durations[key] = {
            "count": float(len(ordered)),
            "min_ms": ordered[0],
            "max_ms": ordered[-1],
            "avg_ms": round(sum(ordered) / len(ordered), 3),
        }
    return {
        "counters": snapshot.counters,
        "durations": durations,
    }
