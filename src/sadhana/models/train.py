"""Train, test and score the nightly models for one office.

- missed_visit: chance a booked visit ends as a no-show or late cancel
- recall_self_book: chance an overdue patient books a cleaning on their own within 60 days, with nothing more
  than the office's usual reminders. Low scores are the patients outreach should go to first
- treatment_accept: chance a diagnosed item gets booked within 90 days under the office's usual follow-up
- churn: chance an active patient has no visit in the next 12 months
- cosmetic_interest: chance an adult who opted in to cosmetic information is interested (cross-fitted, below)

Each model is XGBoost on point-in-time features, tested on the most recent months it never saw (train on the
past, early-stop on the next stretch, test on the latest), then used to score what is open today.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd
from sklearn.calibration import calibration_curve
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score
from sklearn.model_selection import StratifiedKFold
from xgboost import XGBClassifier

from sadhana.benefits.rules import add_months
from sadhana.data.catalog import cosmetic_codes
from sadhana.models import features as F
from sadhana.models import reasons as R

VERSION = "1"
PARAMS = {
    "n_estimators": 800,
    "learning_rate": 0.03,
    "max_depth": 4,
    "min_child_weight": 5,
    "subsample": 0.8,
    "colsample_bytree": 0.8,
    "reg_lambda": 1.0,
    "tree_method": "hist",
    "eval_metric": "logloss",
    "early_stopping_rounds": 50,
    "random_state": 42,
    "n_jobs": 4,
}


# Missed visits are rare (about 1 in 10) and the signal is weak, so that model gets shallower, more regularized
# trees; on the scorecard this holds up better on hidden offices than the shared settings (docs/13_m10_segments.md)
MODEL_PARAMS = {
    "missed_visit": {"max_depth": 3, "min_child_weight": 30, "reg_lambda": 5.0, "colsample_bytree": 0.6},
}


class Predictor:
    """The trained model plus an optional Platt adjustment fit on the most recent months, so probabilities stay
    honest when behavior drifts over time (acceptance rates rising, for example)."""

    def __init__(self, clf: XGBClassifier, feats: list[str]) -> None:
        self.clf, self.feats = clf, feats
        self.a, self.b = 1.0, 0.0

    def _raw(self, rows: pd.DataFrame) -> np.ndarray:
        return self.clf.predict_proba(rows[self.feats])[:, 1]

    def recalibrate(self, rows: pd.DataFrame, y: np.ndarray) -> None:
        if len(set(y)) < 2:
            return
        z = _logit(self._raw(rows)).reshape(-1, 1)
        lr = LogisticRegression(C=1e6).fit(z, y)
        a, b = float(lr.coef_[0][0]), float(lr.intercept_[0])
        if a < 0.2 or len(y) < RECAL_SLOPE_MIN_ROWS:
            # a flat or negative slope on a small window would flatten or flip the model's ranking (found by the
            # scorecard), and a slope needs far more rows than a level: below that, keep the ranking and only shift
            # the level to the recent rate (137 recent items fit a slope of 1.2 that made calibration worse)
            a, b = 1.0, float(_logit(np.array([y.mean()]))[0] - np.mean(z))
        # an unregularized fit on a few hundred recent rows can stretch every score to the extremes (the small
        # practice's treatment model: calibration error 0.21 on about 150 rows). Pulled toward no change in
        # proportion to how little it saw: thousands of rows keep nearly all of the refit, 150 about a quarter
        w = len(y) / (len(y) + RECAL_PRIOR_ROWS)
        self.a, self.b = 1 + w * (a - 1), w * b

    def __call__(self, rows: pd.DataFrame) -> np.ndarray:
        if len(rows) == 0:
            return np.array([])
        return 1 / (1 + np.exp(-(self.a * _logit(self._raw(rows)) + self.b)))

    def scored(self, rows: pd.DataFrame, entity: str, toward: int | None = None) -> pd.DataFrame:
        """entity_id, patient_id, score and its top reasons in plain words (JSON lists) for the rows scored tonight,
        with the direction they explain (+1 up, -1 down; `toward=None`: whichever way each score sits). The
        adjustment above only rescales the score (its slope is kept positive), so the inputs pushing it up or down
        are the trees' own."""
        if toward is None:
            words, used = R.explain_either_way(self.clf, rows, self.feats)
        else:
            words, used = R.explain(self.clf, rows, self.feats, toward), [toward] * len(rows)
        return pd.DataFrame(
            {
                "entity_id": rows[entity].to_numpy(),
                "patient_id": rows["patient_id"].to_numpy(),
                "score": self(rows),
                "reasons": [json.dumps(w) for w in words],
                "reasons_toward": used,
            }
        )


