"""Contract tests for provider cache and rate-limit controls (DATA-011)."""

import logging
from collections.abc import Callable

import pytest
from pydantic import ValidationError

from apex.data_platform.controls import (
    GuardedSessionCatalog,
    GuardedSessionData,
    ProviderControlPolicy,
    ProviderGateway,
    RateLimitPolicy,
    RetryPolicy,
)
from apex.data_platform.ports import (
    CatalogFilters,
    FetchResult,
    ProviderDriver,
    ProviderEntityRef,
    ProviderLap,
    ProviderMeeting,
    ProviderName,
    ProviderPermanentError,
    ProviderPitStop,
    ProviderRaceControlEvent,
    ProviderSession,
    ProviderStint,
    ProviderTelemetrySample,
    ProviderTransientError,
    ProviderWeatherSample,
    SessionCatalogPort,
    SessionDataPort,
    TimeRange,
)

SESSION = ProviderEntityRef(provider=ProviderName.FASTF1, key="session-1")
DRIVER = ProviderEntityRef(provider=ProviderName.FASTF1, key="44")


def _clock_and_sleep() -> tuple[Callable[[], float], Callable[[float], None], list[float]]:
    now = [0.0]
    sleeps: list[float] = []

    def clock() -> float:
        return now[0]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    return clock, sleep, sleeps


def _gateway(
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    policy: ProviderControlPolicy | None = None,
) -> ProviderGateway:
    return ProviderGateway(ProviderName.FASTF1, clock, sleep, policy)


def test_successful_call_is_cached_by_operation_and_key() -> None:
    clock, sleep, _ = _clock_and_sleep()
    gateway = _gateway(
        clock, sleep, ProviderControlPolicy(cache_ttl_s=60, cache_max_entries=10)
    )
    calls = 0

    def action() -> str:
        nonlocal calls
        calls += 1
        return "ok"

    first = gateway.call("lookup", "key-1", action)
    second = gateway.call("lookup", "key-1", action)

    assert first.cache_hit is False
    assert first.attempts == 1
    assert second.cache_hit is True
    assert second.attempts == 0
    assert second.value == "ok"
    assert calls == 1


def test_cache_ttl_expires_with_injected_clock() -> None:
    now = [0.0]
    sleeps: list[float] = []
    gateway = _gateway(
        lambda: now[0],
        lambda seconds: sleeps.append(seconds),
        ProviderControlPolicy(cache_ttl_s=1),
    )
    calls = 0

    def action() -> int:
        nonlocal calls
        calls += 1
        return calls

    assert gateway.call("lookup", "key", action).value == 1
    now[0] = 2.0
    assert gateway.call("lookup", "key", action).value == 2
    assert calls == 2


def test_zero_ttl_disables_caching() -> None:
    clock, sleep, _ = _clock_and_sleep()
    gateway = _gateway(clock, sleep)
    calls = 0

    def action() -> int:
        nonlocal calls
        calls += 1
        return calls

    assert gateway.call("lookup", "key", action).value == 1
    assert gateway.call("lookup", "key", action).value == 2


def test_rate_limiter_waits_for_rolling_window() -> None:
    clock, sleep, sleeps = _clock_and_sleep()
    gateway = _gateway(
        clock,
        sleep,
        ProviderControlPolicy(rate_limit=RateLimitPolicy(max_calls=1, period_s=2)),
    )

    first = gateway.call("lookup", "first", lambda: "a")
    second = gateway.call("lookup", "second", lambda: "b")

    assert first.waited_s == 0
    assert second.waited_s == 2.0
    assert sleeps == [2.0]
    assert clock() == 2.0


def test_transient_failures_retry_with_deterministic_backoff() -> None:
    clock, sleep, sleeps = _clock_and_sleep()
    gateway = _gateway(
        clock,
        sleep,
        ProviderControlPolicy(
            retry=RetryPolicy(
                max_attempts=3,
                initial_backoff_s=0.5,
                multiplier=2,
                max_backoff_s=10,
            )
        ),
    )
    attempts = 0

    def action() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ProviderTransientError("temporary")
        return "recovered"

    result = gateway.call("lookup", "key", action)

    assert result.value == "recovered"
    assert result.attempts == 3
    assert sleeps == [0.5, 1.0]


