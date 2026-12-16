"""Year-end insurance push (October to December): benefits that reset December 31 and would otherwise go unused.

Three lists, rebuilt with each plan:
- Covered checkup: insured, active patients with benefits left who can still fit this year's cleaning in before
  Dec 31 (fewer than two this year, the last one at least six months back by Dec 31, nothing booked). Outreach
  contacts them first among overdue cleanings, with a line that this year's benefits reset Dec 31. Preventive care
  only, so it is always appropriate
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
from sadhana.data.queries import office_fees
from sadhana.data.schema import year_end_checkups, year_end_cosmetic, year_end_notes

Row = dict[str, Any]


def load_settings(configs_dir: Path) -> Row:
    cfg = json.loads((configs_dir / "year_end.json").read_text())
    return {**cfg, "cosmetic_codes": sorted(cosmetic_codes(configs_dir))}  # the catalog's list, never a copy


def in_window(today: date, cfg: Row) -> bool:
    return today.month in cfg["months"]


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


def _benefits_left(conn: Connection, year: int) -> dict[str, float]:
    return {
        p: float(r)
        for p, r in conn.execute(
            text(
                "SELECT b.patient_id, b.remaining FROM benefits b JOIN patient_status s USING (patient_id) "
                "WHERE b.year = :y AND b.rank = 'primary' AND b.remaining > 0 AND s.status = 'active' "
                "ORDER BY b.patient_id"
            ),
            {"y": year},
        ).tuples()
    }


def covered_checkups(conn: Connection, today: date, cfg: Row, visit_value: float = 0.0) -> pd.DataFrame:
    """Who can still use this year's cleaning before benefits reset."""
    cols = ["patient_id", "remaining", "cleanings_this_year", "last_cleaning", "due_from", "visit_value"]
    left = _benefits_left(conn, today.year)
    if not left:
        return pd.DataFrame(columns=cols)
    year_end = date(today.year, 12, 31)
    codes = cfg["cleaning_codes"]
    done = dict(
        conn.execute(
            text(
                "SELECT patient_id, count(DISTINCT date) FROM procedures WHERE code = ANY(:c) "
                "AND date >= :y0 AND date <= :t GROUP BY patient_id"
            ),
            {"c": codes, "y0": date(today.year, 1, 1), "t": today},
        )
        .tuples()
        .all()  # dict() on a result would treat it as a mapping (it has .keys()); take the rows first
    )
    status = {
        r[0]: r[1:]
        for r in conn.execute(text("SELECT patient_id, last_cleaning, next_cleaning FROM patient_status")).tuples()
    }
    rows = []
    for pid, remaining in left.items():
        n = int(done.get(pid, 0))
        if n >= cfg["cleanings_per_year"]:
            continue
        last, nxt = status.get(pid, (None, None))
        if nxt is not None and today < nxt <= year_end:
            continue  # already booked before the reset
        due_from = _add_months(last, cfg["months_between_cleanings"]) if last else today
        if due_from > year_end:
            continue  # the plan would not pay for another cleaning this year
        rows.append({"patient_id": pid, "remaining": remaining, "cleanings_this_year": n, "last_cleaning": last,
                     "due_from": max(due_from, today), "visit_value": visit_value})  # fmt: skip
    out = pd.DataFrame(rows, columns=cols)
    return out.sort_values(["remaining", "patient_id"], ascending=[False, True]).reset_index(drop=True)


def benefit_notes(conn: Connection, today: date, fees: dict[str, float], cfg: Row) -> pd.DataFrame:
    """Booked visits soon for patients with benefits left and diagnosed, unbooked work: a note for the dentist."""
    cols = ["appt_id", "date", "patient_id", "remaining", "open_items", "open_value", "codes", "note"]
    left = _benefits_left(conn, today.year)
    if not left:
        return pd.DataFrame(columns=cols)
    visits = conn.execute(
        text(
            "SELECT appt_id, date, patient_id FROM appointments WHERE status = 'scheduled' AND date >= :t "
            "AND date <= :e ORDER BY date, start, appt_id"
        ),
        {"t": today, "e": min(today + timedelta(days=cfg["note_days_ahead"]), date(today.year, 12, 31))},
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
        if pid not in left or not items or pid in seen:
            continue
        seen.add(pid)
        value = round(sum(fees.get(c, 0.0) for c in items), 2)
        plural = "s" if len(items) > 1 else ""
        note = (
            f"${left[pid]:,.0f} of insurance left this year (resets Dec 31); {len(items)} diagnosed item{plural} "
            f"not booked ({', '.join(items[:4])}), about ${value:,.0f}"
        )
        rows.append(
            {"appt_id": appt_id, "date": d, "patient_id": pid, "remaining": left[pid], "open_items": len(items),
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
    if not in_window(today, cfg):
        return YearEnd(today, False)
    fees = office_fees(office, configs_dir)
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
