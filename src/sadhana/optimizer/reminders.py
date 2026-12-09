"""Reminders by risk: more for visits likely to be missed, fewer for reliable patients.

Every booked visit in the plan's two weeks gets a tier from where its missed-visit score ranks among the office's
booked visits (a weak model bunches its scores near the average, so cut-offs relative to the average put almost
everyone in the middle; the ranking still separates them):

- Reliable (the lowest 30%): the office's own reminder only. No extra text: it would not change much, and it
  would use up the patient's weekly message cap that outreach could use
- Usual: one confirmation text two days before ("reply C to confirm or R to reschedule")
- Likely to miss (the top 10%, and at least a 5% chance): a confirmation text three days before, and if there is
  no reply by the day before, a front desk call

The day before, every texted visit with no reply is rescored (agents.reply_signal: no reply makes a miss more
likely, by a ratio measured on the office's own confirmations). A usual visit whose raised chance reaches the
likely-to-miss tier gets the desk call too.

Texts and calls land on send days only (moved earlier when the day falls on one the office does not send). The
confirmation is the same holdout-measured message as before; patients in the holdout group get no text and no call.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import Connection, insert, text

from sadhana.data.schema import reminder_plan

Row = dict[str, Any]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "reminders.json").read_text())


def _send_day(d: date, send_days: list[str]) -> date:
    while DAYS[d.weekday()] not in send_days:
        d -= timedelta(days=1)
    return d


def build(booked: pd.DataFrame, missed: dict[str, float], today: date, cfg: Row, send_days: list[str]) -> list[Row]:
    scored = sorted(missed[a] for a in booked["appt_id"] if a in missed)
    if not scored:
        return []
    # the office's own ranking: a weak model bunches its scores near the average, but still ranks people usefully
    low_cut = scored[int(len(scored) * cfg["reliable_share"])] if len(scored) > 1 else -1.0
    high_cut = max(cfg["high_floor"], scored[min(len(scored) - 1, int(len(scored) * (1 - cfg["high_share"])))])
    out = []
    for r in booked.sort_values(["date", "start", "appt_id"]).itertuples():
        p = missed.get(r.appt_id)
        if p is None:
            continue
        tier = "high" if p >= high_cut else ("reliable" if p < low_cut else "usual")
        text_on = call_on = None
        if tier != "reliable":
            text_on = max(_send_day(r.date - timedelta(days=cfg["text_days_before"][tier]), send_days),
                          today + timedelta(days=1))  # fmt: skip
            if text_on >= r.date:
                text_on = None  # too late to text ahead of the visit
        if text_on is not None:  # the day before: no reply raises the chance; a call if it reaches the top tier
            call_on = _send_day(r.date - timedelta(days=cfg["call_days_before"]), send_days)
            if call_on <= today or call_on <= text_on:
                call_on = None
        out.append({"appt_id": r.appt_id, "patient_id": r.patient_id, "date": r.date, "start": r.start,
                    "tier": tier, "p_missed": round(p, 4), "text_on": text_on, "call_on": call_on,
                    "call_cut": round(high_cut, 4)})  # fmt: skip
    return out


def save(conn: Connection, office_id: str, rows: list[Row]) -> None:
    conn.execute(text("DELETE FROM reminder_plan"))
    if rows:
        conn.execute(insert(reminder_plan), [{"office_id": office_id, **r} for r in rows])


def summary(rows: list[Row]) -> Row:
    tiers = {t: sum(r["tier"] == t for r in rows) for t in ("reliable", "usual", "high")}
    return {**tiers, "texts": sum(r["text_on"] is not None for r in rows),
            "day_before_checks": sum(r["call_on"] is not None for r in rows)}  # fmt: skip