def _logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


@dataclass
class ModelResult:
    model: str
    version: str
    n_train: int
    n_test: int
    base_rate: float
    auc: float
    brier: float
    log_loss: float
    calibration_error: float  # mean gap between predicted and observed rates across ten bins
    top_features: list[tuple[str, float]]
    scores: pd.DataFrame = field(repr=False)  # entity_id, patient_id, score, reasons (plain words), reasons_toward
    test_scores: pd.DataFrame = field(default_factory=pd.DataFrame, repr=False)  # held-out rows, for grading
    in_use: bool = True  # False: trained and graded, but too weak at this office to put in front of anyone
    kind: str = "trees"  # "simple": past behavior beat the full model on this office's own history
    note: str = ""

    def metrics(self) -> dict:
        return {
            "n_train": self.n_train,
            "n_test": self.n_test,
            "base_rate": round(self.base_rate, 4),
            "auc": round(self.auc, 4),
            "brier": round(self.brier, 4),
            "log_loss": round(self.log_loss, 4),
            "calibration_error": round(self.calibration_error, 4),
            "top_features": [[n, round(v, 4)] for n, v in self.top_features],
            "in_use": self.in_use,
            "kind": self.kind,
        }


# A small office has a few hundred of the rarer outcome to learn from, too few for the full model to beat simple
# past behavior reliably (the small-office study: the full missed-visit model tested at 0.50 where past misses alone
# scored 0.58). Below SMALL_OFFICE_RARE in the history before the test, the two are compared on the office's own
# history in rolling three-month windows, and the simple one is used when it does at least as well
SMALL_OFFICE_RARE = 1500
# Recall only: for missed visits the choice itself was as noisy as the problem (picked in the long-visits study
# office, the simple model tested at 0.45 where the full one had 0.55); for recall it helped where chosen
SIMPLE_FEATURES = {
    "recall_self_book": ["days_overdue", "days_since_last_visit", "prior_completed", "prior_miss_rate"],
}


class SimplePredictor:
    """A few behavior signals in a regularized logistic regression on standardized inputs. Its reasons are each
    signal's pull: coefficient times how far this patient sits from the average one."""

    def __init__(self, feats: list[str]) -> None:
        self.feats = feats

    def fit(self, x: pd.DataFrame, y: np.ndarray) -> SimplePredictor:
        raw = x[self.feats].astype(float)
        self.mu, self.sd = raw.mean(), raw.std().replace(0, 1).fillna(1)
        self.lr = LogisticRegression(C=1.0, max_iter=1000).fit(self._z(x), y)
        return self

    def _z(self, rows: pd.DataFrame) -> np.ndarray:
        return ((rows[self.feats].astype(float).fillna(self.mu) - self.mu) / self.sd).to_numpy()

    def __call__(self, rows: pd.DataFrame) -> np.ndarray:
        return self.lr.predict_proba(self._z(rows))[:, 1] if len(rows) else np.array([])

    def contributions(self, rows: pd.DataFrame) -> np.ndarray:
        return self._z(rows) * self.lr.coef_[0] if len(rows) else np.zeros((0, len(self.feats)))

    def scored(self, rows: pd.DataFrame, entity: str, toward: int | None = None) -> pd.DataFrame:
        if toward is None:
            words, used = R.explain_either_way(self, rows, self.feats)  # type: ignore[arg-type]
        else:
            words, used = R.explain(self, rows, self.feats, toward), [toward] * len(rows)  # type: ignore[arg-type]
        return pd.DataFrame(
            {
                "entity_id": rows[entity].to_numpy(),
                "patient_id": rows["patient_id"].to_numpy(),
                "score": self(rows),
                "reasons": [json.dumps(w) for w in words],
                "reasons_toward": used,
            }
        )


