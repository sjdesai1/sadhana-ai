"""Simulated patients answering outreach, from their hidden traits (decision 0006: the product never sees them).

For every target, outreach group or holdout, the chance of acting within 90 days with no outreach comes from
hidden traits (recall compliance, trust, price sensitivity, no-show and late-cancel rates). Outreach moves a share
of the people who would not have acted, depending on the channel, how responsive and trusting the person is, and
how price sensitive they are for treatment. Texts can also draw a STOP, more likely the more messages someone has
had lately; replies and opt-outs go through the product's own inbound handler.

`true_lift` gives the answer the measurement should find, for tests.
"""

from __future__ import annotations

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, insert, text

from sadhana.agents import desk
from sadhana.agents.outreach import approve
from sadhana.agents.replies import ReplyDesk
from sadhana.config import settings
from sadhana.data.schema import outreach_results

Row = dict[str, Any]


VIA = {"desk_call": "desk_call", "flagged": "huddle"}  # how a target without a message reached the patient
CLINICAL = ("care_due", "re_present")  # flagged on the huddle sheet, not messaged


def _window(cfg: Row, group: str) -> int:
    """Days until the outcome is known: a confirmation on the visit, care due at the visit itself, the rest 90."""
    if group == "confirm":
        return cfg["confirm_window_days"]
    if group == "care_due":
        return 0
    return cfg["window_days"]


def load_truth(sim_dir: Path) -> dict[str, Row]:
    """Each patient's hidden traits, plus whether they have really left (moved, switched dentists) even when the
    office does not know: a text cannot bring them back."""
    with (sim_dir / "truth.csv").open(newline="") as f:
        truth = {r["patient_id"]: {k: _num(v) for k, v in r.items()} for r in csv.DictReader(f)}
    flows = sim_dir / "flow_truth.csv"
    if flows.exists():
        with flows.open(newline="") as f:
            for r in csv.DictReader(f):
                if r["patient_id"] in truth:
                    truth[r["patient_id"]]["left_on"] = r.get("left_on") or ""
    return truth


def _num(v: str) -> Any:
    try:
        return float(v)
    except ValueError:
        return v


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "simulator" / "responses.json").read_text())


def chances(
    t: Row, purpose: str, group: str, channel: str, cfg: Row, segment: str = "", code: str = ""
) -> tuple[float, float]:
    """(chance of success with no outreach, chance with this outreach) for one person. Care due and declined
    treatment are flagged on the huddle sheet (channel "huddle"), not messaged."""
    nat, lift = cfg["natural"], cfg["lift"]
    if group in ("care_due", "re_present"):
        c = cfg["clinical"]
        if group == "care_due":
            base = c["done_anyway"].get(code, c["done_anyway_other"])
            effect = c["care_due_effect"] * (0.6 + 0.8 * t["trust_baseline"])
        else:
            base = t["trust_baseline"] * (1 - t["price_sensitivity"] / 2) * c["re_present_scale"]
            effect = c["re_present_effect"] * (1.4 - t["price_sensitivity"])
        if channel != "huddle":
            return base, base
        return base, base + (1 - base) * min(effect, 0.9)
    if group == "confirm":
        miss = min(0.9, t["no_show_rate"] + t["late_cancel_rate"])
        base = 1 - miss
        if not channel:
            return base, base
        cut = lift["confirm_effect"] * lift["channel"][channel] * (0.4 + t["text_responsiveness"])
        return base, 1 - miss * max(0.0, 1 - min(cut, 0.9))
    if group == "recall":
        base = t["recall_compliance"] * nat["recall_scale"]
        effect = lift["recall"]
    elif group == "win_back":
        if t.get("left_on"):
            return 0.0, 0.0  # moved away or switched dentists: no message brings them back
        base = t["recall_compliance"] * nat["win_back_scale"]
        effect = lift["win_back"]
    else:
        base = t["trust_baseline"] * (1 - t["price_sensitivity"] / 2) * nat["treatment_scale"]
        effect = lift["treatment"] * (1.4 - t["price_sensitivity"])
    if not channel:
        return base, base
    effect *= lift["channel"][channel] * (0.5 + t["text_responsiveness"]) * (0.6 + 0.8 * t["trust_baseline"])
    if purpose == "slot_offer":
        effect *= lift["slot_offer_factor"]
    effect *= lift.get("segment_factor", {}).get(segment, 1.0)
    effect = min(effect, 0.9)
    return base, base + (1 - base) * effect


