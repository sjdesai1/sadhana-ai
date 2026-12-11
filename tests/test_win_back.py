"""Win-back: patients gone 18 months or more, ranked by value if they come back, with their own holdout.

The first test runs anywhere; the rest need Postgres (make up), skip locally without it, required in CI.
"""

from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text

from sadhana.agents.run import run_outreach
from sadhana.benefits.rules import add_months
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.messaging.templates import TEMPLATES
from sadhana.models.run import run_office
from sadhana.optimizer import win_back
from sadhana.optimizer.run import plan_office
from sadhana.simulator.build import write
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"


def test_months_gone() -> None:
    assert win_back._months(date(2025, 3, 15), date(2026, 11, 1)) == 19
    assert win_back._months(date(2025, 5, 1), date(2026, 11, 1)) == 18
    assert win_back._months(date(2025, 5, 2), date(2026, 11, 1)) == 17


@pytest.fixture(scope="module")
def listed(engine, synced):
    run_office(engine, OFFICE, SIM_TODAY)
    result = plan_office(engine, OFFICE, SIM_TODAY)
    with office_session(engine, OFFICE) as conn:
        rows = conn.execute(
            text(
                "SELECT w.patient_id, w.last_visit, w.months_gone, w.value_if_back, w.reason, s.status, "
                "s.next_appointment FROM win_back_list w JOIN patient_status s USING (patient_id) "
                "ORDER BY w.value_if_back DESC, w.months_gone, w.patient_id"
            )
        ).all()
        archived = conn.execute(text("SELECT count(*) FROM patient_status WHERE status = 'archived'")).scalar()
    return result, rows, archived


def test_the_list_is_who_is_gone_and_never_who_the_office_marked_gone(listed) -> None:
    result, rows, archived = listed
    cfg = win_back.load_settings(settings.configs_dir)
    assert rows, "the group office has patients gone 18 months or more"
    assert archived, "and patients the office archived, who must never be on it"
    assert result.win_back["patients"] == len(rows)
    for pid, last, months, value, reason, status, nxt in rows:
        assert status not in ("archived", "deceased"), pid
        assert nxt is None, pid
        assert cfg["min_months"] <= months <= cfg["max_months"], pid
        assert last <= add_months(SIM_TODAY, -cfg["min_months"])
        assert value > 0 and reason.startswith(f"no visit in {months} months")
    values = [float(r[3]) for r in rows]
    assert values == sorted(values, reverse=True)  # most valuable first


@pytest.fixture(scope="module")
def pilot(engine, listed, group_sim, tmp_path_factory):
    sim_dir = Path(write(group_sim, tmp_path_factory.mktemp("winback")))
    return run_outreach(engine, OFFICE, SIM_TODAY, days=10, sim_dir=sim_dir)


def test_win_back_has_its_own_holdout_and_plain_message(engine, pilot) -> None:
    with office_session(engine, OFFICE) as conn:
        arms = dict(
            conn.execute(
                text("SELECT arm, count(*) FROM outreach_targets WHERE lift_group = 'win_back' GROUP BY arm")
            ).all()
        )
        archived = conn.execute(
            text(
                "SELECT count(*) FROM outreach_targets t JOIN patient_status s USING (patient_id) "
                "WHERE t.lift_group = 'win_back' AND s.status IN ('archived', 'deceased')"
            )
        ).scalar()
        twice = conn.execute(
            text(
                "SELECT count(*) FROM (SELECT patient_id FROM outreach_targets WHERE lift_group = 'win_back' "
                "GROUP BY 1 HAVING count(*) > 1) x"
            )
        ).scalar()
        bodies = [
            b
            for (b,) in conn.execute(
                text(
                    "SELECT m.body FROM messages m JOIN outreach_targets t USING (target_id) "
                    "WHERE t.lift_group = 'win_back' AND m.channel = 'sms'"
                )
            )
        ]
        booked = conn.execute(
            text(
                "SELECT count(DISTINCT b.patient_id) FROM pending_bookings b JOIN outreach_targets t "
                "ON t.patient_id = b.patient_id AND t.lift_group = 'win_back' AND t.arm = 'outreach' "
                "WHERE b.kind = 'book'"
            )
        ).scalar()
    assert arms.get("outreach") and arms.get("holdout"), arms
    assert 0.1 < arms["holdout"] / (arms["holdout"] + arms["outreach"]) < 0.3
    assert archived == 0
    assert twice == 0  # one win-back message per patient every six months at most
    assert bodies
    opening = TEMPLATES["win_back"]["en"].split("{office}")[1][:40]
    spanish = TEMPLATES["win_back"]["es"].split("{office}")[1][:40]
    assert all(opening in b or spanish in b for b in bodies)  # no name, no diagnosis, no codes in the text
    assert booked >= 1, "a 'Yes' to a win-back text books a cleaning"
    est = {e["lift_group"]: e for e in pilot.estimates if not e["segment"]}
    assert "win_back" in est