def _simple_wins(
    model_name: str, before: pd.DataFrame, time_col: str, target: str, feats: list[str], trees: int
) -> tuple[bool, float, float]:
    """Rolling three-month windows over the history before the test: each model fit on what came before a window
    and scored on it. True when the simple model's average AUC is at least the full model's."""
    simple_feats, end = SIMPLE_FEATURES[model_name], before[time_col].max()
    full, simple = [], []
    for k in range(3):
        hi, lo = end - pd.DateOffset(months=3 * k), end - pd.DateOffset(months=3 * (k + 1))
        fit, score = before[before[time_col] < lo], before[(before[time_col] >= lo) & (before[time_col] <= hi)]
        if fit[target].nunique() < 2 or score[target].nunique() < 2:
            continue
        params = {**PARAMS, **MODEL_PARAMS.get(model_name, {}), "n_estimators": max(trees, 20)}
        params.pop("early_stopping_rounds", None)
        clf = XGBClassifier(**params).fit(fit[feats], fit[target], verbose=False)
        full.append(roc_auc_score(score[target], clf.predict_proba(score[feats])[:, 1]))
        sp = SimplePredictor(simple_feats).fit(fit, fit[target].to_numpy())
        simple.append(roc_auc_score(score[target], sp(score)))
    if not full:
        return False, float("nan"), float("nan")
    return float(np.mean(simple)) >= float(np.mean(full)), float(np.mean(simple)), float(np.mean(full))


def _fit_and_test(
    model_name: str,
    labeled: pd.DataFrame,
    time_col: str,
    target: str,
    feats: list[str],
    test_from: pd.Timestamp,
    valid_from: pd.Timestamp,
    recalibrate: bool = False,
) -> tuple[Predictor, ModelResult]:
    train = labeled[labeled[time_col] < valid_from]
    valid = labeled[(labeled[time_col] >= valid_from) & (labeled[time_col] < test_from)]
    test = labeled[labeled[time_col] >= test_from]
    if min(len(train), len(valid), len(test)) == 0 or train[target].nunique() < 2:
        raise ValueError(f"{model_name}: not enough history to train and test")
    clf = XGBClassifier(**{**PARAMS, **MODEL_PARAMS.get(model_name, {})})
    clf.fit(train[feats], train[target], eval_set=[(valid[feats], valid[target])], verbose=False)
    model: Predictor | SimplePredictor = Predictor(clf, feats)
    if recalibrate:
        model.recalibrate(valid[feats], valid[target].to_numpy())
    kind, note = "trees", ""
    before = pd.concat([train, valid])
    rare = min(int(before[target].sum()), int(len(before) - before[target].sum()))
    if model_name in SIMPLE_FEATURES and rare < SMALL_OFFICE_RARE:
        trees = int(getattr(clf, "best_iteration", None) or PARAMS["n_estimators"]) + 1
        wins, a_simple, a_full = _simple_wins(model_name, before, time_col, target, feats, trees)
        if wins:
            model = SimplePredictor(SIMPLE_FEATURES[model_name]).fit(before, before[target].to_numpy())
            kind = "simple"
            note = (f"past behavior alone beat the full model on this office's own history (AUC {a_simple:.2f} "
                    f"against {a_full:.2f} over the last three quarters): too few cases at this office to learn "
                    "more from")  # fmt: skip
    p = model(test)
    y = test[target].to_numpy()
    obs, pred = calibration_curve(y, p, n_bins=10, strategy="quantile")
    if kind == "simple":
        w = np.abs(model.lr.coef_[0])  # type: ignore[union-attr]
        gain = dict(zip(SIMPLE_FEATURES[model_name], w / (w.sum() or 1.0), strict=True))
    else:
        gain = clf.get_booster().get_score(importance_type="gain")
    total = sum(gain.values()) or 1.0
    top = sorted(((k, v / total) for k, v in gain.items()), key=lambda kv: -kv[1])[:8]
    result = ModelResult(
        model_name,
        VERSION,
        len(train),
        len(test),
        float(y.mean()),
        float(roc_auc_score(y, p)) if len(set(y)) > 1 else float("nan"),
        float(brier_score_loss(y, p)),
        float(log_loss(y, p, labels=[0, 1])),
        float(np.mean(np.abs(obs - pred))),
        top,
        pd.DataFrame(),
        kind=kind,
        note=note,
    )
    return model, result


def train_missed_visit(data: dict[str, pd.DataFrame], today: date, ctx: dict | None = None) -> ModelResult:
    rows = F.with_payer_dummies(F.missed_visit_frame(data))
    t = pd.Timestamp(today)
    labeled = rows[rows["missed"].notna() & (rows["date"] < t)]
    test_from = pd.Timestamp(add_months(today, -4))
    valid_from = pd.Timestamp(add_months(today, -6))
    clf, result = _fit_and_test("missed_visit", labeled, "date", "missed", F.MISSED_FEATURES, test_from, valid_from)
    upcoming = rows[rows["status"].eq("scheduled") & (rows["date"] >= t)]
    result.scores = clf.scored(upcoming, "appt_id")  # why the chance of missing is high (or low)
    return result