def respond(
    conn: Connection, office: Row, msg_settings: Row, truth: dict[str, Row], cfg: Row, day: date, seed: int,
    agent: ReplyDesk | None = None,
) -> Row:  # fmt: skip
    """Results for every target picked on `day`, plus replies and opt-outs for the messages sent that day. Replies
    go through the product's reply agent, so a "Yes" books, an "R" frees a slot that is offered to backups, and
    backups answer those offers the same day."""
    rng = random.Random(f"{seed}|{office['office_id']}|{day}")
    clinical = random.Random(f"{seed}|{office['office_id']}|{day}|clinical")
    if agent is None:
        agent = ReplyDesk(conn, office, msg_settings, day)
    agent.new_day(day)
    before = dict(agent.counts)
    targets = (
        conn.execute(
            text(
                "SELECT t.target_id, t.patient_id, t.purpose, t.lift_group, t.status, t.segment, t.code, m.channel, "
                "m.contact_id FROM outreach_targets t LEFT JOIN messages m USING (target_id) "
                "WHERE t.targeted_on = :d ORDER BY t.target_id"
            ),
            {"d": day},
        )
        .mappings()
        .all()
    )
    recent = dict(
        conn.execute(
            text(
                "SELECT contact_id, count(*) FROM messages WHERE sent_on > :d AND sent_on < :t "
                "AND coalesce(kind, '') <> 'reply' GROUP BY contact_id"
            ),
            {"d": day - timedelta(days=30), "t": day},
        ).all()
    )
    rows, stops = [], 0

    def pick_if_offered(contact: str) -> None:
        state = conn.execute(text("SELECT state FROM conversations WHERE contact_id = :c"), {"c": contact}).scalar()
        if state == "offered" and rng.random() < cfg["pick_option"]:
            res = agent.receive(contact, "sms", rng.choice(["1", "1", "2"]))
            if "Reply WAIT" in (res.get("auto_reply") or "") and rng.random() < cfg["waitlist"]["join"]:
                agent.receive(contact, "sms", "WAIT")  # booked far out: would like something sooner

    for r in targets:
        t = truth.get(r["patient_id"])
        if t is None:
            continue
        channel = r["channel"] or VIA.get(r["status"], "")
        base, p = chances(t, r["purpose"], r["lift_group"], channel, cfg, r["segment"] or "", r["code"] or "")
        # care due and declined work draw from their own stream, so adding them left every outreach result as it was
        success = (clinical if r["lift_group"] in CLINICAL else rng).random() < p
        rows.append(
            {
                "office_id": office["office_id"],
                "target_id": r["target_id"],
                "patient_id": r["patient_id"],
                "success": success,
                "observed_on": day + timedelta(days=_window(cfg, r["lift_group"])),
            }
        )
        if r["channel"] not in ("sms", "email"):
            continue
        contact_id = r["contact_id"]
        contact = truth.get(contact_id, t)
        o = cfg["opt_out"]
        if r["channel"] == "sms":
            p_stop = o["sms_base"] * (1 + o["per_recent_message"] * recent.get(contact_id, 0))
            p_stop *= 1.6 - contact["trust_baseline"]
        else:
            p_stop = o["email_base"]
        if rng.random() < p_stop:
            body = (
                rng.choice(["STOP", "stop", "Unsubscribe", "Please stop texting me"])
                if r["channel"] == "sms"
                else "unsubscribe"
            )
            agent.receive(contact_id, r["channel"], body)
            stops += 1
            continue
        if r["channel"] != "sms" or rng.random() >= contact["text_responsiveness"]:
            continue
        if success:
            agent.receive(contact_id, "sms", "C" if r["purpose"] == "confirm" else rng.choice(["Yes", "yes", "Sure"]))
            pick_if_offered(contact_id)
        elif r["purpose"] == "confirm" and rng.random() < cfg["confirm_then_miss"]:
            agent.receive(contact_id, "sms", "C")  # confirms, then does not come anyway
        elif r["purpose"] == "confirm" and rng.random() < cfg["reschedule_share"]:
            agent.receive(contact_id, "sms", rng.choice(["R", "Can I do another day instead?"]))
            pick_if_offered(contact_id)
        elif rng.random() < cfg["reply_when_not_booking"]:
            question = rng.random() < cfg["question_share"]
            body = rng.choice(QUESTIONS) if question else rng.choice(["Not right now, thanks", "No thanks"])
            agent.receive(contact_id, "sms", body)
    if rows:
        conn.execute(insert(outreach_results), rows)

    # review requests: a few opt out, a few write back (a person at the desk reads it); whether they post a review
    # happens on Google and is not simulated
    for contact_id, channel in conn.execute(
        text("SELECT contact_id, channel FROM messages WHERE kind = 'review' AND sent_on = :d ORDER BY message_id"),
        {"d": day},
    ).all():
        who = truth.get(contact_id)
        if who is None:
            continue
        if rng.random() < (cfg["opt_out"]["sms_base"] if channel == "sms" else cfg["opt_out"]["email_base"]):
            agent.receive(contact_id, channel, "STOP" if channel == "sms" else "unsubscribe")
            stops += 1
        elif channel == "sms" and rng.random() < cfg["review_reply"]:
            agent.receive(contact_id, "sms", rng.choice(["Thanks!", "Will do", "Thank you, great visit"]))

    # patients whose visit the office had to move pick one of the two new times
    for contact_id, channel in conn.execute(
        text("SELECT contact_id, channel FROM messages WHERE kind = 'rebook' AND sent_on = :d ORDER BY message_id"),
        {"d": day},
    ).all():
        who = truth.get(contact_id)
        if channel != "sms" or who is None:
            continue
        if rng.random() < who["text_responsiveness"] and rng.random() < cfg["rebook_reply"]:
            agent.receive(contact_id, "sms", rng.choice(["1", "1", "2"]))

    # some booked patients cancel ahead of time; the PMS reports it and the slot is offered to backups
    upcoming = conn.execute(
        text(
            "SELECT appt_id FROM appointments WHERE status = 'scheduled' AND date > :d AND date <= :e "
            "AND appt_id NOT IN (SELECT appt_id FROM pending_bookings WHERE kind = 'cancel') ORDER BY appt_id"
        ),
        {"d": day + timedelta(days=1), "e": day + timedelta(days=14)},
    ).all()
    for (appt_id,) in upcoming:
        if rng.random() < cfg["advance_cancel_per_day"]:
            agent.cancellation(appt_id)

    # backups answer refill offers made today; the first yes gets the slot
    offers = conn.execute(
        text(
            "SELECT o.patient_id, o.contact_id, o.plan_id, m.channel, o.moves_appt FROM refill_offers o "
            "JOIN messages m ON m.ref_id = o.offer_id WHERE o.offered_on = :d AND o.status = 'offered' "
            "ORDER BY o.offer_id"
        ),
        {"d": day},
    ).all()
    offers = list(offers)
    rng.shuffle(offers)
    for pid, contact_id, plan_id, channel, moves in offers:
        t = truth.get(pid)
        if t is None or channel != "sms":
            continue
        if moves:  # on the waitlist: they asked for an earlier time
            p = cfg["waitlist"]["accept"]
        else:
            _, p = chances(t, "slot_offer", "treatment" if plan_id else "recall", channel, cfg)
        if rng.random() < p and rng.random() < truth.get(contact_id, t)["text_responsiveness"]:
            agent.receive(contact_id, "sms", "Yes")
            pick_if_offered(contact_id)
    today = {k: v - before.get(k, 0) for k, v in agent.counts.items() if v - before.get(k, 0)}
    return {"results": len(rows), "opt_outs": stops, **today}


