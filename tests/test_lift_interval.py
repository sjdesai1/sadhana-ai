"""The lift interval stays honest when the holdout is small (no database needed)."""

from sadhana.agents.lift import _estimate


def test_no_successes_in_a_small_holdout_still_leaves_uncertainty() -> None:
    e = _estimate(139, 26 / 139, 32, 0.0)
    assert e["lift"] == round(26 / 139, 4)  # the lift itself is the plain difference
    assert e["ci_high"] - e["ci_low"] > 2 * 1.96 * 0.04  # the plain formula gave about 0.033 per side here


def test_large_arms_match_the_plain_interval() -> None:
    e = _estimate(5000, 0.30, 5000, 0.20)
    plain_half = 1.96 * ((0.3 * 0.7 / 5000 + 0.2 * 0.8 / 5000) ** 0.5) / 0.8
    assert abs((e["ci_high"] - e["ci_low"]) / 2 - plain_half) < 0.002
