"""FastF1 catalog and session data adapters.

The adapters depend on narrow client protocols, not on a provider SDK import at
module load time. Optional SDK-backed clients are constructed lazily and fail
with an actionable error when FastF1 is not installed. All live access is
operator-triggered; the test suite uses fake clients and committed fixtures.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol, TypeVar, runtime_checkable

from pydantic import ValidationError

from apex.data_platform.ports import (
    CatalogFilters,
    FetchResult,
    ProviderDriver,
    ProviderEntityRef,
    ProviderError,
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
    ProviderValidationError,
    ProviderWeatherSample,
    SourceRef,
    TimeRange,
    source_ref,
)
from apex.platform.logging import get_correlation_id

Row = Mapping[str, object]
T = TypeVar("T")
LOG = logging.getLogger("apex.data_platform.fastf1")


@runtime_checkable
class FastF1Client(Protocol):
    """Normalized FastF1 client boundary; SDK details stay behind this port."""

    def get_events(self, year: int) -> Sequence[Row]:
        ...

    def get_sessions(self, year: int, event_slug: str) -> Sequence[Row]:
        ...

    def get_drivers(self, year: int, event_slug: str, session_slug: str) -> Sequence[Row]:
        ...


class FastF1CatalogAdapter:
    """Map normalized FastF1 rows onto provider-neutral catalog DTOs."""

    def __init__(self, client: FastF1Client, clock: Callable[[], datetime] | None = None) -> None:
        self._client = client
        self._clock = clock if clock is not None else lambda: datetime.now(UTC)

    def list_meetings(self, filters: CatalogFilters) -> FetchResult[ProviderMeeting]:
        if filters.season_year is None:
            return FetchResult(warnings=("FastF1 catalog requires season_year; nothing queried",))

        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._call("get_events", lambda: self._client.get_events(filters.season_year or 0))
        meetings: list[ProviderMeeting] = []

        for row in rows:
            raw_key = self._row_key(row, "key", "name")
            key = f"{filters.season_year}-{raw_key}" if raw_key is not None else None
            if key is None:
                warnings.append("skipped event row without a usable key")
                continue
            name = _text(row, "name")
            if name is None:
                warnings.append(f"skipped event {key}: missing name")
                continue
            meeting = ProviderMeeting(
                provider=ProviderName.FASTF1,
                key=key,
                name=name,
                circuit=_text(row, "circuit", "location"),
                country=_text(row, "country"),
                start_at=_aware(row.get("start_at"), warnings, f"event {key} start"),
                end_at=_aware(row.get("end_at"), warnings, f"event {key} end"),
                source_ref=self._source(key, retrieved_at),
            )
            if filters.meeting_name_contains is not None:
                if filters.meeting_name_contains.casefold() not in name.casefold():
                    continue
            if not self._in_window(meeting.start_at, filters, warnings, key):
                continue
            meetings.append(meeting)

        return FetchResult(
            items=tuple(meetings[: filters.limit]),
            warnings=tuple(warnings),
            partial=bool(warnings),
            source_ref=self._source("events", retrieved_at),
        )

    def list_sessions(self, meeting: ProviderEntityRef) -> FetchResult[ProviderSession]:
        year, event_slug = self._parse_meeting_key(meeting.key)
        if year is None or event_slug is None:
            return FetchResult(warnings=(f"unrecognized FastF1 meeting key: {meeting.key}",))

        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._call("get_sessions", lambda: self._client.get_sessions(year, event_slug))
        sessions: list[ProviderSession] = []

        for row in rows:
            raw_key = self._row_key(row, "key", "name", "type")
            key = f"{meeting.key}-{raw_key}" if raw_key is not None else None
            if key is None:
                warnings.append("skipped session row without a usable key")
                continue
            session_type = _text(row, "type")
            if session_type is None:
                warnings.append(f"skipped session {key}: missing type")
                continue
            sessions.append(
                ProviderSession(
                    provider=ProviderName.FASTF1,
                    key=key,
                    meeting_key=meeting.key,
                    session_type=session_type,
                    name=_text(row, "name"),
                    start_at=_aware(row.get("start_at"), warnings, f"session {key} start"),
                    end_at=_aware(row.get("end_at"), warnings, f"session {key} end"),
                    source_ref=self._source(key, retrieved_at),
                )
            )

        return FetchResult(
            items=tuple(sessions),
            warnings=tuple(warnings),
            partial=bool(warnings),
            source_ref=self._source(f"{meeting.key}:sessions", retrieved_at),
        )

    def list_drivers(self, session: ProviderEntityRef) -> FetchResult[ProviderDriver]:
        parsed = self._parse_session_key(session.key)
        if parsed is None:
            return FetchResult(warnings=(f"unrecognized FastF1 session key: {session.key}",))
        year, event_slug, session_slug = parsed

        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._call(
            "get_drivers", lambda: self._client.get_drivers(year, event_slug, session_slug)
        )
        drivers: list[ProviderDriver] = []

        for row in rows:
            key = self._row_key(row, "key", "number", "code")
            if key is None:
                warnings.append("skipped driver row without a usable key")
                continue
            drivers.append(
                ProviderDriver(
                    provider=ProviderName.FASTF1,
                    key=key,
                    number=_int(row.get("number")),
                    code=_text(row, "code"),
                    name=_text(row, "name", "full_name"),
                    team_name=_text(row, "team_name", "team"),
                    source_ref=self._source(key, retrieved_at),
                )
            )

        return FetchResult(
            items=tuple(drivers),
            warnings=tuple(warnings),
            partial=bool(warnings),
            source_ref=self._source(f"{session.key}:drivers", retrieved_at),
        )

    @staticmethod
    def _source(key: str, retrieved_at: datetime) -> SourceRef:
        return source_ref(ProviderName.FASTF1, key, retrieved_at)

    @staticmethod
    def _row_key(row: Row, *fields: str) -> str | None:
        for field_name in fields:
            value = _text(row, field_name)
            if value is not None:
                return _slug(value)
        return None

    @staticmethod
    def _parse_meeting_key(key: str) -> tuple[int | None, str | None]:
        parts = key.split("-", 1)
        if len(parts) != 2 or not parts[0].isdigit() or not parts[1]:
            return None, None
        return int(parts[0]), _slug(parts[1])

    @classmethod
    def _parse_session_key(cls, key: str) -> tuple[int, str, str] | None:
        parts = key.split("-")
        if len(parts) < 3 or not parts[0].isdigit():
            return None
        year = int(parts[0])
        event_slug = _slug("-".join(parts[1:-1]))
        session_slug = _slug(parts[-1])
        if not event_slug or not session_slug:
            return None
        return year, event_slug, session_slug

    @staticmethod
    def _in_window(
        start: datetime | None, filters: CatalogFilters, warnings: list[str], key: str
    ) -> bool:
        if start is None:
            return True
        if filters.from_date is not None and start < filters.from_date:
            warnings.append(f"event {key} excluded: before from_date")
            return False
        if filters.to_date is not None and start > filters.to_date:
            warnings.append(f"event {key} excluded: after to_date")
            return False
        return True

    @staticmethod
    def _call(operation: str, action: Callable[[], T]) -> T:
        return _guard(operation, action)


@runtime_checkable
class FastF1DataClient(Protocol):
    """Normalized FastF1 session-data boundary; SDK details stay behind it."""

    def get_laps(self, year: int, event_slug: str, session_slug: str) -> Sequence[Row]:
        ...

    def get_telemetry(
        self, year: int, event_slug: str, session_slug: str, driver_key: str
    ) -> Sequence[Row]:
        ...

    def get_weather(self, year: int, event_slug: str, session_slug: str) -> Sequence[Row]:
        ...

    def get_race_control(self, year: int, event_slug: str, session_slug: str) -> Sequence[Row]:
        ...

    def get_pit_and_stints(
        self, year: int, event_slug: str, session_slug: str
    ) -> tuple[Sequence[Row], Sequence[Row]]:
        ...


class FastF1SessionDataAdapter:
    """Map FastF1 session rows to provider DTOs without domain calculation."""

    def __init__(
        self,
        client: FastF1DataClient,
        clock: Callable[[], datetime] | None = None,
        max_samples: int = 10_000,
    ) -> None:
        if max_samples < 1:
            raise ValueError("max_samples must be positive")
        self._client = client
        self._clock = clock if clock is not None else lambda: datetime.now(UTC)
        self._max_samples = max_samples

    def fetch_laps(
        self, session: ProviderEntityRef, filters: CatalogFilters
    ) -> FetchResult[ProviderLap]:
        parsed = FastF1CatalogAdapter._parse_session_key(session.key)
        if parsed is None:
            return FetchResult(warnings=(f"unrecognized FastF1 session key: {session.key}",))
        year, event_slug, session_slug = parsed
        if filters.season_year is not None and filters.season_year != year:
            return FetchResult(
                warnings=(f"session {session.key} is outside season {filters.season_year}",)
            )

        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._guard_call(
            "get_laps", lambda: self._client.get_laps(year, event_slug, session_slug)
        )
        laps: list[ProviderLap] = []
        for index, row in enumerate(rows):
            driver_key = _key_text(row, "driver_number", "driver_key", "code")
            lap_number = _int(row.get("lap_number"))
            if driver_key is None or lap_number is None:
                warnings.append(f"skipped lap row {index}: missing driver or lap number")
                continue
            sectors = _sectors(row, warnings, f"lap {lap_number}")
            try:
                laps.append(
                    ProviderLap(
                        provider=ProviderName.FASTF1,
                        key=f"{session.key}-d{driver_key}-l{lap_number}",
                        session_key=session.key,
                        driver_key=driver_key,
                        lap_number=lap_number,
                        lap_time_s=_positive_float(row.get("lap_time_s"), "lap time"),
                        sector_times_s=sectors,
                        compound=_text(row, "compound"),
                        tyre_age_laps=_int(row.get("tyre_age_laps")),
                        is_pit_in=_boolean(row.get("is_pit_in")) or False,
                        is_pit_out=_boolean(row.get("is_pit_out")) or False,
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped lap row {index}: {_reason_code(exc)}")

        return self._result(laps, warnings, retrieved_at, f"{session.key}:laps", filters.limit)

    def fetch_telemetry(
        self, session: ProviderEntityRef, driver: ProviderEntityRef, window: TimeRange
    ) -> FetchResult[ProviderTelemetrySample]:
        parsed = FastF1CatalogAdapter._parse_session_key(session.key)
        if parsed is None:
            return FetchResult(warnings=(f"unrecognized FastF1 session key: {session.key}",))
        year, event_slug, session_slug = parsed

        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._guard_call(
            "get_telemetry",
            lambda: self._client.get_telemetry(
                year, event_slug, session_slug, driver.key
            ),
        )
        samples: list[ProviderTelemetrySample] = []
        for index, row in enumerate(rows):
            timestamp = _sample_timestamp(row, warnings, f"telemetry row {index}")
            if timestamp is None:
                continue
            if window.start is not None and timestamp < window.start:
                continue
            if window.end is not None and timestamp > window.end:
                continue
            try:
                samples.append(
                    ProviderTelemetrySample(
                        provider=ProviderName.FASTF1,
                        session_key=session.key,
                        driver_key=driver.key,
                        timestamp_utc=timestamp,
                        speed_kph=_nonnegative_float(row.get("speed_kph"), "speed"),
                        throttle_pct=_nonnegative_float(row.get("throttle_pct"), "throttle"),
                        brake_pct=_nonnegative_float(row.get("brake_pct"), "brake"),
                        rpm=_nonnegative_float(row.get("rpm"), "rpm"),
                        gear=_bounded_int(row.get("gear"), -1, 20, "gear"),
                        drs_state=_boolean(row.get("drs_state")),
                        x=_coordinate(row.get("x")),
                        y=_coordinate(row.get("y")),
                        z=_coordinate(row.get("z")),
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped telemetry row {index}: {_reason_code(exc)}")

        return self._result(
            samples, warnings, retrieved_at, f"{session.key}:{driver.key}:telemetry"
        )

    def fetch_weather(self, session: ProviderEntityRef) -> FetchResult[ProviderWeatherSample]:
        parsed = FastF1CatalogAdapter._parse_session_key(session.key)
        if parsed is None:
            return FetchResult(warnings=(f"unrecognized FastF1 session key: {session.key}",))
        year, event_slug, session_slug = parsed

        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._guard_call(
            "get_weather", lambda: self._client.get_weather(year, event_slug, session_slug)
        )
        samples: list[ProviderWeatherSample] = []
        for index, row in enumerate(rows):
            timestamp = _sample_timestamp(row, warnings, f"weather row {index}")
            if timestamp is None:
                continue
            try:
                samples.append(
                    ProviderWeatherSample(
                        provider=ProviderName.FASTF1,
                        session_key=session.key,
                        timestamp_utc=timestamp,
                        air_temp_c=_finite_float(row.get("air_temp_c")),
                        track_temp_c=_finite_float(row.get("track_temp_c")),
                        humidity_pct=_nonnegative_float(
                            row.get("humidity_pct"), "humidity"
                        ),
                        pressure=_finite_float(row.get("pressure")),
                        wind_speed=_nonnegative_float(row.get("wind_speed"), "wind speed"),
                        wind_direction=_finite_float(row.get("wind_direction")),
                        rainfall=_boolean(row.get("rainfall")),
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped weather row {index}: {_reason_code(exc)}")

        return self._result(samples, warnings, retrieved_at, f"{session.key}:weather")

    def fetch_race_control(
        self, session: ProviderEntityRef
    ) -> FetchResult[ProviderRaceControlEvent]:
        parsed = FastF1CatalogAdapter._parse_session_key(session.key)
        if parsed is None:
            return FetchResult(warnings=(f"unrecognized FastF1 session key: {session.key}",))
        year, event_slug, session_slug = parsed

        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._guard_call(
            "get_race_control",
            lambda: self._client.get_race_control(year, event_slug, session_slug),
        )
        events: list[ProviderRaceControlEvent] = []
        for index, row in enumerate(rows):
            timestamp = _sample_timestamp(row, warnings, f"race control row {index}")
            if timestamp is None:
                continue
            try:
                events.append(
                    ProviderRaceControlEvent(
                        provider=ProviderName.FASTF1,
                        session_key=session.key,
                        timestamp_utc=timestamp,
                        category=_text(row, "category"),
                        flag=_text(row, "flag"),
                        message=_text(row, "message"),
                        driver_key=_key_text(row, "driver_number", "driver_key"),
                        lap_number=_int(row.get("lap_number")),
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped race control row {index}: {_reason_code(exc)}")

        return self._result(events, warnings, retrieved_at, f"{session.key}:race-control")

    def fetch_pit_and_stints(
        self, session: ProviderEntityRef
    ) -> tuple[FetchResult[ProviderPitStop], FetchResult[ProviderStint]]:
        parsed = FastF1CatalogAdapter._parse_session_key(session.key)
        if parsed is None:
            warning = f"unrecognized FastF1 session key: {session.key}"
            return FetchResult(warnings=(warning,)), FetchResult(warnings=(warning,))
        year, event_slug, session_slug = parsed

        retrieved_at = self._clock()
        warnings: list[str] = []
        pit_rows, stint_rows = self._guard_call(
            "get_pit_and_stints",
            lambda: self._client.get_pit_and_stints(year, event_slug, session_slug),
        )
        stops: list[ProviderPitStop] = []
        for index, row in enumerate(pit_rows):
            driver_key = _key_text(row, "driver_number", "driver_key")
            lap_number = _int(row.get("lap_number"))
            if driver_key is None or lap_number is None:
                warnings.append(f"skipped pit row {index}: missing driver or lap number")
                continue
            try:
                stops.append(
                    ProviderPitStop(
                        provider=ProviderName.FASTF1,
                        session_key=session.key,
                        driver_key=driver_key,
                        lap_number=lap_number,
                        stop_duration_s=_positive_float(row.get("stop_duration_s"), "stop time"),
                        lane_duration_s=_positive_float(row.get("lane_duration_s"), "lane time"),
                        timestamp_utc=_sample_timestamp(row, warnings, f"pit row {index}"),
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped pit row {index}: {_reason_code(exc)}")

        stints: list[ProviderStint] = []
        for index, row in enumerate(stint_rows):
            driver_key = _key_text(row, "driver_number", "driver_key")
            stint_number = _int(row.get("stint_number"))
            start_lap = _int(row.get("start_lap"))
            end_lap = _int(row.get("end_lap"))
            if (
                driver_key is None
                or stint_number is None
                or start_lap is None
                or end_lap is None
            ):
                warnings.append(f"skipped stint row {index}: missing identity or lap bounds")
                continue
            if end_lap < start_lap:
                warnings.append(f"skipped stint row {index}: end lap precedes start lap")
                continue
            try:
                stints.append(
                    ProviderStint(
                        provider=ProviderName.FASTF1,
                        session_key=session.key,
                        driver_key=str(driver_key),
                        stint_number=int(stint_number),
                        compound=_text(row, "compound"),
                        start_lap=int(start_lap),
                        end_lap=int(end_lap),
                        tyre_age_start=_int(row.get("tyre_age_start")),
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped stint row {index}: {_reason_code(exc)}")

        pit_result = self._result(stops, warnings, retrieved_at, f"{session.key}:pit")
        stint_result = self._result(stints, warnings, retrieved_at, f"{session.key}:stints")
        return pit_result, stint_result

    def _guard_call(self, operation: str, action: Callable[[], T]) -> T:
        return _guard(operation, action)

    @staticmethod
    def _source(key: str, retrieved_at: datetime) -> SourceRef:
        return source_ref(ProviderName.FASTF1, key, retrieved_at)

    def _result(
        self,
        items: list[Any],
        warnings: list[str],
        retrieved_at: datetime,
        key: str,
        limit: int | None = None,
    ) -> FetchResult[Any]:
        cap = self._max_samples if limit is None else min(limit, self._max_samples)
        if len(items) > cap:
            warnings.append(f"truncated {len(items) - cap} rows to local cap {cap}")
        return FetchResult(
            items=tuple(items[:cap]),
            warnings=tuple(warnings),
            partial=bool(warnings),
            source_ref=self._source(key, retrieved_at),
        )


def _guard(operation: str, action: Callable[[], T]) -> T:
    try:
        return action()
    except ProviderError:
        LOG.warning(
            "fastf1_provider_error operation=%s correlation_id=%s",
            operation,
            get_correlation_id(),
        )
        raise
    except (TimeoutError, ConnectionError, OSError) as exc:
        LOG.warning(
            "fastf1_transient_error operation=%s error=%s correlation_id=%s",
            operation,
            type(exc).__name__,
            get_correlation_id(),
        )
        raise ProviderTransientError(
            f"FastF1 {operation} failed transiently ({type(exc).__name__})"
        ) from exc
    except Exception as exc:
        LOG.warning(
            "fastf1_permanent_error operation=%s error=%s correlation_id=%s",
            operation,
            type(exc).__name__,
            get_correlation_id(),
        )
        raise ProviderPermanentError(
            f"FastF1 {operation} failed permanently ({type(exc).__name__})"
        ) from exc


def _reason_code(error: ValidationError) -> str:
    fields = sorted({str(item.get("loc", ("unknown",))[-1]) for item in error.errors()})
    return "invalid_fields=" + ",".join(fields) if fields else "invalid_payload"


def _finite_float(value: object) -> float | None:
    if hasattr(value, "total_seconds"):
        try:
            value = value.total_seconds()
        except (TypeError, ValueError):
            return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _nonnegative_float(value: object, label: str) -> float | None:
    number = _finite_float(value)
    if number is None:
        return None
    if number < 0:
        LOG.warning("fastf1_invalid_value field=%s", label)
        return None
    return number


def _positive_float(value: object, label: str) -> float | None:
    number = _finite_float(value)
    if number is None:
        return None
    if number <= 0:
        LOG.warning("fastf1_invalid_value field=%s", label)
        return None
    return number


def _coordinate(value: object) -> float | None:
    """Source-frame coordinates are retained without a metres interpretation."""
    return _finite_float(value)


def _bounded_int(value: object, low: int, high: int, label: str) -> int | None:
    number = _int(value)
    if number is None:
        return None
    if not low <= number <= high:
        LOG.warning("fastf1_invalid_value field=%s", label)
        return None
    return number


def _boolean(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "1", "yes"}:
            return True
        if normalized in {"false", "0", "no"}:
            return False
    return None


def _sample_timestamp(row: Row, warnings: list[str], label: str) -> datetime | None:
    """Prefer an absolute UTC timestamp; derive one only with explicit session start."""
    timestamp = _aware(row.get("timestamp_utc"), warnings, label)
    if timestamp is not None:
        return timestamp
    seconds = _finite_float(row.get("time_s"))
    start = _aware(row.get("session_start_utc"), [], f"{label} session start")
    if seconds is None or start is None:
        warnings.append(f"{label}: missing or invalid UTC timestamp ignored")
        return None
    if seconds < 0:
        warnings.append(f"{label}: negative relative time ignored")
        return None
    return start + timedelta(seconds=seconds)


def _sectors(
    row: Row, warnings: list[str], label: str
) -> tuple[float | None, float | None, float | None] | None:
    raw = row.get("sector_times_s")
    values: list[float | None]
    if isinstance(raw, list | tuple) and len(raw) == 3:
        values = [_positive_float(item, f"{label} sector") for item in raw]
    else:
        values = [
            _positive_float(row.get(f"sector{index}_s"), f"{label} sector")
            for index in range(1, 4)
        ]
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        warnings.append(f"{label}: incomplete sector times retained as nulls")
    return values[0], values[1], values[2]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")


def _text(row: Row, *fields: str) -> str | None:
    for field_name in fields:
        value = row.get(field_name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _key_text(row: Row, *fields: str) -> str | None:
    """Provider keys may arrive as strings or numeric identifiers."""
    text = _text(row, *fields)
    if text is not None:
        return text
    for field_name in fields:
        number = _int(row.get(field_name))
        if number is not None:
            return str(number)
    return None


def _int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _aware(value: object, warnings: list[str], label: str) -> datetime | None:
    """Convert only timezone-aware timestamps; naive source dates are not assumed UTC."""
    if value is None:
        return None
    parsed: datetime | None = None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            warnings.append(f"{label}: unparseable timestamp ignored")
            return None
    else:
        warnings.append(f"{label}: unsupported timestamp type ignored")
        return None
    if parsed.tzinfo is None:
        warnings.append(f"{label}: naive timestamp ignored (timezone unknown)")
        return None
    return parsed.astimezone(UTC)


class FastF1SdkClient:
    """Optional lazy SDK binding.

    Constructing this client imports FastF1 on demand. It is not used by tests;
    live use requires an operator-installed SDK and an allowed cache directory.
    """

    def __init__(self, cache_dir: Path | None = None) -> None:
        try:
            import fastf1  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ProviderPermanentError(
                "FastF1 SDK is not installed; install fastf1 or inject a FastF1Client"
            ) from exc
        self._fastf1: Any = fastf1
        if cache_dir is not None:
            self._fastf1.Cache.enable_cache(str(cache_dir))

    def get_events(self, year: int) -> Sequence[Row]:
        schedule = self._fastf1.get_event_schedule(year)
        return [
            {
                "key": str(row.get("EventName", "")),
                "name": row.get("EventName"),
                "country": row.get("Country"),
                "circuit": row.get("Location"),
                "start_at": row.get("EventDate"),
            }
            for row in schedule.to_dict("records")
        ]

    def get_sessions(self, year: int, event_slug: str) -> Sequence[Row]:
        schedule = self._fastf1.get_event_schedule(year)
        matches = [
            row
            for row in schedule.to_dict("records")
            if _slug(str(row.get("EventName", ""))) == event_slug
        ]
        if not matches:
            raise ProviderPermanentError(f"FastF1 event not found: {event_slug} ({year})")
        event = matches[0]
        rows: list[Row] = []
        for index in range(1, 6):
            name = event.get(f"Session{index}")
            if name is None or (isinstance(name, str) and not name.strip()):
                continue
            rows.append(
                {
                    "key": _slug(str(name)),
                    "meeting_key": f"{year}-{event_slug}",
                    "name": name,
                    "type": name,
                    "start_at": event.get(f"Session{index}Date"),
                }
            )
        return rows

    def get_drivers(self, year: int, event_slug: str, session_slug: str) -> Sequence[Row]:
        schedule = self._fastf1.get_event_schedule(year)
        matches = [
            row
            for row in schedule.to_dict("records")
            if _slug(str(row.get("EventName", ""))) == event_slug
        ]
        if not matches:
            raise ProviderPermanentError(f"FastF1 event not found: {event_slug} ({year})")
        session_name = session_slug
        for index in range(1, 6):
            candidate = matches[0].get(f"Session{index}")
            if candidate is not None and _slug(str(candidate)) == session_slug:
                session_name = str(candidate)
                break
        session = self._fastf1.get_session(year, matches[0].get("EventName"), session_name)
        session.load()
        results = session.results
        return [
            {
                "key": str(row.get("DriverNumber", "")),
                "number": row.get("DriverNumber"),
                "code": row.get("Abbreviation"),
                "name": row.get("FullName"),
                "team_name": row.get("TeamName"),
            }
            for row in results.to_dict("records")
        ]


class FastF1SdkDataClient:
    """Optional lazy SDK binding for session data.

    The live path is operator-triggered and was not executed in this work. SDK
    relative ``Time`` values are converted to UTC only when the session exposes
    a timezone-aware start; otherwise a validation error is raised rather than
    inventing a timestamp.
    """

    def __init__(self, cache_dir: Path | None = None) -> None:
        try:
            import fastf1
        except ImportError as exc:
            raise ProviderPermanentError(
                "FastF1 SDK is not installed; install fastf1 or inject a FastF1DataClient"
            ) from exc
        self._fastf1: Any = fastf1
        if cache_dir is not None:
            self._fastf1.Cache.enable_cache(str(cache_dir))

    def _session(self, year: int, event_slug: str, session_slug: str) -> Any:
        schedule = self._fastf1.get_event_schedule(year)
        matches = [
            row
            for row in schedule.to_dict("records")
            if _slug(str(row.get("EventName", ""))) == event_slug
        ]
        if not matches:
            raise ProviderPermanentError(f"FastF1 event not found: {event_slug} ({year})")
        session_name = session_slug
        for index in range(1, 6):
            candidate = matches[0].get(f"Session{index}")
            if candidate is not None and _slug(str(candidate)) == session_slug:
                session_name = str(candidate)
                break
        return self._fastf1.get_session(year, matches[0].get("EventName"), session_name)

    @staticmethod
    def _rows(frame: Any) -> list[Row]:
        if frame is None or not hasattr(frame, "to_dict"):
            return []
        rows = frame.to_dict("records")
        return [row for row in rows if isinstance(row, dict)]

    @staticmethod
    def _relative_seconds(value: object) -> float | None:
        if hasattr(value, "total_seconds"):
            return _finite_float(value.total_seconds())
        return _finite_float(value)

    def get_laps(self, year: int, event_slug: str, session_slug: str) -> Sequence[Row]:
        session = self._session(year, event_slug, session_slug)
        session.load(laps=True, telemetry=False, weather=False, messages=False)
        return [
            {
                "driver_number": row.get("DriverNumber"),
                "lap_number": row.get("LapNumber"),
                "lap_time_s": row.get("LapTime"),
                "sector_times_s": [
                    row.get("Sector1Time"),
                    row.get("Sector2Time"),
                    row.get("Sector3Time"),
                ],
                "compound": row.get("Compound"),
                "tyre_age_laps": row.get("TyreLife"),
                "is_pit_in": row.get("PitInTime") is not None,
                "is_pit_out": row.get("PitOutTime") is not None,
            }
            for row in self._rows(session.laps)
        ]

    def get_telemetry(
        self, year: int, event_slug: str, session_slug: str, driver_key: str
    ) -> Sequence[Row]:
        session = self._session(year, event_slug, session_slug)
        session.load(laps=True, telemetry=True, weather=False, messages=False)
        start = getattr(session, "start_time", None)
        if start is None or getattr(start, "tzinfo", None) is None:
            raise ProviderValidationError(
                "FastF1 session start is not timezone-aware; cannot derive UTC timestamps"
            )
        rows: list[Row] = []
        laps = session.laps
        selected = laps[laps["DriverNumber"].astype(str) == str(driver_key)]
        for _, lap in selected.iterrows():
            for sample in self._rows(lap.get_telemetry()):
                seconds = self._relative_seconds(sample.get("Time"))
                if seconds is None:
                    continue
                rows.append(
                    {
                        "time_s": seconds,
                        "session_start_utc": start,
                        "speed_kph": sample.get("Speed"),
                        "throttle_pct": sample.get("Throttle"),
                        "brake_pct": sample.get("Brake"),
                        "rpm": sample.get("RPM"),
                        "gear": sample.get("nGear"),
                        "drs_state": sample.get("DRS"),
                        "x": sample.get("X"),
                        "y": sample.get("Y"),
                        "z": sample.get("Z"),
                    }
                )
        return rows

    def get_weather(self, year: int, event_slug: str, session_slug: str) -> Sequence[Row]:
        session = self._session(year, event_slug, session_slug)
        session.load(laps=False, telemetry=False, weather=True, messages=False)
        start = getattr(session, "start_time", None)
        if start is None or getattr(start, "tzinfo", None) is None:
            raise ProviderValidationError(
                "FastF1 session start is not timezone-aware; cannot derive UTC timestamps"
            )
        return [
            {
                "time_s": self._relative_seconds(row.get("Time")),
                "session_start_utc": start,
                "air_temp_c": row.get("AirTemp"),
                "track_temp_c": row.get("TrackTemp"),
                "humidity_pct": row.get("Humidity"),
                "pressure": row.get("Pressure"),
                "wind_speed": row.get("WindSpeed"),
                "wind_direction": row.get("WindDirection"),
                "rainfall": row.get("Rainfall"),
            }
            for row in self._rows(session.weather_data)
        ]

    def get_race_control(self, year: int, event_slug: str, session_slug: str) -> Sequence[Row]:
        session = self._session(year, event_slug, session_slug)
        session.load(laps=False, telemetry=False, weather=False, messages=True)
        start = getattr(session, "start_time", None)
        if start is None or getattr(start, "tzinfo", None) is None:
            raise ProviderValidationError(
                "FastF1 session start is not timezone-aware; cannot derive UTC timestamps"
            )
        return [
            {
                "time_s": self._relative_seconds(row.get("Time")),
                "session_start_utc": start,
                "category": row.get("Category"),
                "flag": row.get("Flag"),
                "message": row.get("Message"),
                "driver_number": row.get("Driver"),
                "lap_number": row.get("Lap"),
            }
            for row in self._rows(getattr(session, "race_control_messages", None))
        ]

    def get_pit_and_stints(
        self, year: int, event_slug: str, session_slug: str
    ) -> tuple[Sequence[Row], Sequence[Row]]:
        session = self._session(year, event_slug, session_slug)
        session.load(laps=True, telemetry=False, weather=False, messages=False)
        start = getattr(session, "start_time", None)
        pits: list[Row] = []
        for row in self._rows(session.laps):
            pit_in = row.get("PitInTime")
            if pit_in is None:
                continue
            pits.append(
                {
                    "driver_number": row.get("DriverNumber"),
                    "lap_number": row.get("LapNumber"),
                    "lane_duration_s": self._relative_seconds(pit_in),
                    "timestamp_utc": pit_in if getattr(pit_in, "tzinfo", None) else None,
                }
            )
        stints: list[Row] = []
        for driver_number, driver_stints in dict(getattr(session, "stints", {}) or {}).items():
            for index, stint in enumerate(self._rows(driver_stints), start=1):
                stints.append(
                    {
                        "driver_number": driver_number,
                        "stint_number": index,
                        "compound": stint.get("Compound"),
                        "start_lap": stint.get("StartLap"),
                        "end_lap": stint.get("EndLap"),
                        "tyre_age_start": stint.get("TyreAge"),
                    }
                )
        if start is None:
            LOG.warning("fastf1_session_start_missing operation=pit_and_stints")
        return pits, stints


def create_fastf1_catalog(
    client: FastF1Client | None = None,
    cache_dir: Path | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FastF1CatalogAdapter:
    """Build an adapter from an injected client or a lazy SDK client."""
    effective = client if client is not None else FastF1SdkClient(cache_dir=cache_dir)
    return FastF1CatalogAdapter(effective, clock)


def create_fastf1_data(
    client: FastF1DataClient | None = None,
    cache_dir: Path | None = None,
    clock: Callable[[], datetime] | None = None,
    max_samples: int = 10_000,
) -> FastF1SessionDataAdapter:
    """Build a session-data adapter from an injected client or a lazy SDK client."""
    effective = client if client is not None else FastF1SdkDataClient(cache_dir=cache_dir)
    return FastF1SessionDataAdapter(effective, clock, max_samples)
