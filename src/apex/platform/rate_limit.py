"""In-memory rate limits and simulation quotas (OPS-003).

Limits are deterministic and process-local. They protect local/dev deployments
and provide typed 429 responses; distributed enforcement requires an external
store in a future deployment.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from threading import Lock

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from apex.platform.api.errors import ApiError, ErrorCode, ErrorEnvelope
from apex.platform.config import Settings
from apex.platform.logging import get_correlation_id


@dataclass
class SlidingWindowLimiter:
    limit: int
    window_seconds: int
    _events: dict[str, deque[float]] = field(default_factory=lambda: defaultdict(deque))
    _lock: Lock = field(default_factory=Lock, repr=False)

    def check(self, key: str, now: float | None = None) -> tuple[bool, int]:
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window_seconds
        with self._lock:
            bucket = self._events[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry_after = max(1, int(self.window_seconds - (ts - bucket[0]) + 0.999))
                return False, retry_after
            bucket.append(ts)
            return True, 0


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app: object,
        settings: Settings,
        limiter: SlidingWindowLimiter | None = None,
        sim_limiter: SlidingWindowLimiter | None = None,
    ) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self.settings = settings
        self.limiter = limiter or SlidingWindowLimiter(
            settings.rate_limit_requests_per_window, settings.rate_limit_window_seconds
        )
        self.sim_limiter = sim_limiter or SlidingWindowLimiter(
            settings.simulation_quota_per_window,
            settings.simulation_quota_window_seconds,
        )

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        try:
            if not self.settings.rate_limit_enabled:
                return await call_next(request)
            if request.url.path in {"/health/live", "/health/ready", "/openapi.json"}:
                return await call_next(request)

            client_host = request.client.host if request.client else "unknown"
            identity = request.headers.get("X-Correlation-ID") or client_host
            allowed, retry_after = self.limiter.check(f"req:{identity}")
            if not allowed:
                raise ApiError(
                    ErrorCode.RATE_LIMITED,
                    "rate limit exceeded",
                    429,
                    {"retry_after_seconds": retry_after},
                )

            is_strategy_post = (
                request.url.path.startswith("/api/v1/strategy/")
                and request.method == "POST"
            )
            if is_strategy_post:
                sim_key = f"sim:{identity}"
                allowed, retry_after = self.sim_limiter.check(sim_key)
                if not allowed:
                    raise ApiError(
                        ErrorCode.RATE_LIMITED,
                        "simulation quota exceeded",
                        429,
                        {
                            "retry_after_seconds": retry_after,
                            "quota": "strategy_simulation",
                        },
                    )

            return await call_next(request)
        except ApiError as exc:
            request_id = (
                get_correlation_id()
                or request.headers.get("X-Correlation-ID")
                or "unknown"
            )
            envelope = ErrorEnvelope(
                code=exc.code,
                message=exc.message,
                details=exc.details,
                request_id=request_id,
            )
            return JSONResponse(
                status_code=exc.status_code,
                content=envelope.model_dump(mode="json"),
            )