def train_recall_self_book(data: dict[str, pd.DataFrame], today: date, ctx: dict | None = None) -> ModelResult:
    first = data["appointments"]["date"].min().date()
    snaps = []
    d = date(first.year, first.month, 1)
    d = add_months(d, 7)  # enough history for anyone to be overdue
    while d <= today:
        snaps.append(d)
        d = add_months(d, 1)
    if snaps[-1] != today:
        snaps.append(today)
    rows = F.with_payer_dummies(F.recall_frame(data, snaps))
    labeled = rows[rows["booked"].notna()]
    last_labeled = labeled["snapshot"].max()
    test_from = last_labeled - pd.DateOffset(months=3)
    valid_from = last_labeled - pd.DateOffset(months=5)
    clf, result = _fit_and_test(
        "recall_self_book", labeled, "snapshot", "booked", F.RECALL_FEATURES, test_from, valid_from
    )
    now = rows[rows["snapshot"].eq(pd.Timestamp(today))]
    result.scores = clf.scored(now, "patient_id")  # why they are unlikely (or likely) to book on their own
    return result


def train_treatment_accept(data: dict[str, pd.DataFrame], today: date, ctx: dict | None = None) -> ModelResult:
    """`ctx` carries the office's fees, benefit classes and patient-cost estimates (see run.py)."""
    ctx = ctx or {}
    rows = F.with_payer_dummies(
        F.treatment_frame(data, ctx.get("fees", {}), ctx.get("classes", {}), ctx.get("patient_cost", {}))
    )
    labeled = rows[rows["booked"].notna()]
    last = labeled["diagnosed_on"].max()
    # acceptance drifts over time, so test on six months, recalibrate on the three before them
    test_from = last - pd.DateOffset(months=6)
    valid_from = last - pd.DateOffset(months=9)
    clf, result = _fit_and_test(
        "treatment_accept",
        labeled,
        "diagnosed_on",
        "booked",
        F.TREATMENT_FEATURES,
        test_from,
        valid_from,
        recalibrate=True,
    )
    open_items = rows[rows["status"].isin(F.OPEN_STATUSES)]
    result.scores = clf.scored(open_items, "plan_id")  # what points to a yes, or holds it back
    return result


def train_churn(data: dict[str, pd.DataFrame], today: date, ctx: dict | None = None) -> ModelResult:
    """Chance an active patient has no visit in the next 12 months: monthly snapshots of who was active, labeled
    by whether they came back within a year; tested on the latest three snapshots whose year is over."""
    first = data["appointments"]["date"].min().date()
    snaps, d = [], add_months(date(first.year, first.month, 1), 12)
    while d <= today:
        snaps.append(d)
        d = add_months(d, 1)
    if snaps[-1] != today:
        snaps.append(today)
    rows = F.with_payer_dummies(F.churn_frame(data, snaps))
    labeled = rows[rows["churned"].notna()]
    last = labeled["snapshot"].max()
    model, result = _fit_and_test(
        "churn", labeled, "snapshot", "churned", F.CHURN_FEATURES,
        last - pd.DateOffset(months=2), last - pd.DateOffset(months=5), recalibrate=True,
    )  # fmt: skip
    test = labeled[labeled["snapshot"] >= last - pd.DateOffset(months=2)]
    result.test_scores = pd.DataFrame(
        {"patient_id": test["patient_id"].to_numpy(), "snapshot": test["snapshot"].to_numpy(), "score": model(test)}
    )
    now = rows[rows["snapshot"].eq(pd.Timestamp(today))]
    result.scores = model.scored(now, "patient_id")  # why they are likely (or unlikely) to leave
    return result


# a small, steady model for a small population: no early stopping (there is no later stretch to stop on)
COSMETIC_PARAMS = {**{k: v for k, v in PARAMS.items() if k != "early_stopping_rounds"},
                   "n_estimators": 250, "learning_rate": 0.05, "max_depth": 3, "min_child_weight": 10,
                   "reg_lambda": 5.0}  # fmt: skip
