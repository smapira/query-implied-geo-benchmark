"""Tests for the derived optimization metrics (T4-6).

Every test runs with sockets blocked and uses synthetic score vectors only.
The definitions follow IF-GEO (Findings of ACL 2026) equations (1), (2),
(6), (7), and (8).
"""

from __future__ import annotations

import socket
from collections.abc import Callable, Sequence
from typing import Any

import pytest

from benchmarks.metrics import (
    downside_risk,
    mean_gain,
    win_tie_rate,
    worst_case_performance,
)

BASELINE = [0.1, 0.2, 0.3]
OPTIMIZED = [0.1, 0.25, 0.2]

DerivedMetric = Callable[[Sequence[float], Sequence[float]], float | None]
DERIVED_METRICS: list[DerivedMetric] = [
    mean_gain,
    win_tie_rate,
    worst_case_performance,
    downside_risk,
]


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("network access is forbidden in unit tests")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


def test_win_tie_rate_counts_non_negative_gains() -> None:
    """Δv = [0.0, +0.05, -0.1] なので同等以上の 2/3 を win/tie と数える。"""
    assert win_tie_rate(BASELINE, OPTIMIZED) == pytest.approx(2 / 3)


def test_downside_risk_averages_squared_negative_gains() -> None:
    """負の差分のみを二乗して平均する: (1/3) * (0.1)^2。"""
    assert downside_risk(BASELINE, OPTIMIZED) == pytest.approx((1 / 3) * (0.1**2))


def test_worst_case_performance_is_minimum_gain() -> None:
    """最大の下落幅は最小の Δv = -0.1。"""
    assert worst_case_performance(BASELINE, OPTIMIZED) == pytest.approx(-0.1)


def test_mean_gain_averages_gains() -> None:
    """Δv の平均: (0.0 + 0.05 - 0.1) / 3 = -0.05 / 3。"""
    assert mean_gain(BASELINE, OPTIMIZED) == pytest.approx(-0.05 / 3)


@pytest.mark.parametrize("metric", DERIVED_METRICS)
def test_empty_input_returns_none_with_warning(metric: DerivedMetric) -> None:
    """分母が 0 のときは nan ではなく None を返し、理由を警告で記録する。"""
    with pytest.warns(UserWarning, match=rf"{metric.__name__}.*denominator is 0"):
        result = metric([], [])
    assert result is None


@pytest.mark.parametrize("metric", DERIVED_METRICS)
def test_length_mismatch_raises_value_error(metric: DerivedMetric) -> None:
    """baseline と optimized の長さが違う場合は理由付きの ValueError。"""
    with pytest.raises(ValueError, match=r"same length, got 2 and 1"):
        metric([0.1, 0.2], [0.1])


def test_identical_vectors_count_all_ties_as_wins() -> None:
    """差分がすべて 0 のとき WTR は 1.0、他の指標は 0.0。"""
    baseline = (0.2, 0.4)
    optimized = (0.2, 0.4)

    assert win_tie_rate(baseline, optimized) == 1.0
    assert mean_gain(baseline, optimized) == 0.0
    assert worst_case_performance(baseline, optimized) == 0.0
    assert downside_risk(baseline, optimized) == 0.0
