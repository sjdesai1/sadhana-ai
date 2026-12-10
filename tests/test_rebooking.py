"""Rebooking when the office has to cancel: a provider out, or a closure. Every visit moved, nothing booked with
that provider that day, new times offered by text from the day after.

Needs Postgres (make up) except the pure test; skips locally without it, required in CI.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from sadhana.agents.rebooking import rebook
from sadhana.agents.replies import ReplyDesk
from sadhana.agents.run import OUTREACH_TABLES
from sadhana.agents.scheduling import Scheduler
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.messaging.policy import load_settings
from sadhana.models.run import run_office
from sadhana.office_calendar import Calendar
from sadhana.optimizer.run import plan_office
from sadhana.simulator.build import load_office
from sadhana.simulator.population import SIM_TODAY

OFFICE = "solo_manhattan"


def test_a_provider_taken_out_has_no_open_time() -> None:
    cal = Calendar(load_office(OFFICE, settings.configs_dir), set())
    d = date(2026, 11, 4)
    pid = cal.providers(d, "hygiene")[0]
    assert cal.gaps(d, pid, 20)
    cal.take_out(d, pid)
    assert cal.gaps(d, pid, 20) == [] and cal.find(d, 60, "any", "hygiene", {pid}, horizon=1) is None


def test_observed_holidays_and_the_offices_own_closures() -> None:
    from sadhana.office_calendar import holidays

    h = holidays(range(2026, 2028))
    assert date(2026, 7, 3) in h  # July 4, 2026 is a Saturday: the Friday before is off
    assert date(2026, 1, 19) not in h  # MLK Day: most dental offices are open
    assert date(2026, 12, 24) not in h and date(2026, 11, 27) not in h  # half days or the office's choice
    queens = Calendar(load_office("group_queens", settings.configs_dir), h)
    assert queens.hours(date(2026, 2, 17)) is None  # Lunar New Year: the Queens office closes
    assert queens.hours(date(2026, 12, 24)) == (480, 780) and queens.hours(date(2026, 12, 31)) == (480, 780)
    assert queens.hours(date(2026, 11, 27)) == (480, 780)  # the day after Thanksgiving: a half day here
    solo = Calendar(load_office(OFFICE, settings.configs_dir), h)
    assert solo.hours(date(2026, 11, 27)) is None and solo.hours(date(2026, 2, 17)) is not None
    assert solo.hours(date(2026, 1, 19)) is not None  # MLK Day: open


@pytest.fixture(scope="module")
def office(engine, synced):
    run_office(engine, OFFICE, SIM_TODAY)
    plan_office(engine, OFFICE, SIM_TODAY)
    with engine.connect() as conn:
        config = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()
    yield config
    with office_session(engine, OFFICE) as conn:
        for t in OUTREACH_TABLES:
            conn.execute(text(f"DELETE FROM {t}"))


@pytest.fixture(scope="module")
def moved(engine, office):
    with office_session(engine, OFFICE) as conn:
        when, pid, n = conn.execute(
            text("SELECT date, provider_id, count(*) FROM appointments WHERE status = 'scheduled' AND date > :d "
                 "AND \"column\" = 'hygiene' GROUP BY 1, 2 HAVING count(*) >= 3 ORDER BY 1, 2 LIMIT 1"),
            {"d": SIM_TODAY + timedelta(days=1)},
        ).one()  # fmt: skip
        s = load_settings(settings.configs_dir)
        rd = ReplyDesk(conn, office, s, SIM_TODAY)
        counts = rebook(conn, office, s, SIM_TODAY, when, pid, replies=rd)
        return when, pid, n, counts, rd


def test_every_visit_is_cancelled_and_offered_new_times(engine, moved) -> None:
    when, pid, n, counts, _ = moved
    assert counts["visits"] == n and sum(v for k, v in counts.items() if k != "visits") == n
    with office_session(engine, OFFICE) as conn:
        cancelled = conn.execute(
            text(
                "SELECT count(*) FROM pending_bookings WHERE kind = 'cancel' AND source = 'provider_out' AND date = :d"
            ),
            {"d": when},
        ).scalar()
        texts = conn.execute(text("SELECT count(*) FROM messages WHERE kind = 'rebook'")).scalar()
        calls = conn.execute(text("SELECT count(*) FROM desk_tasks WHERE ref_id LIKE 'move-%'")).scalar()
        out = conn.execute(text("SELECT reason FROM provider_out WHERE date = :d AND provider_id = :p"),
                           {"d": when, "p": pid}).scalar()  # fmt: skip
        options = [r[0] for r in conn.execute(text("SELECT options FROM conversations WHERE state = 'offered'"))]
    assert cancelled == n and texts + calls == n and out == "provider_out"
    for opts in options:
        for o in opts:
            assert date.fromisoformat(o["date"]) > when  # from the day after
            assert not (o["date"] == when.isoformat() and o["provider_id"] == pid)


def test_a_reply_books_the_new_time(engine, office, moved) -> None:
    when = moved[0]
    with office_session(engine, OFFICE) as conn:
        contact = conn.execute(
            text("SELECT contact_id FROM messages WHERE kind = 'rebook' AND channel = 'sms' ORDER BY message_id")
        ).scalar()
        if contact is None:
            pytest.skip("nobody affected takes texts")
        res = ReplyDesk(conn, office, load_settings(settings.configs_dir), SIM_TODAY).receive(contact, "sms", "1")
        booked = conn.execute(
            text("SELECT date FROM pending_bookings WHERE kind = 'book' AND patient_id IN (SELECT patient_id FROM "
                 "conversations WHERE contact_id = :c)"), {"c": contact},
        ).scalar()  # fmt: skip
    assert res["intent"] == "choose" and booked is not None and booked > when


def test_nothing_else_is_booked_with_them_that_day(engine, office, moved) -> None:
    when, pid, _, _, _ = moved
    with office_session(engine, OFFICE) as conn:
        sched = Scheduler(conn, office, SIM_TODAY)
        assert sched.cal.gaps(when, pid, 20) == []
        others = [r[0] for r in conn.execute(text("SELECT patient_id FROM patients ORDER BY patient_id LIMIT 30"))]
        for p in others:
            for o in sched.openings(p, sched.visit(p, ""), 4, when):
                assert not (o["date"] == when.isoformat() and o["provider_id"] == pid)
