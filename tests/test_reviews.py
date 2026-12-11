"""Review requests: every patient seen is asked (no gating), once a year at most, never with an incentive, and a
reply to one goes to a person, never an automatic answer.

The first test runs anywhere; the rest need Postgres (make up), skip locally without it, required in CI.
"""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from sadhana.agents.outreach import load_patients, load_policy
from sadhana.agents.replies import ReplyDesk
from sadhana.agents.run import run_outreach
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.messaging.templates import TEMPLATES, render
from sadhana.models.run import run_office
from sadhana.optimizer.run import plan_office
from sadhana.simulator.build import write
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"


def test_the_ask_is_plain_and_offers_nothing() -> None:
    for lang, body in TEMPLATES["review"].items():
        low = body.lower()
        assert "{link}" in body and "{office}" in body, lang
        for word in ("discount", "gift", "free", "reward", "raffle", "descuento", "regalo", "gratis", "premio"):
            assert word not in low, (lang, word)  # an incentive for a review breaks Google's and the FTC's rules
    sms = render("review", "English", "sms", office="X", link="https://example.invalid/r")
    assert sms.endswith("Reply STOP to opt out.")


@pytest.fixture(scope="module")
def pilot(engine, synced, group_sim, tmp_path_factory):
    run_office(engine, OFFICE, SIM_TODAY)
    plan_office(engine, OFFICE, SIM_TODAY)
    sim_dir = Path(write(group_sim, tmp_path_factory.mktemp("reviews")))
    return run_outreach(engine, OFFICE, SIM_TODAY, days=3, sim_dir=sim_dir)


def test_everyone_seen_and_reachable_is_asked_once(engine, pilot) -> None:
    rcfg = json.loads((settings.configs_dir / "reviews.json").read_text())
    msg = json.loads((settings.configs_dir / "messaging.json").read_text())
    with office_session(engine, OFFICE) as conn:
        first = conn.execute(text("SELECT min(sent_on) FROM messages WHERE kind <> 'reply'")).scalar()
        patients = load_patients(conn)
        policy = load_policy(conn, msg, patients, first)
        seen = [
            p
            for (p,) in conn.execute(
                text(
                    "SELECT DISTINCT patient_id FROM appointments WHERE status = 'completed' AND date >= :a "
                    "AND date < :d"
                ),
                {"a": first - timedelta(days=rcfg["within_days"]), "d": first},
            )  # fmt: skip
            if p in patients
        ]
        asked = dict(
            conn.execute(text("SELECT contact_id, count(*) FROM messages WHERE kind = 'review' GROUP BY 1")).all()
        )
        bodies = [b for (b,) in conn.execute(text("SELECT body FROM messages WHERE kind = 'review'"))]
    reachable = set()
    for p in seen:
        c = policy.contact_for(p, first)
        r = patients[c]
        if (r.get("phone_type") == "cell" and r.get("sms_consent")) or r.get("email_on_file"):
            reachable.add(c)
    assert seen and reachable, "patients were seen in the days before the pilot"
    assert len(reachable & set(asked)) / len(reachable) >= 0.9  # no gating: everyone reachable is asked
    assert max(asked.values()) == 1  # a guardian with two children seen is asked once
    assert bodies and all("https://example.invalid/review/group-queens" in b for b in bodies)


def test_a_reply_to_a_review_request_goes_to_a_person(engine, pilot) -> None:
    msg = json.loads((settings.configs_dir / "messaging.json").read_text())
    with office_session(engine, OFFICE) as conn:
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"),
            {"o": OFFICE},
        ).scalar_one()
        contact, day = conn.execute(
            text(
                "SELECT contact_id, sent_on FROM messages m WHERE kind = 'review' AND channel = 'sms' "
                "AND NOT EXISTS (SELECT 1 FROM messages n WHERE n.contact_id = m.contact_id "
                "AND n.kind NOT IN ('reply', 'review') AND n.sent_on >= m.sent_on) "
                "AND contact_id NOT IN (SELECT contact_id FROM opt_outs) ORDER BY message_id LIMIT 1"
            )
        ).one()
        booked_before = conn.execute(text("SELECT count(*) FROM pending_bookings")).scalar()
        desk = ReplyDesk(conn, office, msg, day + timedelta(days=1))
        res = desk.receive(contact, "sms", "Yes")
        booked_after = conn.execute(text("SELECT count(*) FROM pending_bookings")).scalar()
        task = conn.execute(
            text("SELECT count(*) FROM desk_tasks WHERE contact_id = :c AND summary LIKE 'Reply to a review request%'"),
            {"c": contact},
        ).scalar()
    assert res["auto_reply"] == ""  # no automatic answer
    assert booked_after == booked_before  # a "Yes" to a review request books nothing
    assert task == 1
