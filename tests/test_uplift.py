"""The uplift model's pieces, on made-up data where the answer is known (no database needed)."""

import numpy as np
import pandas as pd

from sadhana.agents.uplift import UpliftModel, beats_confidence, calibrate, qini


def _trial(n: int = 4000, seed: int = 0) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray]:
    """Half contacted at random; outreach moves people with high x1 and never people with low x1."""
    rng = np.random.default_rng(seed)
    x = pd.DataFrame({"x1": rng.normal(size=n), "x2": rng.normal(size=n)})
    t = rng.integers(0, 2, n)
    true_uplift = 0.25 / (1 + np.exp(-3 * x["x1"].to_numpy()))
    base = 0.2 + 0.1 * (x["x2"].to_numpy() > 0)  # x2 changes who books anyway, not who outreach moves
    y = (rng.random(n) < base + t * true_uplift).astype(int)
    return x, t, y, true_uplift


def test_qini_rewards_the_right_order() -> None:
    x, t, y, true = _trial()
    assert qini(true, t, y) > 0.005
    assert abs(qini(np.random.default_rng(1).random(len(y)), t, y)) < 0.005
    assert qini(-true, t, y) < -0.005


def test_model_learns_who_outreach_moves_not_who_books_anyway() -> None:
    x, t, y, true = _trial()
    m = UpliftModel(["x1", "x2"], c=1.0).fit(x, t, y)
    u, p1, p0 = m.predict(x)
    assert np.corrcoef(u, true)[0, 1] > 0.8
    assert np.all(p1 >= 0) and np.all(p0 <= 1)
    assert m.top_terms(1)[0][0] == "x1"


def test_confidence_that_an_order_beats_another() -> None:
    x, t, y, true = _trial()
    noise = np.random.default_rng(2).random(len(y))
    assert beats_confidence(true, noise, t, y, 100, seed=3) >= 0.95
    assert beats_confidence(noise, true, t, y, 100, seed=3) <= 0.05


def test_calibration_shrinks_noisy_spread_and_keeps_real_spread() -> None:
    x, t, y, true = _trial()
    center, mean, slope = calibrate(true * 4, t, y)  # right order, four times too spread out
    assert 0.12 < slope < 0.4 and 0.08 < center < 0.18
    noise = np.random.default_rng(5).normal(size=len(y))
    assert calibrate(noise, t, y)[2] < 0.02  # pure noise: no spread survives
