"""Outreach agent on the demo offices, with simulated patients answering. Graded against hidden truth.

Needs Postgres (make up); skips locally without it, required in CI.
"""

from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import text

from sadhana.agents.lift import latest
from sadhana.agents.outreach import in_holdout
from sadhana.agents.run import run_outreach
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.models.run import run_office
from sadhana.optimizer.run import plan_office
from sadhana.simulator import responses
from sadhana.simulator.build import write
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"


@pytest.fixture(scope="module")
def pilot(engine, synced, group_sim, tmp_path_factory):
    run_office(engine, OFFICE, SIM_TODAY)
    plan_office(engine, OFFICE, SIM_TODAY)
    sim_dir = Path(write(group_sim, tmp_path_factory.mktemp("truth")))  # the same simulation that was synced
    return run_outreach(engine, OFFICE, SIM_TODAY, days=20, sim_dir=sim_dir), sim_dir


def test_holdout_is_fixed_and_the_right_size() -> None:
    picks = [in_holdout("o", f"P{i:06d}", "recall", 0.2) for i in range(20_000)]
    assert 0.19 < sum(picks) / len(picks) < 0.21
    assert picks == [in_holdout("o", f"P{i:06d}", "recall", 0.2) for i in range(20_000)]


def test_nobody_is_over_messaged_or_messaged_after_stop(engine, pilot) -> None:
    with office_session(engine, OFFICE) as conn:
        per_day = conn.execute(
            text(
                "SELECT max(n) FROM (SELECT contact_id, sent_on, count(*) n FROM messages WHERE kind <> 'reply' "
                "AND kind <> 'rebook' GROUP BY 1, 2) x"  # moving a cancelled visit is not outreach (uncapped)
            )
        ).scalar()
        weekly = conn.execute(
            text(
                "SELECT max(n) FROM (SELECT a.contact_id, a.sent_on, count(*) n FROM messages a JOIN messages b "
                "ON a.contact_id = b.contact_id AND b.sent_on > a.sent_on - 7 AND b.sent_on <= a.sent_on "
                "WHERE a.kind NOT IN ('reply', 'rebook') AND b.kind NOT IN ('reply', 'rebook') GROUP BY 1, 2) x"
            )
        ).scalar()
        after_stop = conn.execute(
            text(
                "SELECT count(*) FROM messages m JOIN opt_outs o ON o.contact_id = m.contact_id "
                "AND o.channel = m.channel AND m.sent_on > o.opted_out_on AND m.body NOT LIKE '%unsubscribed%'"
            )
        ).scalar()
        held_out_messaged = conn.execute(
            text("SELECT count(*) FROM messages JOIN outreach_targets USING (target_id) WHERE arm = 'holdout'")
        ).scalar()
        no_consent = conn.execute(
            text(
                "SELECT count(*) FROM messages m JOIN patients c ON c.patient_id = m.contact_id "
                "WHERE (m.channel = 'sms' AND NOT c.sms_consent) OR (m.channel = 'email' AND NOT c.email_on_file)"
            )
        ).scalar()
    assert per_day == 1 and weekly <= 2
    assert after_stop == 0 and held_out_messaged == 0 and no_consent == 0
    assert pilot[0].opt_outs > 0  # some people do say STOP, and the inbound handler records it


def test_children_are_reached_through_guardians(engine, pilot) -> None:
    with office_session(engine, OFFICE) as conn:
        rows = conn.execute(
            text(
                "SELECT p.guardian_id, m.contact_id FROM messages m JOIN patients p ON p.patient_id = m.patient_id "
                "WHERE p.guardian_id IS NOT NULL AND p.birth_date > :d"
            ),
            {"d": SIM_TODAY.replace(year=SIM_TODAY.year - 17)},
        ).all()
    assert rows and all(g == c for g, c in rows)


