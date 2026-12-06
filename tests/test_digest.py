"""The weekly owner digest: numbers that match the source tables, actions only past their thresholds, and the page.

Needs Postgres (make up) except the pure tests; skips locally without it, required in CI.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from sadhana.agents.run import OUTREACH_TABLES, run_outreach
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.data.queries import office_fees
from sadhana.models.run import run_office
from sadhana.optimizer.run import plan_office
from sadhana.practice import digest
from sadhana.simulator.build import write
from sadhana.simulator.population import SIM_TODAY

OFFICE = "solo_manhattan"


@pytest.fixture(scope="module")
def office(engine, synced):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()


@pytest.fixture(scope="module")
def week(engine, office, solo_sim, tmp_path_factory):
    run_office(engine, OFFICE, SIM_TODAY)
    plan_office(engine, OFFICE, SIM_TODAY)
    run_outreach(engine, OFFICE, SIM_TODAY, days=6, sim_dir=write(solo_sim, tmp_path_factory.mktemp("sim")))
    with office_session(engine, OFFICE) as conn:
        built = digest.build(conn, office, digest.default_end(SIM_TODAY, True), settings.configs_dir)
    yield built
    with office_session(engine, OFFICE) as conn:  # leave the office clean for the modules after this one
        for t in OUTREACH_TABLES:
            conn.execute(text(f"DELETE FROM {t}"))
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM sadhana_meta.lift_estimates WHERE office_id = :o"), {"o": OFFICE})
        conn.execute(text("DELETE FROM sadhana_meta.uplift_models WHERE office_id = :o"), {"o": OFFICE})


def test_the_week_ends_on_a_sunday() -> None:
    assert digest.default_end(date(2026, 11, 1), True) == date(2026, 11, 8)  # a simulated office: the first week
    assert digest.default_end(date(2026, 12, 7), False) == date(2026, 12, 6)  # sent Monday: yesterday
    assert digest.default_end(date(2026, 12, 6), False) == date(2026, 11, 29)  # a Sunday: the week before
    assert all(digest.default_end(date(2026, 12, d), False).weekday() == 6 for d in range(1, 15))


def test_office_week_matches_the_appointments(engine, office, week) -> None:
    w = week["office"]
    assert w and w["end"] <= SIM_TODAY and w["start"] == w["end"] - timedelta(days=6)
    fees = office_fees(office, settings.configs_dir)
    with office_session(engine, OFFICE) as conn:
        rows = conn.execute(
            text("SELECT status, coalesce(codes, '') FROM appointments WHERE date BETWEEN :s AND :e "
                 "AND status IN ('completed', 'no_show', 'late_cancel')"),
            {"s": w["start"], "e": w["end"]},
        ).all()  # fmt: skip
        paid = conn.execute(
            text("SELECT coalesce(sum(amount), 0) FROM payments WHERE date BETWEEN :s AND :e"),
            {"s": w["start"], "e": w["end"]},
        ).scalar()
    assert w["visits"] == len(rows) and w["missed"] == sum(s != "completed" for s, _ in rows)
    produced = sum(fees.get(c, 0.0) for s, codes in rows if s == "completed" for c in codes.split())
    assert w["production"] == pytest.approx(produced, abs=0.01)
    assert w["collected"] == pytest.approx(float(paid), abs=0.01)
    assert 0.4 < w["production"] / w["usual_production"] < 2.5  # an ordinary week lands near the usual one
    assert 0 <= w["prebooked"] <= w["cleanings"] and w["cleanings"] > 0


def test_practice_health_is_in_range(week) -> None:
    h = week["health"]
    assert h["month_to_date"] > 0 and h["last_month"] > 0
    assert 0 <= h["new_patients_back"] <= h["new_patient_cohort"]
    assert 0 <= h["perio_on_schedule"] <= h["perio_patients"]
    assert set(h["claims_waiting"]) == {"0-30", "31-60", "61-90", "90+"}


def test_postcards_go_only_to_overdue_patients_texts_cannot_reach(engine, week) -> None:
    cards, oe = week["health"]["postcards"], week["office"]["end"]
    with office_session(engine, OFFICE) as conn:
        for c in cards[:50]:
            status, last, nxt = conn.execute(
                text("SELECT status, last_cleaning, next_appointment FROM patient_status WHERE patient_id = :p"),
                {"p": c["patient_id"]},
            ).one()
            assert status == "active" and (oe - last).days > 183 and (nxt is None or nxt <= oe)
            assert c["why"] in ("opted out of texts", "no text consent", "no cell phone")
            if c["why"] == "no cell phone":
                phone = conn.execute(
                    text("SELECT coalesce(g.phone_type, p.phone_type) FROM patients p LEFT JOIN patients g ON "
                         "g.patient_id = p.guardian_id AND p.birth_date > :a WHERE p.patient_id = :p"),
                    {"p": c["patient_id"], "a": date(oe.year - 18, oe.month, min(oe.day, 28))},
                ).scalar()  # fmt: skip
                assert phone != "cell"


def test_sadhana_week_counts_only_that_week(engine, week) -> None:
    s = week["sadhana"]
    assert s["end"] == week["week_end"] and s["messages"] > 0
    with office_session(engine, OFFICE) as conn:
        sent = conn.execute(
            text("SELECT count(*) FROM messages WHERE kind <> 'reply' AND sent_on BETWEEN :s AND :e"),
            {"s": s["start"], "e": s["end"]},
        ).scalar()
        books = conn.execute(text("SELECT count(*) FROM pending_bookings WHERE kind = 'book'")).scalar()
    assert s["messages"] == sent and 0 <= s["booked_by_text"] <= books


def test_next_week_is_booked_within_chair_time(week) -> None:
    nw = week["next_week"]
    assert nw["start"] == week["week_end"] + timedelta(days=1) and "hygiene" in nw["columns"]
    for c in nw["columns"].values():
        assert 0 <= c["booked_hours"] <= c["chair_hours"] and 0 <= c["fill"] <= 1
    assert 0 <= nw["open_hygiene_hours"] <= nw["columns"]["hygiene"]["chair_hours"]


def test_actions_appear_only_past_their_thresholds() -> None:
    cfg = digest.load_settings(settings.configs_dir)
    quiet = {
        "office": {"missed_rate": 0.05, "prebook_rate": 0.9},
        "health": {"claims_waiting": {b: {"claims": 0, "expected": 0.0} for b in ("0-30", "31-60", "61-90", "90+")},
                   "perio_patients": 10, "perio_on_schedule": 9, "perio_rate": 0.9, "postcards": []},
        "sadhana": {"desk_open": 0, "opt_out_rate": 0.005},
        "next_week": {"open_hygiene_hours": 1.0, "emptiest_day": date(2026, 11, 10), "emptiest_day_open_hours": 1.0},
        "accepted_not_booked": (1, 200.0),
    }  # fmt: skip
    assert digest.actions(quiet, cfg) == []
    busy = {**quiet, "office": {"missed_rate": 0.15, "prebook_rate": 0.6},
            "next_week": {**quiet["next_week"], "open_hygiene_hours": 12.0, "emptiest_day_open_hours": 5.0},
            "accepted_not_booked": (8, 9200.0)}  # fmt: skip
    acts = digest.actions(busy, cfg)
    assert any("Missed visits ran 15%" in a for a in acts) and any("12 hygiene hours" in a for a in acts)
    assert any("$9,200 of treatment accepted" in a for a in acts) and any("60% of cleaning" in a for a in acts)
    assert len(acts) <= cfg["max_actions"]


def test_accepted_work_is_recent_and_from_active_patients(engine, office, week) -> None:
    n, value = week["accepted_not_booked"]
    oe = week["office"]["end"]
    with office_session(engine, OFFICE) as conn:
        everything = conn.execute(text("SELECT count(*) FROM treatment_plan WHERE status = 'accepted'")).scalar()
        old = digest.accepted_not_booked(conn, office_fees(office, settings.configs_dir), oe, 3650)
    assert 0 <= n <= old[0] <= everything and value <= old[1]


def test_page_and_endpoint(week) -> None:
    from fastapi.testclient import TestClient

    from sadhana.api.main import app

    page = digest.render(week, "Demo Office")
    assert "To act on" in page and "Sadhana," in page and "not value recovered" in page
    r = TestClient(app).get(f"/offices/{OFFICE}/digest?end={week['week_end'].isoformat()}")
    assert r.status_code == 200 and r.json()["sadhana"]["messages"] == week["sadhana"]["messages"]
    assert TestClient(app).get(f"/offices/{OFFICE}/digest?end=bad").status_code == 422
