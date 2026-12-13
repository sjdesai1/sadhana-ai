"""Reason codes: the top reasons behind each score, in plain words, for the office staff and the dentist.

Each tree model's score is split exactly into one contribution per input (TreeSHAP, which XGBoost computes:
the contributions plus a base value add up to the score on the log-odds scale). The reasons shown are the inputs
pushing hardest toward what the suggestion is about, worded from the patient's own value: "2 no-shows before",
"8 months overdue for a cleaning".

- Direction: each score is explained the way it sits against the model's average (the base value), up when above,
  down when below, and the direction is stored with the reasons. That lines up with the suggestions on its own: a
  visit flagged at risk sits above average (why the chance of missing is high), a recall target below (why they
  are unlikely to book on their own), and treatment either way (what points to a yes, or what holds it back)
- Only inputs with wording are shown (configs/reasons.json). Who the patient is (age, how they pay) is never shown
  as a reason, even where it is a model input; a value with no sensible wording ("0 no-shows") is skipped
- Reasons never go to a patient

Limits: a contribution says how the model used an input for this person, not what would change the outcome. When
two inputs carry the same signal (no-shows and miss rate), the model may split the credit between them, so the
words can vary from one night to the next for the same patient.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from xgboost import DMatrix, XGBClassifier

from sadhana.config import settings

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@lru_cache(maxsize=4)
def load_settings(configs_dir: Path | None = None) -> dict:
    return json.loads(((configs_dir or settings.configs_dir) / "reasons.json").read_text())


def phrase(feature: str, value: float, cfg: dict | None = None) -> str | None:
    """Plain words for one input's value, or None when it has none (never shown, or no sensible wording)."""
    cfg = cfg or load_settings()
    spec = cfg["features"].get(feature)
    if feature in cfg["never_shown"] or spec is None or value is None or value != value:
        return None
    kind, v = spec["kind"], float(value)
    if kind == "flag":
        return spec.get(str(int(round(v))))
    if kind == "count":
        n = int(round(v))
        return spec.get("zero") if n == 0 else spec.get("one") if n == 1 else spec["many"].format(n=n)
    if kind == "share":
        if round(v * 100) == 0:
            return spec.get("zero_text")
        return spec["text"].format(p=f"{v:.0%}")
    if kind in ("months", "days", "years"):
        n = int(round(v / {"months": 30.44, "days": 1, "years": 365.25}[kind]))
        if n == 0:
            return spec.get("under_one", spec.get("zero"))
        if n == 1 and "one" in spec:
            return spec["one"]
        return spec["text"].format(n=n)
    if kind == "money":
        if round(v) == 0:
            return spec.get("zero")
        return spec["text"].format(v=f"{v:,.0f}")
    if kind == "weekday":
        return spec["text"].format(day=DAYS[int(v) % 7])
    if kind == "hour":
        h = int(v)
        return spec["text"].format(time=f"{(h - 1) % 12 + 1} {'am' if h < 12 else 'pm'}")
    return None


def contributions(clf: XGBClassifier, rows: pd.DataFrame, feats: list[str]) -> np.ndarray:
    """One column per input (the base value dropped): how much it moved each score, on the log-odds scale."""
    if len(rows) == 0:
        return np.zeros((0, len(feats)))
    m = DMatrix(rows[feats], feature_names=list(feats))
    return clf.get_booster().predict(m, pred_contribs=True)[:, : len(feats)]


def _contrib(model: object, rows: pd.DataFrame, feats: list[str]) -> np.ndarray:
    """Trees: TreeSHAP. A simple model brings its own (each signal's pull against the average patient)."""
    own = getattr(model, "contributions", None)
    return own(rows) if callable(own) else contributions(model, rows, feats)  # type: ignore[arg-type]


def explain(
    clf: XGBClassifier, rows: pd.DataFrame, feats: list[str], toward: int = 1, top_n: int | None = None
) -> list[list[str]]:
    """The top reasons for each row: inputs pushing the score in the `toward` direction, strongest first."""
    cfg = load_settings()
    top_n = top_n or cfg["top_n"]
    contrib = _contrib(clf, rows, feats) * toward
    values = rows[feats].to_numpy(dtype=float)
    out = []
    for c, v in zip(contrib, values, strict=True):
        words = []
        for j in np.argsort(-c):
            if c[j] <= 0 or len(words) == top_n:
                break
            w = phrase(feats[j], v[j], cfg)
            if w and w not in words:
                words.append(w)
        out.append(words)
    return out


def explain_either_way(
    clf: XGBClassifier, rows: pd.DataFrame, feats: list[str], top_n: int | None = None
) -> tuple[list[list[str]], list[int]]:
    """Each score explained the way it sits against the model's average: up when above, down when below. Returns
    the reasons and the direction used for each row; a row with nothing worded that way is explained the other
    way, and labeled so."""
    contrib = _contrib(clf, rows, feats)
    toward = np.where(contrib.sum(axis=1) >= 0, 1, -1)
    up, down = explain(clf, rows, feats, 1, top_n), explain(clf, rows, feats, -1, top_n)
    words, used = [], []
    for t, u, d in zip(toward, up, down, strict=True):
        first, second = (u, d) if t > 0 else (d, u)
        words.append(first or second)
        used.append(int(t) if first or not second else int(-t))
    return words, used


def as_text(reasons: list[str] | str | None) -> str:
    """Reasons for a sheet or an offer: '2 no-shows before, booked 40 days ahead'."""
    if isinstance(reasons, str):
        reasons = json.loads(reasons) if reasons.startswith("[") else [reasons]
    return ", ".join(reasons or [])
