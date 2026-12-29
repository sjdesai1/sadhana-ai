"""The outreach agent: each send day, decide who hears from the office, about what, and on which channel.

Order of work: confirmations for booked visits at risk of being missed, then the slot plan's offers (first day
only, while the slots are open), then treatment follow-up by expected value, then patients whose plan year resets
within three months and can still use a covered cleaning, then overdue cleanings, least likely to come back on their own
first, then patients gone 18 months or more, then new patients who never came back after their first visit.
Daily limits keep the front desk from being flooded with replies.

A random holdout group (fixed per patient) gets nothing, so the effect of outreach is measured, not assumed.
Arms are assigned before consent and caps are checked, and results are compared by arm (intention to treat),
so the measured lift is what the office would really get.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, time, timedelta
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import Connection, insert, text

from sadhana.agents import desk, reply_signal, uplift
from sadhana.config import settings as app_settings
from sadhana.data.queries import CURRENT_PLAN, current_plan, not_back, office_fees
from sadhana.data.schema import messages, outreach_targets
from sadhana.messaging.policy import Policy
from sadhana.messaging.templates import language_code, render
from sadhana.optimizer import reminders
from sadhana.practice import gaps

Row = dict[str, Any]


@dataclass
class Target:
    target_id: str
    patient_id: str
    purpose: str
    lift_group: str
    ref_id: str
    code: str
    targeted_on: date
    arm: str = "outreach"
    status: str = ""
    reason: str = ""
    channel: str = ""
    contact_id: str = ""
    segment: str = ""


def in_holdout(office_id: str, patient_id: str, lift_group: str, share: float) -> bool:
    """Fixed per patient and group, so the same people stay in the holdout from day to day."""
    h = hashlib.sha256(f"{office_id}|{patient_id}|{lift_group}".encode()).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF < share


NAMES = {
    "en": (
        ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    ),
    "es": (
        ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"],
        ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"],
    ),
}


def _friendly(d: date, start: str, language: str | None = None) -> tuple[str, str]:
    """Day and time the way the patient would say them: "Tuesday Nov 3", "9:40 AM"; "martes 3 nov", "9:40"."""
    h, m = (int(x) for x in start[:5].split(":"))
    code = language_code(language)
    days, months = NAMES[code]
    if code == "es":
        return f"{days[d.weekday()]} {d.day} {months[d.month - 1]}", f"{h}:{m:02d}"
    return (
        f"{days[d.weekday()]} {months[d.month - 1]} {d.day}",
        f"{(h - 1) % 12 + 1}:{m:02d} {'AM' if h < 12 else 'PM'}",
    )


friendly = _friendly


def load_patients(conn: Connection) -> dict[str, Row]:
    """What the rules need about each patient and contact."""
    rows = conn.execute(
        text(
            "SELECT patient_id, guardian_id, birth_date, language, phone_type, sms_consent, email_on_file, "
            "marketing_consent FROM patients"
        )
    ).mappings()
    return {r["patient_id"]: dict(r) for r in rows}


def load_policy(conn: Connection, settings: Row, patients: dict[str, Row], day: date) -> Policy:
    """The rules with today's opt-outs and the last week's outreach (replies in a conversation do not count)."""
    opt = {(c, ch) for c, ch in conn.execute(text("SELECT contact_id, channel FROM opt_outs")).all()}
    policy = Policy(settings, patients, opt)
    for contact, sent_on in conn.execute(
        text("SELECT contact_id, sent_on FROM messages WHERE sent_on > :d AND coalesce(kind, '') <> 'reply'"),
        {"d": day - timedelta(days=7)},
    ):
        policy.remember(contact, sent_on)
    return policy


class OutreachAgent:
    def __init__(self, conn: Connection, office: Row, settings: Row, today: date) -> None:
        self.conn, self.office, self.s, self.today = conn, office, settings, today
        q = lambda sql, **p: pd.DataFrame(conn.execute(text(sql), p).mappings().all())  # noqa: E731
        self.patients = load_patients(conn)
        self.status = {
            r["patient_id"]: dict(r)
            for r in conn.execute(
                text("SELECT patient_id, first_visit, last_visit, completed_visits FROM patient_status")
            ).mappings()
        }
        self.slot_plan = q(
            "SELECT id, date, start, patient_id, plan_id, code, reason FROM slot_plan ORDER BY date, start, id"
        )
        # reminders by risk: who gets a confirmation text on which day, and who gets a desk call the day before
        self.reminders = q(
            "SELECT appt_id, patient_id, date, start, tier, p_missed, text_on, call_on, call_cut FROM reminder_plan "
            "WHERE tier <> 'reliable' ORDER BY text_on, p_missed DESC, appt_id"
        )
        self.next_best = q(
            "SELECT patient_id, plan_id, code, value, expected_value, benefits_this_year FROM next_best "
            "ORDER BY expected_value DESC, patient_id"
        )
        self.recall = q(
            "SELECT patient_id, score FROM scores WHERE model = 'recall_self_book' ORDER BY score, patient_id"
        )
        # texts start on each patient's own reset; before it the list is for the desk to pre-book
        self.new_year = q(
            "SELECT patient_id, plan_id, code, resets_on FROM new_year_restart ORDER BY open_value DESC, patient_id"
        )
        if len(self.new_year):
            started = self.new_year["resets_on"].map(lambda r: r is None or r <= today)
            self.new_year = self.new_year[started]
        self.new_year_ids = set(self.new_year["patient_id"]) if len(self.new_year) else set()
        self.year_end = q(
            "SELECT patient_id, due_from, resets_on FROM year_end_checkups ORDER BY remaining DESC, patient_id"
        )
        # each insured patient's current plan year reset, for the line on when benefits reset
        self.resets = {
            pid: r
            for pid, r in self.conn.execute(
                text(f"SELECT b.patient_id, b.resets_on FROM benefits b WHERE b.rank = 'primary' AND {CURRENT_PLAN}"),
                current_plan(self.today),
            ).tuples()
        }
        self.year_end_ids = set(self.year_end["patient_id"]) if len(self.year_end) else set()
        # gone 18 months or more, most valuable first (optimizer/win_back.py); archived patients are never listed
        self.win_back = q("SELECT patient_id FROM win_back_list ORDER BY value_if_back DESC, months_gone, patient_id")
        self.win_back_days = json.loads((app_settings.configs_dir / "win_back.json").read_text())["retarget_days"]
        # new patients who never came back: the first visit 60 to 180 days ago, nothing since, nothing booked
        nr = json.loads((app_settings.configs_dir / "new_return.json").read_text())
        self.new_return = not_back(conn, today, nr["after_days"], nr["until_days"]) if nr["enabled"] else []
        self.review_cfg = json.loads((app_settings.configs_dir / "reviews.json").read_text())
        self.first_day = None
        self.uplift = uplift.trusted_scores(conn)
        if "recall" in self.uplift and len(self.recall):  # contact first the patients outreach moves most
            u = self.uplift["recall"]
            self.recall["u"] = self.recall["patient_id"].map(u).fillna(min(u.values()))
            self.recall = self.recall.sort_values(["u", "patient_id"], ascending=[False, True]).drop(columns="u")
        if "treatment" in self.uplift and len(
            self.next_best
        ):  # what outreach adds: item value x how much it moves them
            u = self.uplift["treatment"]
            moved = self.next_best["patient_id"].map(u).fillna(float(np.mean(list(u.values())))).clip(lower=0)
            self.next_best["v"] = self.next_best["value"].astype(float) * moved
            self.next_best = self.next_best.sort_values(["v", "patient_id"], ascending=[False, True]).drop(columns="v")

    def _history(self, day: date) -> tuple[Policy, set[tuple[str, str]]]:
        policy = load_policy(self.conn, self.s, self.patients, day)
        since = day - timedelta(days=self.s["caps"]["retarget_after_days"])
        recent = {
            (p, g)
            for p, g in self.conn.execute(
                text("SELECT patient_id, lift_group FROM outreach_targets WHERE targeted_on > :d"), {"d": since}
            )
        }
        done = {
            r[0]
            for r in self.conn.execute(
                text(
                    "SELECT r.patient_id FROM outreach_results r JOIN outreach_targets t USING (target_id) "
                    # care done at a visit is not a booking: it does not end recall or treatment outreach
                    "WHERE r.success AND t.lift_group NOT IN ('care_due', 're_present')"
                )
            )
        }
        done |= {
            r[0]
            for r in self.conn.execute(
                text("SELECT patient_id FROM pending_bookings WHERE kind = 'book' AND date > :d"),
                {"d": day - timedelta(days=180)},  # booked by the agents: coming up, or seen in the last six months
            )
        }
        return policy, recent | {(p, g) for p in done for g in ("recall", "treatment", "win_back", "new_return")}

    def segment(self, patient_id: str, day: date) -> str:
        """New (first visit within a year, or two visits or fewer), lapsed (no visit in 18 months) or established."""
        st = self.status.get(patient_id)
        if st is None or st["last_visit"] is None or (day - st["last_visit"]).days > 548:
            return "lapsed"
        if (st["completed_visits"] or 0) <= 2 or (st["first_visit"] and (day - st["first_visit"]).days <= 365):
            return "new"
        return "established"

    def _candidates(self, day: date, skip: set[tuple[str, str]]) -> list[Target]:
        out: list[Target] = []
        seen: set[str] = set()

        def add(pid: str, purpose: str, group: str, ref: str, code: str = "") -> None:
            if pid in seen or (pid, group) in skip or pid not in self.patients:
                return
            seen.add(pid)
            t = Target(f"{day:%Y%m%d}-{purpose}-{ref}", pid, purpose, group, ref, code, day)
            t.segment = self.segment(pid, day)
            out.append(t)

        if self.first_day is None:
            self.first_day = day
        for r in self.reminders.itertuples() if len(self.reminders) else []:
            due = r.text_on is not None and (r.text_on == day or (day == self.first_day and r.text_on < day))
            if due and r.date > day:
                add(r.patient_id, "confirm", "confirm", r.appt_id)
        if day == self.first_day:
            for r in self.slot_plan.itertuples() if len(self.slot_plan) else []:
                if r.date > day:
                    add(r.patient_id, "slot_offer", "treatment" if r.plan_id else "recall", f"slot{r.id}", r.code)
        limit = self.s["daily_limit"]
        n = 0
        for r in self.new_year.itertuples() if len(self.new_year) else []:  # their new plan year has started
            if n >= limit["treatment"]:
                break
            before = len(out)
            add(r.patient_id, "treatment", "treatment", r.plan_id, r.code)
            n += len(out) - before
        for r in self.next_best.itertuples() if len(self.next_best) else []:
            if n >= limit["treatment"]:
                break
            before = len(out)
            add(r.patient_id, "treatment", "treatment", r.plan_id, r.code)
            n += len(out) - before
        n = 0
        for r in self.year_end.itertuples() if len(self.year_end) else []:  # benefits reset within three months
            if n >= limit["recall"]:
                break
            if r.due_from is not None and r.due_from > day + timedelta(days=30):
                continue  # the plan would not pay for it yet
            before = len(out)
            add(r.patient_id, "recall", "recall", f"yearend-{r.patient_id}")
            n += len(out) - before
        for r in self.recall.itertuples() if len(self.recall) else []:
            if n >= limit["recall"]:
                break
            before = len(out)
            add(r.patient_id, "recall", "recall", f"recall-{r.patient_id}")
            n += len(out) - before
        if len(self.win_back) and limit.get("win_back", 0):
            asked = {  # one win-back message per patient every six months at most, held out or not
                p
                for (p,) in self.conn.execute(
                    text("SELECT patient_id FROM outreach_targets WHERE lift_group = 'win_back' AND targeted_on > :d"),
                    {"d": day - timedelta(days=self.win_back_days)},
                )
            }
            n = 0
            for r in self.win_back.itertuples():
                if n >= limit["win_back"]:
                    break
                if r.patient_id in asked:
                    continue
                before = len(out)
                add(r.patient_id, "win_back", "win_back", f"winback-{r.patient_id}")
                n += len(out) - before
        if self.new_return and limit.get("new_return", 0):
            asked = {  # asked once, held out or not
                p
                for (p,) in self.conn.execute(text("SELECT patient_id FROM outreach_targets WHERE lift_group = "
                                                   "'new_return'"))
            }  # fmt: skip
            n = 0
            for pid in self.new_return:
                if n >= limit["new_return"]:
                    break
                if pid in asked:
                    continue
                before = len(out)
                add(pid, "new_return", "new_return", f"newreturn-{pid}")
                n += len(out) - before
        return out

    def _body(self, t: Target, channel: str) -> str:
        name = self.office.get("name", "your dental office")
        lang = self.patients[t.contact_id].get("language")
        fields: Row = {"office": name, "unsubscribe": f"https://example.invalid/u/{t.contact_id}"}
        if t.purpose == "slot_offer":
            r = self.slot_plan[self.slot_plan["id"].astype(str) == t.ref_id.removeprefix("slot")].iloc[0]
            fields["day"], fields["time"] = _friendly(r["date"], str(r["start"]), lang)
            reason = str(r.get("reason") or "")
            if reason.startswith("family:"):
                # the family's visit is mentioned only to whoever has it or is its guardian, never to another adult
                anchor = reason.split()[0].removeprefix("family:")
                guardian = (self.patients.get(anchor) or {}).get("guardian_id")
                fields["family"] = t.contact_id in {anchor, guardian}
            # same-day time goes to the patient (or a child's guardian) whose visit it is next to
            fields["same_day"] = reason.startswith("same_day:")
        if t.purpose == "confirm":
            r = self.reminders[self.reminders["appt_id"] == t.ref_id].iloc[0]
            fields["day"], fields["time"] = _friendly(r["date"], str(r["start"]), lang)
        if t.purpose == "treatment":
            nb = self.next_best[self.next_best["patient_id"] == t.patient_id]
            insured_care = not self._cosmetic(t)  # cosmetic is out of pocket: no insurance line
            fields["benefits_expiring"] = insured_care and bool(
                len(nb) and float(nb.iloc[0]["benefits_this_year"] or 0) > 0
            )
        if t.purpose == "recall":
            fields["benefits_expiring"] = t.ref_id.startswith("yearend-")
        if fields.get("benefits_expiring"):
            fields["benefits_reset"] = self.resets.get(t.patient_id)
        if t.purpose == "treatment" and t.patient_id in self.new_year_ids:
            fields["new_benefits"] = True
        return render(t.purpose, lang, channel, **fields)

    def message_row(self, t: Target, channel: str, day: date) -> Row:
        return {
            "office_id": self.office["office_id"],
            "message_id": f"m-{t.target_id}",
            "target_id": t.target_id,
            "kind": "outreach",
            "patient_id": t.patient_id,
            "contact_id": t.contact_id,
            "channel": channel,
            "language": self.patients[t.contact_id].get("language"),
            "body": self._body(t, channel),
            "sent_on": day,
            "sent_at": time.fromisoformat(self.s["send_at"]),
            "status": "sent",
        }

    def _cosmetic(self, t: Target) -> bool:
        """By the item's code, or by how the dentist charted it (bonding, a tooth-colored replacement)."""
        if not hasattr(self, "_cosmetic_items"):
            self._cosmetic_items = {
                p for (p,) in self.conn.execute(text("SELECT plan_id FROM treatment_plan WHERE priority = 'cosmetic'"))
            }
        return t.code in self.s["cosmetic_codes"] or t.ref_id in self._cosmetic_items

    def run_day(self, day: date) -> list[Target]:
        """Pick today's targets, assign arms, check the rules, and send through the (simulated) sender. Front desk
        calls and approvals go to the desk queue."""
        policy, skip = self._history(day)
        targets = self._candidates(day, skip)
        office_id = self.office["office_id"]
        share = self.s["holdout_share"]
        approver = self.s["approval_needed"]["cosmetic"]
        sent_rows, target_rows = [], []
        for t in targets:
            if in_holdout(office_id, t.patient_id, t.lift_group, share):
                t.arm, t.status, t.reason = "holdout", "held_out", "holdout group"
            else:
                t.contact_id, d = policy.decide(t.patient_id, t.purpose, day, t.code, self._cosmetic(t))
                t.status, t.reason, t.channel = d.status, d.reason, d.channel
                if d.status == "messaged" and self._cosmetic(t):
                    t.status, t.reason = "needs_approval", f"cosmetic follow-up waits for the {approver}"
                    desk.add(self.conn, office_id, self.s, "approval", t.patient_id,
                             "Approve cosmetic follow-up text", day, t.contact_id, t.target_id, approver)  # fmt: skip
                elif d.status == "messaged":
                    policy.remember(t.contact_id, day)
                    sent_rows.append(self.message_row(t, d.channel, day))
                elif d.status == "desk_call":
                    desk.add(self.conn, office_id, self.s, "call", t.patient_id,
                             f"Call about {t.purpose.replace('_', ' ')} (no text or email consent)", day,
                             t.contact_id, t.target_id)  # fmt: skip
            target_rows.append(
                {
                    "office_id": office_id,
                    **{
                        k: getattr(t, k)
                        for k in ("target_id", "patient_id", "purpose", "lift_group", "ref_id", "segment")
                    },  # fmt: skip
                    "code": t.code,
                    "targeted_on": day,
                    "arm": t.arm,
                    "status": t.status,
                    "reason": t.reason,
                }
            )
        target_rows += self._clinical_flags(day)
        if target_rows:
            self.conn.execute(insert(outreach_targets), target_rows)
        if sent_rows:
            self.conn.execute(insert(messages), sent_rows)
        self._review_requests(day, policy)
        self._day_before_calls(day)
        return targets

    def _clinical_flags(self, day: date) -> list[Row]:
        """Care due and declined treatment for the patients seen today, as the huddle sheet flags them: one target per
        item, held back (no flag) for the same share as outreach, so the report can measure what the flags add. No
        message goes out; the outcome is whether the item is done at the visit (or booked, for declined work)."""
        visits = self.conn.execute(
            text(
                "SELECT patient_id, appt_id, coalesce(codes, '') FROM appointments WHERE date = :d "
                "AND status IN ('scheduled', 'completed') ORDER BY appt_id"
            ),  # fmt: skip
            {"d": day},
        ).all()
        if not visits:
            return []
        appt = {pid: a for pid, a, _ in visits}
        booked = {pid: set(c.split()) for pid, _, c in visits}
        fees = office_fees(self.office, app_settings.configs_dir)
        found = gaps.find(self.conn, sorted(appt), day, fees, app_settings.configs_dir, booked)
        office_id, share, rows = self.office["office_id"], self.s["holdout_share"], []
        for pid, items in sorted(found.items()):
            for g in items:
                held = gaps.held_back(office_id, g, share)
                rows.append({
                    "office_id": office_id, "target_id": f"{g.kind[0]}-{day:%Y%m%d}-{pid}-{g.code}{g.tooth}",
                    "patient_id": pid, "purpose": g.kind, "lift_group": g.kind, "ref_id": appt[pid],
                    "segment": self.segment(pid, day),
                    "code": g.code, "targeted_on": day, "arm": "holdout" if held else "outreach",
                    "status": "held_out" if held else "flagged",
                    "reason": "holdout group" if held else "on the huddle sheet for the dentist and hygienist",
                })  # fmt: skip
        return rows

    def _review_requests(self, day: date, policy: Policy) -> None:
        """A Google review request after a completed visit. Every patient seen is asked: no score, survey, mood or
        reply decides who (review gating breaks Google's policy and the FTC's rule), and no incentive is offered.
        Once a year per contact at most, sent last in the day so care messages go first, and never as a call."""
        cfg, url = self.review_cfg, self.office.get("review_url")
        if not cfg["enabled"] or not url:
            return
        seen = self.conn.execute(
            text(
                "SELECT DISTINCT ON (patient_id) patient_id, appt_id FROM appointments WHERE status = 'completed' "
                "AND date >= :a AND date < :d ORDER BY patient_id, date DESC, appt_id"
            ),
            {"a": day - timedelta(days=cfg["within_days"]), "d": day},
        ).all()
        asked = {
            c
            for (c,) in self.conn.execute(
                text("SELECT DISTINCT contact_id FROM messages WHERE kind = 'review' AND sent_on > :d"),
                {"d": day - timedelta(days=cfg["once_per_days"])},
            )
        }
        name = self.office.get("name", "your dental office")
        rows = []
        for pid, appt in seen:
            if pid not in self.patients:
                continue
            contact, d = policy.decide(pid, "review", day)
            if contact in asked or d.status != "messaged":
                continue  # blocked (opted out, no consent, caps) or a call: nobody is phoned to ask for a review
            asked.add(contact)
            policy.remember(contact, day)
            lang = self.patients[contact].get("language")
            body = render("review", lang, d.channel, office=name, link=url,
                          unsubscribe=f"https://example.invalid/u/{contact}")  # fmt: skip
            rows.append(
                {
                    "office_id": self.office["office_id"],
                    "message_id": f"m-review-{appt}",
                    "target_id": None,
                    "kind": "review",
                    "ref_id": appt,
                    "patient_id": pid,
                    "contact_id": contact,
                    "channel": d.channel,
                    "language": lang,
                    "body": body,
                    "sent_on": day,
                    "sent_at": time.fromisoformat(self.s["send_at"]),
                    "status": "sent",
                }
            )
        if rows:
            self.conn.execute(insert(messages), rows)

    def _day_before_calls(self, day: date) -> None:
        """The day before, a texted visit with no reply is rescored (no reply makes a miss more likely); likely
        no-shows, and visits whose raised chance reaches that tier, get a front desk call. Never the holdout."""
        if not len(self.reminders):
            return
        due = self.reminders[self.reminders["call_on"].eq(day) & (self.reminders["date"] > day)]
        if due.empty:
            return
        office_id = self.office["office_id"]
        confirmed = reply_signal.confirmed(self.conn)
        signal = reply_signal.ratio(self.conn, day, reminders.load_settings(app_settings.configs_dir)["no_reply"])
        cancelled = {
            r[0]
            for r in self.conn.execute(text("SELECT appt_id FROM pending_bookings WHERE kind = 'cancel' AND appt_id "
                                            "IS NOT NULL"))
        }  # fmt: skip
        calls = []
        for r in due.itertuples():
            if r.appt_id in confirmed or r.appt_id in cancelled:
                continue
            if in_holdout(office_id, r.patient_id, "confirm", self.s["holdout_share"]):
                continue
            raised = reply_signal.adjust(float(r.p_missed), signal["ratio"])
            if r.tier != "high" and raised < float(r.call_cut):
                continue
            calls.append((raised, r))
        # the desk can only make so many calls: what today's staff can do, less what is already waiting
        per = json.loads((app_settings.configs_dir / "practice.json").read_text())["desk"]["tasks_per_person_per_day"]
        room = max(0, desk.capacity(self.office, day, per) - desk.open_work(self.conn))
        for raised, r in sorted(calls, key=lambda c: (-c[0], c[1].appt_id))[:room]:
            desk.add(self.conn, office_id, self.s, "call", r.patient_id,
                     f"Call to confirm tomorrow's visit at {r.start} (no reply to the text; {raised:.0%} chance of "
                     "missing)", day, r.patient_id, f"remind-{r.appt_id}")  # fmt: skip