def test_measured_lift_finds_the_hidden_truth(engine, pilot) -> None:
    result, sim_dir = pilot
    truth = responses.load_truth(sim_dir)
    cfg = responses.load_settings(settings.configs_dir)
    with office_session(engine, OFFICE) as conn:
        true = {g: responses.true_lift(conn, truth, cfg, g) for g in ("recall", "treatment")}
    est = {e["lift_group"]: e for e in result.estimates if not e["segment"]}
    for group, value in true.items():
        # the product reports a 95% interval, which misses the truth 1 time in 20 by design. A simulated pilot is one
        # fixed draw, and any change to the simulation redraws it, so the test asks the question it can answer: is
        # the measurement off by more than chance allows (99.9%: 3.29 standard errors)? A bias in the arms or the
        # results (unequal groups, a success counted twice) fails it
        lo, hi = est[group]["ci_low"], est[group]["ci_high"]
        se = (hi - lo) / 2 / 1.96
        assert abs(value - (lo + hi) / 2) <= 3.29 * se, (group, value, est[group])
        assert est[group]["n_holdout"] >= 100
    # the optimizer's guesses were too high; measuring is the point
    assert est["recall"]["lift"] < 0.3 and est["treatment"]["lift"] < 0.15


def test_lift_by_segment_finds_each_segments_truth(engine, pilot) -> None:
    """Regular patients answer more than new ones, lapsed ones far less (hidden); each measured segment lift sits
    within a few standard errors of its own truth."""
    result, sim_dir = pilot
    truth = responses.load_truth(sim_dir)
    cfg = responses.load_settings(settings.configs_dir)
    segs = [e for e in result.estimates if e["segment"] and e["lift_group"] in ("recall", "treatment")]
    assert {e["segment"] for e in segs} >= {"new", "established"}
    with office_session(engine, OFFICE) as conn:
        for e in segs:
            if e["n_holdout"] < 30:
                continue
            true = responses.true_lift(conn, truth, cfg, e["lift_group"], e["segment"])
            se = (e["ci_high"] - e["ci_low"]) / (2 * 1.96)
            assert abs(e["lift"] - true) <= 3.5 * se, (e, true)
        segments = {r[0] for r in conn.execute(text("SELECT DISTINCT segment FROM outreach_targets"))}
    assert segments <= {"new", "established", "lapsed"}


def test_optimizer_switches_to_the_measured_lift(engine, pilot) -> None:
    measured = latest(engine, OFFICE, 100)
    assert set(measured) >= {"recall", "treatment"}
    plan = plan_office(engine, OFFICE, SIM_TODAY).summary()
    assert plan["lift_source"]["recall"] == "measured"
    assert plan["outreach_lift"]["recall"] == pytest.approx(measured["recall"])


def test_replies_book_without_double_booking_and_refills_have_one_winner(engine, pilot) -> None:
    result, _ = pilot
    assert result.replies.get("booked", 0) > 50 and result.replies.get("refilled", 0) > 0
    with office_session(engine, OFFICE) as conn:
        overlaps = conn.execute(
            text(
                "WITH x AS (SELECT provider_id, date, start, start + make_interval(mins => minutes) e FROM "
                "pending_bookings WHERE kind = 'book' AND booking_id NOT IN (SELECT appt_id FROM pending_bookings "
                "WHERE kind = 'cancel' AND appt_id IS NOT NULL) UNION ALL SELECT provider_id, date, start, "
                "\"end\" FROM appointments WHERE status = 'scheduled' AND appt_id NOT IN (SELECT appt_id FROM "
                "pending_bookings WHERE kind = 'cancel')) SELECT count(*) FROM x a JOIN x b "
                "ON a.provider_id = b.provider_id AND a.date = b.date AND a.start < b.start AND a.e > b.start"
            )
        ).scalar()
        winners = conn.execute(
            text(
                "SELECT max(n) FROM (SELECT slot_key, count(*) n FROM refill_offers WHERE status = 'won' GROUP BY 1) x"
            )
        ).scalar()
        twice = conn.execute(
            text("SELECT count(*) FROM (SELECT patient_id FROM pending_bookings WHERE kind = 'book' AND booking_id "
                 "NOT IN (SELECT appt_id FROM pending_bookings WHERE kind = 'cancel' AND appt_id IS NOT NULL) "
                 "GROUP BY 1 HAVING count(*) > 1) x")  # a booking later moved up does not count
        ).scalar()  # fmt: skip
        replies_after_stop = conn.execute(
            text(
                "SELECT count(*) FROM messages m JOIN opt_outs o ON o.contact_id = m.contact_id AND o.channel = "
                "m.channel WHERE m.kind = 'reply' AND m.body NOT LIKE '%unsubscribed%' AND (m.sent_on > o.opted_out_on)"
            )
        ).scalar()
    assert overlaps == 0 and winners == 1 and twice == 0 and replies_after_stop == 0


