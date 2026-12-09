"""Reminders by risk: reliable patients get the office's own reminder only, likely no-shows a text and a call.

Needs Postgres (make up) except the pure tests; skips locally without it, required in CI.
"""

from datetime import date

import pandas as pd
import pytest
from sqlalchemy import text

from sadhana.agents import reply_signal
from sadhana.agents.outreach import in_holdout
from sadhana.agents.run import OUTREACH_TABLES, run_outreach
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.models.run import run_office
from sadhana.optimizer import reminders
from sadhana.optimizer.run import plan_office
from sadhana.simulator.build import write
from sadhana.simulator.population import SIM_TODAY

OFFICE = "solo_manhattan"
SEND = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


def test_tiers_and_send_days() -> None:
    cfg = reminders.load_settings(settings.configs_dir)
    today = date(2026, 11, 1)  # a Sunday
    booked = pd.DataFrame(
        {
            "appt_id": ["a", "b", "c", "d"],
            "patient_id": ["A", "B", "C", "D"],
            "date": [date(2026, 11, 10), date(2026, 11, 10), date(2026, 11, 10), date(2026, 11, 2)],
            "start": ["09:00", "10:00", "11:00", "09:00"],
        }
    )
    rows = {r["appt_id"]: r for r in reminders.build(booked, {"a": 0.01, "b": 0.12, "c": 0.3, "d": 0.3}, today, cfg,
                                                       SEND)}  # fmt: skip
    assert rows["a"]["tier"] == "reliable" and rows["a"]["text_on"] is None and rows["a"]["call_on"] is None
    assert rows["b"]["tier"] == "usual" and rows["b"]["text_on"] == date(2026, 11, 7)
    assert rows["b"]["call_on"] == date(2026, 11, 9)  # a day-before check: a call only if no reply raises the chance
    assert rows["c"]["tier"] == "high" and rows["c"]["text_on"] == date(2026, 11, 7)  # Saturday, not Sunday the 8th
    assert rows["c"]["call_on"] == date(2026, 11, 9)
    assert rows["d"]["text_on"] is None and rows["d"]["call_on"] is None  # tomorrow: too late for either


@pytest.fixture(scope="module")
def pilot(engine, synced, solo_sim, tmp_path_factory):
    run_office(engine, OFFICE, SIM_TODAY)
    plan = plan_office(engine, OFFICE, SIM_TODAY)
    run_outreach(engine, OFFICE, SIM_TODAY, days=6, sim_dir=write(solo_sim, tmp_path_factory.mktemp("sim")))
    yield plan
    with office_session(engine, OFFICE) as conn:  # leave the office clean for the modules after this one
        for t in OUTREACH_TABLES:
            conn.execute(text(f"DELETE FROM {t}"))
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM sadhana_meta.lift_estimates WHERE office_id = :o"), {"o": OFFICE})
        conn.execute(text("DELETE FROM sadhana_meta.uplift_models WHERE office_id = :o"), {"o": OFFICE})


def test_every_scored_visit_has_a_tier(engine, pilot) -> None:
    s = pilot.summary()["reminders"]
    assert s["reliable"] > 0 and s["usual"] > 0 and s["high"] > 0
    with office_session(engine, OFFICE) as conn:
        rows = [dict(r) for r in conn.execute(text("SELECT * FROM reminder_plan")).mappings()]
    assert len(rows) == s["reliable"] + s["usual"] + s["high"]
    for r in rows:
        if r["tier"] == "reliable":
            assert r["text_on"] is None and r["call_on"] is None
        assert r["call_on"] is None or (r["text_on"] is not None and r["call_on"] > r["text_on"])
        if r["text_on"] is not None:
            assert r["text_on"] < r["date"]


def test_confirmations_follow_the_plan(engine, pilot) -> None:
    with office_session(engine, OFFICE) as conn:
        plan = {r["appt_id"]: dict(r) for r in conn.execute(text("SELECT * FROM reminder_plan")).mappings()}
        first = conn.execute(text("SELECT min(targeted_on) FROM outreach_targets")).scalar()
        sent = conn.execute(
            text("SELECT ref_id, targeted_on FROM outreach_targets WHERE purpose = 'confirm' AND status = 'messaged'")
        ).all()
        calls = conn.execute(text("SELECT patient_id, ref_id, created_on FROM desk_tasks WHERE ref_id LIKE 'remind-%'"))
        calls = calls.all()
    assert sent, "usual and likely-to-miss visits get confirmation texts"
    for ref, day in sent:
        r = plan[ref]
        assert r["tier"] != "reliable" and (day == r["text_on"] or (day == first and r["text_on"] < first))
    share = 0.2
    with office_session(engine, OFFICE) as conn:
        confirmed = reply_signal.confirmed(conn)
    for pid, ref, day in calls:
        appt = ref.removeprefix("remind-")
        r = plan[appt]
        assert r["tier"] != "reliable" and day == r["call_on"] and appt not in confirmed
        assert not in_holdout(OFFICE, pid, "confirm", share)


def test_no_reply_raises_the_chance() -> None:
    assert reply_signal.adjust(0.1, 2.0) == pytest.approx(0.2) and reply_signal.adjust(0.6, 2.0) == 0.95
