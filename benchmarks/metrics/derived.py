"""Derived optimization metrics over query-level score vectors (T4-6).

Implements the four derived metrics defined by IF-GEO (Zhou et al.,
Findings of ACL 2026, https://aclanthology.org/2026.findings-acl.1373.pdf,
equations (1), (2), (6), (7), and (8)). Given baseline scores
``v(D, q_i)`` and optimized scores ``v(D', q_i)`` over queries ``q_1..q_m``,
the per-query gain (equation (1)) is:

    Δv_i = v(D', q_i) - v(D, q_i)

The derived metrics are:

    Mean Gain = (1/m) Σ Δv_i                                    (2)
    Worst-Case Performance (WCP) = min_i Δv_i                   (6)
    Downside Risk (DR) = (1/m) Σ min(0, Δv_i)^2                 (7)
    Win-Tie Rate (WTR) = (1/m) Σ I(Δv_i >= 0)                   (8)

where ``I`` is the indicator function. A tie (``Δv_i == 0``) counts as a win
in WTR, matching the "win or tie" definition of IF-GEO.

Note on the QI-GEO paper: QI-GEO calls this quantity the average relative
improvement, but the definition it cites (IF-GEO, reference [13]) averages
absolute score differences as shown above rather than a ratio. These
functions follow the cited IF-GEO equations.

An empty input vector (``m == 0``, a zero denominator; also no queries to
take the minimum over for WCP) is undefined. Instead of returning ``nan``,
all four functions return ``None`` and emit a :class:`UserWarning` that
records the reason. Mismatched vector lengths raise :class:`ValueError`.
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence


def _delta_values(
    baseline: Sequence[float],
    optimized: Sequence[float],
) -> list[float]:
    """Validate lengths and return ``optimized[i] - baseline[i]``."""
    if len(baseline) != len(optimized):
        raise ValueError(
            "baseline and optimized must have the same length, "
            f"got {len(baseline)} and {len(optimized)}"
        )
    return [float(o) - float(b) for b, o in zip(baseline, optimized, strict=True)]


def _warn_empty(metric: str) -> None:
    warnings.warn(
        f"{metric} is undefined for empty input (m=0, denominator is 0); returning None",
        UserWarning,
        stacklevel=3,
    )


def mean_gain(baseline: Sequence[float], optimized: Sequence[float]) -> float | None:
    """Return the Mean Gain ``(1/m) Σ Δv_i`` (IF-GEO equation (2)).

    ``Δv_i = optimized[i] - baseline[i]`` is the per-query score difference
    (IF-GEO equation (1)). QI-GEO describes this metric as an average relative
    improvement, but its cited IF-GEO definition averages absolute differences
    as implemented here.

    Args:
        baseline: Baseline scores ``v(D, q_i)`` ordered by query.
        optimized: Optimized scores ``v(D', q_i)`` in the same query order.
            Must have the same length as ``baseline``.

    Returns:
        The mean of the per-query gains, or ``None`` (with a
        :class:`UserWarning`) when the input is empty.

    Raises:
        ValueError: If ``baseline`` and ``optimized`` have different lengths.
    """
    deltas = _delta_values(baseline, optimized)
    if not deltas:
        _warn_empty("mean_gain")
        return None
    return sum(deltas) / len(deltas)


def win_tie_rate(baseline: Sequence[float], optimized: Sequence[float]) -> float | None:
    """Return the Win-Tie Rate ``(1/m) Σ I(Δv_i >= 0)`` (IF-GEO equation (8)).

    ``Δv_i = optimized[i] - baseline[i]`` (IF-GEO equation (1)). A query is
    counted as a win when the optimized score is greater than or equal to the
    baseline score, so ties count as wins.

    Args:
        baseline: Baseline scores ``v(D, q_i)`` ordered by query.
        optimized: Optimized scores ``v(D', q_i)`` in the same query order.
            Must have the same length as ``baseline``.

    Returns:
        The fraction of queries with ``Δv_i >= 0``, or ``None`` (with a
        :class:`UserWarning`) when the input is empty.

    Raises:
        ValueError: If ``baseline`` and ``optimized`` have different lengths.
    """
    deltas = _delta_values(baseline, optimized)
    if not deltas:
        _warn_empty("win_tie_rate")
        return None
    wins = sum(1 for delta in deltas if delta >= 0.0)
    return wins / len(deltas)


def worst_case_performance(baseline: Sequence[float], optimized: Sequence[float]) -> float | None:
    """Return the Worst-Case Performance ``min_i Δv_i`` (IF-GEO equation (6)).

    ``Δv_i = optimized[i] - baseline[i]`` (IF-GEO equation (1)). The result is
    the largest drop across queries, i.e. the smallest per-query gain.

    Args:
        baseline: Baseline scores ``v(D, q_i)`` ordered by query.
        optimized: Optimized scores ``v(D', q_i)`` in the same query order.
            Must have the same length as ``baseline``.

    Returns:
        The minimum per-query gain, or ``None`` (with a :class:`UserWarning`)
        when the input is empty.

    Raises:
        ValueError: If ``baseline`` and ``optimized`` have different lengths.
    """
    deltas = _delta_values(baseline, optimized)
    if not deltas:
        _warn_empty("worst_case_performance")
        return None
    return min(deltas)


def downside_risk(baseline: Sequence[float], optimized: Sequence[float]) -> float | None:
    """Return the Downside Risk ``(1/m) Σ min(0, Δv_i)^2`` (IF-GEO equation (7)).

    ``Δv_i = optimized[i] - baseline[i]`` (IF-GEO equation (1)). Only negative
    gains contribute; non-negative gains are clipped to zero before squaring.

    Args:
        baseline: Baseline scores ``v(D, q_i)`` ordered by query.
        optimized: Optimized scores ``v(D', q_i)`` in the same query order.
            Must have the same length as ``baseline``.

    Returns:
        The mean squared downside, or ``None`` (with a :class:`UserWarning`)
        when the input is empty.

    Raises:
        ValueError: If ``baseline`` and ``optimized`` have different lengths.
    """
    deltas = _delta_values(baseline, optimized)
    if not deltas:
        _warn_empty("downside_risk")
        return None
    squared_downside = sum(min(0.0, delta) ** 2 for delta in deltas)
    return squared_downside / len(deltas)


__all__ = [
    "downside_risk",
    "mean_gain",
    "win_tie_rate",
    "worst_case_performance",
]