# Used only where it clearly beats a coin flip at this office (out of fold); below that its flags would be noise in
# front of the dentist. Found by the scorecard: an office with few opted-in patients got a weak model that still
# flagged visits. The fix is this gate, not a lower bar on the scorecard
# A small office tests on a few hundred patients, where a weak model can reach 0.6 by luck (the small-practice demo
# office tested at 0.607 on 336 patients; its true AUC was 0.54). So it must also be clearly above 0.55: the AUC's
# lower 95% one-sided bound (Hanley and McNeil's standard error) at least `floor`
RECAL_PRIOR_ROWS = 400  # how much a recent-window refit has to see before it is trusted over the trained model
RECAL_SLOPE_MIN_ROWS = 500  # below this, the refit only moves the level, never the slope

COSMETIC_MIN = {"rows": 60, "each_class": 10, "auc": 0.6, "floor": 0.55, "z": 1.645}


def auc_se(auc: float, n_pos: int, n_neg: int) -> float:
    """Standard error of an AUC (Hanley and McNeil, 1982): wide when there are few of either class."""
    q1, q2 = auc / (2 - auc), 2 * auc**2 / (1 + auc)
    var = (auc * (1 - auc) + (n_pos - 1) * (q1 - auc**2) + (n_neg - 1) * (q2 - auc**2)) / max(n_pos * n_neg, 1)
    return float(np.sqrt(max(var, 0.0)))


def train_cosmetic_interest(data: dict[str, pd.DataFrame], today: date, ctx: dict | None = None) -> ModelResult | None:
    """Chance an adult who opted in to hear about cosmetic options is interested, learned from who has asked
    (a cosmetic item on their chart). Interest is a trait, not an event in time, so instead of a past/future split
    the opted-in patients are split five ways: each fifth is scored by a model fit on the other four, and the test
    numbers are on those out-of-fold scores. For the dentist only: these scores never trigger a message.
    None when too few patients have opted in to learn anything."""
    codes = (ctx or {}).get("cosmetic_codes") or sorted(cosmetic_codes())
    rows = F.cosmetic_frame(data, today, codes)
    if len(rows) < COSMETIC_MIN["rows"]:
        return None
    y = rows["interested"].to_numpy()
    if min(int(y.sum()), int(len(y) - y.sum())) < COSMETIC_MIN["each_class"]:
        return None
    x = rows[F.COSMETIC_FEATURES]
    oof, gain, why, way = np.zeros(len(rows)), {}, [""] * len(rows), [1] * len(rows)
    for fit, held in StratifiedKFold(5, shuffle=True, random_state=42).split(x, y):
        clf = XGBClassifier(**COSMETIC_PARAMS)
        clf.fit(x.iloc[fit], y[fit], verbose=False)
        oof[held] = clf.predict_proba(x.iloc[held])[:, 1]
        # each patient's reasons come from the model that scored them, the one that never saw them
        words, used = R.explain_either_way(clf, x.iloc[held], F.COSMETIC_FEATURES)
        for i, w, u in zip(held, words, used, strict=True):
            why[i], way[i] = json.dumps(w), u
        for k, v in clf.get_booster().get_score(importance_type="gain").items():
            gain[k] = gain.get(k, 0.0) + v
    obs, pred = calibration_curve(y, oof, n_bins=10, strategy="quantile")
    total = sum(gain.values()) or 1.0
    scores = pd.DataFrame(
        {"entity_id": rows["patient_id"].to_numpy(), "patient_id": rows["patient_id"].to_numpy(), "score": oof,
         "reasons": why, "reasons_toward": way}
    )  # fmt: skip
    auc = float(roc_auc_score(y, oof))
    low = auc - COSMETIC_MIN["z"] * auc_se(auc, int(y.sum()), int(len(y) - y.sum()))
    in_use = auc >= COSMETIC_MIN["auc"] and low >= COSMETIC_MIN["floor"]
    if not in_use:
        scores = scores.iloc[0:0]
    return ModelResult(
        "cosmetic_interest", VERSION, len(rows), len(rows), float(y.mean()), auc,
        float(brier_score_loss(y, oof)), float(log_loss(y, oof, labels=[0, 1])), float(np.mean(np.abs(obs - pred))),
        sorted(((k, v / total) for k, v in gain.items()), key=lambda kv: -kv[1])[:8], scores,
        test_scores=rows[["patient_id", "interested"]].assign(score=oof), in_use=in_use,
    )  # fmt: skip
