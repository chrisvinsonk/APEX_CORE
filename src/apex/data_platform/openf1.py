"""OpenF1 catalog and session data adapters.

The adapters talk to a narrow JSON client protocol so tests use fixtures rather
than the network. Historical/free endpoints are the default; no sponsored live
feature or credential handling is implemented here.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol, TypeVar, runtime_checkable
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pydantic import ValidationError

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
    SourceRef,
    TimeRange,
    source_ref,
)
from apex.platform.logging import get_correlation_id

Row = Mapping[str, object]
T = TypeVar("T")
LOG = logging.getLogger("apex.data_platform.openf1")
CATALOG_ENDPOINTS = frozenset({"meetings", "sessions", "drivers"})
DATA_ENDPOINTS = frozenset({"laps", "car_telemetry", "weather", "race_control", "pit", "stints"})
ALL_ENDPOINTS = CATALOG_ENDPOINTS | DATA_ENDPOINTS


class OpenF1HttpError(Exception):
    """HTTP failure with a classified status code."""

    def __init__(self, status_code: int) -> None:
        super().__init__(f"OpenF1 HTTP {status_code}")
        self.status_code = status_code


@runtime_checkable
class OpenF1Client(Protocol):
    """Minimal JSON client boundary for the historical OpenF1 API."""

    def get_json(self, endpoint: str, params: Mapping[str, str | int]) -> Sequence[Row]:
        ...


class OpenF1CatalogAdapter:
    """Map OpenF1 JSON rows onto provider-neutral catalog DTOs."""

    def __init__(self, client: OpenF1Client, clock: Callable[[], datetime] | None = None) -> None:
        self._client = client
        self._clock = clock if clock is not None else lambda: datetime.now(UTC)

    def list_meetings(self, filters: CatalogFilters) -> FetchResult[ProviderMeeting]:
        params: dict[str, str | int] = {}
        if filters.season_year is not None:
            params["year"] = filters.season_year

        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._call("meetings", params)
        meetings: list[ProviderMeeting] = []

        for row in rows:
            key = _provider_key(row, "meeting_key")
            if key is None:
                warnings.append("skipped meeting row without meeting_key")
                continue
            name = _text(row, "meeting_name", "meeting_official_name", "location")
            if name is None:
                warnings.append(f"skipped meeting {key}: missing name")
                continue
            start = _aware(row.get("date_start"), warnings, f"meeting {key} start")
            end = _aware(row.get("date_end"), warnings, f"meeting {key} end")
            meeting = ProviderMeeting(
                provider=ProviderName.OPENF1,
                key=key,
                name=name,
                circuit=_text(row, "location"),
                country=_text(row, "country_name"),
                start_at=start,
                end_at=end,
                source_ref=self._source(key, retrieved_at),
            )
            if filters.meeting_name_contains is not None:
                if filters.meeting_name_contains.casefold() not in name.casefold():
                    continue
            if not self._in_window(start, filters, warnings, key):
                continue
            meetings.append(meeting)

        return FetchResult(
            items=tuple(meetings[: filters.limit]),
            warnings=tuple(warnings),
            partial=bool(warnings),
            source_ref=self._source("meetings", retrieved_at),
        )

    def list_sessions(self, meeting: ProviderEntityRef) -> FetchResult[ProviderSession]:
        meeting_key = _as_int(meeting.key)
        if meeting_key is None:
            return FetchResult(warnings=(f"unrecognized OpenF1 meeting key: {meeting.key}",))

        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._call("sessions", {"meeting_key": meeting_key})
        sessions: list[ProviderSession] = []

        for row in rows:
            key = _provider_key(row, "session_key")
            if key is None:
                warnings.append("skipped session row without session_key")
                continue
            session_type = _text(row, "session_type", "session_name")
            if session_type is None:
                warnings.append(f"skipped session {key}: missing type")
                continue
            row_meeting = _provider_key(row, "meeting_key")
            if row_meeting is not None and row_meeting != meeting.key:
                warnings.append(f"skipped session {key}: meeting_key mismatch")
                continue
            sessions.append(
                ProviderSession(
                    provider=ProviderName.OPENF1,
                    key=key,
                    meeting_key=meeting.key,
                    session_type=session_type,
                    name=_text(row, "session_name"),
                    start_at=_aware(row.get("date_start"), warnings, f"session {key} start"),
                    end_at=_aware(row.get("date_end"), warnings, f"session {key} end"),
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
        session_key = _as_int(session.key)
        if session_key is None:
            return FetchResult(warnings=(f"unrecognized OpenF1 session key: {session.key}",))

        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._call("drivers", {"session_key": session_key})
        drivers: list[ProviderDriver] = []

        for row in rows:
            key = _provider_key(row, "driver_number")
            if key is None:
                warnings.append("skipped driver row without driver_number")
                continue
            drivers.append(
                ProviderDriver(
                    provider=ProviderName.OPENF1,
                    key=key,
                    number=_as_int(row.get("driver_number")),
                    code=_text(row, "name_acronym"),
                    name=_text(row, "full_name"),
                    team_name=_text(row, "team_name"),
                    source_ref=self._source(key, retrieved_at),
                )
            )

        return FetchResult(
            items=tuple(drivers),
            warnings=tuple(warnings),
            partial=bool(warnings),
            source_ref=self._source(f"{session.key}:drivers", retrieved_at),
        )

    def _call(self, endpoint: str, params: Mapping[str, str | int]) -> Sequence[Row]:
        if endpoint not in CATALOG_ENDPOINTS:
            raise ProviderPermanentError(f"OpenF1 endpoint not allowed: {endpoint}")
        return _guard(endpoint, lambda: self._client.get_json(endpoint, params))

    @staticmethod
    def _source(key: str, retrieved_at: datetime) -> SourceRef:
        return source_ref(ProviderName.OPENF1, key, retrieved_at)

    @staticmethod
    def _in_window(
        start: datetime | None, filters: CatalogFilters, warnings: list[str], key: str
    ) -> bool:
        if start is None:
            return True
        if filters.from_date is not None and start < filters.from_date:
            warnings.append(f"meeting {key} excluded: before from_date")
            return False
        if filters.to_date is not None and start > filters.to_date:
            warnings.append(f"meeting {key} excluded: after to_date")
            return False
        return True


@runtime_checkable
class OpenF1DataClient(Protocol):
    """Minimal JSON client boundary for historical OpenF1 session data."""

    def get_json(self, endpoint: str, params: Mapping[str, str | int]) -> Sequence[Row]:
        ...


class OpenF1SessionDataAdapter:
    """Map historical OpenF1 rows onto provider-neutral session DTOs."""

    def __init__(
        self,
        client: OpenF1DataClient,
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
        number = self._session_number(session)
        if number is None:
            return FetchResult(warnings=(f"unrecognized OpenF1 session key: {session.key}",))
        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._call("laps", {"session_key": number})
        laps: list[ProviderLap] = []
        for index, row in enumerate(rows):
            driver_key = _provider_key(row, "driver_number")
            lap_number = _as_int(row.get("lap_number"))
            if driver_key is None or lap_number is None:
                warnings.append(f"skipped lap row {index}: missing driver or lap number")
                continue
            try:
                laps.append(
                    ProviderLap(
                        provider=ProviderName.OPENF1,
                        key=f"{session.key}-d{driver_key}-l{lap_number}",
                        session_key=session.key,
                        driver_key=driver_key,
                        lap_number=lap_number,
                        lap_time_s=_positive_float(_first(row, "lap_duration", "lap_time_s")),
                        sector_times_s=_sectors(row, warnings, f"lap {lap_number}"),
                        compound=_text(row, "compound"),
                        tyre_age_laps=_as_int(_first(row, "tyre_age_at_start", "tyre_age_laps")),
                        is_pit_in=_boolean(_first(row, "is_pit_in_lap", "is_pit_in")) or False,
                        is_pit_out=_boolean(_first(row, "is_pit_out_lap", "is_pit_out")) or False,
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped lap row {index}: {_reason_code(exc)}")

        return self._result(laps, warnings, retrieved_at, f"{session.key}:laps", filters.limit)

    def fetch_telemetry(
        self, session: ProviderEntityRef, driver: ProviderEntityRef, window: TimeRange
    ) -> FetchResult[ProviderTelemetrySample]:
        session_number = self._session_number(session)
        driver_number = _as_int(driver.key)
        if session_number is None or driver_number is None:
            return FetchResult(
                warnings=(f"unrecognized OpenF1 reference: {session.key}/{driver.key}",)
            )
        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._call(
            "car_telemetry",
            {"session_key": session_number, "driver_number": driver_number},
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
                        provider=ProviderName.OPENF1,
                        session_key=session.key,
                        driver_key=driver.key,
                        timestamp_utc=timestamp,
                        speed_kph=_nonnegative_float(_first(row, "speed", "speed_kph")),
                        throttle_pct=_nonnegative_float(_first(row, "throttle", "throttle_pct")),
                        brake_pct=_nonnegative_float(_first(row, "brake", "brake_pct")),
                        rpm=_nonnegative_float(row.get("rpm")),
                        gear=_bounded_int(_first(row, "n_gear", "gear"), -1, 20),
                        drs_state=_drs_state(_first(row, "drs", "drs_state")),
                        x=_finite_float(row.get("x")),
                        y=_finite_float(row.get("y")),
                        z=_finite_float(row.get("z")),
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped telemetry row {index}: {_reason_code(exc)}")

        return self._result(
            samples, warnings, retrieved_at, f"{session.key}:{driver.key}:telemetry"
        )

    def fetch_weather(self, session: ProviderEntityRef) -> FetchResult[ProviderWeatherSample]:
        number = self._session_number(session)
        if number is None:
            return FetchResult(warnings=(f"unrecognized OpenF1 session key: {session.key}",))
        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._call("weather", {"session_key": number})
        samples: list[ProviderWeatherSample] = []
        for index, row in enumerate(rows):
            timestamp = _sample_timestamp(row, warnings, f"weather row {index}")
            if timestamp is None:
                continue
            try:
                samples.append(
                    ProviderWeatherSample(
                        provider=ProviderName.OPENF1,
                        session_key=session.key,
                        timestamp_utc=timestamp,
                        air_temp_c=_finite_float(_first(row, "air_temperature", "air_temp_c")),
                        track_temp_c=_finite_float(
                            _first(row, "track_temperature", "track_temp_c")
                        ),
                        humidity_pct=_nonnegative_float(_first(row, "humidity", "humidity_pct")),
                        pressure=_finite_float(row.get("pressure")),
                        wind_speed=_nonnegative_float(row.get("wind_speed")),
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
        number = self._session_number(session)
        if number is None:
            return FetchResult(warnings=(f"unrecognized OpenF1 session key: {session.key}",))
        retrieved_at = self._clock()
        warnings: list[str] = []
        rows = self._call("race_control", {"session_key": number})
        events: list[ProviderRaceControlEvent] = []
        for index, row in enumerate(rows):
            timestamp = _sample_timestamp(row, warnings, f"race control row {index}")
            if timestamp is None:
                continue
            try:
                events.append(
                    ProviderRaceControlEvent(
                        provider=ProviderName.OPENF1,
                        session_key=session.key,
                        timestamp_utc=timestamp,
                        category=_text(row, "category"),
                        flag=_text(row, "flag"),
                        message=_text(row, "message"),
                        driver_key=_provider_key(row, "driver_number"),
                        lap_number=_as_int(row.get("lap_number")),
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped race control row {index}: {_reason_code(exc)}")

        return self._result(events, warnings, retrieved_at, f"{session.key}:race-control")

    def fetch_pit_and_stints(
        self, session: ProviderEntityRef
    ) -> tuple[FetchResult[ProviderPitStop], FetchResult[ProviderStint]]:
        number = self._session_number(session)
        if number is None:
            warning = f"unrecognized OpenF1 session key: {session.key}"
            return FetchResult(warnings=(warning,)), FetchResult(warnings=(warning,))
        retrieved_at = self._clock()
        warnings: list[str] = []
        pit_rows = self._call("pit", {"session_key": number})
        stint_rows = self._call("stints", {"session_key": number})

        stops: list[ProviderPitStop] = []
        for index, row in enumerate(pit_rows):
            driver_key = _provider_key(row, "driver_number")
            lap_number = _as_int(row.get("lap_number"))
            if driver_key is None or lap_number is None:
                warnings.append(f"skipped pit row {index}: missing driver or lap number")
                continue
            try:
                stops.append(
                    ProviderPitStop(
                        provider=ProviderName.OPENF1,
                        session_key=session.key,
                        driver_key=driver_key,
                        lap_number=lap_number,
                        stop_duration_s=_positive_float(
                            _first(row, "pit_duration", "stop_duration_s")
                        ),
                        lane_duration_s=_positive_float(row.get("lane_duration_s")),
                        timestamp_utc=_sample_timestamp(row, warnings, f"pit row {index}"),
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped pit row {index}: {_reason_code(exc)}")

        stints: list[ProviderStint] = []
        for index, row in enumerate(stint_rows):
            driver_key = _provider_key(row, "driver_number")
            stint_number = _as_int(row.get("stint_number"))
            start_lap = _as_int(_first(row, "lap_start", "start_lap"))
            end_lap = _as_int(_first(row, "lap_end", "end_lap"))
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
                        provider=ProviderName.OPENF1,
                        session_key=session.key,
                        driver_key=driver_key,
                        stint_number=stint_number,
                        compound=_text(row, "compound"),
                        start_lap=start_lap,
                        end_lap=end_lap,
                        tyre_age_start=_as_int(_first(row, "tyre_age_at_start", "tyre_age_start")),
                        source_ref=self._source(session.key, retrieved_at),
                    )
                )
            except ValidationError as exc:
                warnings.append(f"skipped stint row {index}: {_reason_code(exc)}")

        pit_result = self._result(stops, warnings, retrieved_at, f"{session.key}:pit")
        stint_result = self._result(stints, warnings, retrieved_at, f"{session.key}:stints")
        return pit_result, stint_result

    def _session_number(self, session: ProviderEntityRef) -> int | None:
        if session.provider is not ProviderName.OPENF1:
            return None
        return _as_int(session.key)

    def _call(self, endpoint: str, params: Mapping[str, str | int]) -> Sequence[Row]:
        if endpoint not in DATA_ENDPOINTS:
            raise ProviderPermanentError(f"OpenF1 endpoint not allowed: {endpoint}")
        return _guard(endpoint, lambda: self._client.get_json(endpoint, params))

    @staticmethod
    def _source(key: str, retrieved_at: datetime) -> SourceRef:
        return source_ref(ProviderName.OPENF1, key, retrieved_at)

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


def _guard(endpoint: str, action: Callable[[], T]) -> T:
    try:
        return action()
    except ProviderPermanentError:
        raise
    except OpenF1HttpError as exc:
        LOG.warning(
            "openf1_http_error endpoint=%s status=%s correlation_id=%s",
            endpoint,
            exc.status_code,
            get_correlation_id(),
        )
        if 400 <= exc.status_code < 500:
            raise ProviderPermanentError(str(exc)) from exc
        raise ProviderTransientError(str(exc)) from exc
    except (TimeoutError, ConnectionError, OSError) as exc:
        LOG.warning(
            "openf1_transient_error endpoint=%s error=%s correlation_id=%s",
            endpoint,
            type(exc).__name__,
            get_correlation_id(),
        )
        raise ProviderTransientError(
            f"OpenF1 {endpoint} failed transiently ({type(exc).__name__})"
        ) from exc
    except Exception as exc:
        LOG.warning(
            "openf1_permanent_error endpoint=%s error=%s correlation_id=%s",
            endpoint,
            type(exc).__name__,
            get_correlation_id(),
        )
        raise ProviderPermanentError(
            f"OpenF1 {endpoint} failed permanently ({type(exc).__name__})"
        ) from exc


def _reason_code(error: ValidationError) -> str:
    fields = sorted({str(item.get("loc", ("unknown",))[-1]) for item in error.errors()})
    return "invalid_fields=" + ",".join(fields) if fields else "invalid_payload"


def _first(row: Row, *fields: str) -> object:
    for field_name in fields:
        value = row.get(field_name)
        if value is not None:
            return value
    return None


def _finite_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _nonnegative_float(value: object) -> float | None:
    number = _finite_float(value)
    return number if number is not None and number >= 0 else None


def _positive_float(value: object) -> float | None:
    number = _finite_float(value)
    return number if number is not None and number > 0 else None


def _bounded_int(value: object, low: int, high: int) -> int | None:
    number = _as_int(value)
    return number if number is not None and low <= number <= high else None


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


def _drs_state(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    number = _as_int(value)
    if number is None:
        return None
    if number < 0:
        return None
    return number > 0


def _sample_timestamp(row: Row, warnings: list[str], label: str) -> datetime | None:
    """Use only timezone-aware ISO timestamps from the provider."""
    timestamp = _aware(_first(row, "date", "timestamp_utc"), warnings, label)
    if timestamp is None:
        warnings.append(f"{label}: missing or invalid UTC timestamp ignored")
    return timestamp


def _sectors(
    row: Row, warnings: list[str], label: str
) -> tuple[float | None, float | None, float | None] | None:
    values = tuple(
        _positive_float(_first(row, f"duration_sector_{index}", f"sector{index}_s"))
        for index in range(1, 4)
    )
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        warnings.append(f"{label}: incomplete sector times retained as nulls")
    return values[0], values[1], values[2]


def _provider_key(row: Row, field_name: str) -> str | None:
    value = row.get(field_name)
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _text(row: Row, *fields: str) -> str | None:
    for field_name in fields:
        value = row.get(field_name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _aware(value: object, warnings: list[str], label: str) -> datetime | None:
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


class OpenF1HttpClient:
    """Historical/free OpenF1 JSON client with a bounded timeout."""

    def __init__(self, base_url: str = "https://api.openf1.org/v1", timeout: float = 10.0) -> None:
        if not base_url.startswith("https://"):
            raise ProviderPermanentError("OpenF1 base_url must use https")
        if timeout <= 0:
            raise ProviderPermanentError("OpenF1 timeout must be positive")
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    def get_json(self, endpoint: str, params: Mapping[str, str | int]) -> Sequence[Row]:
        if endpoint not in ALL_ENDPOINTS:
            raise ProviderPermanentError(f"OpenF1 endpoint not allowed: {endpoint}")
        query = urlencode({key: str(value) for key, value in params.items()})
        url = f"{self._base_url}/{endpoint}"
        if query:
            url = f"{url}?{query}"
        request = Request(url, headers={"Accept": "application/json"})
        try:
            with urlopen(request, timeout=self._timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except TimeoutError as exc:
            raise ProviderTransientError("OpenF1 request timed out") from exc
        except OSError as exc:
            raise ProviderTransientError(
                f"OpenF1 request failed ({type(exc).__name__})"
            ) from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderPermanentError("OpenF1 response was not valid JSON") from exc
        if not isinstance(payload, list):
            raise ProviderPermanentError("OpenF1 response was not a JSON array")
        return [row for row in payload if isinstance(row, dict)]


def create_openf1_catalog(
    client: OpenF1Client | None = None,
    base_url: str = "https://api.openf1.org/v1",
    timeout: float = 10.0,
    clock: Callable[[], datetime] | None = None,
) -> OpenF1CatalogAdapter:
    """Build an adapter from an injected client or the historical HTTP client."""
    effective = client if client is not None else OpenF1HttpClient(base_url, timeout)
    return OpenF1CatalogAdapter(effective, clock)


def create_openf1_data(
    client: OpenF1DataClient | None = None,
    base_url: str = "https://api.openf1.org/v1",
    timeout: float = 10.0,
    clock: Callable[[], datetime] | None = None,
    max_samples: int = 10_000,
) -> OpenF1SessionDataAdapter:
    """Build a session-data adapter from an injected or historical HTTP client."""
    effective = client if client is not None else OpenF1HttpClient(base_url, timeout)
    return OpenF1SessionDataAdapter(effective, clock, max_samples)
