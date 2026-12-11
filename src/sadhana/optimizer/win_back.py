"""Win-back: patients with no visit in 18 months or more, asked to come back in for a cleaning and checkup.

- Who: no visit in 18 months to 5 years, nothing booked. Patients the office marked as gone (archived: moved,
  transferred their records, asked not to be contacted; or deceased) are never on the list. Past five years the
  number and the relationship are usually gone
- Ranked by value if they come back: the margin they brought in a year while they were coming in (payments in the
  two years before their last visit, times the office's margin share), over the next three years, each year
  weighted by the chance a returning patient stays (lower than a regular's) and discounted 10% a year
- Outreach texts them from this list with its own holdout (lift group win_back), so the office sees what the
  campaign really brings back, apart from people who would have returned anyway. The message is a plain "come
  back in" for a cleaning and checkup; diagnosed work stays on the list for the desk and never goes in a message
- At most one win-back message per patient every six months; opt-outs, consent and caps as for any outreach
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import Connection, insert, text

from sadhana.benefits.rules import add_months
from sadhana.data.queries import office_fees
from sadhana.data.schema import win_back_list
from sadhana.models.value import margin_share

Row = dict[str, Any]
VISIT = ("D1110", "D0120")  # a cleaning and a periodic exam: the visit a returning patient comes back for


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "win_back.json").read_text())


@dataclass
class WinBack:
    today: date
    patients: pd.DataFrame = field(default_factory=pd.DataFrame)

    def summary(self) -> Row:
        p = self.patients
        return {
            "patients": len(p),
            "value_if_back": round(float(p["value_if_back"].sum()), 2) if len(p) else 0.0,
            "top_100_value": round(float(p["value_if_back"].head(100).sum()), 2) if len(p) else 0.0,
            "with_open_items": int((p["open_items"] > 0).sum()) if len(p) else 0,
        }


def _months(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + b.month - a.month - (b.day < a.day)


def build(conn: Connection, office: Row, today: date, configs_dir: Path) -> WinBack:
    cfg = load_settings(configs_dir)
    out = WinBack(today)
    if not cfg["enabled"]:
        return out
    gone = conn.execute(
        text(
            "SELECT patient_id, last_visit FROM patient_status WHERE status NOT IN ('archived', 'deceased') "
            "AND last_visit IS NOT NULL AND next_appointment IS NULL AND last_visit <= :late AND last_visit > :early "
            "ORDER BY patient_id"
        ),
        {"late": add_months(today, -cfg["min_months"]), "early": add_months(today, -cfg["max_months"])},
    ).all()
    if not gone:
        return out
    last = {p: d for p, d in gone}
    # booked by the agents since the last sync counts as booked
    booked = {
        r[0]
        for r in conn.execute(
            text("SELECT patient_id FROM pending_bookings WHERE kind = 'book' AND date > :d"), {"d": today}
        )
    }
    paid: dict[str, float] = {}
    for pid, _d, amount in conn.execute(
        text(
            "SELECT l.patient_id, l.date, coalesce(l.primary_paid, 0) + coalesce(l.secondary_paid, 0) + "
            "coalesce(l.patient_portion, 0) FROM ledger l JOIN patient_status s USING (patient_id) "
            "WHERE s.patient_id = ANY(:p) AND l.date > s.last_visit - 730 AND l.date <= s.last_visit"
        ),
        {"p": list(last)},
    ).all():
        paid[pid] = paid.get(pid, 0.0) + float(amount or 0)
    open_items = dict(
        conn.execute(
            text(
                "SELECT patient_id, count(*) FROM treatment_plan WHERE status IN ('proposed', 'accepted') "
                "AND patient_id = ANY(:p) GROUP BY 1"
            ),
            {"p": list(last)},
        ).all()
    )
    share = margin_share(conn, office)
    fees = office_fees(office, configs_dir)
    floor = cfg["cleanings_per_year_floor"] * sum(fees.get(c, 0.0) for c in VISIT) * share
    weight = sum(cfg["stay_if_back"] ** y * cfg["discount"] ** (y - 1) for y in range(1, cfg["years_if_back"] + 1))
    rows = []
    for pid, lv in last.items():
        if pid in booked:
            continue
        annual = max(paid.get(pid, 0.0) / 2 * share, floor)
        months = _months(lv, today)
        n_open = int(open_items.get(pid, 0))
        reason = f"no visit in {months} months; worth about ${annual:,.0f} a year while coming in"
        if n_open:
            reason += f"; {n_open} diagnosed item{'s' if n_open > 1 else ''} not done"
        rows.append(
            {
                "patient_id": pid,
                "last_visit": lv,
                "months_gone": months,
                "annual_value": round(annual, 2),
                "value_if_back": round(annual * weight, 2),
                "open_items": n_open,
                "reason": reason,
            }
        )
    df = pd.DataFrame(rows)
    if len(df):  # most valuable first; among equals, the more recently gone (more likely to come back)
        df = df.sort_values(["value_if_back", "months_gone", "patient_id"], ascending=[False, True, True])
    out.patients = df.reset_index(drop=True)
    return out


def save(conn: Connection, office_id: str, wb: WinBack) -> None:
    conn.execute(text("DELETE FROM win_back_list"))
    if len(wb.patients):
        conn.execute(insert(win_back_list), [{"office_id": office_id, **r} for r in wb.patients.to_dict("records")])
