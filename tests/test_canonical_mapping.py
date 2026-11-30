"""Contract tests for canonical mapping and validation (DATA-008)."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from apex.data_platform.canonical import (
    CANONICAL_SCHEMA_VERSION,
    IngestionStatus,
    SessionStatus,
)
from apex.data_platform.mapping import (
    CanonicalMapper,
    ValidationLimits,
    map_fetch_result,
    provider_ref,
)
from apex.data_platform.persistence import InMemoryCanonicalRepository, LineageEntry
from apex.data_platform.ports import (
    DataClassification,
    FetchResult,
    ProviderDriver,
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
    source_ref,
)

NOW = datetime(2026, 9, 6, 11, 0, tzinfo=UTC)
SRC: SourceRef = source_ref(
    ProviderName.FASTF1,
    "2026-italian-grand-prix-race",
    NOW,
    raw_payload_ref="fastf1/abc123.json",
)


def _meeting() -> ProviderMeeting:
    return ProviderMeeting(
        provider=ProviderName.FASTF1,
        key="2026-italian-grand-prix",
        name="Italian Grand Prix",
        circuit="Monza",
        country="Italy",
        start_at=NOW,
        source_ref=SRC,
    )


def _session() -> ProviderSession:
    return ProviderSession(
        provider=ProviderName.FASTF1,
        key="2026-italian-grand-prix-race",
        meeting_key="2026-italian-grand-prix",
        session_type="Race",
        start_at=NOW,
        source_ref=SRC,
    )


def _driver() -> ProviderDriver:
    return ProviderDriver(
        provider=ProviderName.FASTF1,
        key="44",
        number=44,
        code="HAM",
        name="Lewis Hamilton",
        team_name="Ferrari",
        source_ref=SRC,
    )


def _lap() -> ProviderLap:
    return ProviderLap(
        provider=ProviderName.FASTF1,
        key="44-1",
        session_key=SRC.provider_key,
        driver_key="44",
        lap_number=1,
        lap_time_s=88.45,
        sector_times_s=(25.1, 30.2, 33.15),
        compound="SOFT",
        tyre_age_laps=1,
        source_ref=SRC,
    )


def _telemetry() -> ProviderTelemetrySample:
    return ProviderTelemetrySample(
        provider=ProviderName.FASTF1,
        session_key=SRC.provider_key,
        driver_key="44",
        timestamp_utc=NOW,
        speed_kph=310.5,
        throttle_pct=100,
        source_ref=SRC,
    )


def test_meeting_and_session_mapping_carries_provenance_and_explicit_status() -> None:
    mapper = CanonicalMapper(ingestion_run_id="run-1")

    meeting = mapper.map_meeting(_meeting(), "fastf1:season:2026")
    session = mapper.map_session(_session(), meeting.items[0].id)

    assert meeting.items[0].id == "fastf1:meeting:2026-italian-grand-prix"
    assert meeting.items[0].season_id == "fastf1:season:2026"
    assert meeting.items[0].circuit == "Monza"
    assert meeting.items[0].provider_refs == ("fastf1:2026-italian-grand-prix",)
    assert session.items[0].meeting_id == meeting.items[0].id
    assert session.items[0].status is SessionStatus.UNKNOWN
    assert session.items[0].classification is DataClassification.OBSERVED
    assert session.items[0].provenance.ingestion_run_id == "run-1"
    assert session.items[0].provenance.raw_payload_ref == "fastf1/abc123.json"
    assert session.items[0].provenance.source_timestamp == NOW
    assert session.items[0].schema_version == CANONICAL_SCHEMA_VERSION


def test_missing_parent_identifiers_are_quarantined() -> None:
    mapper = CanonicalMapper()

    meeting = mapper.map_meeting(_meeting(), "")
    session = mapper.map_session(_session(), "")

    assert meeting.items == ()
    assert meeting.issues[0].reason_code == "missing_identifier"
    assert meeting.issues[0].detail == "season_id"
    assert session.issues[0].detail == "meeting_id"
    assert meeting.partial is True


def test_lap_mapping_preserves_sectors_and_deduplicates_by_canonical_id() -> None:
    mapper = CanonicalMapper()
    session_id = "fastf1:session:2026-italian-grand-prix-race"

    first = mapper.map_lap(_lap(), session_id, "fastf1:driver:44")
    second = mapper.map_lap(_lap(), session_id, "fastf1:driver:44")

    assert len(first.items) == 1
    assert first.items[0].lap_time_s == 88.45
    assert first.items[0].sector1_s == 25.1
    assert first.items[0].sector3_s == 33.15
    assert first.items[0].validity_flags == ()
    assert second.items == ()
    assert second.issues[0].reason_code == "duplicate"


def test_lap_plausibility_limit_flags_outliers_without_deleting_them() -> None:
    mapper = CanonicalMapper(limits=ValidationLimits(max_lap_time_s=50.0))
    result = mapper.map_lap(
        _lap(), "fastf1:session:s1", "fastf1:driver:44"
    )

    assert result.items[0].lap_time_s == 88.45
    assert result.items[0].quality_flags[0].value == "out_of_range"
    assert any("plausibility limit" in warning for warning in result.warnings)


def test_missing_lap_channels_are_flagged_not_fabricated() -> None:
    provider_lap = _lap().model_copy(update={"lap_time_s": None, "sector_times_s": None})
    result = CanonicalMapper().map_lap(
        provider_lap, "fastf1:session:s1", "fastf1:driver:44"
    )

    assert result.items[0].lap_time_s is None
    assert result.items[0].sector1_s is None
    assert any(flag.value == "missing_channel" for flag in result.items[0].quality_flags)
    assert any("missing channel" in warning for warning in result.warnings)
    assert result.partial is True


def test_telemetry_mapping_uses_natural_key_and_flags_missing_channels() -> None:
    mapper = CanonicalMapper(limits=ValidationLimits(max_speed_kph=300.0))
    session_id = "fastf1:session:s1"
    driver_id = "fastf1:driver:44"

    first = mapper.map_telemetry(_telemetry(), session_id, driver_id)
    second = mapper.map_telemetry(_telemetry(), session_id, driver_id)

    assert first.items[0].id.startswith("fastf1:telemetry_sample:")
    assert first.items[0].timestamp_utc == NOW
    assert first.items[0].speed_kph == 310.5
    assert first.items[0].throttle_pct == 100
    assert first.items[0].brake_pct is None
    assert any(flag.value == "missing_channel" for flag in first.items[0].quality_flags)
    assert any(flag.value == "out_of_range" for flag in first.items[0].quality_flags)
    assert second.issues[0].reason_code == "duplicate"


def test_weather_pit_stint_and_race_control_map_explicit_fields() -> None:
    mapper = CanonicalMapper()
    session_id = "fastf1:session:s1"

    weather = mapper.map_weather(
        ProviderWeatherSample(
            provider=ProviderName.FASTF1,
            session_key=SRC.provider_key,
            timestamp_utc=NOW,
            air_temp_c=27.5,
            source_ref=SRC,
        ),
        session_id,
    )
    pit = mapper.map_pit_stop(
        ProviderPitStop(
            provider=ProviderName.FASTF1,
            session_key=SRC.provider_key,
            driver_key="44",
            lap_number=12,
            stop_duration_s=22.4,
            source_ref=SRC,
        ),
        session_id,
        "fastf1:driver:44",
    )
    stint = mapper.map_stint(
        ProviderStint(
            provider=ProviderName.FASTF1,
            session_key=SRC.provider_key,
            driver_key="44",
            stint_number=1,
            start_lap=1,
            end_lap=12,
            compound="SOFT",
            source_ref=SRC,
        ),
        session_id,
        "fastf1:driver:44",
    )
    event = mapper.map_race_control(
        ProviderRaceControlEvent(
            provider=ProviderName.FASTF1,
            session_key=SRC.provider_key,
            timestamp_utc=NOW,
            category="Flag",
            flag="YELLOW",
            driver_key="44",
            source_ref=SRC,
        ),
        session_id,
    )

    assert weather.items[0].air_temp_c == 27.5
    assert weather.items[0].track_temp_c is None
    assert pit.items[0].stop_duration_s == 22.4
    assert pit.items[0].lap_number == 12
    assert stint.items[0].compound == "SOFT"
    assert stint.items[0].end_lap == 12
    assert event.items[0].driver_id == "fastf1:driver:44"
    assert event.items[0].flag == "YELLOW"
    assert all(
        result.items[0].provenance.source_timestamp == NOW
        for result in (weather, pit, event)
    )


def test_invalid_canonical_entity_is_quarantined_with_field_reason_code() -> None:
    invalid_lap = _lap().model_copy(update={"lap_number": 0})
    result = CanonicalMapper().map_lap(
        invalid_lap, "fastf1:session:s1", "fastf1:driver:44"
    )

    assert result.items == ()
    assert result.issues[0].reason_code.startswith("invalid_fields=")
    assert result.issues[0].entity_type == "Lap"
    assert result.partial is True


def test_invalid_stint_range_is_quarantined_without_fabrication() -> None:
    invalid_stint = ProviderStint(
        provider=ProviderName.FASTF1,
        session_key=SRC.provider_key,
        driver_key="44",
        stint_number=2,
        start_lap=20,
        end_lap=5,
        source_ref=SRC,
    )
    result = CanonicalMapper().map_stint(
        invalid_stint, "fastf1:session:s1", "fastf1:driver:44"
    )

    assert result.items == ()
    assert result.issues[0].entity_type == "Stint"


def test_team_and_driver_mapping_are_explicit_about_missing_team_id() -> None:
    mapper = CanonicalMapper()

    team = mapper.map_team(_driver())
    driver = mapper.map_driver(_driver())
    no_team = mapper.map_driver(_driver().model_copy(update={"team_name": None}))

    assert team.items[0].name == "Ferrari"
    assert team.items[0].id == "fastf1:team:ferrari"
    assert driver.items[0].team_id is None
    assert any("unmapped reference: team" in warning for warning in driver.warnings)
    assert no_team.warnings == ()


def test_map_fetch_result_preserves_upstream_warnings_and_partial_state() -> None:
    upstream = FetchResult(
        items=(_telemetry(),), warnings=("upstream partial",), partial=True
    )
    mapper = CanonicalMapper()

    result = map_fetch_result(
        upstream,
        lambda item: mapper.map_telemetry(
            item, "fastf1:session:s1", "fastf1:driver:44"
        ),
    )

    assert len(result.items) == 1
    assert "upstream partial" in result.warnings
    assert result.partial is True


def test_ingestion_run_helper_has_no_implicit_counts_or_completion() -> None:
    mapper = CanonicalMapper()
    run = mapper.ingestion_run(
        "run-1", ProviderName.FASTF1, SRC.provider_key, NOW, IngestionStatus.RUNNING
    )

    assert run.status is IngestionStatus.RUNNING
    assert run.counts == {}
    assert run.finished_at is None


def test_validation_limits_reject_invalid_configuration() -> None:
    with pytest.raises(ValidationError):
        ValidationLimits(max_speed_kph=0)

    with pytest.raises(ValidationError):
        ValidationLimits(max_gear=-1)


def test_provider_ref_is_stable_and_provider_scoped() -> None:
    assert provider_ref(ProviderName.FASTF1, "44") == "fastf1:44"
    assert provider_ref(ProviderName.OPENF1, "44") == "openf1:44"


def test_mapped_entities_are_accepted_by_canonical_repository() -> None:
    mapper = CanonicalMapper(ingestion_run_id="run-1")
    mapped = mapper.map_meeting(_meeting(), "fastf1:season:2026")
    entity = mapped.items[0]
    repository = InMemoryCanonicalRepository()

    assert repository.upsert(entity) is True
    assert repository.upsert(entity) is False
    assert repository.get("Meeting", entity.id) == entity

    repository.record_lineage(
        LineageEntry(
            entity_type="Meeting",
            entity_id=entity.id,
            provider=entity.provenance.provider,
            raw_payload_ref=str(entity.provenance.raw_payload_ref),
            ingestion_run_id="run-1",
            recorded_at=NOW,
        )
    )
    lineage = repository.lineage_for(entity.id)
    assert len(lineage) == 1
    assert lineage[0].mapping_version == CANONICAL_SCHEMA_VERSION
