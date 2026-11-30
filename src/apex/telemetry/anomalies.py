"""Telemetry anomaly baseline and detection (TEL-007).

A deterministic per-channel baseline is computed from observed samples with the
median and median absolute deviation. It is a descriptive comparison, not a
fault diagnosis: insufficient history yields an explicit warning and no
detections. No LLM output is used to calculate anomaly scores.
"""

from __future__ import annotations

from statistics import median

from pydantic import AwareDatetime, Field

from apex.telemetry.contracts import (
    TELEMETRY_METHOD_VERSION,
    StrictTelemetryModel,
)
from apex.telemetry.interpolation import CHANNEL_UNITS

BASELINE_METHOD_VERSION = TELEMETRY_METHOD_VERSION
MAD_SCALE = 1.4826


class BaselineConfig(StrictTelemetryModel):
    min_samples: int = Field(default=5, ge=3)
    z_threshold: float = Field(default=3.0, gt=0)
    channels: tuple[str, ...] = ("speed_kph", "throttle_pct", "brake_pct", "rpm")


class ChannelBaseline(StrictTelemetryModel):
    channel: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    center: float
    spread: float = Field(ge=0.0)
    sample_count: int = Field(ge=1)
    method_version: str = BASELINE_METHOD_VERSION
    source_refs: tuple[str, ...] = Field(min_length=1)


class Anomaly(StrictTelemetryModel):
    channel: str = Field(min_length=1)
    timestamp_utc: AwareDatetime
    value: float
    score: float
    source_ref: str = Field(min_length=1)


class AnomalyReport(StrictTelemetryModel):
    anomalies: tuple[Anomaly, ...] = ()
    baselines: tuple[ChannelBaseline, ...] = ()
    warnings: tuple[str, ...] = ()
    method_version: str = BASELINE_METHOD_VERSION


def build_baseline(
    samples: tuple[object, ...],
    config: BaselineConfig | None = None,
) -> tuple[ChannelBaseline, ...]:
    """Build one robust baseline per configured channel with enough data."""
    rules = config if config is not None else BaselineConfig()
    baselines: list[ChannelBaseline] = []
    for channel in rules.channels:
        values, sources = _observed(samples, channel)
        if len(values) < rules.min_samples:
            continue
        center = float(median(values))
        deviations = tuple(abs(value - center) for value in values)
        spread = MAD_SCALE * float(median(deviations))
        baselines.append(
            ChannelBaseline(
                channel=channel,
                unit=CHANNEL_UNITS.get(channel, "source_defined"),
                center=round(center, 6),
                spread=round(spread, 6),
                sample_count=len(values),
                source_refs=sources,
            )
        )
    return tuple(baselines)


def detect_anomalies(
    samples: tuple[object, ...],
    baselines: tuple[ChannelBaseline, ...],
    config: BaselineConfig | None = None,
) -> AnomalyReport:
    """Flag observations far from a baseline; never modify the samples."""
    rules = config if config is not None else BaselineConfig()
    warnings: list[str] = []
    by_channel = {baseline.channel: baseline for baseline in baselines}
    missing = [channel for channel in rules.channels if channel not in by_channel]
    if missing:
        warnings.append(
            "no baseline for: " + ",".join(sorted(missing)) + "; no detections for those channels"
        )

    anomalies: list[Anomaly] = []
    for sample in samples:
        timestamp = getattr(sample, "timestamp_utc", None)
        source_ref = getattr(sample, "source_ref", None)
        if timestamp is None or source_ref is None:
            continue
        for channel, baseline in by_channel.items():
            value = getattr(sample, channel, None)
            if value is None:
                continue
            numeric = float(value)
            score = _score(numeric, baseline, rules.z_threshold)
            if score >= rules.z_threshold:
                anomalies.append(
                    Anomaly(
                        channel=channel,
                        timestamp_utc=timestamp,
                        value=round(numeric, 6),
                        score=round(score, 6),
                        source_ref=source_ref,
                    )
                )
    return AnomalyReport(
        anomalies=tuple(anomalies),
        baselines=baselines,
        warnings=tuple(warnings),
    )


def _observed(
    samples: tuple[object, ...], channel: str
) -> tuple[tuple[float, ...], tuple[str, ...]]:
    values: list[float] = []
    sources: list[str] = []
    for sample in samples:
        value = getattr(sample, channel, None)
        source_ref = getattr(sample, "source_ref", None)
        if value is None or source_ref is None:
            continue
        values.append(float(value))
        sources.append(str(source_ref))
    return tuple(values), tuple(dict.fromkeys(sources))


def _score(value: float, baseline: ChannelBaseline, threshold: float) -> float:
    if baseline.spread == 0.0:
        return 0.0 if value == baseline.center else threshold + 1.0
    return abs(value - baseline.center) / baseline.spread