def test_outreach_and_inbound_endpoints(engine, pilot) -> None:
    from fastapi.testclient import TestClient

    from sadhana.api.main import app

    client = TestClient(app)
    body = client.get(f"/offices/{OFFICE}/outreach").json()
    assert body["messages"]["sms"] > 0 and body["targets"]["recall"]["held_out"] > 0
    assert {r["lift_group"] for r in body["lift"]} >= {"recall", "treatment"}
    with office_session(engine, OFFICE) as conn:
        contact = conn.execute(
            text("SELECT patient_id FROM patients WHERE patient_id NOT IN (SELECT contact_id FROM opt_outs) LIMIT 1")
        ).scalar()
    r = client.post(f"/offices/{OFFICE}/inbound", json={"contact_id": contact, "body": "STOP"}).json()
    assert r["action"] == "opt_out" and "START" in r["auto_reply"]
    r = client.post(f"/offices/{OFFICE}/inbound", json={"contact_id": contact, "body": "START"}).json()
    assert r["action"] == "opt_in"
    assert client.post(f"/offices/{OFFICE}/inbound", json={"contact_id": "nobody", "body": "hi"}).status_code == 404


def test_uplift_model_is_graded_and_only_used_when_it_beats_the_simple_rule(engine, pilot) -> None:
    from scipy.stats import spearmanr

    from sadhana.agents import uplift
    from sadhana.agents.outreach import OutreachAgent
    from sadhana.messaging.policy import load_settings

    result, sim_dir = pilot
    groups = {g.lift_group: g for g in result.uplift}
    assert set(groups) == {"recall", "treatment"}
    truth = responses.load_truth(sim_dir)
    cfg = responses.load_settings(settings.configs_dir)
    with office_session(engine, OFFICE) as conn:
        trusted = uplift.trusted_scores(conn)
        cands = uplift.candidates(conn, result.days[-1])
        for name, g in groups.items():
            if g.trusted:
                # a model outreach uses must match how much outreach really moves each patient
                c = cands[cands["lift_group"].eq(name) & cands["patient_id"].isin(trusted[name])]
                true = [np.subtract(*responses.chances(truth[p], name, name, "sms", cfg, s)[::-1])
                        for p, s in zip(c["patient_id"], c["segment"], strict=True)]  # fmt: skip
                assert spearmanr(c["patient_id"].map(trusted[name]), true)[0] > 0.1
            else:
                assert name not in trusted
        office = conn.execute(text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"),
                              {"o": OFFICE}).scalar_one()  # fmt: skip
        agent = OutreachAgent(conn, office, load_settings(settings.configs_dir), SIM_TODAY)
    if "recall" in trusted:  # next month's outreach contacts the patients it moves most first
        order = agent.recall["patient_id"].map(trusted["recall"]).dropna().to_numpy()
        assert (np.diff(order) <= 0).all()


def test_new_patients_who_never_came_back_are_asked_once(engine, pilot) -> None:
    """New patients seen 60 to 180 days ago with nothing since are asked once to book their next visit, with their
    own holdout; never anyone the office archived, and the text is the plain follow-up."""
    from sadhana.messaging.templates import TEMPLATES

    with office_session(engine, OFFICE) as conn:
        rows = conn.execute(
            text(
                "SELECT t.patient_id, t.arm, t.targeted_on, s.status, m.body FROM outreach_targets t "
                "JOIN patient_status s USING (patient_id) LEFT JOIN messages m USING (target_id) "
                "WHERE t.lift_group = 'new_return'"
            )
        ).all()
        first = dict(
            conn.execute(
                text(
                    "SELECT patient_id, min(date) FROM appointments WHERE kind = 'new_patient' "
                    "AND status = 'completed' GROUP BY 1"
                )
            ).all()
        )
    assert rows, "the group office has new patients who have not come back"
    pids = [r[0] for r in rows]
    assert len(pids) == len(set(pids))  # asked once, held out or not
    assert {r[1] for r in rows} == {"outreach", "holdout"}
    assert all(r[3] not in ("archived", "deceased") for r in rows)
    for pid, *_ in rows:  # a kept new-patient visit 60 to 180 days before the list was made
        assert pid in first and 60 <= (SIM_TODAY - first[pid]).days <= 180, pid
    opening = TEMPLATES["new_return"]["en"].split("{office}")[1][:40]
    spanish = TEMPLATES["new_return"]["es"].split("{office}")[1][:40]
    bodies = [r[4] for r in rows if r[4]]
    assert bodies and all(opening in b or spanish in b for b in bodies)
    assert all(r[4] is None for r in rows if r[1] == "holdout")


