"""Who outreach actually moves: an uplift model learned from the outreach group and the holdout.

Ranking by "likely to book" contacts many people who would have booked anyway, and people no message will move.
What matters is the difference outreach makes for each person: P(book | contacted) - P(book | left alone).

The model: logistic regression with every feature also crossed with "was contacted" (an S-learner with
interactions), L2-regularized. Holdouts are a few hundred people a month, too few for two separate tree models to
learn a difference reliably; the shared terms learn who books anyway, the crossed terms learn who outreach moves.

Graded on data it was not fit on (5-fold cross-fitting), against the order outreach already uses and against a
simple rule (the lift measured in each segment: new, established, lapsed). Raw predictions are shrunk to the spread
the held-out data supports (calibration). Outreach uses the model's order only when it finds more than both, the
patients it ranks in the top half really do show more lift than the bottom half, and 90% of bootstrap resamples
agree it beats the usual order. Training uses every month of outreach so far, so it sharpens as months add up.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold
from sklearn.preprocessing import StandardScaler
from sqlalchemy import Connection, Engine, insert, text

from sadhana.config import settings
from sadhana.data.schema import uplift_models, uplift_scores
from sadhana.models import features as F

Row = dict[str, Any]


def load_settings() -> Row:
    return json.loads((settings.configs_dir / "uplift.json").read_text())


class UpliftModel:
    def __init__(self, feats: list[str], c: float) -> None:
        self.feats, self.c = feats, c
        self.scaler = StandardScaler()
        self.clf = LogisticRegression(C=c, max_iter=5000)

    def _design(self, x: np.ndarray, t: np.ndarray) -> np.ndarray:
        return np.hstack([x, t[:, None], x * t[:, None]])

    def fit(self, rows: pd.DataFrame, treated: np.ndarray, y: np.ndarray) -> UpliftModel:
        x = self.scaler.fit_transform(rows[self.feats].to_numpy(float))
        self.clf.fit(self._design(x, treated.astype(float)), y)
        return self

    def predict(self, rows: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(uplift, chance if contacted, chance if left alone) per row."""
        x = self.scaler.transform(rows[self.feats].to_numpy(float))
        p1 = self.clf.predict_proba(self._design(x, np.ones(len(x))))[:, 1]
        p0 = self.clf.predict_proba(self._design(x, np.zeros(len(x))))[:, 1]
        return p1 - p0, p1, p0

    def top_terms(self, n: int = 5) -> list[tuple[str, float]]:
        """Features that most change how much outreach moves someone (the crossed terms), signed."""
        k = len(self.feats)
        crossed = self.clf.coef_[0][k + 1 :]
        order = np.argsort(-np.abs(crossed))[:n]
        return [(self.feats[i], round(float(crossed[i]), 3)) for i in order]


def qini(score: np.ndarray, treated: np.ndarray, y: np.ndarray) -> float:
    """Area between the Qini curve and random targeting, per person: extra successes found by contacting people
    in the score's order, compared with contacting them in random order. 0 = no better than random."""
    order = np.argsort(-score, kind="stable")
    t, yy = treated[order].astype(float), y[order].astype(float)
    nt, nc = np.cumsum(t), np.cumsum(1 - t)
    yt, yc = np.cumsum(yy * t), np.cumsum(yy * (1 - t))
    curve = yt - np.divide(yc * nt, nc, out=np.zeros_like(yc), where=nc > 0)
    n = len(score)
    random = curve[-1] * np.arange(1, n + 1) / n
    return float((curve - random).sum() / n / n)


def beats_confidence(
    model: np.ndarray, usual: np.ndarray, treated: np.ndarray, y: np.ndarray, n: int, seed: int
) -> float:  # fmt: skip
    """Share of bootstrap resamples where the model's order finds more than the usual order: how sure the gain is
    not noise."""
    rng = np.random.default_rng(seed)
    wins = 0
    for _ in range(n):
        i = rng.integers(0, len(y), len(y))
        wins += qini(model[i], treated[i], y[i]) > qini(usual[i], treated[i], y[i])
    return wins / n


