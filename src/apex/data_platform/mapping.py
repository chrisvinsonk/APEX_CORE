"""Canonical mapping and validation for provider-neutral DTOs.

Mapping is deterministic: provider DTOs become frozen canonical entities with
stable IDs, provenance and explicit quality flags. Missing upstream values stay
``None``; invalid entities are quarantined as typed issues with sanitized reason
codes rather than silently discarded or silently changed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

from apex.data_platform.canonical import (
    CANONICAL_SCHEMA_VERSION,
    DataIngestionRun,
    Driver,
    IngestionStatus,
    Lap,
    Meeting,
    PitStop,
    QualityFlag,
    RaceControlEvent,
    Session,
    SessionStatus,
    Stint,
    Team,
    TelemetrySample,
    WeatherSample,
    canonical_id,
    observed_provenance,
)
from apex.data_platform.ports import (
    DataClassification,
    FetchResult,
    ProviderDriver,
    ProviderEntityRef,
    ProviderLap,
    ProviderMeeting,
    ProviderName,
    ProviderPitStop,
    ProviderRaceControlEvent,
    ProviderSession,
    ProviderStint,
    ProviderTelemetrySample,
    ProviderWeatherSample,
    SourceRef,
    StrictModel,
)

P = TypeVar("P", bound=BaseModel)
T = TypeVar("T", bound=BaseModel)


class ValidationLimits(StrictModel):
    """Local plausibility thresholds; values above them are flagged, not deleted."""

    max_lap_time_s: float = 300.0
    max_speed_kph: float = 450.0
    max_rpm: float = 20_000.0
    max_gear: int = 20

    def model_post_init(self, __context: object) -> None:
        if min(self.max_lap_time_s, self.max_speed_kph, self.max_rpm) <= 0:
            raise ValueError("validation limits must be positive")
        if self.max_gear < 0:
            raise ValueError("max_gear must not be negative")


class MappingIssue(StrictModel):
    """A quarantined provider record with a sanitized reason code."""

    provider: ProviderName
    provider_key: str
    entity_type: str
    reason_code: str
    detail: str = ""


class MappingResult(StrictModel, Generic[T]):
    """Mapped canonical entities, quarantined issues and explicit warnings."""

    items: tuple[T, ...] = ()
    issues: tuple[MappingIssue, ...] = ()
    warnings: tuple[str, ...] = ()
    partial: bool = False


def provider_ref(provider: ProviderName, key: str) -> str:
    """Stable provider-qualified reference stored on canonical entities."""
    return f"{provider.value}:{key}"


def _source_timestamp(source_ref: SourceRef, event_timestamp: datetime | None) -> datetime:
    return event_timestamp if event_timestamp is not None else source_ref.retrieved_at


def _reason_code(error: ValidationError) -> str:
    fields: set[str] = set()
    for item in error.errors():
        location = item.get("loc") or ("unknown",)
        fields.add(str(location[-1]))
    return "invalid_fields=" + ",".join(sorted(fields)) if fields else "invalid_payload"


class CanonicalMapper:
    """Stateless-per-entity mapping with per-run duplicate detection."""

    def __init__(
        self,
        ingestion_run_id: str | None = None,
        limits: ValidationLimits | None = None,
    ) -> None:
        self._ingestion_run_id = ingestion_run_id
        self._limits = limits if limits is not None else ValidationLimits()
        self._seen: set[tuple[str, str]] = set()

    @property
    def limits(self) -> ValidationLimits:
        return self._limits

    def map_meeting(
        self, meeting: ProviderMeeting, season_id: str
    ) -> MappingResult[Meeting]:
        if not season_id:
            return self._issue_result(
                meeting.source_ref, "Meeting", "missing_identifier", "season_id"
            )
        entity = self._build(
            Meeting,
            meeting.source_ref,
            canonical_id(meeting.provider, "meeting", meeting.key),
            {
                "season_id": season_id,
                "name": meeting.name,
                "circuit": meeting.circuit,
                "country": meeting.country,
                "start_at": meeting.start_at,
                "end_at": meeting.end_at,
                "provider_refs": (provider_ref(meeting.provider, meeting.key),),
            },
        )
        return entity

    def map_session(
        self, session: ProviderSession, meeting_id: str
    ) -> MappingResult[Session]:
        if not meeting_id:
            return self._issue_result(
                session.source_ref, "Session", "missing_identifier", "meeting_id"
            )
        # Upstream status is not available; UNKNOWN is explicit, not an inference.
        return self._build(
            Session,
            session.source_ref,
            canonical_id(session.provider, "session", session.key),
            {
                "meeting_id": meeting_id,
                "session_type": session.session_type,
                "name": session.name,
                "start_at": session.start_at,
                "end_at": session.end_at,
                "status": SessionStatus.UNKNOWN,
                "provider_refs": (provider_ref(session.provider, session.key),),
            },
        )

    def map_team(self, driver: ProviderDriver) -> MappingResult[Team]:
        if driver.team_name is None:
            return MappingResult()
        return self._build(
            Team,
            driver.source_ref,
            canonical_id(driver.provider, "team", _slug(driver.team_name)),
            {"name": driver.team_name},
        )

    def map_driver(
        self, driver: ProviderDriver, team_id: str | None = None
    ) -> MappingResult[Driver]:
        warnings: list[str] = []
        if driver.team_name is not None and team_id is None:
            warnings.append("unmapped reference: team")
        return self._build(
            Driver,
            driver.source_ref,
            canonical_id(driver.provider, "driver", driver.key),
            {
                "number": driver.number,
                "code": driver.code,
                "name": driver.name,
                "team_id": team_id,
                "season_validity": (),
            },
            warnings=warnings,
        )

    def map_lap(
        self, lap: ProviderLap, session_id: str, driver_id: str
    ) -> MappingResult[Lap]:
        if not session_id or not driver_id:
            return self._issue_result(
                lap.source_ref, "Lap", "missing_identifier", "session_id,driver_id"
            )
        flags, warnings = _channel_flags(
            {"lap_time_s": lap.lap_time_s, "sector_times_s": lap.sector_times_s}
        )
        if lap.lap_time_s is not None and lap.lap_time_s > self._limits.max_lap_time_s:
            flags = _with_flag(flags, "out_of_range")
            warnings.append("lap_time_s above configured plausibility limit")
        sectors = lap.sector_times_s or (None, None, None)
        return self._build(
            Lap,
            lap.source_ref,
            canonical_id(lap.provider, "lap", lap.key),
            {
                "session_id": session_id,
                "driver_id": driver_id,
                "lap_number": lap.lap_number,
                "lap_time_s": lap.lap_time_s,
                "sector1_s": sectors[0],
                "sector2_s": sectors[1],
                "sector3_s": sectors[2],
                "compound": lap.compound,
                "tyre_age_laps": lap.tyre_age_laps,
                "is_pit_in": lap.is_pit_in,
                "is_pit_out": lap.is_pit_out,
                "quality_flags": flags,
                "validity_flags": flags,
            },
            source_timestamp=lap.source_ref.retrieved_at,
            warnings=warnings,
        )

    def map_telemetry(
        self,
        sample: ProviderTelemetrySample,
        session_id: str,
        driver_id: str,
    ) -> MappingResult[TelemetrySample]:
        if not session_id or not driver_id:
            return self._issue_result(
                sample.source_ref, "TelemetrySample", "missing_identifier", "session_id,driver_id"
            )
        flags, warnings = _channel_flags(
            {
                "speed_kph": sample.speed_kph,
                "throttle_pct": sample.throttle_pct,
                "brake_pct": sample.brake_pct,
                "rpm": sample.rpm,
                "gear": sample.gear,
                "drs_state": sample.drs_state,
            }
        )
        if sample.speed_kph is not None and sample.speed_kph > self._limits.max_speed_kph:
            flags = _with_flag(flags, "out_of_range")
            warnings.append("speed_kph above configured plausibility limit")
        if sample.rpm is not None and sample.rpm > self._limits.max_rpm:
            flags = _with_flag(flags, "out_of_range")
            warnings.append("rpm above configured plausibility limit")
        natural_key = (
            f"{sample.session_key}:{sample.driver_key}:{sample.timestamp_utc.isoformat()}"
        )
        return self._build(
            TelemetrySample,
            sample.source_ref,
            canonical_id(sample.provider, "telemetry_sample", natural_key),
            {
                "session_id": session_id,
                "driver_id": driver_id,
                "timestamp_utc": sample.timestamp_utc,
                "speed_kph": sample.speed_kph,
                "throttle_pct": sample.throttle_pct,
                "brake_pct": sample.brake_pct,
                "rpm": sample.rpm,
                "gear": sample.gear,
                "drs_state": sample.drs_state,
                "x": sample.x,
                "y": sample.y,
                "z": sample.z,
                "quality_flags": flags,
            },
            source_timestamp=sample.timestamp_utc,
            warnings=warnings,
        )

    def map_weather(
        self, sample: ProviderWeatherSample, session_id: str
    ) -> MappingResult[WeatherSample]:
        if not session_id:
            return self._issue_result(
                sample.source_ref, "WeatherSample", "missing_identifier", "session_id"
            )
        flags, warnings = _channel_flags(
            {
                "air_temp_c": sample.air_temp_c,
                "track_temp_c": sample.track_temp_c,
                "humidity_pct": sample.humidity_pct,
                "pressure": sample.pressure,
                "wind_speed": sample.wind_speed,
                "wind_direction": sample.wind_direction,
                "rainfall": sample.rainfall,
            }
        )
        natural_key = f"{sample.session_key}:{sample.timestamp_utc.isoformat()}"
        return self._build(
            WeatherSample,
            sample.source_ref,
            canonical_id(sample.provider, "weather_sample", natural_key),
            {
                "session_id": session_id,
                "timestamp_utc": sample.timestamp_utc,
                "air_temp_c": sample.air_temp_c,
                "track_temp_c": sample.track_temp_c,
                "humidity_pct": sample.humidity_pct,
                "pressure": sample.pressure,
                "wind_speed": sample.wind_speed,
                "wind_direction": sample.wind_direction,
                "rainfall": sample.rainfall,
                "quality_flags": flags,
            },
            source_timestamp=sample.timestamp_utc,
            warnings=warnings,
        )

    def map_pit_stop(
        self, stop: ProviderPitStop, session_id: str, driver_id: str
    ) -> MappingResult[PitStop]:
        if not session_id or not driver_id:
            return self._issue_result(
                stop.source_ref, "PitStop", "missing_identifier", "session_id,driver_id"
            )
        flags, warnings = _channel_flags({"stop_duration_s": stop.stop_duration_s})
        natural_key = f"{stop.session_key}:{stop.driver_key}:{stop.lap_number}:pit"
        return self._build(
            PitStop,
            stop.source_ref,
            canonical_id(stop.provider, "pit_stop", natural_key),
            {
                "session_id": session_id,
                "driver_id": driver_id,
                "lap_number": stop.lap_number,
                "stop_duration_s": stop.stop_duration_s,
                "lane_duration_s": stop.lane_duration_s,
                "timestamp_utc": stop.timestamp_utc,
                "quality_flags": flags,
            },
            source_timestamp=stop.timestamp_utc,
            warnings=warnings,
        )

    def map_stint(
        self, stint: ProviderStint, session_id: str, driver_id: str
    ) -> MappingResult[Stint]:
        if not session_id or not driver_id:
            return self._issue_result(
                stint.source_ref, "Stint", "missing_identifier", "session_id,driver_id"
            )
        natural_key = f"{stint.session_key}:{stint.driver_key}:{stint.stint_number}"
        return self._build(
            Stint,
            stint.source_ref,
            canonical_id(stint.provider, "stint", natural_key),
            {
                "session_id": session_id,
                "driver_id": driver_id,
                "stint_number": stint.stint_number,
                "compound": stint.compound,
                "start_lap": stint.start_lap,
                "end_lap": stint.end_lap,
                "tyre_age_start": stint.tyre_age_start,
            },
        )

    def map_race_control(
        self, event: ProviderRaceControlEvent, session_id: str
    ) -> MappingResult[RaceControlEvent]:
        if not session_id:
            return self._issue_result(
                event.source_ref, "RaceControlEvent", "missing_identifier", "session_id"
            )
        natural_key = (
            f"{event.session_key}:{event.timestamp_utc.isoformat()}:"
            f"{event.category or 'event'}"
        )
        return self._build(
            RaceControlEvent,
            event.source_ref,
            canonical_id(event.provider, "race_control_event", natural_key),
            {
                "session_id": session_id,
                "timestamp_utc": event.timestamp_utc,
                "category": event.category,
                "flag": event.flag,
                "message": event.message,
                "driver_id": (
                    canonical_id(event.provider, "driver", event.driver_key)
                    if event.driver_key is not None
                    else None
                ),
                "lap_number": event.lap_number,
            },
            source_timestamp=event.timestamp_utc,
        )

    @staticmethod
    def ingestion_run(
        run_id: str,
        provider: ProviderName,
        session_ref: str,
        started_at: datetime,
        status: IngestionStatus,
    ) -> DataIngestionRun:
        """Create an ingestion record without inferring counts or completion."""
        return DataIngestionRun(
            id=run_id,
            provider=provider,
            session_ref=session_ref,
            started_at=started_at,
            status=status,
        )

    def _build(
        self,
        model: type[T],
        source: SourceRef,
        entity_id: str,
        fields: Mapping[str, object],
        *,
        source_timestamp: datetime | None = None,
        warnings: Iterable[str] = (),
    ) -> MappingResult[T]:
        key = (model.__name__, entity_id)
        all_warnings = list(warnings)
        if key in self._seen:
            issue = MappingIssue(
                provider=source.provider,
                provider_key=source.provider_key,
                entity_type=model.__name__,
                reason_code="duplicate",
                detail="entity_id",
            )
            return MappingResult(issues=(issue,), warnings=tuple(all_warnings), partial=True)
        provenance = observed_provenance(
            source.provider,
            source.provider_key,
            _source_timestamp(source, source_timestamp),
            source.raw_payload_ref,
        ).model_copy(update={"ingestion_run_id": self._ingestion_run_id})
        try:
            entity = model.model_validate(
                {
                    "id": entity_id,
                    "schema_version": CANONICAL_SCHEMA_VERSION,
                    "classification": DataClassification.OBSERVED,
                    "provenance": provenance,
                    **dict(fields),
                }
            )
        except ValidationError as exc:
            issue = MappingIssue(
                provider=source.provider,
                provider_key=source.provider_key,
                entity_type=model.__name__,
                reason_code=_reason_code(exc),
            )
            return MappingResult(issues=(issue,), warnings=tuple(all_warnings), partial=True)
        self._seen.add(key)
        return MappingResult(
            items=(entity,),
            warnings=tuple(all_warnings),
            partial=bool(all_warnings),
        )

    def _issue_result(
        self, source: SourceRef, entity_type: str, reason_code: str, detail: str
    ) -> MappingResult[T]:
        return MappingResult(
            issues=(
                MappingIssue(
                    provider=source.provider,
                    provider_key=source.provider_key,
                    entity_type=entity_type,
                    reason_code=reason_code,
                    detail=detail,
                ),
            ),
            partial=True,
        )


def map_fetch_result(
    result: FetchResult[P], map_item: Callable[[P], MappingResult[T]]
) -> MappingResult[T]:
    """Map a provider fetch result while preserving upstream warnings."""
    items: list[T] = []
    issues: list[MappingIssue] = []
    warnings = list(result.warnings)
    for item in result.items:
        mapped = map_item(item)
        items.extend(mapped.items)
        issues.extend(mapped.issues)
        warnings.extend(mapped.warnings)
    return MappingResult(
        items=tuple(items),
        issues=tuple(issues),
        warnings=tuple(warnings),
        partial=result.partial or bool(issues) or bool(warnings),
    )


def _channel_flags(
    values: Mapping[str, object], strict: bool = True
) -> tuple[tuple[QualityFlag, ...], list[str]]:
    flags: list[QualityFlag] = []
    warnings: list[str] = []
    for name, value in values.items():
        if value is None:
            if strict:
                if QualityFlag.MISSING_CHANNEL not in flags:
                    flags.append(QualityFlag.MISSING_CHANNEL)
                warnings.append(f"missing channel: {name}")
            else:
                warnings.append(f"unmapped reference: {name}")
    return tuple(flags), warnings


def _with_flag(flags: tuple[QualityFlag, ...], flag: str) -> tuple[QualityFlag, ...]:
    resolved = QualityFlag(flag)
    if resolved in flags:
        return flags
    return (*flags, resolved)


def _slug(value: str) -> str:
    lowered = value.casefold().strip()
    return "-".join(part for part in lowered.replace("/", "-").split() if part) or "unknown"


__all__ = [
    "CANONICAL_SCHEMA_VERSION",
    "CanonicalMapper",
    "DataClassification",
    "DataIngestionRun",
    "MappingIssue",
    "MappingResult",
    "ProviderEntityRef",
    "ValidationLimits",
    "map_fetch_result",
    "provider_ref",
]