def test_kept_is_recorded_for_every_result_and_never_without_a_booking(engine, pilot) -> None:
    with office_session(engine, OFFICE) as conn:
        bad, missing, booked, kept = conn.execute(
            text(
                "SELECT count(*) FILTER (WHERE r.kept AND NOT r.success), count(*) FILTER (WHERE r.kept IS NULL), "
                "count(*) FILTER (WHERE r.success AND t.lift_group = 'recall'), "
                "count(*) FILTER (WHERE r.kept AND t.lift_group = 'recall') "
                "FROM outreach_results r JOIN outreach_targets t USING (target_id)"
            )
        ).one()
    assert bad == 0 and missing == 0
    assert 0.6 < kept / booked < 1.0  # some bookings are missed, as in any office


def test_new_patient_chances_and_kept_chance() -> None:
    cfg = responses.load_settings(settings.configs_dir)
    t = {"recall_compliance": 0.6, "text_responsiveness": 0.5, "trust_baseline": 0.5, "no_show_rate": 0.1,
         "late_cancel_rate": 0.1, "price_sensitivity": 0.5}  # fmt: skip
    base, p = responses.chances(t, "new_return", "new_return", "sms", cfg, "new")
    assert 0 < base < p < 1
    assert responses.chances(t, "new_return", "new_return", "", cfg, "new") == (base, base)  # held out
    assert responses.chances({**t, "left_on": "2026-05-01"}, "new_return", "new_return", "sms", cfg) == (0.0, 0.0)
    assert responses.kept_chance(t, cfg) == pytest.approx(1 - 0.1 - 0.1 * 0.5)
    assert responses.kept_chance({**t, "no_show_rate": 0.9, "late_cancel_rate": 0.5}, cfg) == pytest.approx(0.1)


def test_lab_work_ready_is_asked_once_per_case(engine, pilot) -> None:
    """Lab work back at least two days with no visit booked to place it: one text per case, its own holdout, and
    never held up as a cosmetic offer (the patient already said yes and the work is made)."""
    from sadhana.messaging.templates import TEMPLATES

    with office_session(engine, OFFICE) as conn:
        rows = conn.execute(
            text(
                "SELECT t.ref_id, t.arm, t.status, m.body, l.received_on, l.seated_on FROM outreach_targets t "
                "LEFT JOIN messages m USING (target_id) JOIN lab_cases l ON l.plan_id = t.ref_id "
                "WHERE t.lift_group = 'lab_ready'"
            )
        ).all()
    assert rows, "the group office has lab work back and not placed"
    refs = [r[0] for r in rows]
    assert len(refs) == len(set(refs))
    assert all(r[4] is not None and (SIM_TODAY - r[4]).days >= 2 and r[5] is None for r in rows)
    assert all(r[2] != "needs_approval" for r in rows)
    opening = TEMPLATES["lab_ready"]["en"].split("{office}")[1][:30]
    spanish = TEMPLATES["lab_ready"]["es"].split("{office}")[1][:30]
    bodies = [r[3] for r in rows if r[3]]
    assert bodies and all(opening in b or spanish in b for b in bodies)
    assert all(r[3] is None for r in rows if r[1] == "holdout")


def test_balance_reminders_carry_no_amount_and_go_to_the_family(engine, pilot) -> None:
    with office_session(engine, OFFICE) as conn:
        rows = conn.execute(
            text(
                "SELECT t.patient_id, t.arm, m.body, b.balance - coalesce(b.insurance_pending, 0), "
                "coalesce(b.on_payment_plan, false) FROM outreach_targets t LEFT JOIN messages m USING (target_id) "
                "JOIN balances b ON b.guarantor_id = t.patient_id WHERE t.lift_group = 'balance'"
            )
        ).all()
    assert rows, "the group office has families with balances over 30 days"
    pids = [r[0] for r in rows]
    assert len(pids) == len(set(pids))  # at most once in 90 days
    assert all(float(r[3]) >= 50 and not r[4] for r in rows)
    bodies = [r[2] for r in rows if r[2]]
    # the message itself, before the opt-out line (an email's unsubscribe link is required, not a payment link)
    words = [b.split("Reply STOP")[0].split("Responda STOP")[0].split("\n\n")[0] for b in bodies]
    assert bodies and not any("$" in w or "http" in w for w in words)
    assert all(r[2] is None for r in rows if r[1] == "holdout")


