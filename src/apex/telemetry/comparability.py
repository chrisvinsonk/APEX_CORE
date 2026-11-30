"""Lap selection and comparability validation (TEL-001).

Selection is deterministic and conservative: a lap is accepted only when every
configured comparability rule passes. Rejections carry reason codes and are
never silently dropped or repaired.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from apex.telemetry.contracts import (
    TELEMETRY_METHOD_VERSION,
    LapRow,
    StrictTelemetryModel,
)

SELECTION_METHOD_VERSION = TELEMETRY_METHOD_VERSION


class ComparabilityPolicy(StrictTelemetryModel):
    """Injected rules for deciding whether two laps can be compared."""

    allow_pit_laps: bool = False
    require_same_session: bool = True
    require_same_config: bool = True
    require_same_compound: bool = False
    require_lap_time: bool = True
    allow_invalid_laps: bool = False


class SelectionDecision(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class LapDecision(StrictTelemetryModel):
    lap: LapRow
    decision: SelectionDecision
    reasons: tuple[str, ...] = ()


class LapSelection(StrictTelemetryModel):
    session_ref: str = Field(min_length=1)
    reference: LapRow | None = None
    comparable: tuple[LapRow, ...] = ()
    rejected: tuple[LapDecision, ...] = ()
    warnings: tuple[str, ...] = ()
    method_version: str = SELECTION_METHOD_VERSION


def select_comparable_laps(
    laps: tuple[LapRow, ...],
    reference_lap_number: int,
    policy: ComparabilityPolicy | None = None,
) -> LapSelection:
    """Select laps comparable to ``reference_lap_number`` under ``policy``."""
    rules = policy if policy is not None else ComparabilityPolicy()
    warnings: list[str] = []
    if not laps:
        return LapSelection(
            session_ref="<none>",
            warnings=("no laps supplied; nothing selected",),
        )

    session_ref = laps[0].session_ref
    reference = next(
        (lap for lap in laps if lap.lap_number == reference_lap_number), None
    )
    if reference is None:
        warnings.append(
            f"reference lap {reference_lap_number} not found; nothing selected"
        )
        return LapSelection(session_ref=session_ref, warnings=tuple(warnings))

    comparable: list[LapRow] = []
    rejected: list[LapDecision] = []
    for lap in laps:
        if lap.lap_number == reference_lap_number:
            continue
        reasons = _rejection_reasons(lap, reference, rules)
        if reasons:
            rejected.append(
                LapDecision(lap=lap, decision=SelectionDecision.REJECTED, reasons=reasons)
            )
        else:
            comparable.append(lap)

    if rejected:
        warnings.append(f"{len(rejected)} lap(s) rejected by comparability rules")
    return LapSelection(
        session_ref=reference.session_ref,
        reference=reference,
        comparable=tuple(comparable),
        rejected=tuple(rejected),
        warnings=tuple(warnings),
    )


def _rejection_reasons(
    lap: LapRow, reference: LapRow, policy: ComparabilityPolicy
) -> tuple[str, ...]:
    reasons: list[str] = []
    if not policy.allow_pit_laps and (lap.is_pit_in or lap.is_pit_out):
        reasons.append("pit lap")
    if not policy.allow_invalid_laps and lap.validity_flags:
        reasons.append("invalid lap:" + ",".join(sorted(lap.validity_flags)))
    if policy.require_same_session and lap.session_ref != reference.session_ref:
        reasons.append("session mismatch")
    if policy.require_same_config and lap.config_ref != reference.config_ref:
        reasons.append("config mismatch")
    if (
        policy.require_same_compound
        and lap.compound is not None
        and reference.compound is not None
        and lap.compound != reference.compound
    ):
        reasons.append("compound mismatch")
    if policy.require_lap_time and lap.lap_time_s is None:
        reasons.append("missing lap time")
    if lap.lap_number == reference.lap_number:
        reasons.append("same lap")
    return tuple(dict.fromkeys(reasons))
