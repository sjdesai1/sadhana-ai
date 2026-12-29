"""The morning huddle sheet: flags only where the data says so, and the left-without-a-next-visit list.

Needs Postgres (make up); skips locally without it, required in CI.
"""

from datetime import date

import pytest
from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.models.run import run_office
from sadhana.practice import huddle
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"
KINDS = {
    "at_risk",
    "balance",
    "insurance",
    "treatment",
    "likely_to_leave",
    "family",
    "cosmetic",
    "same_day",
    "late",
    "care_due",
    "re_present",
    "lab_ready",
}


@pytest.fixture(scope="module")
def office(engine, synced):
    run_office(engine, OFFICE, SIM_TODAY)
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()


@pytest.fixture(scope="module")
def sheet(engine, office):
    with office_session(engine, OFFICE) as conn:
        day = huddle.next_day(conn, SIM_TODAY)
        return huddle.build(conn, office, day, settings.configs_dir)


def test_flags_follow_the_data(engine, sheet) -> None:
    cfg = huddle.load_settings(settings.configs_dir)
    assert sheet["visits"] and sheet["date"] > SIM_TODAY
    with office_session(engine, OFFICE) as conn:
        miss = dict(conn.execute(text("SELECT entity_id, score FROM scores WHERE model = 'missed_visit'")).all())
        open_tx = {r[0] for r in conn.execute(text("SELECT patient_id FROM treatment_plan WHERE status IN "
                                                   "('proposed', 'accepted')"))}  # fmt: skip
        dates = {r[0] for r in conn.execute(text("SELECT date FROM appointments WHERE appt_id = ANY(:a)"),
                                            {"a": [v["appt_id"] for v in sheet["visits"]]})}  # fmt: skip
    assert dates == {sheet["date"]}
    for v in sheet["visits"]:
        kinds = {f["kind"] for f in v["flags"]}
        assert kinds <= KINDS
        # the model's score, raised when the patient has not answered the confirmation text
        assert v["p_missed"] >= float(miss.get(v["appt_id"], 0)) - 1e-9
        assert v["no_reply"] or abs(v["p_missed"] - float(miss.get(v["appt_id"], 0))) < 1e-9
        assert ("at_risk" in kinds) == (v["p_missed"] >= sheet["miss_cut"])
        assert ("treatment" in kinds) == (v["patient_id"] in open_tx)
    assert sheet["counts"]["treatment"] > 0 and sheet["miss_cut"] >= cfg["miss_risk_floor"]
    assert sheet["production_scheduled"] > 0 and sheet["usual_production"] > 0
    # the usual day is measured like the scheduled one, so an ordinary day lands near it
    assert 0.4 < sheet["production_scheduled"] / sheet["usual_production"] < 2.5


def test_left_unbooked_really_have_nothing_booked(engine, sheet) -> None:
    with office_session(engine, OFFICE) as conn:
        for r in sheet["left_unbooked"]:
            ahead = conn.execute(
                text("SELECT count(*) FROM appointments WHERE patient_id = :p AND status = 'scheduled' AND date > :d"),
                {"p": r["patient_id"], "d": r["visit_date"]},
            ).scalar()
            seen = conn.execute(
                text("SELECT count(*) FROM appointments WHERE patient_id = :p AND status = 'completed' AND date = :d"),
                {"p": r["patient_id"], "d": r["visit_date"]},
            ).scalar()
            assert ahead == 0 and seen >= 1 and r["reason"]


def test_january_visits_get_an_insurance_recheck(engine, office) -> None:
    with office_session(engine, OFFICE) as conn:
        jan = conn.execute(
            text("SELECT min(date) FROM appointments WHERE status = 'scheduled' AND date >= :d"),
            {"d": date(SIM_TODAY.year + 1, 1, 2)},
        ).scalar()
        if jan is None or jan.month != 1:
            pytest.skip("no January visits booked in this simulation")
        h = huddle.build(conn, office, jan, settings.configs_dir)
    flagged = [v for v in h["visits"] if any(f["text"] == "re-check insurance: new plan year" for f in v["flags"])]
    assert flagged


def test_sheet_and_endpoint(engine, office, sheet) -> None:
    from fastapi.testclient import TestClient

    from sadhana.api.main import app

    page = huddle.render(sheet, office.get("name", OFFICE))
    assert "huddle for" in page and "Left without a next visit" in page
    r = TestClient(app).get(f"/offices/{OFFICE}/huddle?day={sheet['date'].isoformat()}")
    assert r.status_code == 200 and len(r.json()["visits"]) == len(sheet["visits"])
    assert TestClient(app).get(f"/offices/{OFFICE}/huddle?day=bad").status_code == 422
