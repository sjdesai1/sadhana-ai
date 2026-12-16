"""Real-time refill: when a visit is cancelled, offer the slot right away to the best few backups at once; the
first yes gets it, everyone after hears it was taken and gets other times.

Patients on the waitlist (they replied WAIT for an earlier time) hear first: if the freed slot is earlier than
their visit, fits it and the provider can do it, they are offered to move up. A yes moves them and frees their later
time, which is offered in turn.

Backups are the planner's candidates (overdue cleanings, open diagnosed treatment), valued for this exact slot the
same way the slot plan values them: chance they book x chance they show x margin with this provider.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from typing import Any

from sqlalchemy import Connection, insert, text

from sadhana.agents.outreach import friendly
from sadhana.agents.scheduling import Scheduler, _hhmm
from sadhana.data.catalog import is_cosmetic
from sadhana.data.schema import messages, refill_offers
from sadhana.messaging.policy import Policy
from sadhana.messaging.templates import render
from sadhana.office_calendar import to_min

Row = dict[str, Any]


def offer(
    conn: Connection, office: Row, settings: Row, sched: Scheduler, policy: Policy, patients: dict[str, Row],
    slot: Row, day: date,
) -> list[str]:  # fmt: skip
    """Offer a freed slot to the best backups the rules allow; returns who was offered it."""
    cfg = settings["refill"]
    slot_date = slot["date"]
    if slot_date < day + timedelta(days=cfg["min_lead_days"]):
        return []
    block = {"date": slot_date, "provider_id": slot["provider_id"], "column": slot["column"],
             "start": to_min(_hhmm(slot["start"])), "minutes": slot["minutes"]}  # fmt: skip
    ranked = sorted(
        (
            (sched.planner._value(block, c)[0], c)
            for c in sched.candidates()
            if c["patient_id"] != slot.get("patient_id")
        ),
        key=lambda x: -x[0],
    )
    key = f"{slot['provider_id']}-{slot_date}-{_hhmm(slot['start'])}"
    offered: list[str] = []
    # anyone already offered this slot (it can open again after a move-up or a second cancellation) is not asked twice
    asked = {r[0] for r in conn.execute(text("SELECT patient_id FROM refill_offers WHERE slot_key = :k"), {"k": key})}
    name = office.get("name", "your dental office")
    wait = settings.get("waitlist", {})
    waiting = conn.execute(
        text(
            "SELECT patient_id, contact_id, appt_id, code, minutes FROM waitlist WHERE status = 'waiting' "
            'AND "column" = :col AND appt_date >= :d ORDER BY joined_on, patient_id'
        ),
        {"col": slot["column"], "d": slot_date + timedelta(days=wait.get("min_days_earlier", 2))},
    ).all()
    for pid, _, appt_id, code, minutes in waiting:
        if len(offered) >= cfg["offers_at_once"]:
            break
        if pid == slot.get("patient_id") or pid in asked or (minutes or 0) > slot["minutes"]:
            continue
        if code and slot["provider_id"] not in sched.planner.eligible.get(code, {slot["provider_id"]}):
            continue  # scope of practice
        if not sched.planner.allowed(pid, "", slot_date, code or ""):
            continue  # moving earlier would land before the day insurance pays
        contact, d = policy.decide(pid, "slot_offer", day, code or "")
        if d.status != "messaged":
            continue
        policy.remember(contact, day)
        offer_id = f"o-{key}-{pid}"
        conn.execute(
            insert(refill_offers).values(
                office_id=office["office_id"], offer_id=offer_id, slot_key=key, patient_id=pid, contact_id=contact,
                date=slot_date, start=time.fromisoformat(_hhmm(slot["start"])), minutes=minutes or slot["minutes"],
                provider_id=slot["provider_id"], column=slot["column"], code=code, plan_id=None, offered_on=day,
                status="offered", moves_appt=appt_id,
            )
        )  # fmt: skip
        lang = patients[contact].get("language")
        day_s, time_s = friendly(slot_date, _hhmm(slot["start"]), lang)
        conn.execute(
            insert(messages).values(
                office_id=office["office_id"], message_id=f"m-{offer_id}", kind="refill", ref_id=offer_id,
                patient_id=pid, contact_id=contact, channel=d.channel, language=lang,
                body=render("refill_earlier", lang, d.channel, office=name, day=day_s, time=time_s,
                            unsubscribe=f"https://example.invalid/u/{contact}"),
                sent_on=day, sent_at=time.fromisoformat(settings["send_at"]), status="sent",
            )
        )  # fmt: skip
        offered.append(pid)
    for value, c in ranked:
        if value <= 0 or len(offered) >= cfg["offers_at_once"]:
            break
        if c["patient_id"] in offered or c["patient_id"] in asked:
            continue
        cosmetic = is_cosmetic(c["code"], c.get("priority"))
        contact, d = policy.decide(c["patient_id"], "slot_offer", day, c["code"], cosmetic)
        if d.status != "messaged" or cosmetic:
            continue
        policy.remember(contact, day)
        offer_id = f"o-{key}-{c['patient_id']}"  # one offer per patient per slot
        length = sched.cal.duration(slot["provider_id"], c["minutes"])
        conn.execute(
            insert(refill_offers).values(
                office_id=office["office_id"], offer_id=offer_id, slot_key=key, patient_id=c["patient_id"],
                contact_id=contact, date=slot_date, start=time.fromisoformat(_hhmm(slot["start"])), minutes=length,
                provider_id=slot["provider_id"], column=slot["column"], code=c["code"], plan_id=c["plan_id"] or None,
                offered_on=day, status="offered",
            )
        )  # fmt: skip
        lang = patients[contact].get("language")
        day_s, time_s = friendly(slot_date, _hhmm(slot["start"]), lang)
        conn.execute(
            insert(messages).values(
                office_id=office["office_id"], message_id=f"m-{offer_id}", kind="refill", ref_id=offer_id,
                patient_id=c["patient_id"], contact_id=contact, channel=d.channel, language=lang,
                body=render("refill", lang, d.channel, office=office.get("name", "your dental office"), day=day_s,
                            time=time_s, unsubscribe=f"https://example.invalid/u/{contact}"),
                sent_on=day, sent_at=time.fromisoformat(settings["send_at"]), status="sent",
            )
        )  # fmt: skip
        offered.append(c["patient_id"])
    return offered
