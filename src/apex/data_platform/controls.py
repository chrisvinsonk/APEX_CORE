"""Provider cache, rate-limit and retry controls.

Controls wrap provider ports and are configured by the caller; no upstream rate
limit or credential is hard coded. Retries are limited to classified transient
failures, backoff is deterministic, and injected clocks/sleepers keep tests
fast and reproducible.
"""

from __future__ import annotations

import json
import logging
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from pydantic import Field

from apex.data_platform.ports import (
    CatalogFilters,
    FetchResult,
    ProviderEntityRef,
    ProviderName,
    ProviderPitStop,
    ProviderStint,
    ProviderTransientError,
    SessionCatalogPort,
    SessionDataPort,
    StrictModel,
    TimeRange,
)
from apex.platform.logging import get_correlation_id

LOG = logging.getLogger("apex.data_platform.controls")
T = TypeVar("T")


class RetryPolicy(StrictModel):
    """Bounded deterministic retry configuration for transient failures."""

    max_attempts: int = Field(default=1, ge=1, le=10)
    initial_backoff_s: float = Field(default=0.0, ge=0)
    multiplier: float = Field(default=1.0, ge=1)
    max_backoff_s: float = Field(default=60.0, ge=0)


class RateLimitPolicy(StrictModel):
    """Maximum calls in a rolling window; ``None`` disables the limiter."""

    max_calls: int = Field(ge=1)
    period_s: float = Field(gt=0)


class ProviderControlPolicy(StrictModel):
    """Local resource controls supplied by the operator, not provider limits."""

    cache_ttl_s: float = Field(default=0.0, ge=0)
    cache_max_entries: int = Field(default=1000, ge=1)
    retry: RetryPolicy = Field(default_factory=RetryPolicy)
    rate_limit: RateLimitPolicy | None = None

    def model_post_init(self, __context: object) -> None:
        if self.cache_ttl_s > 0 and self.cache_max_entries < 1:
            raise ValueError("cache_max_entries must be positive")


@dataclass(frozen=True)
class ControlResult(Generic[T]):
    """Outcome of a guarded provider call."""

    value: T
    cache_hit: bool
    attempts: int
    waited_s: float


class TTLCache(Generic[T]):
    """In-process LRU cache with an injected clock and no payload inspection."""

    def __init__(
        self,
        clock: Callable[[], float],
        ttl_s: float,
        max_entries: int,
    ) -> None:
        self._clock = clock
        self._ttl_s = ttl_s
        self._max_entries = max_entries
        self._entries: OrderedDict[str, _Entry[T]] = OrderedDict()

    def get(self, key: str) -> T | None:
        if self._ttl_s <= 0:
            return None
        entry = self._entries.get(key)
        if entry is None:
            return None
        if self._clock() - entry.stored_at > self._ttl_s:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return entry.value

    def put(self, key: str, value: T) -> None:
        if self._ttl_s <= 0:
            return
        self._entries[key] = _Entry(value=value, stored_at=self._clock())
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def __len__(self) -> int:
        return len(self._entries)


@dataclass(frozen=True)
class _Entry(Generic[T]):
    value: T
    stored_at: float


class RateLimiter:
    """Sliding-window limiter that waits via an injected sleep function."""

    def __init__(
        self,
        clock: Callable[[], float],
        sleep: Callable[[float], None],
        policy: RateLimitPolicy,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._policy = policy
        self._calls: deque[float] = deque()

    def acquire(self) -> float:
        now = self._clock()
        waited = 0.0
        while len(self._calls) >= self._policy.max_calls:
            remaining = self._policy.period_s - (now - self._calls[0])
            if remaining <= 0:
                self._calls.popleft()
                continue
            self._sleep(remaining)
            waited += remaining
            now = self._clock()
        self._calls.append(now)
        return waited


class ProviderGateway:
    """Apply cache, rate limiting and bounded retry around a provider call."""

    def __init__(
        self,
        provider: ProviderName,
        clock: Callable[[], float],
        sleep: Callable[[float], None],
        policy: ProviderControlPolicy | None = None,
    ) -> None:
        self._provider = provider
        self._clock = clock
        self._sleep = sleep
        self._policy = policy if policy is not None else ProviderControlPolicy()
        self._cache: TTLCache[Any] = TTLCache(
            clock, self._policy.cache_ttl_s, self._policy.cache_max_entries
        )
        self._limiter = (
            RateLimiter(clock, sleep, self._policy.rate_limit)
            if self._policy.rate_limit is not None
            else None
        )

    def call(self, operation: str, key: str, action: Callable[[], T]) -> ControlResult[T]:
        cache_key = f"{self._provider.value}:{operation}:{key}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            LOG.info(
                "provider_cache_hit provider=%s operation=%s correlation_id=%s",
                self._provider.value,
                operation,
                get_correlation_id(),
            )
            return ControlResult(value=cached, cache_hit=True, attempts=0, waited_s=0.0)

        waited = self._limiter.acquire() if self._limiter is not None else 0.0
        attempts = 0
        while True:
            attempts += 1
            try:
                value = action()
                break
            except ProviderTransientError as exc:
                if attempts >= self._policy.retry.max_attempts:
                    LOG.warning(
                        "provider_retry_exhausted provider=%s operation=%s attempts=%d "
                        "error=%s correlation_id=%s",
                        self._provider.value,
                        operation,
                        attempts,
                        type(exc).__name__,
                        get_correlation_id(),
                    )
                    raise
                delay = _backoff(self._policy.retry, attempts)
                LOG.warning(
                    "provider_retry_scheduled provider=%s operation=%s attempt=%d "
                    "delay_s=%s error=%s correlation_id=%s",
                    self._provider.value,
                    operation,
                    attempts,
                    delay,
                    type(exc).__name__,
                    get_correlation_id(),
                )
                self._sleep(delay)
        self._cache.put(cache_key, value)
        LOG.info(
            "provider_call_completed provider=%s operation=%s attempts=%d waited_s=%s "
            "correlation_id=%s",
            self._provider.value,
            operation,
            attempts,
            waited,
            get_correlation_id(),
        )
        return ControlResult(
            value=value, cache_hit=False, attempts=attempts, waited_s=waited
        )