QUESTIONS = [
    "How much will it cost with my insurance?",
    "Does my insurance cover this?",
    "Can my daughter come at the same time?",
    "What is this for exactly?",
]


def work_desk(conn: Connection, office: Row, msg_settings: Row, cfg: Row, day: date, seed: int) -> Row:
    """The simulated front desk works its queue, oldest first, as far as the people working today get (a busy day
    leaves work for tomorrow); the dentist approves most cosmetic follow-ups. Whatever is left can escalate. A
    reminder call that reaches a patient who would have missed brings some of them in."""
    rng = random.Random(f"desk|{seed}|{office['office_id']}|{day}")
    done = approved = 0
    per = json.loads((settings.configs_dir / "practice.json").read_text())["desk"]["tasks_per_person_per_day"]
    room = desk.capacity(office, day, per)
    rows = conn.execute(
        text("SELECT task_id, kind, ref_id FROM desk_tasks WHERE status = 'open' ORDER BY created_on, task_id")
    ).all()
    for task_id, kind, ref in rows:
        if kind == "approval":
            if rng.random() < cfg["desk"]["approve"]:
                approved += int(bool(approve(conn, office, msg_settings, task_id, day)["sent"]))
            continue
        if kind == "fyi" or room <= 0:
            continue
        room -= 1
        if rng.random() < cfg["desk"]["resolve_when_reached"] and desk.resolve(conn, task_id, day):
            done += 1
            if (ref or "").startswith("remind-"):
                _call_effect(conn, ref.removeprefix("remind-"), cfg, rng)
    return {"desk_done": done, "approved": approved}


