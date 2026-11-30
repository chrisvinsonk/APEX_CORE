"""Fixture-backed ingestion integration tests (DATA-012).

These tests exercise the real OpenF1 adapters, the real ingestion orchestrator
and the file-backed repositories together. Provider responses come only from
checked-in JSON fixtures through a fake client: no live provider is contacted.
The suite is the executable evidence for the Stage 1 data exit gate.
"""

import json
import logging
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from apex.data_platform.canonical import IngestionStatus, QualityFlag, canonical_id
from apex.data_platform.ingestion import IngestionRequest, SessionIngestor
from apex.data_platform.openf1 import OpenF1CatalogAdapter, OpenF1SessionDataAdapter
from apex.data_platform.persistence import (
    ENTITY_TYPES,
    FileSystemCanonicalRepository,
    FileSystemRawPayloadStore,
)
from apex.data_platform.ports import (
    ProviderEntityRef,
    ProviderName,
)
from apex.data_platform.quality import CoverageExpectation, QualityReporter

FIXTURES = Path(__file__).parent / "fixtures" / "openf1"
NOW = datetime(2026, 9, 6, 14, 0, tzinfo=UTC)
SESSION_KEY = "9001"
MEETING_KEY = "1250"
DRIVER_KEY = "44"
SESSION_ID = canonical_id(ProviderName.OPENF1, "session", SESSION_KEY)
DRIVER_ID = canonical_id(ProviderName.OPENF1, "driver", DRIVER_KEY)
RAW_KEYS: dict[str, str] = {
    "meetings": "meetings.json",
    "sessions": "sessions.json",
    "drivers": "drivers.json",
    "laps": "laps.json",
    "car_telemetry:44": "car_telemetry.json",
    "weather": "weather.json",
    "race_control": "race_control.json",
    "pit": "pit.json",
    "stints": "stints.json",
}


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _rows(name: str) -> list[dict[str, Any]]:
    return json.loads(_text(name))


def _raw_payloads() -> dict[str, str]:
    return {key: _text(filename) for key, filename in RAW_KEYS.items()}


class FixtureClient:
    """Return checked-in fixture rows; optionally fail one endpoint."""

    def __init__(
        self,
        overrides: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
        failing_endpoint: str | None = None,
    ) -> None:
        self.rows: dict[str, Sequence[Mapping[str, Any]]] = {
            "meetings": _rows("meetings.json"),
            "sessions": _rows("sessions.json"),
            "drivers": _rows("drivers.json"),
            "laps": _rows("laps.json"),
            "car_telemetry": _rows("car_telemetry.json"),
            "weather": _rows("weather.json"),
            "race_control": _rows("race_control.json"),
            "pit": _rows("pit.json"),
            "stints": _rows("stints.json"),
        }
        if overrides is not None:
            self.rows.update(overrides)
        self.failing_endpoint = failing_endpoint
        self.calls: list[tuple[str, tuple[tuple[str, Any], ...]]] = []

    def get_json(
        self, endpoint: str, params: Mapping[str, str | int]
    ) -> Sequence[Mapping[str, Any]]:
        self.calls.append((endpoint, tuple(sorted(params.items()))))
        if endpoint == self.failing_endpoint:
            raise TimeoutError(f"fixture timeout for {endpoint}")
        return self.rows.get(endpoint, ())


def _request(
    correlation_id: str | None = None,
    raw_payloads: dict[str, str] | None = None,
) -> IngestionRequest:
    return IngestionRequest(
        provider=ProviderName.OPENF1,
        session_ref=ProviderEntityRef(provider=ProviderName.OPENF1, key=SESSION_KEY),
        meeting_ref=ProviderEntityRef(provider=ProviderName.OPENF1, key=MEETING_KEY),
        driver_refs=(
            ProviderEntityRef(provider=ProviderName.OPENF1, key=DRIVER_KEY),
        ),
        season_year=2026,
        raw_payloads=_raw_payloads() if raw_payloads is None else raw_payloads,
        correlation_id=correlation_id,
    )


def _clock() -> datetime:
    return NOW


def _ingestor(client: FixtureClient, root: Path) -> SessionIngestor:
    return SessionIngestor(
        OpenF1CatalogAdapter(client, clock=_clock),
        OpenF1SessionDataAdapter(client, clock=_clock),
        FileSystemCanonicalRepository(root),
        FileSystemRawPayloadStore(root),
        clock=_clock,
    )


def _snapshot(root: Path) -> dict[str, tuple[str, ...]]:
    repository = FileSystemCanonicalRepository(root)
    return {
        name: tuple(sorted(entity.id for entity in repository.all(name)))
        for name in ENTITY_TYPES
    }


def _lineage(root: Path) -> dict[str, tuple[str, ...]]:
    repository = FileSystemCanonicalRepository(root)
    ids = {
        entity.id
        for name in ENTITY_TYPES
        for entity in repository.all(name)
    }
    return {
        entity_id: tuple(
            f"{entry.ingestion_run_id}:{entry.raw_payload_ref}"
            for entry in repository.lineage_for(entity_id)
        )
        for entity_id in sorted(ids)
    }