def test_referral_asks_only_to_established_patients_with_consent(engine, pilot) -> None:
    """The referral line rides on the review request for established patients who agreed to hear from the office;
    on its own later only. Never with an incentive, never twice a year to one contact."""
    from sadhana.messaging.templates import referral_marks

    with office_session(engine, OFFICE) as conn:
        asks = conn.execute(
            text(
                "SELECT m.contact_id, m.kind, c.marketing_consent, s.completed_visits, m.body FROM messages m "
                "JOIN patients c ON c.patient_id = m.contact_id JOIN patient_status s ON s.patient_id = m.patient_id "
                "WHERE m.kind = 'referral' OR (m.kind = 'review' AND m.body LIKE ANY(:marks))"
            ),
            {"marks": referral_marks()},
        ).all()
        plain = conn.execute(
            text(
                "SELECT count(*) FROM messages m JOIN patients c ON c.patient_id = m.contact_id "
                "JOIN patient_status s ON s.patient_id = m.patient_id WHERE m.kind = 'review' "
                "AND NOT m.body LIKE ANY(:marks) AND c.marketing_consent AND s.completed_visits >= 3"
            ),
            {"marks": referral_marks()},
        ).scalar()
    assert asks, "established patients seen before the pilot who agreed to hear from the office are asked"
    assert all(r[2] and r[3] >= 3 for r in asks)
    contacts = [r[0] for r in asks]
    assert len(contacts) == len(set(contacts))  # once a year per contact
    assert plain == 0  # every established, consenting patient's review request carried it
    for word in ("$", "gift", "discount", "free", "reward", "regalo", "descuento", "gratis"):
        assert not any(word in r[4].lower() for r in asks), word


def test_the_same_message_never_goes_to_the_same_person_twice_in_a_week(engine, pilot) -> None:
    with office_session(engine, OFFICE) as conn:
        dupes = conn.execute(
            text(
                "SELECT count(*) FROM messages a JOIN messages b ON a.contact_id = b.contact_id AND a.body = b.body "
                "AND a.message_id < b.message_id AND abs(b.sent_on - a.sent_on) < 7 "
                "WHERE a.kind IN ('outreach', 'review', 'referral') AND b.kind IN ('outreach', 'review', 'referral')"
            )
        ).scalar()
        held = conn.execute(
            text(
                "SELECT count(*) FROM outreach_targets WHERE reason = 'the same message went to this contact this week'"
            )
        ).scalar()
    assert dupes == 0
    assert held >= 0  # how many were held is reported; none slipped through


def test_lab_and_balance_chances() -> None:
    cfg = responses.load_settings(settings.configs_dir)
    t = {"recall_compliance": 0.6, "text_responsiveness": 0.5, "trust_baseline": 0.5, "no_show_rate": 0.1,
         "late_cancel_rate": 0.1, "price_sensitivity": 0.5}  # fmt: skip
    for group in ("lab_ready", "balance"):
        base, p = responses.chances(t, group, group, "sms", cfg, "established")
        assert 0 < base < p < 1, group
        assert responses.chances(t, group, group, "", cfg, "established") == (base, base)
    assert responses.chances({**t, "left_on": "2026-05-01"}, "lab_ready", "lab_ready", "sms", cfg) == (0.0, 0.0)


def test_demo_text_examples_come_from_the_run(engine, pilot) -> None:
    from sadhana.demo.texts import MAX_LINES, examples

    with office_session(engine, OFFICE) as conn:
        threads = examples(conn)
    titles = [t["title"] for t in threads]
    assert "A cleaning due" in titles
    for t in threads:
        assert 1 <= len(t["lines"]) <= MAX_LINES
        assert t["lines"][0]["who"] == "office"  # every thread starts with the office's message


def test_patients_reply_in_their_own_language(engine, pilot) -> None:
    with office_session(engine, OFFICE) as conn:
        bodies = [
            b
            for (b,) in conn.execute(
                text(
                    "SELECT i.body FROM inbound_messages i JOIN patients p ON p.patient_id = i.contact_id "
                    "WHERE p.language = 'Spanish' AND i.action = 'reply'"
                )
            )
        ]
    assert bodies, "the group office has Spanish-speaking patients who reply"
    assert not any(
        b in ("Yes", "yes", "Sure", "No thanks", "Not right now, thanks", "Thanks!", "Will do") for b in bodies
    )
