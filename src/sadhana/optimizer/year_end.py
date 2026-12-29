"""Benefits before they reset: each patient in the three months before their own plan year ends (most plans on
December 31, some on June 30 or September 30), so the push runs all year and never jams one month.

Three lists, rebuilt with each plan:
- Covered checkup: insured, active patients with benefits left who can still fit this plan year's cleaning in
  before it resets (fewer than two this plan year, the last one at least six months back by the plan's last day,
  nothing booked). Outreach contacts them first among overdue cleanings, with a line on the day their benefits reset.
  Preventive care only, so it is always appropriate
- Benefits-left notes for the dentist: booked visits in the next weeks for patients with benefits left and
  treatment a dentist already diagnosed but nobody booked. The note goes on the day's schedule for the dentist;
  the patient never gets a sales message, and only diagnosed work is listed
- Cosmetic for review: open cosmetic items for patients who gave marketing consent, paid out of pocket (insurance
  does not cover them), listed for the dentist to approve before anyone hears about them

Insurance-driven offers stay to diagnosed or preventive care. Codes appear only in notes for the dentist, never
in a message.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import Connection, insert, text

from sadhana.data.catalog import cosmetic_codes
from sadhana.data.queries import CURRENT_PLAN, current_plan, office_fees, resets_on
from sadhana.data.schema import year_end_checkups, year_end_cosmetic, year_end_notes

Row = dict[str, Any]


def load_settings(configs_dir: Path) -> Row:
    cfg = json.loads((configs_dir / "year_end.json").read_text())
    return {**cfg, "cosmetic_codes": sorted(cosmetic_codes(configs_dir))}  # the catalog's list, never a copy


def in_window(today: date, reset: date, cfg: Row) -> bool:
    """This patient's plan year ends within the window (the last covered day is the day before the reset)."""
    return (reset - today).days - 1 < cfg["window_days"]


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, min(d.day, 28))


@dataclass
class YearEnd:
    today: date
    active: bool
    checkups: pd.DataFrame = field(default_factory=pd.DataFrame)
    notes: pd.DataFrame = field(default_factory=pd.DataFrame)
    cosmetic: pd.DataFrame = field(default_factory=pd.DataFrame)

    def summary(self) -> Row:
        c, n = self.checkups, self.notes
        return {
            "active": self.active,
            "covered_checkups": len(c),
            "checkup_visit_value": round(float(c["visit_value"].sum()), 2) if len(c) else 0.0,
            "checkup_benefits_left": round(float(c["remaining"].sum()), 2) if len(c) else 0.0,
            "notes": len(n),
            "notes_open_value": round(float(n["open_value"].sum()), 2) if len(n) else 0.0,
            "notes_benefits_left": round(float(n["remaining"].sum()), 2) if len(n) else 0.0,
            "cosmetic_for_review": len(self.cosmetic),
        }


def _benefits_left(conn: Connection, today: date, cfg: Row) -> dict[str, tuple[float, date, date]]:
    """Patients whose current plan year ends within the window, with benefits left: (remaining, plan year start,
    reset day)."""
    out = {}
    for p, r, start, reset in conn.execute(
        text(
            "SELECT b.patient_id, b.remaining, b.starts_on, b.resets_on FROM benefits b "
            f"JOIN patient_status s USING (patient_id) WHERE {CURRENT_PLAN} AND b.rank = 'primary' "
            "AND b.remaining > 0 AND s.status = 'active' ORDER BY b.patient_id"
        ),
        current_plan(today),
    ).tuples():
        reset = resets_on(reset, today)
        if in_window(today, reset, cfg):
            out[p] = (float(r), start or date(reset.year - 1, reset.month, 1), reset)
    return out


def covered_checkups(conn: Connection, today: date, cfg: Row, visit_value: float = 0.0) -> pd.DataFrame:
    """Who can still use this year's cleaning before benefits reset."""
    cols = ["patient_id", "remaining", "cleanings_this_year", "last_cleaning", "due_from", "visit_value", "resets_on"]
    left = _benefits_left(conn, today, cfg)
    if not left:
        return pd.DataFrame(columns=cols)
    codes = cfg["cleaning_codes"]
    cleanings: dict[str, list[date]] = {}
    for pid, d in conn.execute(
        text("SELECT DISTINCT patient_id, date FROM procedures WHERE code = ANY(:c) AND date <= :t"),
        {"c": codes, "t": today},
    ).tuples():
        cleanings.setdefault(pid, []).append(d)
    status = {
        r[0]: r[1:]
        for r in conn.execute(text("SELECT patient_id, last_cleaning, next_cleaning FROM patient_status")).tuples()
    }
    rows = []
    for pid, (remaining, start, reset) in left.items():
        year_end = reset - timedelta(days=1)  # the plan's last covered day
        n = sum(1 for d in cleanings.get(pid, []) if d >= start)  # cleanings this plan year
        if n >= cfg["cleanings_per_year"]:
            continue
        last, nxt = status.get(pid, (None, None))
        if nxt is not None and today < nxt <= year_end:
            continue  # already booked before the reset
        due_from = _add_months(last, cfg["months_between_cleanings"]) if last else today
        if due_from > year_end:
            continue  # the plan would not pay for another cleaning this plan year
        rows.append({"patient_id": pid, "remaining": remaining, "cleanings_this_year": n, "last_cleaning": last,
                     "due_from": max(due_from, today), "visit_value": visit_value, "resets_on": reset})  # fmt: skip
    out = pd.DataFrame(rows, columns=cols)
    return out.sort_values(["remaining", "patient_id"], ascending=[False, True]).reset_index(drop=True)


