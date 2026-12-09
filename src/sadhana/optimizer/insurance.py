"""Insurance-aware booking: the first day insurance pays for a visit, when booking sooner would cost the patient.

Two cases, both from the benefits engine:
- Cleanings: the plan's frequency limit (2 per 12 months, 4 for perio maintenance). A patient whose plan covers the
  next cleaning only from a later date is not offered a time before it, by the plan, a refill or a text booking
- Splitting work across benefit years: in the last months of the year, non-urgent diagnosed work that would run past
  this year's annual max waits for January, when next year's max covers it, if that saves the patient at least
  $50. Urgent work is never moved; work this year's max still covers is booked as usual

Each window is a row in `booking_windows`, rebuilt with the nightly plan. The planner, the refill agent, the waitlist
and the reply agent all check it, so nothing is offered or booked before the day the patient's plan pays.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, insert, text

from sadhana.benefits.engine import BenefitsEngine
from sadhana.benefits.rules import next_eligible, parse_freq
from sadhana.data.schema import booking_windows

Row = dict[str, Any]


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "insurance_booking.json").read_text())


def build(conn: Connection, office: Row, today: date, configs_dir: Path) -> list[Row]:
    cfg = load_settings(configs_dir)
    if not cfg["enabled"]:
        return []
    eng = BenefitsEngine(office, configs_dir, today)
    people = conn.execute(
        text(
            "SELECT p.patient_id, p.payer, p.birth_date, coalesce(pe.maintenance, false) AS maint FROM patients p "
            "JOIN patient_status s USING (patient_id) LEFT JOIN perio pe USING (patient_id) "
            "WHERE s.status = 'active' ORDER BY p.patient_id"
        )
    ).mappings()
    benefits = eng._benefit_rows(conn)
    history: dict[tuple[str, str], list[date]] = {}
    for pid, code, d in conn.execute(
        text("SELECT patient_id, code, date FROM ledger WHERE primary_paid > 0 AND code = ANY(:c)"),
        {"c": cfg["cleaning_codes"]},
    ):
        history.setdefault((pid, code), []).append(d)
    items = eng._open_items(conn) if today.month in cfg["phase_months"] else {}
    january = date(today.year + 1, 1, 1)
    out: list[Row] = []
    for p in people:
        pid = p["patient_id"]
        primary = eng.plan(p["payer"], benefits.get((pid, "primary")))
        if primary is None:
            continue  # cash and Medicaid: no annual max or frequency window to wait for here
        age = (today - p["birth_date"]).days / 365.25 if p["birth_date"] else 30
        code = "D4910" if p["maint"] else ("D1120" if age < 14 else "D1110")
        rule = parse_freq(eng.catalog[code].get("freq_limit", ""))
        when = next_eligible(rule, history.get((pid, code), []), today)
        if when is not None and when > today:
            out.append({"patient_id": pid, "plan_id": "", "code": code, "not_before": when, "reason": "frequency",
                        "patient_saves": eng.fee(code)})  # fmt: skip
        if pid in items:
            ph = eng.phase(p["payer"], items[pid], primary)
            if ph["patient_saves"] >= cfg["min_savings"]:
                for e in ph["move_to_january"]:
                    if e["plan_id"]:
                        out.append({"patient_id": pid, "plan_id": e["plan_id"], "code": e["code"],
                                    "not_before": january, "reason": "new_year",
                                    "patient_saves": ph["patient_saves"]})  # fmt: skip
    return out


def save(conn: Connection, office_id: str, rows: list[Row]) -> None:
    conn.execute(text("DELETE FROM booking_windows"))
    if rows:
        conn.execute(insert(booking_windows), [{"office_id": office_id, **r} for r in rows])


def load(conn: Connection) -> list[Row]:
    return [dict(r) for r in conn.execute(text("SELECT patient_id, plan_id, code, not_before FROM booking_windows"))
            .mappings()]  # fmt: skip