def approve(conn: Connection, office: Row, settings: Row, task_id: int, day: date) -> Row:
    """A person approves a waiting message: the rules are checked again (opt-outs and caps may have changed),
    then it is sent."""
    task = conn.execute(
        text("SELECT ref_id FROM desk_tasks WHERE task_id = :i AND kind = 'approval' AND status = 'open'"),
        {"i": task_id},
    ).first()
    if task is None:
        return {"sent": False, "reason": "no open approval with that id"}
    r = conn.execute(text("SELECT * FROM outreach_targets WHERE target_id = :t"), {"t": task.ref_id}).mappings().one()
    agent = OutreachAgent(conn, office, settings, day)
    policy = load_policy(conn, settings, agent.patients, day)
    t = Target(r["target_id"], r["patient_id"], r["purpose"], r["lift_group"], r["ref_id"], r["code"] or "",
               r["targeted_on"], r["arm"])  # fmt: skip
    t.contact_id, d = policy.decide(t.patient_id, t.purpose, day, t.code)
    desk.resolve(conn, task_id, day)
    if d.status != "messaged":
        conn.execute(text("UPDATE outreach_targets SET status = 'blocked', reason = :r WHERE target_id = :t"),
                     {"r": d.reason, "t": t.target_id})  # fmt: skip
        return {"sent": False, "reason": d.reason}
    conn.execute(insert(messages), [agent.message_row(t, d.channel, day)])
    conn.execute(text("UPDATE outreach_targets SET status = 'messaged', reason = 'approved' WHERE target_id = :t"),
                 {"t": t.target_id})  # fmt: skip
    return {"sent": True, "channel": d.channel}