def _call_effect(conn: Connection, appt_id: str, cfg: Row, rng: random.Random) -> None:
    """A day-before call reaches a patient who was going to miss: some of them come after all."""
    target = conn.execute(
        text("SELECT target_id FROM outreach_targets WHERE purpose = 'confirm' AND ref_id = :a "
             "ORDER BY targeted_on DESC LIMIT 1"), {"a": appt_id},
    ).scalar()  # fmt: skip
    if target is None:
        return
    p = cfg["lift"]["confirm_effect"] * cfg["lift"]["channel"]["desk_call"]
    if rng.random() < p:
        conn.execute(text("UPDATE outreach_results SET success = true WHERE target_id = :t AND NOT success"),
                     {"t": target})  # fmt: skip


def sick_calls(
    conn: Connection, office: Row, msg_settings: Row, cfg: Row, day: date, seed: int, agent: ReplyDesk | None
) -> Row:
    """Now and then a provider calls out for tomorrow; the office has Sadhana move their visits."""
    from sadhana.agents.rebooking import rebook
    from sadhana.office_calendar import Calendar, holidays

    rng = random.Random(f"sick|{seed}|{office['office_id']}|{day}")
    tomorrow = day + timedelta(days=1)
    cal = Calendar(office, holidays(range(day.year, day.year + 2)))
    out: Row = {}
    for column in ("hygiene", "doctor", "specialist"):
        for pid in cal.providers(tomorrow, column):
            if rng.random() < cfg["sick_call_per_provider_day"]:
                r = rebook(conn, office, msg_settings, day, tomorrow, pid, "provider_out", agent)
                out["provider_out"] = out.get("provider_out", 0) + 1
                out["visits_moved"] = out.get("visits_moved", 0) + r["visits"]
    return out


def true_lift(conn: Connection, truth: dict[str, Row], cfg: Row, group: str, segment: str | None = None) -> float:
    """The lift the holdout comparison should find for one group: the outreach group's chances with and without
    the outreach they actually got, in the same terms as the estimate."""
    rows = conn.execute(
        text(
            "SELECT t.patient_id, t.purpose, t.status, m.channel, t.segment, t.code FROM outreach_targets t "
            "LEFT JOIN messages m USING (target_id) WHERE t.arm = 'outreach' AND t.lift_group = :g "
            "AND (CAST(:s AS text) IS NULL OR t.segment = :s)"
        ),
        {"g": group, "s": segment},
    ).all()
    base = with_ = 0.0
    n = 0
    for pid, purpose, status, channel, seg, code in rows:
        if pid not in truth:
            continue
        ch = channel or VIA.get(status, "")
        b, p = chances(truth[pid], purpose, group, ch, cfg, seg or "", code or "")
        base, with_, n = base + b, with_ + p, n + 1
    base, with_ = base / n, with_ / n
    return (with_ - base) / (1 - base)
