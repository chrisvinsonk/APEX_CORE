"""Small deterministic statistical helpers for the strategy simulator.

These functions use only the standard library. They are intentionally simple
and reproducible: no model provider, network call or mutable global state is
involved.
"""

from __future__ import annotations

from collections.abc import Sequence
from math import ceil, floor
from statistics import median

from apex.strategy_simulator.contracts import DistributionSummary, stable_hash


def quantile(values: Sequence[float], q: float) -> float:
    """Return a linearly interpolated quantile of non-empty numeric values."""
    if not values:
        raise ValueError("quantile requires at least one value")
    if not 0.0 <= q <= 1.0:
        raise ValueError("quantile q must be in [0, 1]")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * q
    lower = floor(position)
    upper = ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def theil_sen_slope(points: Sequence[tuple[float, float]]) -> float | None:
    """Return the median pairwise slope for ``(x, y)`` points.

    ``None`` means there are fewer than two distinct x values, so a slope is
    not identifiable from the supplied evidence.
    """
    slopes: list[float] = []
    for index, (x0, y0) in enumerate(points):
        for x1, y1 in points[index + 1 :]:
            if x1 == x0:
                continue
            slopes.append((y1 - y0) / (x1 - x0))
    if not slopes:
        return None
    return median(slopes)


def linear_slope(xs: Sequence[float], ys: Sequence[float]) -> float:
    """Return a deterministic least-squares slope, or zero without variance."""
    if len(xs) != len(ys) or not xs:
        raise ValueError("linear_slope requires equal, non-empty sequences")
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    variance_x = sum((value - mean_x) ** 2 for value in xs)
    if variance_x == 0.0:
        return 0.0
    covariance = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=False))
    return covariance / variance_x


def summarize_distribution(values: Sequence[float]) -> DistributionSummary:
    """Summarize simulation trials with deterministic percentiles and a 95% CI."""
    if not values:
        raise ValueError("summarize_distribution requires at least one value")
    count = len(values)
    ordered = sorted(values)
    mean = sum(values) / count
    variance = sum((value - mean) ** 2 for value in values) / count
    stdev = variance**0.5
    standard_error = stdev / count**0.5 if count > 1 else stdev
    margin = 1.96 * standard_error
    return DistributionSummary(
        count=count,
        mean_s=round(mean, 6),
        median_s=round(quantile(ordered, 0.5), 6),
        stdev_s=round(stdev, 6),
        min_s=round(ordered[0], 6),
        max_s=round(ordered[-1], 6),
        p05_s=round(quantile(ordered, 0.05), 6),
        p25_s=round(quantile(ordered, 0.25), 6),
        p75_s=round(quantile(ordered, 0.75), 6),
        p95_s=round(quantile(ordered, 0.95), 6),
        ci_low_s=round(mean - margin, 6),
        ci_high_s=round(mean + margin, 6),
    )


def stable_sequence_hash(prefix: str, values: Sequence[object]) -> str:
    """Return a stable identity for a sequence of already-serializable values."""
    return stable_hash({"prefix": prefix, "values": list(values)})
