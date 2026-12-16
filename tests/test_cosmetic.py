"""The cosmetic interest model: opted-in adults only, cosmetic items kept out of the features, scores for the dentist
and never a path to a message.

Needs Postgres (make up) except the pure tests; skips locally without it, required in CI.
"""

from datetime import timedelta
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.catalog import cosmetic_codes
from sadhana.data.db import office_session
from sadhana.models import features as F
from sadhana.models.run import run_office
from sadhana.models.train import COSMETIC_MIN, auc_se, train_cosmetic_interest
from sadhana.practice import huddle
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"
COSMETIC = sorted(cosmetic_codes())


def _tiny() -> dict[str, pd.DataFrame]:
    """Three patients: an opted-in adult who asked about whitening, an adult who did not opt in, an opted-in child."""
    patients = pd.DataFrame(
        {
            "patient_id": ["A", "B", "C"],
            "household_id": ["h1", "h2", "h3"],
            "birth_date": pd.to_datetime(["1990-01-01", "1985-01-01", "2015-01-01"]),
            "payer": ["Delta", "Cash", "Delta"],
            "secondary_payer": ["", "", ""],
            "phone_type": ["cell", "cell", "cell"],
            "email_on_file": [True, True, True],
            "sms_consent": [True, True, True],
            "marketing_consent": [True, False, True],
            "guardian_id": [None, None, "A"],
            "perio_maintenance": [False, False, False],
        }
    )
    appts = pd.DataFrame(
        {
            "appt_id": ["1", "2", "3"],
            "patient_id": ["A", "B", "C"],
            "date": pd.to_datetime(["2026-03-01"] * 3),
            "status": ["completed"] * 3,
            "status_on": pd.to_datetime(["2026-03-01"] * 3),
        }
    )
    plan = pd.DataFrame(
        {
            "plan_id": ["p1", "p2"],
            "patient_id": ["A", "B"],
            "code": ["D9972", "D9972"],
            "priority": ["elective", "elective"],
            "status": ["proposed", "proposed"],
            "diagnosed_on": pd.to_datetime(["2026-03-01"] * 2),
            "status_on": pd.to_datetime(["2026-03-01"] * 2),
        }
    )
    return {"patients": patients, "appointments": appts, "plan": plan}


def test_only_opted_in_adults_and_no_cosmetic_items_in_the_features() -> None:
    rows = F.cosmetic_frame(_tiny(), SIM_TODAY, COSMETIC)
    assert list(rows["patient_id"]) == ["A"]  # B did not opt in; C is a child
    assert rows.loc[0, "interested"] == 1 and rows.loc[0, "plan_items"] == 0  # whitening is the label, not a feature
    assert not any(p in f for f in F.COSMETIC_FEATURES for p in ("language", "zip", "neighborhood", "sex", "payer"))


def test_too_few_opted_in_means_no_model() -> None:
    assert train_cosmetic_interest(_tiny(), SIM_TODAY, {"cosmetic_codes": COSMETIC}) is None


def test_no_message_path_reads_the_score() -> None:
    """Interest flags go to the dentist; nothing that writes to patients may read them."""
    root = Path(__file__).parents[1] / "src" / "sadhana"
    for part in ("agents", "messaging", "optimizer"):
        for f in (root / part).rglob("*.py"):
            assert "cosmetic_interest" not in f.read_text(), f


@pytest.fixture(scope="module")
def results(engine, synced):
    return {r.model: r for r in run_office(engine, OFFICE, SIM_TODAY)}


def test_scores_only_opted_in_adults(engine, results) -> None:
    r = results.get("cosmetic_interest")
    assert r is not None and 0.5 < r.auc <= 1
    assert r.in_use == (r.auc >= COSMETIC_MIN["auc"]) and (len(r.scores) > 100) == r.in_use  # weak: nothing stored
    with office_session(engine, OFFICE) as conn:
        bad = conn.execute(
            text(
                "SELECT count(*) FROM scores s JOIN patients p ON p.patient_id = s.entity_id WHERE s.model = "
                "'cosmetic_interest' AND (NOT coalesce(p.marketing_consent, false) OR p.birth_date > :adult)"
            ),
            {"adult": SIM_TODAY.replace(year=SIM_TODAY.year - 18)},
        ).scalar()
        runs = conn.execute(
            text("SELECT count(*) FROM sadhana_meta.model_runs WHERE office_id = :o AND model = 'cosmetic_interest'"),
            {"o": OFFICE},
        ).scalar()
    assert bad == 0 and runs >= 1


def test_huddle_flag_is_for_opted_in_patients_who_have_not_asked(engine, results) -> None:
    with engine.connect() as conn:
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()
    day = SIM_TODAY + timedelta(days=1)
    with office_session(engine, OFFICE) as conn:
        sheet = huddle.build(conn, office, day, settings.configs_dir)
        consent = dict(conn.execute(text("SELECT patient_id, marketing_consent FROM patients")).tuples().all())
        asked = {r[0] for r in conn.execute(text("SELECT patient_id FROM treatment_plan WHERE code = ANY(:c)"),
                                            {"c": COSMETIC})}  # fmt: skip
    flagged = [v for v in sheet["visits"] if any(f["kind"] == "cosmetic" for f in v["flags"])]
    assert sheet["counts"]["cosmetic"] == len(flagged)
    for v in flagged:
        assert consent[v["patient_id"]] and v["patient_id"] not in asked
        assert "dentist" in next(f["text"] for f in v["flags"] if f["kind"] == "cosmetic")


def test_a_small_sample_needs_a_clearer_win() -> None:
    """0.607 on 336 patients (55 interested) could be luck; on 1,272 patients the same model is clearly above 0.55."""
    low = lambda auc, pos, neg: auc - COSMETIC_MIN["z"] * auc_se(auc, pos, neg)  # noqa: E731
    assert low(0.607, 55, 281) < COSMETIC_MIN["floor"]
    assert low(0.626, 125, 1147) >= COSMETIC_MIN["floor"]
    assert auc_se(0.7, 50, 50) > auc_se(0.7, 500, 500) > 0