def test_historical_session_ingest_end_to_end(tmp_path: Path) -> None:
    client = FixtureClient()
    report = _ingestor(client, tmp_path).ingest(_request(correlation_id="it-happy"))

    assert report.committed is True
    assert report.run.status is IngestionStatus.COMPLETED
    assert report.run.warnings == ()
    assert report.issues == ()
    assert report.run.counts == {
        "Meeting": 1,
        "Session": 1,
        "Team": 1,
        "Driver": 1,
        "Lap": 1,
        "TelemetrySample": 2,
        "WeatherSample": 1,
        "RaceControlEvent": 1,
        "PitStop": 1,
        "Stint": 1,
    }
    assert len(report.raw_payload_refs) == len(RAW_KEYS)
    assert all((tmp_path / "raw" / ref).is_file() for ref in report.raw_payload_refs)

    snapshot = _snapshot(tmp_path)
    assert snapshot["Session"] == (SESSION_ID,)
    assert snapshot["Driver"] == (DRIVER_ID,)
    assert all(snapshot[name] for name in ENTITY_TYPES if name != "Season")
    assert _lineage(tmp_path)[SESSION_ID]

    reporter = QualityReporter(FileSystemCanonicalRepository(tmp_path), clock=_clock)
    quality = reporter.build(
        CoverageExpectation(
            provider=ProviderName.OPENF1,
            session_id=SESSION_ID,
            driver_ids=(DRIVER_ID,),
            min_telemetry_samples=2,
            max_telemetry_gap_s=5.0,
        ),
        runs=(report,),
    )
    assert quality.partial is False
    assert quality.missing_entity_types == ()
    assert quality.missing_driver_entities == ()
    assert quality.entity_counts["TelemetrySample"] == 2


def test_reingestion_is_idempotent_across_fresh_repositories(tmp_path: Path) -> None:
    first = _ingestor(FixtureClient(), tmp_path).ingest(_request())
    snapshot_before = _snapshot(tmp_path)
    lineage_before = _lineage(tmp_path)
    raw_files_before = sorted(
        str(path.relative_to(tmp_path)) for path in (tmp_path / "raw").rglob("*") if path.is_file()
    )

    second = _ingestor(FixtureClient(), tmp_path).ingest(_request())

    assert second.run.id == first.run.id
    assert second.run.counts == first.run.counts
    assert second.raw_payload_refs == first.raw_payload_refs
    assert _snapshot(tmp_path) == snapshot_before
    assert _lineage(tmp_path) == lineage_before
    assert sorted(
        str(path.relative_to(tmp_path)) for path in (tmp_path / "raw").rglob("*") if path.is_file()
    ) == raw_files_before


def test_partial_fixtures_are_reported_explicitly_without_fabrication(tmp_path: Path) -> None:
    client = FixtureClient(
        overrides={
            "laps": _rows("laps_partial.json"),
            "weather": _rows("weather_partial.json"),
        }
    )

    report = _ingestor(client, tmp_path).ingest(_request())

    assert report.committed is True
    assert report.run.status is IngestionStatus.PARTIAL
    assert any("skipped lap row" in warning for warning in report.run.warnings)
    assert any("unparseable timestamp" in warning for warning in report.run.warnings)
    assert any("missing channel: lap_time_s" in warning for warning in report.run.warnings)
    repository = FileSystemCanonicalRepository(tmp_path)
    laps = repository.all("Lap")
    assert len(laps) == 2
    assert repository.all("WeatherSample") == ()
    assert any(
        QualityFlag.MISSING_CHANNEL in entity.quality_flags
        for entity in laps
        if getattr(entity, "lap_number", None) == 2
    )


def test_provider_failure_does_not_corrupt_prior_data(tmp_path: Path) -> None:
    first = _ingestor(FixtureClient(), tmp_path).ingest(_request())
    snapshot_before = _snapshot(tmp_path)
    lineage_before = _lineage(tmp_path)

    failed = _ingestor(FixtureClient(failing_endpoint="laps"), tmp_path).ingest(_request())

    assert failed.run.status is IngestionStatus.FAILED
    assert failed.error == "ProviderTransientError"
    assert failed.committed is False
    assert failed.raw_payload_refs == ()
    assert failed.run.id == first.run.id
    assert _snapshot(tmp_path) == snapshot_before
    assert _lineage(tmp_path) == lineage_before


def test_empty_provider_responses_are_explicit_and_do_not_infer_rows(tmp_path: Path) -> None:
    client = FixtureClient(overrides={name: [] for name in FixtureClient().rows})

    report = _ingestor(client, tmp_path).ingest(_request())

    assert report.run.status is IngestionStatus.PARTIAL
    assert "meeting not returned by catalog; using provider reference" in report.run.warnings
    assert "session not returned by catalog; using provider reference" in report.run.warnings
    assert all(_snapshot(tmp_path)[name] == () for name in ENTITY_TYPES)


def test_correlation_id_is_bound_and_logs_are_sanitized(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    client = FixtureClient(failing_endpoint="laps")
    caplog.set_level(logging.INFO, logger="apex.data_platform.ingestion")

    report = _ingestor(client, tmp_path).ingest(_request(correlation_id="it-correlation"))

    assert report.run.status is IngestionStatus.FAILED
    messages = [record.getMessage() for record in caplog.records]
    assert any("correlation_id=it-correlation" in message for message in messages)
    marker = "Italian Grand Prix"
    assert not any(marker in message for message in messages)


def test_request_validates_raw_endpoint_allowlist() -> None:
    with pytest.raises(ValidationError, match="not allowed"):
        _request(raw_payloads={"admin": "{}"})