def benefit_notes(conn: Connection, today: date, fees: dict[str, float], cfg: Row) -> pd.DataFrame:
    """Booked visits soon for patients with benefits left and diagnosed, unbooked work: a note for the dentist."""
    cols = ["appt_id", "date", "patient_id", "remaining", "open_items", "open_value", "codes", "note"]
    left = {p: (r, reset) for p, (r, _, reset) in _benefits_left(conn, today, cfg).items()}
    if not left:
        return pd.DataFrame(columns=cols)
    visits = conn.execute(
        text(
            "SELECT appt_id, date, patient_id FROM appointments WHERE status = 'scheduled' AND date >= :t "
            "AND date <= :e ORDER BY date, start, appt_id"
        ),
        {"t": today, "e": today + timedelta(days=cfg["note_days_ahead"])},
    ).tuples()
    cosmetic = set(cfg["cosmetic_codes"])
    open_items: dict[str, list[str]] = {}
    for pid, code in conn.execute(
        text(
            "SELECT patient_id, code FROM treatment_plan WHERE status IN ('proposed', 'accepted') "
            "AND priority IS DISTINCT FROM 'cosmetic' ORDER BY patient_id, diagnosed_on, plan_id"
        )
    ).tuples():
        if code not in cosmetic:  # insurance does not pay for cosmetic work
            open_items.setdefault(pid, []).append(code)
    rows, seen = [], set()
    for appt_id, d, pid in visits:
        items = open_items.get(pid)
        if pid not in left or not items or pid in seen or d >= left[pid][1]:
            continue  # a visit after the reset is on next year's benefits
        seen.add(pid)
        value = round(sum(fees.get(c, 0.0) for c in items), 2)
        plural = "s" if len(items) > 1 else ""
        remaining, reset = left[pid]
        last = (reset - timedelta(days=1)).strftime("%b %-d")
        note = (
            f"about ${remaining:,.0f} of insurance left this plan year, estimated (resets after {last}); "
            f"{len(items)} diagnosed item{plural} not booked ({', '.join(items[:4])}), about ${value:,.0f}"
        )
        rows.append(
            {"appt_id": appt_id, "date": d, "patient_id": pid, "remaining": remaining, "open_items": len(items),
             "open_value": value, "codes": " ".join(items), "note": note}
        )  # fmt: skip
    return pd.DataFrame(rows, columns=cols)


def cosmetic_for_review(conn: Connection, fees: dict[str, float], cfg: Row) -> pd.DataFrame:
    """Open cosmetic items for patients who said yes to marketing: out of pocket, for the dentist to approve."""
    cols = ["patient_id", "plan_id", "code", "fee", "note"]
    rows = conn.execute(
        text(
            "SELECT t.patient_id, t.plan_id, t.code FROM treatment_plan t JOIN patients p USING (patient_id) "
            "JOIN patient_status s USING (patient_id) WHERE t.status IN ('proposed', 'accepted') "
            "AND (t.code = ANY(:c) OR t.priority = 'cosmetic') AND p.marketing_consent AND s.status = 'active' "
            "ORDER BY t.patient_id, t.plan_id"
        ),
        {"c": cfg["cosmetic_codes"]},
    ).tuples()
    out = [
        {"patient_id": pid, "plan_id": plan_id, "code": code, "fee": fees.get(code, 0.0),
         "note": "paid out of pocket, not by insurance; needs the dentist's approval before anyone hears about it"}
        for pid, plan_id, code in rows
    ]  # fmt: skip
    return pd.DataFrame(out, columns=cols)


def build(conn: Connection, office: Row, today: date, configs_dir: Path) -> YearEnd:
    cfg = load_settings(configs_dir)
    fees = office_fees(office, configs_dir)  # all year: each patient enters in the months before their own reset
    visit = round(sum(fees.get(c, 0.0) for c in cfg["checkup_visit_codes"]), 2)  # cleaning + exam, at office fees
    return YearEnd(today, True, covered_checkups(conn, today, cfg, visit), benefit_notes(conn, today, fees, cfg),
                   cosmetic_for_review(conn, fees, cfg))  # fmt: skip


def save(conn: Connection, office_id: str, ye: YearEnd) -> None:
    for table, df in ((year_end_checkups, ye.checkups), (year_end_notes, ye.notes), (year_end_cosmetic, ye.cosmetic)):
        conn.execute(text(f"DELETE FROM {table.name}"))
        if len(df):
            rows = [{"office_id": office_id, **{k: (None if pd.isna(v) else v) for k, v in r.items()}}
                    for r in df.to_dict("records")]  # fmt: skip
            conn.execute(insert(table), rows)
