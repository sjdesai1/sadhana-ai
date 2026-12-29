"""Family scheduling (back-to-back cleanings for the household) and the January restart list.

Needs Postgres (make up); skips locally without it, required in CI.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.messaging.templates import render
from sadhana.models.run import run_office
from sadhana.office_calendar import to_min
from sadhana.optimizer import new_year
from sadhana.optimizer.run import plan_office
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"


@pytest.fixture(scope="module")
def plan(engine, synced):
    run_office(engine, OFFICE, SIM_TODAY)
    return plan_office(engine, OFFICE, SIM_TODAY)


@pytest.fixture(scope="module")
def office(engine, synced):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()


def test_family_offers_sit_next_to_a_household_members_cleaning(engine, plan) -> None:
    family = [f for f in plan.fills if f.reason.startswith("family:")]
    assert family, "the group office has households with members due"
    assert plan.summary()["family_offers"] == len(family)
    with office_session(engine, OFFICE) as conn:
        hh = dict(conn.execute(text("SELECT patient_id, household_id FROM patients")).all())
        visits = conn.execute(
            text(
                "SELECT patient_id, provider_id, date, to_char(start, 'HH24:MI'), to_char(\"end\", 'HH24:MI') "
                "FROM appointments WHERE status = 'scheduled' AND date > :t"
            ),
            {"t": SIM_TODAY},
        ).all()
        future = {v[0] for v in visits}
    for f in family:
        anchor = f.reason.split()[0].removeprefix("family:")
        assert hh[anchor] == hh[f.patient_id] and anchor != f.patient_id
        assert f.patient_id not in future  # nobody already booked is offered more
        assert f.code in ("D1110", "D1120", "D4910") and f.column == "hygiene"
        same_day = [v for v in visits if v[0] == anchor and v[2].isoformat() == f.date]
        assert same_day, "on the same day as the household member's visit"
        s, e = to_min(f.start), to_min(f.start) + f.minutes
        if "side by side" in f.reason:  # another hygienist's chair, starting near the same time
            assert all(v[1] != f.provider_id for v in same_day)
            assert min(abs(s - to_min(v[3])) for v in same_day) <= 30
            continue
        same_day = [v for v in same_day if v[1] == f.provider_id]
        assert same_day, "back-to-back: with the same hygienist"
        near = min(min(abs(s - to_min(v[4])), abs(to_min(v[3]) - e)) for v in same_day)
        assert near <= 2 * (f.minutes + 30)  # right after or before (or right after the first family member)


def test_family_line_only_with_the_flag() -> None:
    plain = render("slot_offer", "English", "sms", office="Demo", day="Tuesday Nov 3", time="9:40 AM")
    fam = render("slot_offer", "English", "sms", office="Demo", day="Tuesday Nov 3", time="9:40 AM", family=True)
    assert "come in together" in fam and "come in together" not in plain
    assert "juntos" in render("slot_offer", "Spanish", "sms", office="Demo", day="martes 3 nov", time="9:40",
                              family=True)  # fmt: skip


def test_new_year_list_is_maxed_out_or_put_off_diagnosed_work(engine, office) -> None:
    cfg = new_year.load_settings(settings.configs_dir)
    dec = date(SIM_TODAY.year, 12, 15)
    with office_session(engine, OFFICE) as conn:
        ny = new_year.build(conn, office, dec, settings.configs_dir)
        plans = {
            r[0]: (float(r[1] or 0), float(r[2] or 0))
            for r in conn.execute(
                text("SELECT patient_id, annual_max, remaining FROM benefits WHERE year = :y AND rank = 'primary'"),
                {"y": dec.year},
            )
        }
        items = {r[0]: r[1:] for r in conn.execute(text("SELECT plan_id, patient_id, status, status_on, code "
                                                        "FROM treatment_plan"))}  # fmt: skip
    assert ny.active and not ny.outreach and len(ny.rows) > 0
    for r in ny.rows.itertuples():
        owner, status, status_on, code = items[r.plan_id]
        assert owner == r.patient_id and code not in cfg["cosmetic_codes"]
        if r.reason == "maxed out":
            mx, rem = plans[r.patient_id]
            assert rem <= max(cfg["maxed_dollars"], cfg["maxed_share"] * mx) and status in ("proposed", "accepted")
        else:
            assert r.reason == "put off" and status == "declined"
            assert dec - timedelta(days=cfg["put_off_days"]) <= status_on <= dec


def test_restart_follows_each_patients_own_plan_year(engine, office) -> None:
    """Calendar-year plans restart in January; in November only plans that started over October 1 are listed."""
    with office_session(engine, OFFICE) as conn:
        jan = new_year.build(conn, office, date(SIM_TODAY.year + 1, 1, 10), settings.configs_dir)
        nov = new_year.build(conn, office, SIM_TODAY, settings.configs_dir)
        new_year.save(conn, OFFICE, jan)
        saved = conn.execute(text("SELECT count(*) FROM new_year_restart")).scalar()
        new_year.save(conn, OFFICE, nov)
    assert jan.active and jan.outreach and saved == len(jan.rows)
    assert all(r.month == 1 for r in jan.rows["resets_on"])
    assert nov.rows.empty or all(r == date(SIM_TODAY.year, 10, 1) for r in nov.rows["resets_on"])
    line = render("treatment", "English", "sms", office="Demo", new_benefits=True)
    assert "new plan year have started" in line and "free" not in line.lower()
