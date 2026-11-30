"""Contract tests for canonical domain schemas (DATA-004)."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from apex.data_platform.canonical import (
    CANONICAL_SCHEMA_VERSION,
    DataIngestionRun,
    IngestionStatus,
    Lap,
    Metric,
    QualityFlag,
    Session,
    Stint,
    TelemetrySample,
    canonical_id,
    observed_provenance,
)
from apex.data_platform.ports import DataClassification, ProviderName

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
PROV = observed_provenance(ProviderName.FASTF1, "session-1", NOW)


def test_canonical_ids_are_deterministic_and_provider_scoped() -> None:
    fastf1 = canonical_id(ProviderName.FASTF1, "session", "s1")
    openf1 = canonical_id(ProviderName.OPENF1, "session", "s1")

    assert fastf1 == "fastf1:session:s1"
    assert fastf1 != openf1
    assert fastf1 == canonical_id(ProviderName.FASTF1, "session", "s1")


def test_provenance_records_observed_lineage() -> None:
    assert PROV.provider is ProviderName.FASTF1
    assert PROV.provider_entity_id == "session-1"
    assert PROV.source_timestamp == NOW
    assert PROV.mapping_version == CANONICAL_SCHEMA_VERSION
    assert PROV.raw_payload_ref is None


def test_session_requires_timezone_aware_timestamps() -> None:
    session = Session(id="s1", meeting_id="m1", session_type="Race", provenance=PROV)
    assert session.status.value == "unknown"
    assert session.schema_version == CANONICAL_SCHEMA_VERSION
    assert session.classification is DataClassification.NORMALIZED

    with pytest.raises(ValidationError):
        Session(
            id="s2",
            meeting_id="m1",
            session_type="Race",
            start_at=datetime(2026, 9, 6, 13, 0),
            provenance=PROV,
        )


def test_telemetry_channels_are_optional_but_bounded() -> None:
    sample = TelemetrySample(
        id="t1", session_id="s1", driver_id="d1", timestamp_utc=NOW, provenance=PROV
    )
    assert sample.speed_kph is None
    assert sample.throttle_pct is None
    assert sample.x is None

    with pytest.raises(ValidationError):
        TelemetrySample(
            id="t2",
            session_id="s1",
            driver_id="d1",
            timestamp_utc=NOW,
            throttle_pct=101,
            provenance=PROV,
        )


def test_lap_validates_duration_and_carries_quality_flags() -> None:
    lap = Lap(
        id="l1",
        session_id="s1",
        driver_id="d1",
        lap_number=1,
        lap_time_s=88.45,
        quality_flags=(QualityFlag.MAPPING_WARNING,),
        provenance=PROV,
    )
    assert lap.lap_time_s == 88.45
    assert lap.quality_flags == (QualityFlag.MAPPING_WARNING,)

    with pytest.raises(ValidationError):
        Lap(
            id="l2",
            session_id="s1",
            driver_id="d1",
            lap_number=0,
            provenance=PROV,
        )


def test_stint_rejects_reversed_lap_range() -> None:
    with pytest.raises(ValidationError, match="must not precede"):
        Stint(
            id="st1",
            session_id="s1",
            driver_id="d1",
            stint_number=1,
            start_lap=10,
            end_lap=2,
            provenance=PROV,
        )


def test_ingestion_run_tracks_counts_and_status() -> None:
    run = DataIngestionRun(
        id="run-1",
        provider=ProviderName.OPENF1,
        session_ref="9001",
        started_at=NOW,
        finished_at=NOW,
        status=IngestionStatus.PARTIAL,
        counts={"laps": 10, "telemetry": 0},
        warnings=("missing channel",),
    )
    assert run.status is IngestionStatus.PARTIAL
    assert run.counts["laps"] == 10


def test_metric_envelope_requires_method_and_sources() -> None:
    metric = Metric(
        value=1.25,
        unit="s",
        method_version="delta-v1",
        source_refs=("lap-1", "lap-2"),
        uncertainty=(-0.1, 0.1),
    )
    assert metric.unit == "s"
    assert metric.source_refs == ("lap-1", "lap-2")

    with pytest.raises(ValidationError):
        Metric(value=1.0, unit="s", method_version="v1", source_refs=())

    with pytest.raises(ValidationError, match="lower bound"):
        Metric(
            value=1.0,
            unit="s",
            method_version="v1",
            source_refs=("x",),
            uncertainty=(0.5, -0.5),
        )


def test_models_reject_unknown_fields_and_are_immutable() -> None:
    with pytest.raises(ValidationError):
        Session(
            id="s1",
            meeting_id="m1",
            session_type="Race",
            provenance=PROV,
            unexpected="value",
        )

    session = Session(id="s1", meeting_id="m1", session_type="Race", provenance=PROV)
    with pytest.raises(ValidationError):
        session.meeting_id = "other"  # type: ignore[misc]


def test_quality_flag_vocabulary_matches_blueprint() -> None:
    assert {flag.value for flag in QualityFlag} == {
        "missing_channel",
        "sparse_samples",
        "timestamp_gap",
        "duplicate",
        "out_of_range",
        "source_conflict",
        "estimated_value",
        "mapping_warning",
    }
