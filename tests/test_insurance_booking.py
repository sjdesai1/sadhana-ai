"""Insurance-aware booking: no offer or booking before the day the patient's plan pays.

Needs Postgres (make up) except the planner rule test; skips locally without it, required in CI.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from sadhana.agents.scheduling import Scheduler
from sadhana.benefits.rules import add_months
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.models.run import run_office
from sadhana.optimizer import insurance
from sadhana.optimizer.plan import Planner
from sadhana.optimizer.run import plan_office
from sadhana.simulator.build import load_office
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"


def test_planner_holds_each_visit_until_its_window() -> None:
    planner = Planner(load_office("solo_manhattan", settings.configs_dir), settings.configs_dir, SIM_TODAY)
    jan = date(2027, 1, 1)
    planner.set_windows([
        {"patient_id": "A", "plan_id": "", "code": "D1110", "not_before": date(2026, 11, 20)},
        {"patient_id": "B", "plan_id": "T1", "code": "D2740", "not_before": jan},
    ])  # fmt: skip
    assert not planner.allowed("A", "", date(2026, 11, 19)) and planner.allowed("A", "", date(2026, 11, 20))
    assert not planner.allowed("B", "T1", date(2026, 12, 30)) and planner.allowed("B", "T1", jan)
    assert planner.allowed("B", "T2", date(2026, 12, 1))  # another item is not held
    assert not planner.allowed("B", "", date(2026, 12, 1), "D2740")  # a waitlisted visit known only by its code
    assert planner.allowed("A", "", date(2026, 11, 2), "D2391")  # A's filling is not held by A's cleaning window
    block = {"date": date(2026, 11, 10), "provider_id": next(iter(planner.eligible["D1110"])), "column": "hygiene",
             "start": 9 * 60, "minutes": 60}  # fmt: skip
    cand = {"patient_id": "A", "plan_id": "", "code": "D1110", "column": "hygiene", "minutes": 60,
            "payer": "Cash", "p_book": 0.5, "p_show": 0.9, "priority": "needed", "pref": "any"}  # fmt: skip
    assert planner._value(block, cand) == (0.0, 0.0)


@pytest.fixture(scope="module")
def plan(engine, synced):
    run_office(engine, OFFICE, SIM_TODAY)
    return plan_office(engine, OFFICE, SIM_TODAY)


@pytest.fixture(scope="module")
def windows(engine, plan):
    with office_session(engine, OFFICE) as conn:
        return [dict(r) for r in conn.execute(text("SELECT * FROM booking_windows")).mappings()]


def test_cleaning_windows_follow_the_frequency_limit(engine, windows) -> None:
    freq = [w for w in windows if w["reason"] == "frequency"]
    assert freq, "some insured patients had two covered cleanings in the last 12 months"
    with office_session(engine, OFFICE) as conn:
        for w in freq[:40]:
            assert w["not_before"] > SIM_TODAY and w["plan_id"] == ""
            dates = sorted(r[0] for r in conn.execute(
                text("SELECT date FROM ledger WHERE patient_id = :p AND code = :c AND primary_paid > 0"),
                {"p": w["patient_id"], "c": w["code"]},
            ))  # fmt: skip
            limit = 4 if w["code"] == "D4910" else 2
            recent = [d for d in dates if d > add_months(SIM_TODAY, -12)]
            assert len(recent) >= limit  # the plan's count for the last 12 months is used up today


def test_january_windows_only_for_non_urgent_work_that_saves_money(engine, windows) -> None:
    cfg = insurance.load_settings(settings.configs_dir)
    moved = [w for w in windows if w["reason"] == "new_year"]
    assert moved, "November: some patients' work runs past this year's max"
    with office_session(engine, OFFICE) as conn:
        pri = dict(conn.execute(text("SELECT plan_id, priority FROM treatment_plan")).tuples().all())
    for w in moved:
        assert w["not_before"] == date(SIM_TODAY.year + 1, 1, 1)
        assert pri[w["plan_id"]] != "urgent" and float(w["patient_saves"]) >= cfg["min_savings"]


def test_no_plan_offer_before_its_window(windows, plan) -> None:
    held = {(w["patient_id"], w["plan_id"]): w["not_before"] for w in windows}
    for f in plan.fills:
        w = held.get((f.patient_id, f.plan_id or ""))
        assert w is None or date.fromisoformat(f.date) >= w
    iw = plan.summary()["insurance_waits"]
    assert iw["items_moved_to_january"] == sum(w["reason"] == "new_year" for w in windows)
    assert iw["cleanings_waiting_for_coverage"] == sum(w["reason"] == "frequency" for w in windows)


def test_text_booking_offers_start_on_the_covered_day(engine, windows) -> None:
    with engine.connect() as conn:
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()
    soon = [w for w in windows if w["reason"] == "frequency" and w["not_before"] > SIM_TODAY + timedelta(days=3)]
    assert soon
    with office_session(engine, OFFICE) as conn:
        sched = Scheduler(conn, office, SIM_TODAY)
        for w in soon[:5]:
            opts = sched.openings(w["patient_id"], sched.visit(w["patient_id"], ""), 3, SIM_TODAY + timedelta(days=1))
            assert all(date.fromisoformat(o["date"]) >= w["not_before"] for o in opts)


def test_no_january_holds_outside_the_last_months(engine) -> None:
    with engine.connect() as conn:
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()
    with office_session(engine, OFFICE) as conn:
        july = insurance.build(conn, office, date(SIM_TODAY.year, 7, 15), settings.configs_dir)
    assert july and all(w["reason"] == "frequency" for w in july)
