"""Lift measured across offices together: the fixed-effect average, weighted by each office's precision."""

import pytest

from sadhana.agents.lift import pooled


def _e(lift: float, half_width: float, n0: int, n1: int = 200) -> dict:
    return {"lift": lift, "ci_low": lift - half_width, "ci_high": lift + half_width, "n_holdout": n0, "n_outreach": n1}


def test_two_equal_offices_keep_the_lift_and_narrow_the_interval() -> None:
    p = pooled([_e(0.10, 0.08, 50), _e(0.10, 0.08, 50)])
    assert p["lift"] == pytest.approx(0.10)
    assert p["ci_high"] - p["ci_low"] == pytest.approx(0.16 / 2**0.5, abs=1e-3)
    assert p["offices"] == 2 and p["n_holdout"] == 100 and p["n_outreach"] == 400


def test_a_tiny_holdout_barely_counts() -> None:
    p = pooled([_e(0.05, 0.04, 300), _e(0.60, 1.30, 3)])
    assert 0.05 <= p["lift"] < 0.06


def test_nothing_measurable_gives_nothing() -> None:
    assert pooled([]) is None
    assert pooled([_e(0.1, 0.0, 10)]) is None
