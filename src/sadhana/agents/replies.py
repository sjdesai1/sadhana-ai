"""The reply agent: answers a patient's text inside the approved templates, or hands it to the front desk.

- "Yes" to a slot offer or refill: book it if it is still free; if not, say so and offer other times
- "Yes" to recall, win-back or treatment follow-up: offer the next two openings; "1" or "2" books one
- "C" to a confirmation: confirmed. "R" or "can I do Tuesday instead?": cancel the visit, offer the freed slot
  to backups right away (refill), and offer the patient two new times
- "WAIT" (offered with bookings more than two weeks out): join the list for an earlier time; when a slot opens
  earlier, they are offered it first, and a yes moves their visit up and frees the later time for someone else
- "No" or "not right now": a polite close
- A question or anything else: a holding reply, and a "needs reply" item for the front desk

Opt-out words are handled first (messaging.inbound); nobody who opted out of a channel gets a reply on it.
Bookings and cancellations wait in `pending_bookings` to be written to the PMS.
"""

from __future__ import annotations

import json
from datetime import date, time, timedelta
from typing import Any

from sqlalchemy import Connection, insert, text

from sadhana.agents import desk, refill
from sadhana.agents.outreach import friendly, load_patients, load_policy
from sadhana.agents.scheduling import Scheduler, _hhmm
from sadhana.data.schema import messages
from sadhana.messaging import inbound
from sadhana.messaging.intents import intent
from sadhana.messaging.templates import TEMPLATES, language_code, render
from sadhana.office_calendar import to_min

Row = dict[str, Any]