class GuardedSessionCatalog:
    """Cache/retry/rate-limit wrapper for any `SessionCatalogPort`."""

    def __init__(self, inner: SessionCatalogPort, gateway: ProviderGateway) -> None:
        self._inner = inner
        self._gateway = gateway

    def list_meetings(self, filters: CatalogFilters) -> FetchResult[Any]:
        return self._gateway.call(
            "list_meetings", _stable_key(filters), lambda: self._inner.list_meetings(filters)
        ).value

    def list_sessions(self, meeting: ProviderEntityRef) -> FetchResult[Any]:
        return self._gateway.call(
            "list_sessions", _stable_key(meeting), lambda: self._inner.list_sessions(meeting)
        ).value

    def list_drivers(self, session: ProviderEntityRef) -> FetchResult[Any]:
        return self._gateway.call(
            "list_drivers", _stable_key(session), lambda: self._inner.list_drivers(session)
        ).value


class GuardedSessionData:
    """Cache/retry/rate-limit wrapper for any `SessionDataPort`."""

    def __init__(self, inner: SessionDataPort, gateway: ProviderGateway) -> None:
        self._inner = inner
        self._gateway = gateway

    def fetch_laps(
        self, session: ProviderEntityRef, filters: CatalogFilters
    ) -> FetchResult[Any]:
        return self._gateway.call(
            "fetch_laps",
            _stable_key(session, filters),
            lambda: self._inner.fetch_laps(session, filters),
        ).value

    def fetch_telemetry(
        self, session: ProviderEntityRef, driver: ProviderEntityRef, window: TimeRange
    ) -> FetchResult[Any]:
        return self._gateway.call(
            "fetch_telemetry",
            _stable_key(session, driver, window),
            lambda: self._inner.fetch_telemetry(session, driver, window),
        ).value

    def fetch_weather(self, session: ProviderEntityRef) -> FetchResult[Any]:
        return self._gateway.call(
            "fetch_weather",
            _stable_key(session),
            lambda: self._inner.fetch_weather(session),
        ).value

    def fetch_race_control(self, session: ProviderEntityRef) -> FetchResult[Any]:
        return self._gateway.call(
            "fetch_race_control",
            _stable_key(session),
            lambda: self._inner.fetch_race_control(session),
        ).value

    def fetch_pit_and_stints(
        self, session: ProviderEntityRef
    ) -> tuple[FetchResult[ProviderPitStop], FetchResult[ProviderStint]]:
        return self._gateway.call(
            "fetch_pit_and_stints",
            _stable_key(session),
            lambda: self._inner.fetch_pit_and_stints(session),
        ).value


def _backoff(policy: RetryPolicy, attempt: int) -> float:
    return min(
        policy.initial_backoff_s * policy.multiplier ** (attempt - 1),
        policy.max_backoff_s,
    )


def _stable_key(*parts: object) -> str:
    return json.dumps(
        [
            part.model_dump(mode="json") if hasattr(part, "model_dump") else part
            for part in parts
        ],
        sort_keys=True,
        separators=(",", ":"),
    )


__all__ = [
    "ControlResult",
    "GuardedSessionCatalog",
    "GuardedSessionData",
    "ProviderControlPolicy",
    "ProviderGateway",
    "RateLimitPolicy",
    "RetryPolicy",
    "TTLCache",
]
