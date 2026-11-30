"""Session coverage and data-quality reports.

Reports are derived only from canonical rows that are actually present and from
explicitly supplied ingestion reports. Expected entity types, drivers and
telemetry thresholds are injected configuration; absence is reported as an
observation gap, never filled with inferred values.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from pydantic import AwareDatetime, Field, ValidationError

from apex.data_platform.canonical import CanonicalModel, QualityFlag
from apex.data_platform.ingestion import IngestionReport
from apex.data_platform.persistence import CanonicalRepositoryPort
from apex.data_platform.ports import ProviderEntityRef, ProviderName, StrictModel

LOG = logging.getLogger("apex.data_platform.quality")
REPORTABLE_ENTITY_TYPES = frozenset(
    {
        "Session",
        "Lap",
        "TelemetrySample",
        "WeatherSample",
        "RaceControlEvent",
        "PitStop",
        "Stint",
    }
)
DRIVER_SCOPED_TYPES = frozenset({"Lap", "TelemetrySample", "PitStop", "Stint"})


class CoverageExpectation(StrictModel):
    """Explicit reporting scope; values here are expectations, not observations."""

    provider: ProviderName
    session_id: str = Field(min_length=1)
    driver_ids: tuple[str, ...] = ()
    entity_types: tuple[str, ...] = tuple(sorted(REPORTABLE_ENTITY_TYPES))
    min_telemetry_samples: int = Field(default=0, ge=0)
    max_telemetry_gap_s: float | None = Field(default=None, gt=0)
    max_examples: int = Field(default=20, ge=1)

    def model_post_init(self, __context: object) -> None:
        unknown = set(self.entity_types) - REPORTABLE_ENTITY_TYPES
        if unknown:
            raise ValueError(f"unsupported reportable entity types: {sorted(unknown)}")


class SessionQualityReport(StrictModel):
    """Deterministic coverage and quality summary for one canonical session."""

    provider: ProviderName
    session_id: str
    generated_at: AwareDatetime
    entity_counts: dict[str, int]
    driver_entity_counts: dict[str, dict[str, int]]
    missing_entity_types: tuple[str, ...]
    missing_driver_entities: tuple[str, ...]
    flag_counts: dict[str, int]
    issue_counts: dict[str, int]
    warnings: tuple[str, ...]
    partial: bool


class QualityReporter:
    """Build reports from a canonical repository and optional ingestion runs."""

    def __init__(
        self,
        repository: CanonicalRepositoryPort,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._clock = clock if clock is not None else lambda: datetime.now(UTC)

    def build(
        self,
        expectation: CoverageExpectation,
        runs: Sequence[IngestionReport] = (),
    ) -> SessionQualityReport:
        """Build a report for a session; no entity is created or modified."""
        entities_by_type = {
            name: self._session_entities(name, expectation.session_id)
            for name in expectation.entity_types
        }
        entity_counts = {name: len(entities) for name, entities in entities_by_type.items()}
        missing_entity_types = tuple(
            sorted(name for name, count in entity_counts.items() if count == 0)
        )

        driver_entity_counts: dict[str, dict[str, int]] = {}
        missing_driver_entities: list[str] = []
        for driver_id in expectation.driver_ids:
            counts = {
                name: sum(
                    1
                    for entity in entities_by_type.get(name, ())
                    if getattr(entity, "driver_id", None) == driver_id
                )
                for name in sorted(DRIVER_SCOPED_TYPES & set(entities_by_type))
            }
            driver_entity_counts[driver_id] = counts
            missing_driver_entities.extend(
                f"{driver_id}:{name}" for name, count in counts.items() if count == 0
            )

        flags = _flag_counts(
            [entity for entities in entities_by_type.values() for entity in entities]
        )
        issues = _issue_counts(runs)
        warnings = _warnings(runs, entities_by_type, expectation)
        if any(warning.startswith("timestamp_gap_seconds=") for warning in warnings):
            flags[QualityFlag.TIMESTAMP_GAP.value] = (
                flags.get(QualityFlag.TIMESTAMP_GAP.value, 0) + 1
            )
        if any(warning.startswith("sparse_samples ") for warning in warnings):
            flags[QualityFlag.SPARSE_SAMPLES.value] = (
                flags.get(QualityFlag.SPARSE_SAMPLES.value, 0) + 1
            )
        partial = bool(
            missing_entity_types
            or missing_driver_entities
            or flags.get(QualityFlag.MISSING_CHANNEL.value, 0)
            or flags.get(QualityFlag.TIMESTAMP_GAP.value, 0)
            or flags.get(QualityFlag.SPARSE_SAMPLES.value, 0)
            or issues
            or any(run.run.status.value in {"partial", "failed"} for run in runs)
        )
        provider = expectation.provider
        for run in runs:
            provider = run.run.provider
            break
        return SessionQualityReport(
            provider=provider,
            session_id=expectation.session_id,
            generated_at=self._clock(),
            entity_counts=entity_counts,
            driver_entity_counts=driver_entity_counts,
            missing_entity_types=missing_entity_types,
            missing_driver_entities=tuple(missing_driver_entities),
            flag_counts=flags,
            issue_counts=issues,
            warnings=tuple(warnings),
            partial=partial,
        )

    def _session_entities(self, entity_type: str, session_id: str) -> Sequence[CanonicalModel]:
        stored = self._repository.all(entity_type)
        if entity_type == "Session":
            return tuple(entity for entity in stored if entity.id == session_id)
        return tuple(
            entity for entity in stored if getattr(entity, "session_id", None) == session_id
        )


def _flag_counts(entities: Sequence[CanonicalModel]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entity in entities:
        flags = list(entity.quality_flags)
        validity = getattr(entity, "validity_flags", ())
        flags.extend(validity)
        for flag in flags:
            value = flag.value if hasattr(flag, "value") else str(flag)
            counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items()))


def _issue_counts(runs: Sequence[IngestionReport]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for run in runs:
        for issue in run.issues:
            key = f"{issue.entity_type}:{issue.reason_code}"
            counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def _warnings(
    runs: Sequence[IngestionReport],
    entities_by_type: dict[str, Sequence[CanonicalModel]],
    expectation: CoverageExpectation,
) -> list[str]:
    warnings: list[str] = []
    for run in runs:
        warnings.extend(run.run.warnings)
        if run.error is not None:
            warnings.append(f"ingestion_error:{run.error}")

    missing_channel_examples = [
        entity.id
        for entities in entities_by_type.values()
        for entity in entities
        if QualityFlag.MISSING_CHANNEL in entity.quality_flags
    ][: expectation.max_examples]
    if missing_channel_examples:
        warnings.append("missing_channel_entities=" + ",".join(missing_channel_examples))

    telemetry = list(entities_by_type.get("TelemetrySample", ()))
    if len(telemetry) < expectation.min_telemetry_samples:
        warnings.append(
            f"sparse_samples observed={len(telemetry)} "
            f"expected_at_least={expectation.min_telemetry_samples}"
        )
    if expectation.max_telemetry_gap_s is not None:
        timestamps = sorted(
            value
            for sample in telemetry
            if (value := getattr(sample, "timestamp_utc", None)) is not None
        )
        for previous, current in zip(timestamps, timestamps[1:], strict=False):
            gap = (current - previous).total_seconds()
            if gap > expectation.max_telemetry_gap_s:
                warnings.append(f"timestamp_gap_seconds={round(gap, 3)}")
    return warnings


def report_from_ref(
    reporter: QualityReporter, ref: ProviderEntityRef, session_id: str
) -> SessionQualityReport:
    """Convenience wrapper for a provider-scoped session reference."""
    expectation = CoverageExpectation(provider=ref.provider, session_id=session_id)
    try:
        return reporter.build(expectation)
    except ValidationError as exc:
        LOG.warning("quality_report_invalid ref=%s error=%s", ref.key, type(exc).__name__)
        raise