def calibrate(pred: np.ndarray, treated: np.ndarray, y: np.ndarray) -> tuple[float, float, float]:
    """How much of the predicted spread between patients is real, from data the model was not fit on. Least
    squares of y ~ 1 + t + pred + t x (pred - mean): the last coefficient is the calibration slope (1 = the spread is
    right, 0 = all noise). Taken one standard error low, so a slope the data can barely support counts as noise.
    Returns (center = measured difference in rates, mean prediction, slope clipped to 0..1). Small holdouts make raw
    predictions far too spread out; ordering by them would drop people outreach does move."""
    m = float(pred.mean())
    x = np.column_stack([np.ones(len(y)), treated, pred, treated * (pred - m)])
    coef, *_ = np.linalg.lstsq(x, y.astype(float), rcond=None)
    resid = y - x @ coef
    cov = np.linalg.pinv(x.T @ x) * float(resid @ resid) / max(len(y) - x.shape[1], 1)
    slope = coef[3] - np.sqrt(max(cov[3, 3], 0.0))
    center = float(y[treated == 1].mean() - y[treated == 0].mean())
    return center, m, float(np.clip(slope, 0.0, 1.0))


def _segment_rule(train: pd.DataFrame, test: pd.DataFrame) -> np.ndarray:
    """Baseline: each test row gets the lift measured in its segment on the training rows (difference of rates)."""
    rate = train.groupby(["segment", "treated"])["y"].mean().unstack()
    overall = train[train["treated"] == 1]["y"].mean() - train[train["treated"] == 0]["y"].mean()
    diff = (rate.get(1) - rate.get(0)) if {0, 1} <= set(rate.columns) else pd.Series(dtype=float)
    return test["segment"].map(diff).fillna(overall).to_numpy(float)


