"""Application service for versioned telemetry comparisons (API-003).

The service validates canonical references, translates canonical rows into
telemetry DTOs and delegates all calculation to the telemetry module. It does
not reimplement alignment, interpolation or metrics. Lap-scoped sample windows
are supplied explicitly: the Stage 1 canonical telemetry schema has no
``lap_number`` field, so assigning samples to laps here would fabricate data.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from pydantic import BaseModel, ConfigDict, Field

from apex.data_platform.canonical import Lap, Session
from apex.data_platform.persistence import CanonicalRepositoryPort
from apex.platform.api.errors import ApiError, ErrorCode
from apex.telemetry.alignment import AlignmentConfig
from apex.telemetry.comparability import ComparabilityPolicy
from apex.telemetry.comparison import (
    DEFAULT_CHANNELS,
    ComparisonRequest,
    ComparisonResult,
    build_comparison,
    comparison_id,
)
from apex.telemetry.contracts import CornerConfiguration, LapRow, SampleRow
from apex.telemetry.interpolation import InterpolationPolicy


class ComparisonCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=200)
    driver_id: str | None = Field(default=None, max_length=200)
    reference_lap_number: int = Field(ge=1)
    comparison_lap_number: int = Field(ge=1)
    samples: dict[int, tuple[SampleRow, ...]] = Field(min_length=1)
    channels: tuple[str, ...] = DEFAULT_CHANNELS
    comparability: ComparabilityPolicy = Field(default_factory=ComparabilityPolicy)
    alignment: AlignmentConfig = Field(default_factory=AlignmentConfig)
    interpolation: InterpolationPolicy = Field(default_factory=InterpolationPolicy)
    corner_config: CornerConfiguration | None = None


class ComparisonService:
    """Store deterministic comparison results by their request identity."""

    def __init__(self, repository: CanonicalRepositoryPort) -> None:
        self._repository = repository
        self._results: dict[str, ComparisonResult] = {}

    def create(self, request: ComparisonCreateRequest) -> tuple[str, ComparisonResult]:
        """Build and store a comparison; identical requests reuse the result."""
        session = self._repository.get("Session", request.session_id)
        if not isinstance(session, Session):
            raise ApiError(
                ErrorCode.NOT_FOUND,
                "session not found",
                404,
                {"session_id": request.session_id},
            )

        laps = tuple(
            _lap_row(lap)
            for lap in cast(Sequence[Lap], self._repository.all("Lap"))
            if lap.session_id == request.session_id
            and (request.driver_id is None or lap.driver_id == request.driver_id)
        )
        numbers = {lap.lap_number for lap in laps}
        for number in (request.reference_lap_number, request.comparison_lap_number):
            if number not in numbers:
                raise ApiError(
                    ErrorCode.NOT_FOUND,
                    "lap not found in session",
                    404,
                    {"session_id": request.session_id, "lap_number": number},
                )

        try:
            telemetry_request = ComparisonRequest(
                session_ref=session.id,
                config_ref=session.id,
                laps=laps,
                samples=request.samples,
                reference_lap_number=request.reference_lap_number,
                comparison_lap_number=request.comparison_lap_number,
                channels=request.channels,
                comparability=request.comparability,
                alignment=request.alignment,
                interpolation=request.interpolation,
                corner_config=request.corner_config,
            )
        except ValueError as exc:
            raise ApiError(
                ErrorCode.VALIDATION_ERROR,
                str(exc),
                422,
                {"field": "samples"},
            ) from exc

        identifier = comparison_id(telemetry_request)
        stored = self._results.get(identifier)
        if stored is not None:
            return identifier, stored
        result = build_comparison(telemetry_request)
        self._results[identifier] = result
        return identifier, result

    def get(self, identifier: str) -> ComparisonResult | None:
        return self._results.get(identifier)


def _lap_row(lap: Lap) -> LapRow:
    """Translate a canonical lap; missing values remain ``None``."""
    return LapRow(
        lap_number=lap.lap_number,
        source_ref=lap.id,
        session_ref=lap.session_id,
        config_ref=lap.session_id,
        lap_time_s=lap.lap_time_s,
        sector1_s=lap.sector1_s,
        sector2_s=lap.sector2_s,
        sector3_s=lap.sector3_s,
        compound=lap.compound,
        is_pit_in=lap.is_pit_in,
        is_pit_out=lap.is_pit_out,
        validity_flags=tuple(flag.value for flag in lap.validity_flags),
    )
