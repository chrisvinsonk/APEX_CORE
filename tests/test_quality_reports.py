"""Contract tests for session coverage and data-quality reports (DATA-010)."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from apex.data_platform.canonical import (
    DataIngestionRun,
    IngestionStatus,
    Lap,
    PitStop,
    QualityFlag,
    RaceControlEvent,
    Session,
    Stint,
    TelemetrySample,
    WeatherSample,
    observed_provenance,
)
from apex.data_platform.ingestion import IngestionReport
from apex.data_platform.mapping import MappingIssue
from apex.data_platform.persistence import InMemoryCanonicalRepository
from apex.data_platform.ports import ProviderEntityRef, ProviderName
from apex.data_platform.quality import CoverageExpectation, QualityReporter, report_from_ref

NOW = datetime(2026, 9, 6, 11, 0, tzinfo=UTC)
SESSION_ID = "fastf1:session:2026-italian-grand-prix-race"
DRIVER_ID = "fastf1:driver:44"


def _provenance(key: str) -> dict[str, object]:
    return observed_provenance(ProviderName.FASTF1, key, NOW).model_dump()


def _session() -> Session:
    return Session.model_validate(
        {
            "id": SESSION_ID,
            "meeting_id": "fastf1:meeting:2026-italian-grand-prix",
            "session_type": "Race",
            "provenance": _provenance("session"),
        }
    )


def _lap(flags: tuple[QualityFlag, ...] = ()) -> Lap:
    return Lap.model_validate(
        {
            "id": "fastf1:lap:1",
            "session_id": SESSION_ID,
            "driver_id": DRIVER_ID,
            "lap_number": 1,
            "lap_time_s": 88.45,
            "sector1_s": 25.1,
            "sector2_s": 30.2,
            "sector3_s": 33.15,
            "quality_flags": flags,
            "validity_flags": flags,
            "provenance": _provenance("lap"),
        }
    )


def _telemetry(timestamp: datetime, flags: tuple[QualityFlag, ...] = ()) -> TelemetrySample:
    return TelemetrySample.model_validate(
        {
            "id": f"fastf1:telemetry:{timestamp.isoformat()}",
            "session_id": SESSION_ID,
            "driver_id": DRIVER_ID,
            "timestamp_utc": timestamp,
            "speed_kph": 310.5,
            "throttle_pct": 100,
            "brake_pct": 0,
            "rpm": 12000,
            "gear": 8,
            "drs_state": True,
            "quality_flags": flags,
            "provenance": _provenance("telemetry"),
        }
    )


def _weather() -> WeatherSample:
    return WeatherSample.model_validate(
        {
            "id": "fastf1:weather:1",
            "session_id": SESSION_ID,
            "timestamp_utc": NOW,
            "air_temp_c": 27.5,
            "track_temp_c": 41.2,
            "humidity_pct": 54,
            "provenance": _provenance("weather"),
        }
    )


def _pit() -> PitStop:
    return PitStop.model_validate(
        {
            "id": "fastf1:pit:1",
            "session_id": SESSION_ID,
            "driver_id": DRIVER_ID,
            "lap_number": 12,
            "stop_duration_s": 22.4,
            "provenance": _provenance("pit"),
        }
    )


def _stint() -> Stint:
    return Stint.model_validate(
        {
            "id": "fastf1:stint:1",
            "session_id": SESSION_ID,
            "driver_id": DRIVER_ID,
            "stint_number": 1,
            "start_lap": 1,
            "end_lap": 12,
            "compound": "SOFT",
            "provenance": _provenance("stint"),
        }
    )


def _race_control() -> RaceControlEvent:
    return RaceControlEvent.model_validate(
        {
            "id": "fastf1:race-control:1",
            "session_id": SESSION_ID,
            "timestamp_utc": NOW,
            "category": "Flag",
            "flag": "YELLOW",
            "provenance": _provenance("race-control"),
        }
    )


def _expectation(**overrides: object) -> CoverageExpectation:
    values: dict[str, object] = {
        "provider": ProviderName.FASTF1,
        "session_id": SESSION_ID,
        "driver_ids": (DRIVER_ID,),
        "min_telemetry_samples": 1,
        "max_telemetry_gap_s": 5.0,
    }
    values.update(overrides)
    return CoverageExpectation.model_validate(values)


def _run(
    status: IngestionStatus = IngestionStatus.COMPLETED,
    issues: tuple[MappingIssue, ...] = (),
    warnings: tuple[str, ...] = (),
) -> IngestionReport:
    return IngestionReport(
        run=DataIngestionRun(
            id="run-1",
            provider=ProviderName.FASTF1,
            session_ref=SESSION_ID,
            started_at=NOW,
            finished_at=NOW,
            status=status,
            warnings=warnings,
        ),
        issues=issues,
        committed=True,
    )


def _full_repository() -> InMemoryCanonicalRepository:
    repository = InMemoryCanonicalRepository()
    for entity in (
        _session(),
        _lap(),
        _telemetry(NOW),
        _weather(),
        _pit(),
        _stint(),
        _race_control(),
    ):
        repository.upsert(entity)
    return repository


def test_full_session_coverage_is_complete_and_not_partial() -> None:
    reporter = QualityReporter(_full_repository(), clock=lambda: NOW)

    report = reporter.build(_expectation())

    assert report.provider is ProviderName.FASTF1
    assert report.generated_at == NOW
    assert report.entity_counts == {
        "Lap": 1,
        "PitStop": 1,
        "RaceControlEvent": 1,
        "Session": 1,
        "Stint": 1,
        "TelemetrySample": 1,
        "WeatherSample": 1,
    }
    assert report.missing_entity_types == ()
    assert report.driver_entity_counts[DRIVER_ID] == {
        "Lap": 1,
        "PitStop": 1,
        "Stint": 1,
        "TelemetrySample": 1,
    }
    assert report.missing_driver_entities == ()
    assert report.partial is False


def test_missing_entities_and_drivers_are_explicit_not_imputed() -> None:
    repository = InMemoryCanonicalRepository()
    repository.upsert(_session())
    repository.upsert(_lap())

    report = QualityReporter(repository, clock=lambda: NOW).build(
        _expectation(driver_ids=(DRIVER_ID, "fastf1:driver:1"))
    )

    assert "TelemetrySample" in report.missing_entity_types
    assert "WeatherSample" in report.missing_entity_types
    assert f"{DRIVER_ID}:TelemetrySample" in report.missing_driver_entities
    assert "fastf1:driver:1:Lap" in report.missing_driver_entities
    assert report.partial is True


def test_flags_issues_and_run_warnings_are_aggregated() -> None:
    repository = _full_repository()
    repository.upsert(
        _lap(flags=(QualityFlag.MISSING_CHANNEL, QualityFlag.OUT_OF_RANGE))
    )
    repository.upsert(_telemetry(NOW, flags=(QualityFlag.OUT_OF_RANGE,)))
    issue = MappingIssue(
        provider=ProviderName.FASTF1,
        provider_key="lap-1",
        entity_type="Lap",
        reason_code="invalid_fields=lap_time_s",
    )

    report = QualityReporter(repository, clock=lambda: NOW).build(
        _expectation(),
        runs=(
            _run(
                status=IngestionStatus.PARTIAL,
                issues=(issue,),
                warnings=("upstream partial",),
            ),
        ),
    )

    assert report.flag_counts["missing_channel"] == 2
    assert report.flag_counts["out_of_range"] == 3
    assert report.issue_counts == {"Lap:invalid_fields=lap_time_s": 1}
    assert "upstream partial" in report.warnings
    assert any(warning.startswith("missing_channel_entities=") for warning in report.warnings)
    assert report.partial is True


def test_telemetry_gap_and_sparse_samples_are_reported() -> None:
    repository = _full_repository()
    repository.upsert(_telemetry(NOW + timedelta(seconds=10)))

    report = QualityReporter(repository, clock=lambda: NOW).build(
        _expectation(min_telemetry_samples=3, max_telemetry_gap_s=5.0)
    )

    assert any(warning.startswith("timestamp_gap_seconds=10.0") for warning in report.warnings)
    assert any(warning.startswith("sparse_samples observed=2") for warning in report.warnings)
    assert report.flag_counts["timestamp_gap"] == 1
    assert report.flag_counts["sparse_samples"] == 1
    assert report.partial is True


def test_expectation_rejects_unknown_entity_types_and_invalid_limits() -> None:
    with pytest.raises(ValidationError, match="unsupported reportable entity types"):
        _expectation(entity_types=("Driver",))

    with pytest.raises(ValidationError):
        _expectation(max_examples=0)


def test_report_from_ref_uses_provider_reference() -> None:
    reporter = QualityReporter(_full_repository(), clock=lambda: NOW)
    ref = ProviderEntityRef(provider=ProviderName.FASTF1, key="2026-italian-grand-prix-race")

    report = report_from_ref(reporter, ref, SESSION_ID)

    assert report.provider is ProviderName.FASTF1
    assert report.session_id == SESSION_ID