def _halves(score: np.ndarray, treated: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Observed lift (outreach rate - holdout rate) among the top half by score, and the bottom half."""
    top = score >= np.median(score)
    out = []
    for m in (top, ~top):
        t, c = y[m & (treated == 1)], y[m & (treated == 0)]
        out.append(float(t.mean() - c.mean()) if len(t) and len(c) else float("nan"))
    return out[0], out[1]


@dataclass
class GroupResult:
    lift_group: str
    n_outreach: int
    n_holdout: int
    qini_model: float = float("nan")
    qini_segment: float = float("nan")
    qini_usual: float = float("nan")  # the order outreach uses today: least likely to book alone, or expected value
    confidence: float = float("nan")  # share of bootstrap resamples where the model's order beats the usual one
    center: float = float("nan")  # measured difference in booking rates, outreach vs holdout
    mean_pred: float = float("nan")
    slope: float = float("nan")  # calibration: how much of the predicted spread between patients is real
    top_half_lift: float = float("nan")
    bottom_half_lift: float = float("nan")
    trusted: bool = False
    reason: str = ""
    top_terms: list[tuple[str, float]] = field(default_factory=list)
    model: UpliftModel | None = field(default=None, repr=False)
    crossfit: pd.DataFrame = field(default_factory=pd.DataFrame, repr=False)


def training_rows(conn: Connection) -> pd.DataFrame:
    return pd.DataFrame(
        conn.execute(
            text(
                "SELECT t.target_id, t.patient_id, t.targeted_on AS at, coalesce(t.segment, 'established') AS segment, "
                "t.lift_group, t.arm, r.success FROM outreach_targets t JOIN outreach_results r USING (target_id) "
                "WHERE t.lift_group IN ('recall', 'treatment') AND t.status IN ('messaged', 'desk_call', 'held_out') "
                "ORDER BY t.target_id"
            )
        )
        .mappings()
        .all()
    )


def usual_orders(conn: Connection) -> dict[str, tuple[dict[str, float], dict[str, float]]]:
    """Per group, the order outreach uses without the model, and what one success is worth: recall goes to the
    patients least likely to book on their own (each visit counts the same); treatment by expected value, worth the
    item's value."""
    recall = conn.execute(text("SELECT patient_id, score FROM scores WHERE model = 'recall_self_book'")).tuples()
    nb = conn.execute(text("SELECT patient_id, value, expected_value FROM next_best")).tuples().all()
    return {
        "recall": ({p: -float(v) for p, v in recall}, {}),
        "treatment": ({p: float(e) for p, _, e in nb}, {p: float(v) for p, v, _ in nb}),
    }


def train(
    data: dict[str, pd.DataFrame], targets: pd.DataFrame, cfg: Row,
    orders: dict[str, tuple[dict[str, float], dict[str, float]]] | None = None,
) -> list[GroupResult]:  # fmt: skip
    """Fit and grade one model per group. Each success counts at what it is worth (a visit, or the item's value),
    and the model's order (worth x calibrated uplift) has to find more than the usual order and the segment rule
    on patients it was not fit on, in 90% of bootstrap resamples."""
    out: list[GroupResult] = []
    if targets.empty:
        return out
    orders = orders or {}
    rows = F.uplift_frame(data, targets)
    rows["treated"] = rows["arm"].eq("outreach").astype(int)
    rows["y"] = rows["success"].astype(int)
    for group in cfg["groups"]:
        g = rows[rows["lift_group"].eq(group)].reset_index(drop=True)
        n1, n0 = int(g["treated"].sum()), int((1 - g["treated"]).sum())
        r = GroupResult(group, n1, n0)
        out.append(r)
        if n1 < cfg["min_outreach"] or n0 < cfg["min_holdout"]:
            r.reason = f"needs {cfg['min_outreach']} contacted and {cfg['min_holdout']} held out"
            continue
        pred, seg = np.zeros(len(g)), np.zeros(len(g))
        folds = StratifiedKFold(cfg["folds"], shuffle=True, random_state=cfg["seed"])
        for tr, te in folds.split(g, g["treated"] * 2 + g["y"]):
            m = UpliftModel(F.UPLIFT_FEATURES, cfg["regularization_c"])
            m.fit(g.iloc[tr], g["treated"].to_numpy()[tr], g["y"].to_numpy()[tr])
            pred[te] = m.predict(g.iloc[te])[0]
            seg[te] = _segment_rule(g.iloc[tr], g.iloc[te])
        t, y = g["treated"].to_numpy(), g["y"].to_numpy()
        usual_map, worth_map = orders.get(group, ({}, {}))
        worth = _mapped(g["patient_id"], worth_map, 1.0)
        usual = _mapped(g["patient_id"], usual_map, 0.0)
        r.center, r.mean_pred, r.slope = calibrate(pred, t, y)
        model_order = worth * np.clip(r.center + r.slope * (pred - r.mean_pred), 0, None)
        if r.slope == 0:
            model_order = worth * pred  # still graded; a zero slope is never trusted
        gained = y * worth
        r.qini_model = qini(model_order, t, gained)
        r.qini_usual = qini(usual, t, gained) if usual_map else 0.0
        r.qini_segment = qini(worth * seg, t, gained)
        r.top_half_lift, r.bottom_half_lift = _halves(pred, t, y)
        r.confidence = beats_confidence(model_order, usual, t, gained, cfg["bootstrap"], cfg["seed"])
        best_other = max(r.qini_usual, r.qini_segment, 0.0)
        r.trusted = (
            r.slope > 0
            and r.qini_model > best_other
            and r.top_half_lift > r.bottom_half_lift
            and r.confidence >= cfg["min_confidence"]
        )
        if r.trusted:
            r.reason = "finds more than the usual order and the segment rule"
        elif r.qini_model <= best_other:
            r.reason = "no better than the usual order yet"
        else:
            r.reason = f"better, but not sure enough yet ({r.confidence:.0%} of resamples)"
        r.model = UpliftModel(F.UPLIFT_FEATURES, cfg["regularization_c"]).fit(g, t, y)
        r.top_terms = r.model.top_terms()
        r.crossfit = g[["target_id", "patient_id", "at", "segment"]].assign(uplift=pred, treated=t, y=y)
    return out


def _mapped(pids: pd.Series, values: dict[str, float], default: float) -> np.ndarray:
    if not values:
        return np.full(len(pids), default)
    fill = float(np.median(list(values.values())))
    return pids.map(values).astype(float).fillna(fill).to_numpy()


def candidates(conn: Connection, today: date) -> pd.DataFrame:
    """Patients outreach could reach next: overdue for a cleaning, or with open treatment (one row per group)."""
    status = {
        r[0]: r[1:]
        for r in conn.execute(text("SELECT patient_id, first_visit, last_visit, completed_visits FROM patient_status"))
    }

    def segment(pid: str) -> str:  # the outreach agent's rule
        first, last, n = status.get(pid, (None, None, 0))
        if last is None or (today - last).days > 548:
            return "lapsed"
        return "new" if (n or 0) <= 2 or (first and (today - first).days <= 365) else "established"

    recall = [r[0] for r in conn.execute(text("SELECT patient_id FROM scores WHERE model = 'recall_self_book'"))]
    treat = [r[0] for r in conn.execute(text("SELECT DISTINCT patient_id FROM next_best ORDER BY patient_id"))]
    rows = [{"patient_id": p, "lift_group": "recall"} for p in sorted(set(recall))]
    rows += [{"patient_id": p, "lift_group": "treatment"} for p in treat]
    df = pd.DataFrame(rows, columns=["patient_id", "lift_group"])
    df["at"] = pd.Timestamp(today)
    df["segment"] = df["patient_id"].map(segment)
    return df


def score(data: dict[str, pd.DataFrame], cands: pd.DataFrame, results: list[GroupResult]) -> pd.DataFrame:
    out = []
    feats = F.uplift_frame(data, cands) if len(cands) else cands
    for r in results:
        if r.model is None:
            continue
        g = feats[feats["lift_group"].eq(r.lift_group)]
        if g.empty:
            continue
        raw, p1, p0 = r.model.predict(g)
        u = r.center + r.slope * (raw - r.mean_pred)  # calibrated: real spread around the measured lift
        out.append(
            pd.DataFrame(
                {
                    "patient_id": g["patient_id"].to_numpy(),
                    "lift_group": r.lift_group,
                    "uplift": u.round(4),
                    "p_contacted": p1.round(4),
                    "p_alone": p0.round(4),
                }
            )  # fmt: skip
        )
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def save(engine: Engine, office_id: str, as_of: date, results: list[GroupResult], scores: pd.DataFrame) -> None:
    from sadhana.data.db import office_session

    with engine.begin() as conn:
        for r in results:
            conn.execute(
                insert(uplift_models).values(
                    office_id=office_id,
                    as_of=as_of,
                    lift_group=r.lift_group,
                    n_outreach=r.n_outreach,
                    n_holdout=r.n_holdout,
                    qini_model=_num(r.qini_model),
                    qini_segment=_num(r.qini_segment),
                    confidence=_num(r.confidence),
                    top_half_lift=_num(r.top_half_lift),
                    bottom_half_lift=_num(r.bottom_half_lift),
                    trusted=r.trusted,
                    reason=r.reason,
                )  # fmt: skip
            )
    with office_session(engine, office_id) as conn:
        conn.execute(text("DELETE FROM uplift_scores"))
        if len(scores):
            conn.execute(insert(uplift_scores), [{"office_id": office_id, **s} for s in scores.to_dict("records")])


def _num(v: float) -> float | None:
    return None if v != v else round(float(v), 6)


def trusted_scores(conn: Connection) -> dict[str, dict[str, float]]:
    """Uplift per patient for each group whose model is trusted; empty otherwise (outreach keeps its usual order).
    Read from the office's own table, so one office never sees another's models."""
    out: dict[str, dict[str, float]] = {}
    for pid, group, u in conn.execute(
        text("SELECT patient_id, lift_group, uplift FROM uplift_scores WHERE trusted ORDER BY lift_group, patient_id")
    ):
        out.setdefault(group, {})[pid] = float(u)
    return out
