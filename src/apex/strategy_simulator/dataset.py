"""Historical lap dataset construction for the strategy simulator.

The builder consumes neutral DTOs supplied by an application-layer translation.
It never fetches provider data and never converts a simulated value into an
observation. Rows with missing or confounding evidence are excluded with
explicit reasons rather than silently imputed.
"""

from __future__ import annotations

from collections.abc import Sequence
from statistics import median

from apex.strategy_simulator.contracts import (
    DatasetExclusion,
    HistoricalLapDataset,
    HistoricalLapObservation,
    ObservationKind,
    QualityFlag,
    stable_hash,
)

OUTLIER_MAD_FACTOR = 4.0
MIN_OUTLIER_MARGIN_S = 5.0


def build_historical_lap_dataset(
    session_ref: str,
    driver_id: str,
    observations: Sequence[HistoricalLapObservation],
) -> HistoricalLapDataset:
    """Return a deterministic dataset with explicit exclusions.

    A lap is clean only when lap time and tyre age are present and none of the
    configured confounders are marked. Outliers are detected from a robust
    median/MAD envelope computed from the supplied observations.
    """
    if not session_ref.strip():
        raise ValueError("session_ref must not be blank")
    if not driver_id.strip():
        raise ValueError("driver_id must not be blank")

    candidate_times = [
        observation.lap_time_s
        for observation in observations
        if observation.lap_time_s is not None
        and not observation.is_out_lap
        and not observation.is_in_lap
        and not observation.is_pit_lap
        and not observation.is_safety_car_lap
    ]
    centre = median(candidate_times) if candidate_times else None
    deviations = (
        [abs(value - centre) for value in candidate_times] if centre is not None else []
    )
    mad = median(deviations) if deviations else 0.0
    outlier_margin = max(MIN_OUTLIER_MARGIN_S, OUTLIER_MAD_FACTOR * mad)

    clean: list[HistoricalLapObservation] = []
    exclusions: list[DatasetExclusion] = []
    warnings: list[str] = []

    for observation in observations:
        reasons: list[QualityFlag] = []
        if observation.lap_time_s is None:
            reasons.append(QualityFlag.MISSING_LAP_TIME)
        if observation.tyre_age_laps is None:
            reasons.append(QualityFlag.MISSING_TYRE_AGE)
        if observation.is_out_lap:
            reasons.append(QualityFlag.OUT_LAP)
        if observation.is_in_lap:
            reasons.append(QualityFlag.IN_LAP)
        if observation.is_pit_lap:
            reasons.append(QualityFlag.PIT_LAP)
        if observation.is_safety_car_lap:
            reasons.append(QualityFlag.SAFETY_CAR_LAP)
        if (
            observation.lap_time_s is not None
            and centre is not None
            and observation.lap_time_s > centre + outlier_margin
        ):
            reasons.append(QualityFlag.OUTLIER)

        if reasons:
            exclusions.append(
                DatasetExclusion(
                    lap_number=observation.lap_number,
                    reasons=tuple(dict.fromkeys(reasons)),
                    source_refs=observation.source_refs,
                )
            )
        else:
            clean.append(observation)

    if not clean:
        warnings.append("NO_CLEAN_LAPS")
        warnings.append("MODEL_FALLBACK_REQUIRED")
    if len(clean) < 3:
        warnings.append("SMALL_CLEAN_SAMPLE")

    dataset_hash = stable_hash(
        {
            "session_ref": session_ref,
            "driver_id": driver_id,
            "observations": [item.model_dump(mode="json") for item in observations],
            "exclusions": [item.model_dump(mode="json") for item in exclusions],
        }
    )
    return HistoricalLapDataset(
        session_ref=session_ref,
        driver_id=driver_id,
        observations=tuple(clean),
        exclusions=tuple(exclusions),
        warnings=tuple(dict.fromkeys(warnings)),
        dataset_sha256=dataset_hash,
        observation_kind=ObservationKind.OBSERVED,
    )