def test_permanent_failure_is_not_retried() -> None:
    clock, sleep, sleeps = _clock_and_sleep()
    gateway = _gateway(
        clock,
        sleep,
        ProviderControlPolicy(retry=RetryPolicy(max_attempts=3)),
    )
    attempts = 0

    def action() -> str:
        nonlocal attempts
        attempts += 1
        raise ProviderPermanentError("bad request")

    with pytest.raises(ProviderPermanentError):
        gateway.call("lookup", "key", action)

    assert attempts == 1
    assert sleeps == []


def test_transient_exhaustion_raises_after_bounded_attempts() -> None:
    clock, sleep, sleeps = _clock_and_sleep()
    gateway = _gateway(
        clock,
        sleep,
        ProviderControlPolicy(
            retry=RetryPolicy(max_attempts=2, initial_backoff_s=0.5)
        ),
    )

    def action() -> str:
        raise ProviderTransientError("still down")

    with pytest.raises(ProviderTransientError):
        gateway.call("lookup", "key", action)

    assert sleeps == [0.5]


class CountingCatalog:
    def __init__(self) -> None:
        self.calls = 0

    def list_meetings(self, filters: CatalogFilters) -> FetchResult[ProviderMeeting]:
        self.calls += 1
        return FetchResult()

    def list_sessions(self, meeting: ProviderEntityRef) -> FetchResult[ProviderSession]:
        self.calls += 1
        return FetchResult()

    def list_drivers(self, session: ProviderEntityRef) -> FetchResult[ProviderDriver]:
        self.calls += 1
        return FetchResult()


class CountingData:
    def __init__(self) -> None:
        self.calls = 0

    def fetch_laps(
        self, session: ProviderEntityRef, filters: CatalogFilters
    ) -> FetchResult[ProviderLap]:
        self.calls += 1
        return FetchResult()

    def fetch_telemetry(
        self, session: ProviderEntityRef, driver: ProviderEntityRef, window: TimeRange
    ) -> FetchResult[ProviderTelemetrySample]:
        self.calls += 1
        return FetchResult()

    def fetch_weather(self, session: ProviderEntityRef) -> FetchResult[ProviderWeatherSample]:
        self.calls += 1
        return FetchResult()

    def fetch_race_control(
        self, session: ProviderEntityRef
    ) -> FetchResult[ProviderRaceControlEvent]:
        self.calls += 1
        return FetchResult()

    def fetch_pit_and_stints(
        self, session: ProviderEntityRef
    ) -> tuple[FetchResult[ProviderPitStop], FetchResult[ProviderStint]]:
        self.calls += 1
        return FetchResult(), FetchResult()


def test_guarded_catalog_satisfies_port_and_caches_distinct_filters() -> None:
    clock, sleep, _ = _clock_and_sleep()
    inner = CountingCatalog()
    guarded = GuardedSessionCatalog(
        inner, _gateway(clock, sleep, ProviderControlPolicy(cache_ttl_s=60))
    )

    assert isinstance(guarded, SessionCatalogPort)

    guarded.list_meetings(CatalogFilters(season_year=2026))
    guarded.list_meetings(CatalogFilters(season_year=2026))
    assert inner.calls == 1

    guarded.list_meetings(CatalogFilters(season_year=2025))
    assert inner.calls == 2


def test_guarded_data_satisfies_port_and_caches_repeated_fetch() -> None:
    clock, sleep, _ = _clock_and_sleep()
    inner = CountingData()
    guarded = GuardedSessionData(
        inner, _gateway(clock, sleep, ProviderControlPolicy(cache_ttl_s=60))
    )

    assert isinstance(guarded, SessionDataPort)

    guarded.fetch_weather(SESSION)
    guarded.fetch_weather(SESSION)
    assert inner.calls == 1

    guarded.fetch_laps(SESSION, CatalogFilters())
    assert inner.calls == 2


def test_control_policies_reject_invalid_configuration() -> None:
    with pytest.raises(ValidationError):
        RetryPolicy(max_attempts=0)

    with pytest.raises(ValidationError):
        RateLimitPolicy(max_calls=0)

    with pytest.raises(ValidationError):
        ProviderControlPolicy(cache_ttl_s=10, cache_max_entries=0)


def test_logs_do_not_include_payload_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock, sleep, _ = _clock_and_sleep()
    gateway = _gateway(clock, sleep)
    marker = "SENSITIVE_PAYLOAD_MARKER"
    caplog.set_level(logging.INFO, logger="apex.data_platform.controls")

    gateway.call("lookup", "key", lambda: FetchResult(warnings=(marker,)))

    assert not any(marker in record.getMessage() for record in caplog.records)
