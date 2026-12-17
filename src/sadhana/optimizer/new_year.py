"""New plan year restart: patients who used up last plan year's insurance, or put off diagnosed work, when their
own new plan year starts (most on January 1, some on July 1 or October 1).

Two groups, both with work a dentist already diagnosed (never cosmetic):
- Maxed out: last year's plan maximum used up (or nearly), with diagnosed work still open
- Put off: declined diagnosed work in the last six months while insured (often waiting for new benefits)

Each patient is listed from a month before their reset (so the desk can pre-book) to two months after. From the
reset on, outreach follows up with them first among treatment, with one line: "Your insurance benefits for the new
plan year have started." It never promises what the new plan pays.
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
from sadhana.data.schema import new_year_restart

Row = dict[str, Any]
COLS = ["patient_id", "reason", "used_last_year", "plan_id", "code", "open_items", "open_value", "resets_on"]


def load_settings(configs_dir: Path) -> Row:
    cfg = json.loads((configs_dir / "new_year.json").read_text())
    return {**cfg, "cosmetic_codes": sorted(cosmetic_codes(configs_dir))}  # the catalog's list, never a copy


@dataclass
class NewYear:
    today: date
    active: bool
    outreach: bool = False  # someone on the list is past their reset: outreach contacts them
    rows: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=COLS))

    def summary(self) -> Row:
        r = self.rows
        return {
            "active": self.active,
            "outreach": self.outreach,
            "maxed_out": int(r["reason"].eq("maxed out").sum()) if len(r) else 0,
            "put_off": int(r["reason"].eq("put off").sum()) if len(r) else 0,
            "open_value": round(float(r["open_value"].sum()), 2) if len(r) else 0.0,
        }


def restart_list(conn: Connection, today: date, fees: dict[str, float], cfg: Row) -> pd.DataFrame:
    # the plan year that ends (or ended) around today: its reset a month ahead to two months back. A row without
    # dates is a calendar-year plan, which resets January 1
    lo, hi = today - timedelta(days=cfg["list_days_after"]), today + timedelta(days=cfg["list_days_before"])
    plans = {}
    for pid, mx, used, rem, year, reset in conn.execute(
        text(
            "SELECT b.patient_id, b.annual_max, b.used, b.remaining, b.year, b.resets_on FROM benefits b "
            "JOIN patient_status s USING (patient_id) WHERE b.rank = 'primary' AND s.status = 'active' "
            "ORDER BY b.patient_id, b.year"
        )
    ):
        reset = reset or date(year + 1, 1, 1)
        if lo <= reset <= hi:
            plans[pid] = (float(mx or 0), float(used or 0), float(rem or 0), reset)
    if not plans:
        return pd.DataFrame(columns=COLS)
    cosmetic = set(cfg["cosmetic_codes"])
    items = pd.DataFrame(
        conn.execute(
            text(
                "SELECT patient_id, plan_id, code, status, status_on FROM treatment_plan "
                "WHERE status IN ('proposed', 'accepted', 'declined') AND priority IS DISTINCT FROM 'cosmetic' "
                "ORDER BY patient_id, plan_id"
            )
        ).all(),
        columns=["patient_id", "plan_id", "code", "status", "status_on"],
    )
    if items.empty:
        return pd.DataFrame(columns=COLS)
    items = items[~items["code"].isin(cosmetic) & items["patient_id"].isin(plans)]
    items = items.assign(fee=items["code"].map(fees).fillna(0.0))
    since = today - timedelta(days=cfg["put_off_days"])
    rows = []
    for pid, g in items.groupby("patient_id", sort=True):
        mx, used, rem, reset = plans[pid]
        open_ = g[g["status"].isin(("proposed", "accepted"))]
        maxed = mx > 0 and rem <= max(cfg["maxed_dollars"], cfg["maxed_share"] * mx)
        put_off = g[g["status"].eq("declined") & g["status_on"].notna()]
        put_off = put_off[put_off["status_on"].map(lambda d: d is not None and since <= d <= today)]
        if maxed and len(open_):
            reason, pick = "maxed out", open_
        elif len(put_off):
            reason, pick = "put off", put_off
        else:
            continue
        top = pick.sort_values(["fee", "plan_id"], ascending=[False, True]).iloc[0]
        rows.append(
            {"patient_id": pid, "reason": reason, "used_last_year": round(used, 2), "plan_id": top["plan_id"],
             "code": top["code"], "open_items": len(pick), "open_value": round(float(pick["fee"].sum()), 2),
             "resets_on": reset}
        )  # fmt: skip
    out = pd.DataFrame(rows, columns=COLS)
    return out.sort_values(["open_value", "patient_id"], ascending=[False, True]).reset_index(drop=True)


def build(conn: Connection, office: Row, today: date, configs_dir: Path) -> NewYear:
    cfg = load_settings(configs_dir)
    rows = restart_list(conn, today, office_fees(office, configs_dir), cfg)
    started = bool(len(rows)) and bool((rows["resets_on"] <= today).any())
    return NewYear(today, bool(len(rows)), started, rows)


def save(conn: Connection, office_id: str, ny: NewYear) -> None:
    conn.execute(text("DELETE FROM new_year_restart"))
    if len(ny.rows):
        conn.execute(insert(new_year_restart), [{"office_id": office_id, **r} for r in ny.rows.to_dict("records")])
