"""FastF1 session catalog adapter.

The adapter depends on a narrow client protocol, not on a provider SDK import at
module load time. An optional SDK-backed client is constructed lazily and fails
with an actionable error when FastF1 is not installed. All live access is
operator-triggered; the test suite uses fake clients and committed fixtures.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, TypeVar, runtime_checkable

from apex.data_platform.ports import (
    CatalogFilters,
    FetchResult,
    ProviderDriver,
    ProviderEntityRef,
    ProviderError,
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


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")


def _text(row: Row, *fields: str) -> str | None:
    for field_name in fields:
        value = row.get(field_name)
        if isinstance(value, str) and value.strip():
            return value.strip()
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


def create_fastf1_catalog(
    client: FastF1Client | None = None,
    cache_dir: Path | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FastF1CatalogAdapter:
    """Build an adapter from an injected client or a lazy SDK client."""
    effective = client if client is not None else FastF1SdkClient(cache_dir=cache_dir)
    return FastF1CatalogAdapter(effective, clock)
