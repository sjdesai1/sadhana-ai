"""Emergency and new-patient holds: kept back from offers and text booking, released the day before.

Needs Postgres (make up); skips locally without it, required in CI.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from sadhana.agents.scheduling import Scheduler
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.models.run import run_office
from sadhana.office_calendar import to_min
from sadhana.optimizer import holds
from sadhana.optimizer.run import plan_office
from sadhana.practice import huddle
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"


@pytest.fixture(scope="module")
def plan(engine, synced):
    run_office(engine, OFFICE, SIM_TODAY)
    return plan_office(engine, OFFICE, SIM_TODAY)


@pytest.fixture(scope="module")
def kept(engine, plan):
    with office_session(engine, OFFICE) as conn:
        return holds.unreleased(conn, SIM_TODAY)


@pytest.fixture(scope="module")
def office(engine, synced):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()


def test_holds_follow_short_notice_demand(engine, kept, plan) -> None:
    cfg = holds.load_settings(settings.configs_dir)
    assert kept and {h["kind"] for h in kept} <= set(cfg["kinds"])
    assert plan.summary()["holds"]["emergency"]["holds"] == sum(h["kind"] == "emergency" for h in kept)
    with office_session(engine, OFFICE) as conn:
        need = holds.demand(conn, SIM_TODAY, cfg)
    per_day: dict[tuple[str, date], int] = {}
    for h in kept:
        assert h["date"] >= SIM_TODAY + timedelta(days=cfg["release_days"] + 1)
        assert h["release_on"] == h["date"] - timedelta(days=cfg["release_days"])
        n = need[(h["kind"], h["date"].weekday())]
        assert h["column"] == n["column"] and h["minutes"] == n["minutes"]
        per_day[(h["kind"], h["date"])] = per_day.get((h["kind"], h["date"]), 0) + 1
    assert all(v <= cfg["kinds"][k]["max_per_day"] for (k, _), v in per_day.items())


def test_no_offer_lands_in_held_time(kept, plan) -> None:
    for f in plan.fills:
        s, e = to_min(f.start), to_min(f.start) + f.minutes
        for h in kept:
            if h["date"].isoformat() == f.date and h["provider_id"] == f.provider_id:
                hs = to_min(h["start"])
                assert e <= hs or s >= hs + h["minutes"]


def test_text_booking_skips_holds_until_released(engine, office, kept) -> None:
    with office_session(engine, OFFICE) as conn:
        sched = Scheduler(conn, office, SIM_TODAY)
        pids = [r[0] for r in conn.execute(text("SELECT patient_id FROM patients ORDER BY patient_id LIMIT 40"))]
        for pid in pids:
            for c in ("", "D2391"):
                for o in sched.openings(pid, sched.visit(pid, c), 6, SIM_TODAY + timedelta(days=1)):
                    s, e = to_min(o["start"]), to_min(o["start"]) + o["minutes"]
                    for h in kept:
                        if h["date"].isoformat() == o["date"] and h["provider_id"] == o["provider_id"]:
                            assert e <= to_min(h["start"]) or s >= to_min(h["start"]) + h["minutes"]
        first = min(kept, key=lambda h: h["date"])
        still = holds.unreleased(conn, first["release_on"])
    assert all(h["date"] != first["date"] for h in still)  # released the day before


def test_huddle_lists_released_holds(engine, office, kept) -> None:
    day = min(h["date"] for h in kept)
    with office_session(engine, OFFICE) as conn:
        sheet = huddle.build(conn, office, day, settings.configs_dir)
    assert len(sheet["released_holds"]) == sum(h["date"] == day for h in kept)
    assert "Released holds" in huddle.render(sheet, "Demo")