class ReplyDesk:
    """Everything replies need for one office and one day, loaded once."""

    def __init__(self, conn: Connection, office: Row, settings: Row, day: date) -> None:
        self.conn, self.office, self.s, self.day = conn, office, settings, day
        self.patients = load_patients(conn)
        self._sched: Scheduler | None = None
        self._policy = None
        self.counts: dict[str, int] = {}
        self.seq = 0

    @property
    def sched(self) -> Scheduler:
        if self._sched is None:
            self._sched = Scheduler(self.conn, self.office, self.day)
        return self._sched

    @property
    def policy(self):  # noqa: ANN201
        if self._policy is None:
            self._policy = load_policy(self.conn, self.s, self.patients, self.day)
        return self._policy

    def new_day(self, day: date) -> None:
        """Keep the calendar and patients; reload the rules (opt-outs and caps change day to day)."""
        self.day, self._policy = day, None

    def cancellation(self, appt_id: str) -> Row:
        """The PMS reports a cancelled visit (the doorbell): free the slot and offer it to backups right away."""
        slot = self.sched.cancel(appt_id, self.day, "pms", status="in_pms")
        if slot is None:
            return {"appt_id": appt_id, "freed": False, "offered": []}
        offered = refill.offer(self.conn, self.office, self.s, self.sched, self.policy, self.patients, slot, self.day)
        desk.add(self.conn, self.office["office_id"], self.s, "fyi", slot["patient_id"],
                 f"Visit {appt_id} cancelled; slot offered to {len(offered)} backups", self.day)  # fmt: skip
        if not offered:  # outside send hours, or nobody the rules allow: a person fills it
            desk.add(self.conn, self.office["office_id"], self.s, "call", slot["patient_id"],
                     f"Open slot {slot['date']} {slot['start']} with {slot['provider_id']}: call the waitlist",
                     self.day, ref_id=appt_id)  # fmt: skip
        self._count("cancellations")
        self.counts["refill_offers"] = self.counts.get("refill_offers", 0) + len(offered)
        return {"appt_id": appt_id, "freed": True, "offered": offered}

    def _count(self, key: str) -> None:
        self.counts[key] = self.counts.get(key, 0) + 1

    # helpers

    def _when(self, d: Any, start: Any, lang: str | None) -> tuple[str, str]:
        d = date.fromisoformat(d) if isinstance(d, str) else d
        return friendly(d, _hhmm(start), lang)

    def _send(self, contact: str, patient: str, channel: str, key: str, lang: str | None, **fields: Any) -> str:
        body = render(key, lang, channel, office=self.office.get("name", "your dental office"), **fields)
        self.conn.execute(
            insert(messages).values(
                office_id=self.office["office_id"], message_id=self._message_id(contact), kind="reply",
                patient_id=patient, contact_id=contact, channel=channel, language=lang, body=body,
                sent_on=self.day, sent_at=time.fromisoformat(self.s["send_at"]), status="sent",
            )
        )  # fmt: skip
        return body

    def _message_id(self, contact: str) -> str:
        """Sorts in the order replies were sent, and is the same on every run of the same simulation."""
        n = self.conn.execute(
            text("SELECT count(*) FROM messages WHERE kind = 'reply' AND contact_id = :c AND sent_on = :d"),
            {"c": contact, "d": self.day},
        ).scalar()
        self.seq += 1
        return f"r-{self.day:%Y%m%d}-{self.seq:06d}-{contact}-{n}"

    def move(self, appt_id: str, when: date, reason: str) -> str:
        """The office has to cancel this visit (a closure, the provider out): cancel it and offer the patient the
        next two times by text, from the day after; a desk call when texts cannot reach them or nothing is open."""
        a = self.sched.appts.get(appt_id)
        if a is None or appt_id in self.sched.cancelled:
            return "gone"
        patient, oid = a["patient_id"], self.office["office_id"]
        codes = [c for c in str(a.get("codes") or "").split() if c in self.sched.planner.catalog]
        code = "" if a["column"] == "hygiene" or not codes else max(codes, key=self.sched.planner._minutes)
        self.sched.cancel(appt_id, self.day, reason)  # the freed time is not offered: nobody can use it that day
        why = {"closure": "the office is closed", "provider_out": "the provider is out"}.get(reason, reason)
        contact, d = self.policy.decide(patient, "rebook", self.day)
        visit = self.sched.visit(patient, code)
        opts = self.sched.openings(patient, visit, self.s["booking_options"], when + timedelta(days=1))
        if d.status != "messaged" or not opts:
            summary = f"Call to move the visit on {when} ({why})" + ("" if opts else "; no openings to offer by text")
            desk.add(self.conn, oid, self.s, "call", patient, summary, self.day, contact or patient, f"move-{appt_id}")
            return "desk_call" if opts else "no_openings"
        self._store_offer(contact, patient, opts, visit["code"], "")
        lang = self.patients[contact].get("language")
        code_l = language_code(lang)
        at = " a las " if code_l == "es" else " at "
        labels = [at.join(self._when(o["date"], o["start"], lang)) for o in opts] + [""]
        old_day, _ = self._when(when, a["start"], lang)
        body = render("rebook_times", lang, d.channel, office=self.office.get("name", "your dental office"),
                      old_day=old_day, why=TEMPLATES[f"rebook_why_{reason}"][code_l], opt1=labels[0],
                      opt2=labels[1] or labels[0], unsubscribe=f"https://example.invalid/u/{contact}")  # fmt: skip
        self.conn.execute(
            insert(messages).values(
                office_id=oid, message_id=f"m-move-{appt_id}", kind="rebook", ref_id=appt_id, patient_id=patient,
                contact_id=contact, channel=d.channel, language=lang, body=body, sent_on=self.day,
                sent_at=time.fromisoformat(self.s["send_at"]), status="sent",
            )
        )  # fmt: skip
        desk.add(self.conn, oid, self.s, "fyi", patient, f"Visit {appt_id} on {when} cancelled ({why}); new times "
                 "offered by text", self.day, contact)  # fmt: skip
        return "texted"

    def _store_offer(self, contact: str, patient: str, opts: list[Row], code: str, plan_id: str) -> None:
        self.conn.execute(
            text(
                "INSERT INTO conversations (office_id, contact_id, patient_id, state, options, code, plan_id, "
                "updated_on) VALUES (:o, :c, :p, 'offered', CAST(:opts AS json), :code, :plan, :d) "
                "ON CONFLICT (contact_id) DO UPDATE SET patient_id = :p, state = 'offered', options = "
                "CAST(:opts AS json), code = :code, plan_id = :plan, updated_on = :d"
            ),
            {"o": self.office["office_id"], "c": contact, "p": patient, "opts": _json(opts), "code": code,
             "plan": plan_id or None, "d": self.day},
        )  # fmt: skip

    def _offer_times(self, contact: str, patient: str, visit: Row, plan_id: str, key: str) -> tuple[str, Row]:
        n = self.s["booking_options"]
        opts = self.sched.openings(patient, visit, n + 1, self.day + timedelta(days=1), plan_id)
        if visit.get("not"):  # a reschedule: the time the patient is moving away from is not an option
            opts = [o for o in opts if (str(o["date"]), _hhmm(o["start"])) != visit["not"]]
        opts = opts[:n]
        if not opts:
            desk.add(self.conn, self.office["office_id"], self.s, "call", patient,
                     "Patient wants to book; no openings to offer by text", self.day, contact)  # fmt: skip
            return "no_openings", {}
        self.conn.execute(
            text(
                "INSERT INTO conversations (office_id, contact_id, patient_id, state, options, code, plan_id, "
                "updated_on) VALUES (:o, :c, :p, 'offered', CAST(:opts AS json), :code, :plan, :d) "
                "ON CONFLICT (contact_id) DO UPDATE SET patient_id = :p, state = 'offered', options = "
                "CAST(:opts AS json), code = :code, plan_id = :plan, updated_on = :d"
            ),
            {"o": self.office["office_id"], "c": contact, "p": patient, "opts": _json(opts), "code": visit["code"],
             "plan": plan_id or None, "d": self.day},
        )  # fmt: skip
        lang = self.patients[contact].get("language")
        at = " a las " if language_code(lang) == "es" else " at "
        labels = [at.join(self._when(o["date"], o["start"], lang)) for o in opts]
        if len(opts) == 1:
            return ("offer_one" if key == "offer_times" else key), {"opt1": labels[0], "opt2": labels[0]}
        return key, {"opt1": labels[0], "opt2": labels[1]}

    def _book(self, contact: str, patient: str, opt: Row, source: str, plan_id: str) -> tuple[str, Row]:
        d = date.fromisoformat(opt["date"]) if isinstance(opt["date"], str) else opt["date"]
        start = _hhmm(opt["start"])
        if not self.sched.free(d, opt["provider_id"], to_min(start), opt["minutes"], opt["column"]):
            return "", {}
        self.sched.book(patient, opt, source, self.day, plan_id)
        self.conn.execute(text("UPDATE conversations SET state = 'idle' WHERE contact_id = :c"), {"c": contact})
        lang = self.patients[contact].get("language")
        day_s, time_s = self._when(d, start, lang)
        desk.add(self.conn, self.office["office_id"], self.s, "fyi", patient,
                 f"Booked by text: {opt.get('code') or 'visit'} {d} {start} with {opt['provider_id']}", self.day,
                 contact)  # fmt: skip
        self._count("booked")
        far = d > self.day + timedelta(days=self.s.get("waitlist", {}).get("offer_after_days", 14))
        return "booked", {"day": day_s, "time": time_s, "wait": far}

    def _last(self, contact: str) -> Row | None:
        """The latest outreach or refill offer this contact got, with what it was about."""
        r = (
            self.conn.execute(
                text(
                    "SELECT m.kind, m.ref_id, m.patient_id, t.purpose, t.ref_id AS target_ref, t.code "
                    "FROM messages m LEFT JOIN outreach_targets t USING (target_id) "
                    "WHERE m.contact_id = :c AND m.kind IN ('outreach', 'refill') "
                    "ORDER BY m.sent_on DESC, m.message_id DESC LIMIT 1"
                ),
                {"c": contact},
            )
            .mappings()
            .first()
        )
        return dict(r) if r else None

    def _latest_kind(self, contact: str) -> str:
        """What the office last sent this contact (outreach, refill, rebook, review), replies aside."""
        return (
            self.conn.execute(
                text(
                    "SELECT kind FROM messages WHERE contact_id = :c AND coalesce(kind, '') <> 'reply' "
                    "ORDER BY sent_on DESC, (kind = 'review'), message_id DESC LIMIT 1"  # same day: the other wins
                ),
                {"c": contact},
            ).scalar()
            or ""
        )

    def _booked_today(self, patient: str) -> bool:
        """They already booked (or moved up) by text today: a later yes must not book a second time."""
        return bool(
            self.conn.execute(
                text(
                    "SELECT 1 FROM pending_bookings WHERE kind = 'book' AND patient_id = :p AND created_on = :d "
                    "AND booking_id NOT IN (SELECT appt_id FROM pending_bookings WHERE kind = 'cancel' "
                    "AND appt_id IS NOT NULL) LIMIT 1"
                ),
                {"p": patient, "d": self.day},
            ).first()
        )

    def _join_waitlist(self, contact: str, last: Row | None) -> tuple[str, Row]:
        patient = (last or {}).get("patient_id") or contact
        v = _next_visit(self.conn, patient, self.day)
        if v is None:
            desk.add(self.conn, self.office["office_id"], self.s, "needs_reply", patient,
                     "Asked for an earlier time; no upcoming visit found", self.day, contact)  # fmt: skip
            return "waitlist_none", {}
        self.conn.execute(
            text(
                'INSERT INTO waitlist (office_id, patient_id, contact_id, appt_id, appt_date, provider_id, "column", '
                "code, minutes, joined_on, status) VALUES (:o, :p, :c, :a, :ad, :pr, :col, :code, :m, :d, 'waiting') "
                "ON CONFLICT (patient_id) DO UPDATE SET contact_id = :c, appt_id = :a, appt_date = :ad, "
                'provider_id = :pr, "column" = :col, code = :code, minutes = :m, joined_on = :d, status = \'waiting\''
            ),
            {"o": self.office["office_id"], "p": patient, "c": contact, "a": v["id"], "ad": v["date"],
             "pr": v["provider_id"], "col": v["column"], "code": v["code"] or None, "m": v["minutes"], "d": self.day},
        )  # fmt: skip
        self._count("waitlisted")
        return "waitlist_ack", {}

    def _move_up(self, contact: str, patient: str, old_appt: str, fields: Row) -> Row:
        """They took an earlier time: cancel the later visit and offer it in turn."""
        self.conn.execute(text("UPDATE waitlist SET status = 'moved' WHERE patient_id = :p"), {"p": patient})
        slot = self.sched.cancel(old_appt, self.day, "moved_earlier")
        if slot is not None:
            offered = refill.offer(self.conn, self.office, self.s, self.sched, self.policy, self.patients, slot,
                                   self.day)  # fmt: skip
            self.counts["refill_offers"] = self.counts.get("refill_offers", 0) + len(offered)
        desk.add(self.conn, self.office["office_id"], self.s, "fyi", patient,
                 f"Moved up from the waitlist; later visit {old_appt} freed", self.day, contact)  # fmt: skip
        self._count("moved_up")
        return {"day": fields.get("day", ""), "time": fields.get("time", "")}

    # the reply

    def receive(self, contact: str, channel: str, body: str) -> Row:
        lang = self.patients.get(contact, {}).get("language")
        what = intent(body, self.s)
        res = inbound.handle(self.conn, self.office, self.s, contact, channel, body, self.day, lang, what)
        if res["action"] != "reply":
            if res["action"] == "opt_out":
                self.policy.opt_outs.add((contact, channel))
            return {**res, "intent": what}
        if (contact, channel) in self.policy.opt_outs:
            desk.add(self.conn, self.office["office_id"], self.s, "needs_reply", contact,
                     f"Message from someone who opted out of {channel}: {body[:120]}", self.day, contact)  # fmt: skip
            return {**res, "intent": what, "auto_reply": ""}
        if self._latest_kind(contact) == "review":  # a reply to a review request: a person reads it, no auto-reply
            desk.add(self.conn, self.office["office_id"], self.s, "needs_reply", contact,
                     f"Reply to a review request: {body[:160]}", self.day, contact)  # fmt: skip
            self._count("review_reply")
            return {**res, "intent": what, "auto_reply": ""}
        key, fields = self._dispatch(contact, what, body)
        reply = self._send(contact, (self._last(contact) or {}).get("patient_id") or contact, channel, key, lang,
                           **fields)  # fmt: skip
        self._count(what)
        return {"action": "reply", "intent": what, "auto_reply": reply}

    def _dispatch(self, contact: str, what: str, body: str) -> tuple[str, Row]:
        oid = self.office["office_id"]
        last = self._last(contact)
        conv = (
            self.conn.execute(
                text("SELECT patient_id, state, options, code, plan_id FROM conversations WHERE contact_id = :c"),
                {"c": contact},
            )
            .mappings()
            .first()
        )
        if what == "choose" and conv and conv["state"] == "offered":
            n = int(body.strip(".!) ")) - 1
            opts = conv["options"] or []
            if 0 <= n < len(opts):
                key, fields = self._book(contact, conv["patient_id"], opts[n], "reply", conv["plan_id"] or "")
                if key:
                    return key, fields
                visit = self.sched.visit(conv["patient_id"], conv["code"] or "")
                return self._offer_times(contact, conv["patient_id"], visit, conv["plan_id"] or "", "taken")
        if what == "wait":
            return self._join_waitlist(contact, last)
        if last is None or what in ("question", "other") or (what == "choose"):
            desk.add(self.conn, oid, self.s, "needs_reply", contact, f"Patient wrote: {body[:160]}", self.day,
                     contact)  # fmt: skip
            return "holding", {}
        patient = last["patient_id"]
        purpose = "refill" if last["kind"] == "refill" else last["purpose"]
        if what == "decline":
            desk.add(self.conn, oid, self.s, "fyi", patient, f"Declined {purpose}", self.day, contact)
            return "declined", {}
        if what in ("accept", "confirm") and purpose == "confirm":
            a = self.sched.appts.get(last["target_ref"])
            desk.add(self.conn, oid, self.s, "fyi", patient, f"Confirmed visit {last['target_ref']}", self.day, contact)
            self._count("confirmed")
            lang = self.patients[contact].get("language")
            if a is None:
                return "holding", {}
            day_s, time_s = self._when(a["date"], a["start"], lang)
            return "confirmed", {"day": day_s, "time": time_s}
        if what == "reschedule" and purpose == "confirm":
            slot = self.sched.cancel(last["target_ref"], self.day, "reschedule")
            if slot is None:
                desk.add(self.conn, oid, self.s, "needs_reply", patient, "Wants to reschedule; visit not found",
                         self.day, contact)  # fmt: skip
                return "holding", {}
            self._count("rescheduled")
            desk.add(self.conn, oid, self.s, "fyi", patient, f"Cancelled {slot['appt_id']} to reschedule; slot "
                     "offered to backups", self.day, contact)  # fmt: skip
            offered = refill.offer(self.conn, self.office, self.s, self.sched, self.policy, self.patients, slot,
                                   self.day)  # fmt: skip
            self.counts["refill_offers"] = self.counts.get("refill_offers", 0) + len(offered)
            same_column = {p["id"] for p in self.sched.cal.columns[slot["column"]]}
            visit = {
                "code": slot["code"],
                "minutes": slot["minutes"],
                "column": slot["column"],
                "allowed": same_column,
                "not": (str(slot["date"]), str(slot["start"])[:5]),
            }  # never offer back the time they are leaving
            return self._offer_times(contact, patient, visit, "", "reschedule_times")
        if (
            what == "accept"
            and purpose in ("refill", "slot_offer", "recall", "treatment", "win_back", "new_return", "lab_ready")
            and self._booked_today(patient)
        ):
            self.conn.execute(text("UPDATE refill_offers SET status = 'expired' WHERE patient_id = :p "
                                   "AND status = 'offered'"), {"p": patient})  # fmt: skip
            return "already_booked", {}
        if what == "accept" and purpose in ("refill", "slot_offer"):
            if purpose == "refill":
                o = self.conn.execute(text("SELECT * FROM refill_offers WHERE offer_id = :i"),
                                      {"i": last["ref_id"]}).mappings().one()  # fmt: skip
                opt = {k: o[k] for k in ("date", "start", "minutes", "provider_id", "column", "code")}
                plan_id = o["plan_id"] or ""
                if o["status"] in ("won", "expired") or (o["status"] == "offered" and self._booked_today(patient)):
                    # they already took a time (this one, or another offer): never a second booking
                    self.conn.execute(text("UPDATE refill_offers SET status = 'expired' WHERE offer_id = :i "
                                           "AND status = 'offered'"), {"i": o["offer_id"]})  # fmt: skip
                    return "already_booked", {}
                key, fields = ("", {}) if o["status"] != "offered" else self._book(contact, patient, opt, "refill",
                                                                                   plan_id)  # fmt: skip
                if key:
                    self.conn.execute(text("UPDATE refill_offers SET status = 'won' WHERE offer_id = :i"),
                                      {"i": o["offer_id"]})  # fmt: skip
                    self.conn.execute(
                        text("UPDATE refill_offers SET status = 'taken' WHERE slot_key = :k AND offer_id <> :i "
                             "AND status = 'offered'"), {"k": o["slot_key"], "i": o["offer_id"]})  # fmt: skip
                    # their other open offers are withdrawn
                    self.conn.execute(text("UPDATE refill_offers SET status = 'expired' WHERE patient_id = :p "
                                           "AND status = 'offered'"), {"p": patient})  # fmt: skip
                    self._count("refilled")
                    if o.get("moves_appt"):
                        return "moved", self._move_up(contact, patient, o["moves_appt"], fields)
                    return key, fields
                self.conn.execute(text("UPDATE refill_offers SET status = 'taken' WHERE offer_id = :i"),
                                  {"i": o["offer_id"]})  # fmt: skip
                if o.get("moves_appt"):  # on the waitlist: they keep their visit and stay on the list
                    return "taken_waitlist", {}
                return self._offer_times(contact, patient, self.sched.visit(patient, o["code"] or ""), plan_id, "taken")
            row = (
                self.conn.execute(
                    text(
                        'SELECT date, start, minutes, provider_id, "column", code, plan_id FROM slot_plan WHERE id = :i'
                    ),
                    {"i": int(str(last["target_ref"]).removeprefix("slot"))},
                )
                .mappings()
                .first()
            )
            if row:
                key, fields = self._book(contact, patient, dict(row), "slot_offer", row["plan_id"] or "")
                if key:
                    return key, fields
            visit = self.sched.visit(patient, last["code"] or "")
            return self._offer_times(contact, patient, visit, (row or {}).get("plan_id") or "", "taken")
        if what == "accept" and purpose in ("recall", "treatment", "win_back", "new_return", "lab_ready"):
            plan_id = last["target_ref"] if purpose in ("treatment", "lab_ready") else ""
            return self._offer_times(contact, patient, self.sched.visit(patient, last["code"] or ""), plan_id,
                                     "offer_times")  # fmt: skip
        desk.add(self.conn, oid, self.s, "needs_reply", patient, f"Patient wrote: {body[:160]}", self.day, contact)
        return "holding", {}


