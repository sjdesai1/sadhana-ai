"""Doctor exam routing during hygiene visits: a free doctor near the end of each cleaning, never double-booked.

Needs Postgres (make up) except the pure test; skips locally without it, required in CI.
"""

import pytest
from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.office_calendar import Calendar, holidays, to_min
from sadhana.practice import exams, huddle
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"


def test_first_free_skips_busy_time() -> None:
    busy = [(540, 600), (610, 660), (720, 780)]
    assert exams._first_free(busy, 540, 10, 1020) == 600  # the 10-minute gap at 10:00
    assert exams._first_free(busy, 540, 15, 1020) == 660  # too short a gap: after the second visit
    assert exams._first_free(busy, 1015, 10, 1020) is None  # no room before closing


def test_blockouts_staggered_lunch_and_time_off() -> None:
    from datetime import date

    from sadhana.simulator.build import load_office

    office = load_office(OFFICE, settings.configs_dir)
    cal = Calendar(office, set())
    mon = date(2026, 11, 2)
    assert (720, 780) in cal.blocked(mon, "D1") and (780, 840) in cal.blocked(mon, "D2")  # lunches staggered
    assert cal.blocked(mon, "H1") == [(720, 780)]  # a hygienist: lunch only (breaks fall in gaps, huddle before open)
    assert (1125, 1140) in cal.blocked(mon, "D1")  # doctors' charting before closing at 19:00
    assert cal.available(mon, "D1") == 660 - 60 - 15
    off = office["time_off"][0]
    away = date.fromisoformat(off["from"])
    assert cal.away(off["provider"], away)
    for column in ("hygiene", "doctor", "specialist"):
        assert off["provider"] not in cal.providers(away, column)


@pytest.fixture(scope="module")
def routed(engine, synced):
    with engine.connect() as conn:
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()
    with office_session(engine, OFFICE) as conn:
        day = huddle.next_day(conn, SIM_TODAY)
        cfg = huddle.load_settings(settings.configs_dir)
        return office, day, exams.route(conn, office, day, settings.configs_dir, cfg)


def test_every_cleaning_with_an_exam_is_planned(engine, routed) -> None:
    office, day, r = routed
    with office_session(engine, OFFICE) as conn:
        need = {
            a
            for a, codes in conn.execute(
                text("SELECT appt_id, coalesce(codes, '') FROM appointments WHERE status = 'scheduled' AND date = :d "
                     "AND \"column\" = 'hygiene'"), {"d": day},
            )
            if any(c in codes.split() for c in exams.EXAMS)
        }  # fmt: skip
    planned = {x["appt_id"] for x in r["exams"]} | {x["appt_id"] for x in r["conflicts"] if "doctor" not in x}
    assert need and planned == need


def test_no_doctor_is_double_booked(engine, routed) -> None:
    office, day, r = routed
    cal = Calendar(office, holidays(range(day.year - 1, day.year + 2)))
    doctors = set(cal.providers(day, "doctor"))
    with office_session(engine, OFFICE) as conn:
        visits = conn.execute(
            text("SELECT provider_id, start, \"end\" FROM appointments WHERE status = 'scheduled' AND date = :d"),
            {"d": day},
        ).all()
    so = huddle.load_settings(settings.configs_dir)["step_out"]
    taken: dict[str, list[tuple[int, int]]] = {}
    for p, s, e in visits:
        a, b = s.hour * 60 + s.minute, e.hour * 60 + e.minute
        if so["enabled"] and p in doctors and b - a >= so["min_visit_minutes"]:
            taken.setdefault(p, []).extend([(a, a + so["from_minute"]), (a + so["to_minute"], b)])  # step-out window
        else:
            taken.setdefault(p, []).append((a, b))
    for d in doctors:  # each doctor's own lunch (staggered) and blockouts
        taken.setdefault(d, []).extend(cal.blocked(day, d))
    for x in r["exams"]:
        assert x["doctor"] in doctors
        s, e = to_min(x["start"]), to_min(x["start"]) + x["minutes"]
        assert all(e <= bs or s >= be for bs, be in taken.get(x["doctor"], []))
        taken.setdefault(x["doctor"], []).append((s, e))
        assert x["wait"] == max(0, e - to_min(x["visit_end"]))


def test_routing_beats_calling_the_doctor_at_the_end(routed) -> None:
    _, _, r = routed
    assert r["wait_minutes"] <= r["usual_way_wait_minutes"]
    assert r["usual_way_wait_minutes"] > 0
