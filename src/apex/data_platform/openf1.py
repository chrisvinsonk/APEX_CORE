"""OpenF1 session catalog adapter.

The adapter talks to a narrow JSON client protocol so tests use fixtures rather
than the network. Historical/free endpoints are the default; no sponsored live
feature or credential handling is implemented here.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Protocol, TypeVar, runtime_checkable
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from apex.data_platform.ports import (
    CatalogFilters,
    FetchResult,
    ProviderDriver,
    ProviderEntityRef,
    ProviderMeeting,
    ProviderName,
    ProviderPermanentError,
    ProviderSession,
    ProviderTransientError,
    SourceRef,
    source_ref,
)
from apex.platform.logging import get_correlation_id

Row = Mapping[str, object]
T = TypeVar("T")
LOG = logging.getLogger("apex.data_platform.openf1")
ENDPOINTS = frozenset({"meetings", "sessions", "drivers"})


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
        if endpoint not in ENDPOINTS:
            raise ProviderPermanentError(f"OpenF1 endpoint not allowed: {endpoint}")
        try:
            return self._client.get_json(endpoint, params)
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
        if endpoint not in ENDPOINTS:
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