def _next_visit(conn: Connection, patient: str, day: date) -> Row | None:
    """The patient's next visit, booked in the PMS or by text, not cancelled."""
    r = (
        conn.execute(
            text(
                """
                SELECT * FROM (
                    SELECT appt_id AS id, date, to_char(start, 'HH24:MI') AS start,
                           (extract(epoch FROM ("end" - start)) / 60)::int AS minutes, provider_id, "column",
                           coalesce(codes, '') AS code
                    FROM appointments WHERE patient_id = :p AND status = 'scheduled' AND date > :d
                    UNION ALL
                    SELECT booking_id, date, to_char(start, 'HH24:MI'), minutes, provider_id, "column",
                           coalesce(code, '')
                    FROM pending_bookings WHERE patient_id = :p AND kind = 'book' AND date > :d
                ) v
                WHERE id NOT IN (SELECT appt_id FROM pending_bookings WHERE kind = 'cancel' AND appt_id IS NOT NULL)
                ORDER BY date, start, id LIMIT 1
                """
            ),
            {"p": patient, "d": day},
        )
        .mappings()
        .first()
    )
    if not r:
        return None
    v = dict(r)
    codes = str(v["code"] or "").split()
    # the visit's main procedure: the cleaning on a hygiene visit (the exam alongside is the dentist's)
    main = [c for c in codes if c in ("D1110", "D1120", "D4910", "D4341", "D4342")]
    v["code"] = (main or codes or [""])[0]
    return v


def _json(v: Any) -> str:
    return json.dumps(v, default=str)
