"""Shared canonical test rows for API contract tests."""

from __future__ import annotations

from datetime import UTC, datetime

from apex.data_platform.canonical import (
    DataIngestionRun,
    IngestionStatus,
    Lap,
    Meeting,
    Season,
    Session,
    TelemetrySample,
    canonical_id,
    observed_provenance,
)
from apex.data_platform.ingestion import IngestionReport
from apex.data_platform.persistence import InMemoryCanonicalRepository
from apex.data_platform.ports import ProviderName

NOW = datetime(2026, 9, 6, 14, 0, tzinfo=UTC)
PROVIDER = ProviderName.OPENF1
MEETING_ID = canonical_id(PROVIDER, "meeting", "1250")
SESSION_ID = canonical_id(PROVIDER, "session", "9001")
DRIVER_ID = canonical_id(PROVIDER, "driver", "44")


def build_repository() -> InMemoryCanonicalRepository:
    """Return a repository containing one small, deterministic session."""
    repository = InMemoryCanonicalRepository()
    for entity in (
        Season(
            id=canonical_id(PROVIDER, "season", "2026"),
            provenance=observed_provenance(PROVIDER, "season:2026", NOW),
            year=2026,
        ),
        Meeting(
            id=MEETING_ID,
            provenance=observed_provenance(PROVIDER, "meeting:1250", NOW),
            season_id=canonical_id(PROVIDER, "season", "2026"),
            name="Italian Grand Prix",
            circuit="Monza",
            country="Italy",
            start_at=NOW,
        ),
        Session(
            id=SESSION_ID,
            provenance=observed_provenance(PROVIDER, "session:9001", NOW),
            meeting_id=MEETING_ID,
            session_type="race",
            name="Race",
            start_at=NOW,
        ),
        lap(12, 92.0),
        lap(13, 91.5),
        lap(14, 95.0, pit=True),
        *samples(12, 280.0),
        *samples(13, 283.0),
    ):
        repository.upsert(entity)
    return repository


def lap(number: int, lap_time: float, *, pit: bool = False) -> Lap:
    return Lap(
        id=canonical_id(PROVIDER, "lap", f"9001:44:{number}"),
        provenance=observed_provenance(PROVIDER, f"9001:44:{number}", NOW),
        session_id=SESSION_ID,
        driver_id=DRIVER_ID,
        lap_number=number,
        lap_time_s=lap_time,
        sector1_s=lap_time / 4,
        sector2_s=lap_time / 3,
        sector3_s=lap_time / 3,
        compound="SOFT",
        is_pit_in=pit,
    )


def samples(lap_number: int, first_speed: float) -> tuple[TelemetrySample, ...]:
    return tuple(
        TelemetrySample(
            id=canonical_id(PROVIDER, "telemetry_sample", f"9001:44:{lap_number}:{index}"),
            provenance=observed_provenance(
                PROVIDER, f"9001:44:{lap_number}:{index}", NOW
            ),
            session_id=SESSION_ID,
            driver_id=DRIVER_ID,
            timestamp_utc=NOW.replace(second=index) if lap_number == 12 else NOW.replace(
                minute=1, second=index
            ),
            speed_kph=first_speed + index,
            throttle_pct=100.0,
            brake_pct=0.0,
            gear=8,
        )
        for index in range(6)
    )


class FakeIngestor:
    """In-memory ingestor double; never contacts a provider."""

    def __init__(self, *, fail: bool = False, partial: bool = False) -> None:
        self.fail = fail
        self.partial = partial
        self.calls: list[str] = []

    def ingest(self, request: object) -> IngestionReport:
        session_ref = request.session_ref.key
        self.calls.append(session_ref)
        if self.fail:
            return IngestionReport(
                run=DataIngestionRun(
                    id="ing-test",
                    provider=PROVIDER,
                    session_ref=session_ref,
                    started_at=NOW,
                    status=IngestionStatus.FAILED,
                ),
                error="ProviderTransientError",
            )
        status = IngestionStatus.PARTIAL if self.partial else IngestionStatus.COMPLETED
        return IngestionReport(
            run=DataIngestionRun(
                id="ing-test",
                provider=PROVIDER,
                session_ref=session_ref,
                started_at=NOW,
                finished_at=NOW,
                status=status,
                counts={"Lap": 3},
                warnings=("fixture warning",) if self.partial else (),
            ),
            committed=True,
        )
