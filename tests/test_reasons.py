"""Reason codes: every score carries its top reasons in plain words, read from the model itself.

The first tests run anywhere; the rest need Postgres (make up), skip locally without it, required in CI.
"""

import json

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text
from xgboost import DMatrix, XGBClassifier

from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.models import features as F
from sadhana.models import reasons as R
from sadhana.models.run import run_office
from sadhana.optimizer.run import plan_office
from sadhana.practice import huddle
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"
MODEL_FEATURES = {
    "missed_visit": F.MISSED_FEATURES,
    "recall_self_book": F.RECALL_FEATURES,
    "treatment_accept": F.TREATMENT_FEATURES,
    "churn": F.CHURN_FEATURES,
    "cosmetic_interest": F.COSMETIC_FEATURES,
}


def test_every_input_has_words_or_is_never_shown() -> None:
    cfg = R.load_settings(settings.configs_dir)
    for model, feats in MODEL_FEATURES.items():
        missing = [f for f in feats if f not in cfg["features"] and f not in cfg["never_shown"]]
        assert not missing, (model, missing)


def test_wording_follows_the_value() -> None:
    assert R.phrase("prior_no_shows", 2) == "2 no-shows before"
    assert R.phrase("prior_no_shows", 1) == "1 no-show before"
    assert R.phrase("prior_no_shows", 0) is None  # "0 no-shows" is never a reason
    assert R.phrase("cell_phone", 0) == "no cell phone on file"
    assert R.phrase("cell_phone", 1) is None
    assert R.phrase("days_overdue", 245) == "8 months overdue for a cleaning"
    assert R.phrase("prior_miss_rate", 0.25) == "missed 25% of past visits"
    assert R.phrase("hour", 8) == "starts at 8 am"
    assert R.phrase("hour", 15) == "starts at 3 pm"
    assert R.phrase("weekday", 0) == "a Monday visit"
    assert R.phrase("patient_cost", 412.4) == "about $412 out of pocket"
    for who in ("age", "payer_medicaid", "payer_cash", "has_secondary", "is_child_record"):
        assert R.phrase(who, 1) is None  # who the patient is: never shown as a reason
    assert R.phrase("not_a_feature", 1) is None


@pytest.fixture(scope="module")
def toy() -> tuple[XGBClassifier, pd.DataFrame, list[str]]:
    """No-shows drive the outcome, a cell phone on file lowers it, the rest is noise."""
    rng = np.random.default_rng(7)
    n = 3000
    x = pd.DataFrame(
        {
            "prior_no_shows": rng.poisson(0.6, n),
            "cell_phone": rng.integers(0, 2, n),
            "prior_visits": rng.integers(0, 20, n),
            "age": rng.uniform(5, 80, n),
        }
    )
    logit = -2.5 + 1.2 * x["prior_no_shows"] - 1.0 * x["cell_phone"]
    y = rng.random(n) < 1 / (1 + np.exp(-logit))
    feats = list(x.columns)
    clf = XGBClassifier(n_estimators=150, max_depth=3, learning_rate=0.1, random_state=0)
    clf.fit(x, y)
    return clf, x, feats


def test_contributions_add_up_to_the_score(toy) -> None:
    clf, x, feats = toy
    full = clf.get_booster().predict(DMatrix(x[feats], feature_names=feats), pred_contribs=True)
    margin = clf.get_booster().predict(DMatrix(x[feats], feature_names=feats), output_margin=True)
    assert np.allclose(full.sum(axis=1), margin, atol=1e-4)
    assert R.contributions(clf, x, feats).shape == (len(x), len(feats))


def test_reasons_come_from_the_model_and_point_the_right_way(toy) -> None:
    clf, x, feats = toy
    risky = pd.DataFrame([{"prior_no_shows": 4, "cell_phone": 0, "prior_visits": 10, "age": 70}])
    up = R.explain(clf, risky, feats, toward=1)[0]
    assert up[0] == "4 no-shows before"
    assert "no cell phone on file" in up
    assert all("age" not in w for w in up)  # a model input, never shown
    safe = pd.DataFrame([{"prior_no_shows": 0, "cell_phone": 1, "prior_visits": 10, "age": 30}])
    assert "4 no-shows before" not in R.explain(clf, safe, feats, toward=1)[0]
    # every shown reason pushes the score the way it is shown for
    c = R.contributions(clf, risky, feats)[0]
    shown = {"4 no-shows before": "prior_no_shows", "no cell phone on file": "cell_phone"}
    for w in up:
        if w in shown:
            assert c[feats.index(shown[w])] > 0


