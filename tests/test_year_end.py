"""The year-end insurance push: covered cleanings for patients with benefits left, notes for the dentist with only
diagnosed work, cosmetic only with marketing consent, and nothing outside October to December.

Needs Postgres (make up); skips locally without it, required in CI.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.messaging.templates import render
from sadhana.optimizer import year_end
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"


@pytest.fixture(scope="module")
def office(engine, synced):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()


@pytest.fixture(scope="module")
def ye(engine, office):
    with office_session(engine, OFFICE) as conn:
        return year_end.build(conn, office, SIM_TODAY, settings.configs_dir)


def test_covered_checkups_are_only_people_who_can_still_use_them(engine, ye) -> None:
    c = ye.checkups
    assert ye.active and len(c) > 20
    cfg = year_end.load_settings(settings.configs_dir)
    assert (c["remaining"] > 0).all()
    assert (c["cleanings_this_year"] < cfg["cleanings_per_year"]).all()
    assert (c["due_from"] <= date(SIM_TODAY.year, 12, 31)).all()
    with office_session(engine, OFFICE) as conn:
        nxt = dict(conn.execute(text("SELECT patient_id, next_cleaning FROM patient_status")).tuples().all())
        active = {r[0] for r in conn.execute(text("SELECT patient_id FROM patient_status WHERE status = 'active'"))}
    for pid in c["patient_id"]:
        assert pid in active
        booked = nxt.get(pid)
        assert booked is None or booked <= SIM_TODAY or booked > date(SIM_TODAY.year, 12, 31)


def test_dentist_notes_list_only_diagnosed_insured_work_on_booked_visits(engine, ye) -> None:
    n = ye.notes
    assert len(n) > 0
    cfg = year_end.load_settings(settings.configs_dir)
    assert n["date"].between(SIM_TODAY, SIM_TODAY + timedelta(days=cfg["note_days_ahead"])).all()
    assert (n["remaining"] > 0).all() and (n["open_items"] > 0).all()
    assert not any(code in cfg["cosmetic_codes"] for codes in n["codes"] for code in codes.split())
    assert n["patient_id"].is_unique
    with office_session(engine, OFFICE) as conn:
        status = dict(conn.execute(text("SELECT appt_id, status FROM appointments")).tuples().all())
    assert all(status[a] == "scheduled" for a in n["appt_id"])
    assert all("resets Dec 31" in x for x in n["note"])


def test_cosmetic_is_only_for_patients_who_agreed_to_marketing(engine, ye) -> None:
    cfg = year_end.load_settings(settings.configs_dir)
    with office_session(engine, OFFICE) as conn:
        consent = dict(conn.execute(text("SELECT patient_id, marketing_consent FROM patients")).tuples().all())
    assert all(consent[p] for p in ye.cosmetic["patient_id"])
    with office_session(engine, OFFICE) as conn:
        charted = {p for (p,) in conn.execute(text("SELECT plan_id FROM treatment_plan WHERE priority = 'cosmetic'"))}
    assert all(
        c in cfg["cosmetic_codes"] or p in charted
        for c, p in zip(ye.cosmetic["code"], ye.cosmetic["plan_id"], strict=True)
    )
    assert all("out of pocket" in x for x in ye.cosmetic["note"])


def test_nothing_outside_october_to_december(engine, office) -> None:
    with office_session(engine, OFFICE) as conn:
        july = year_end.build(conn, office, date(SIM_TODAY.year, 7, 15), settings.configs_dir)
    assert not july.active and july.checkups.empty and july.notes.empty
    assert july.summary()["covered_checkups"] == 0


def test_saved_lists_match_what_was_built(engine, ye) -> None:
    with office_session(engine, OFFICE) as conn:
        year_end.save(conn, OFFICE, ye)
        counts = [conn.execute(text(f"SELECT count(*) FROM {t}")).scalar()
                  for t in ("year_end_checkups", "year_end_notes", "year_end_cosmetic")]  # fmt: skip
    assert counts == [len(ye.checkups), len(ye.notes), len(ye.cosmetic)]
    s = ye.summary()
    assert s["covered_checkups"] == len(ye.checkups) and s["checkup_benefits_left"] > 0
    # a cleaning and exam is worth far less than everything left on the plans: never report the plan total as value
    assert 0 < s["checkup_visit_value"] < s["checkup_benefits_left"]
    assert (ye.checkups["visit_value"] > 150).all()


def test_the_benefits_line_goes_on_cleanings_but_never_promises_free() -> None:
    with_note = render("recall", "English", "sms", office="Demo", benefits_expiring=True)
    plain = render("recall", "English", "sms", office="Demo")
    assert "reset Dec 31" in with_note and "reset Dec 31" not in plain
    assert "free" not in with_note.lower()
    assert "31 de diciembre" in render("recall", "Spanish", "sms", office="Demo", benefits_expiring=True)
