"""Same-day treatment: open time next to a patient's own booked visit, for diagnosed work they have open.

Needs Postgres (make up) except the template test; skips locally without it, required in CI.
"""

from datetime import date

import pytest
from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.messaging.templates import render
from sadhana.models.run import run_office
from sadhana.office_calendar import to_min
from sadhana.optimizer import same_day
from sadhana.optimizer.plan import COSMETIC
from sadhana.optimizer.run import plan_office
from sadhana.practice import huddle
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"


@pytest.fixture(scope="module")
def plan(engine, synced):
    run_office(engine, OFFICE, SIM_TODAY)
    return plan_office(engine, OFFICE, SIM_TODAY)


def test_same_day_offers_sit_next_to_the_patients_own_visit(engine, plan) -> None:
    cfg = same_day.load_settings(settings.configs_dir)
    here = [f for f in plan.fills if f.reason.startswith("same_day:")]
    assert here, "the group office has patients coming in with diagnosed work open"
    assert plan.summary()["same_day_offers"] == len(here)
    assert len({f.patient_id for f in here}) == len(here)  # one item per patient
    with office_session(engine, OFFICE) as conn:
        visits = {
            r[0]: r[1:]
            for r in conn.execute(
                text(
                    "SELECT appt_id, patient_id, date, to_char(start, 'HH24:MI'), to_char(\"end\", 'HH24:MI') "
                    "FROM appointments WHERE status = 'scheduled' AND date > :t"
                ),
                {"t": SIM_TODAY},
            )
        }
        items = {
            r[0]: r[1:]
            for r in conn.execute(text("SELECT plan_id, patient_id, code, priority, status FROM treatment_plan"))
        }
    for f in here:
        appt = f.reason.split()[0].removeprefix("same_day:")
        if appt not in visits:
            continue  # next to a visit booked by text, not yet in the practice software
        pid, day, start, end = visits[appt]
        assert pid == f.patient_id and day.isoformat() == f.date  # their own visit, the same day
        s, e = to_min(f.start), to_min(f.start) + f.minutes
        after = 0 <= s - to_min(end) <= cfg["max_wait_minutes"] + 30
        before = 0 <= to_min(start) - e <= 30
        assert after or before, "right after (within a short wait) or right before the visit"
        owner, code, priority, status = items[f.plan_id]
        assert owner == f.patient_id and code == f.code and code not in COSMETIC
        assert priority in cfg["priorities"] and status in ("proposed", "accepted")


def test_no_two_offers_share_a_providers_time(plan) -> None:
    by: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for f in plan.fills:
        s = to_min(f.start)
        by.setdefault((f.date, f.provider_id), []).append((s, s + f.minutes))
    for spans in by.values():
        spans.sort()
        assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:], strict=False))


def test_the_text_names_no_procedure_or_price() -> None:
    plain = render("slot_offer", "English", "sms", office="Demo", day="Tuesday Nov 3", time="10:40 AM")
    line = render("slot_offer", "English", "sms", office="Demo", day="Tuesday Nov 3", time="10:40 AM", same_day=True)
    assert "same trip" in line and "same trip" not in plain
    assert "$" not in line and not any(c in line for c in ("D2", "D3", "crown", "filling"))
    assert "misma visita" in render("slot_offer", "Spanish", "sms", office="Demo", day="martes 3 nov", time="10:40",
                                    same_day=True)  # fmt: skip


def test_huddle_finds_same_day_openings_live(engine, plan) -> None:
    """The plan starts two days out and is rebuilt nightly, so the huddle finds its own day's openings itself."""
    with engine.connect() as conn:
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()
    with office_session(engine, OFFICE) as conn:
        in_pms = {r[0] for r in conn.execute(text("SELECT appt_id FROM appointments WHERE status = 'scheduled'"))}
    # the huddle lists visits in the practice software; one booked by text earlier in the run is not there yet
    here = [f for f in plan.fills if f.reason.startswith("same_day:")]
    day = date.fromisoformat(min(f.date for f in here if f.reason.split()[0].removeprefix("same_day:") in in_pms))
    with office_session(engine, OFFICE) as conn:
        sheet = huddle.build(conn, office, day, settings.configs_dir)
        open_items = {r[0] for r in conn.execute(text("SELECT DISTINCT patient_id FROM treatment_plan WHERE status "
                                                      "IN ('proposed', 'accepted')"))}  # fmt: skip
    flagged = [v for v in sheet["visits"] if any(f["kind"] == "same_day" for f in v["flags"])]
    assert flagged and sheet["counts"]["same_day"] == len(flagged)
    for v in flagged:
        assert v["patient_id"] in open_items
        note = next(f["text"] for f in v["flags"] if f["kind"] == "same_day")
        assert note.startswith("open at ") and "check-in" in note