def test_either_way_follows_where_the_score_sits(toy) -> None:
    clf, x, feats = toy
    rows = pd.DataFrame(
        [
            {"prior_no_shows": 4, "cell_phone": 0, "prior_visits": 10, "age": 70},
            {"prior_no_shows": 0, "cell_phone": 1, "prior_visits": 10, "age": 30},
        ]
    )
    words, used = R.explain_either_way(clf, rows, feats)
    assert used[0] == 1 and words[0][0] == "4 no-shows before"  # well above average: what points up
    assert set(used) <= {1, -1}
    # every reason shown pushes the score the way it is labeled (the safe row has nothing worded pulling it down:
    # 0 no-shows and a cell phone on file have no wording, age is never shown, so it is explained up, labeled up)
    c = R.contributions(clf, rows, feats)
    for i in range(len(rows)):
        for w in words[i]:
            j = next(j for j, f in enumerate(feats) if R.phrase(f, rows.iloc[i][f]) == w)
            assert c[i][j] * used[i] > 0, (i, w, used[i])


@pytest.fixture(scope="module")
def scored(engine, synced):
    run_office(engine, OFFICE, SIM_TODAY)
    with office_session(engine, OFFICE) as conn:
        return conn.execute(text("SELECT model, entity_id, reasons FROM scores")).all()


def test_every_score_has_reasons_in_words(scored) -> None:
    by_model: dict[str, list[list[str]]] = {}
    for model, _, why in scored:
        by_model.setdefault(model, []).append(json.loads(why or "[]"))
    assert set(MODEL_FEATURES) - {"cosmetic_interest"} <= set(by_model)
    top_n = R.load_settings(settings.configs_dir)["top_n"]
    for model, rows in by_model.items():
        assert np.mean([bool(r) for r in rows]) >= 0.95, model
        for r in rows:
            assert len(r) <= top_n
            for w in r:
                assert "_" not in w and "{" not in w, (model, w)  # never a raw input name or an unfilled template


def test_huddle_flags_and_offers_say_why(engine, scored) -> None:
    with engine.connect() as conn:
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()
    with office_session(engine, OFFICE) as conn:
        day = huddle.next_day(conn, SIM_TODAY)
        sheet = huddle.build(conn, office, day, settings.configs_dir)
    flagged = [f for v in sheet["visits"] for f in v["flags"] if f["kind"] in ("at_risk", "likely_to_leave")]
    assert flagged, "the group office has at-risk or likely-to-leave visits"
    assert all(f["why"] for f in flagged)
    assert "why:" in huddle.render(sheet, office["name"])
    plan = plan_office(engine, OFFICE, SIM_TODAY)
    modeled = [f for f in plan.fills if f.reason.startswith(("overdue for a cleaning", "diagnosed", "urgent"))]
    assert modeled
    assert np.mean([": " in f.reason for f in modeled]) >= 0.9  # the model's reasons follow the rule's


def test_a_simple_model_scores_and_explains_like_the_full_one(toy) -> None:
    from sadhana.models.train import SimplePredictor

    _, x, feats = toy
    y = (x["prior_no_shows"] >= 2).astype(int).to_numpy()
    sp = SimplePredictor(["prior_no_shows", "cell_phone"]).fit(x, y)
    rows = pd.DataFrame([{"prior_no_shows": 4, "cell_phone": 0, "patient_id": "P1", "appt_id": "A1"}])
    out = sp.scored(rows, "appt_id")
    assert list(out.columns) == ["entity_id", "patient_id", "score", "reasons", "reasons_toward"]
    assert out["score"].iloc[0] > 0.5 and out["reasons_toward"].iloc[0] == 1
    assert "4 no-shows before" in json.loads(out["reasons"].iloc[0])
