"""Emergency and new-patient holds: open time kept back for the calls that come in at short notice, released the day
before.

A patient with a toothache calls today and wants to be seen today or tomorrow; a new patient wants a first visit
this week. An office that has filled every hour with recall and treatment offers sends both elsewhere, and the new
patient rarely comes back. So, per weekday, the office's own history sets how much to keep back:

- Demand: visits of that kind booked at short notice (emergencies within a day, new patients within a week) on
  each open day of that weekday over the last 26 weeks
- Holds: a typical day's demand (the 60th percentile of those days), each as long as the typical such visit, in the
  column those visits use (emergencies with a doctor, new patients in hygiene), placed near the time they usually
  start, never more than half the day's open time in that column

Holds come out of the open time before anything else in the plan, so no offer goes there. Booking by text skips them
too. The day before, a hold is released: the desk can give it to anyone, and the huddle lists it as open.
"""

from __future__ import annotations

import json
import math
from datetime import date, time, timedelta
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np
from sqlalchemy import Connection, insert, text

from sadhana.data.schema import slot_holds
from sadhana.office_calendar import hhmm, to_min
from sadhana.optimizer.plan import Planner

Row = dict[str, Any]


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "holds.json").read_text())


def demand(conn: Connection, today: date, cfg: Row) -> dict[tuple[str, int], Row]:
    """Per (kind, weekday): holds a typical day needs, their length and column."""
    since = today - timedelta(weeks=cfg["weeks"])
    open_days = [
        d
        for (d,) in conn.execute(
            text("SELECT DISTINCT date FROM appointments WHERE status = 'completed' AND date >= :s AND date < :t"),
            {"s": since, "t": today},
        )
    ]
    out: dict[tuple[str, int], Row] = {}
    for kind, k in cfg["kinds"].items():
        rows = conn.execute(
            text(
                'SELECT date, "column", start, "end" FROM appointments WHERE kind = :k AND date >= :s AND date < :t '
                "AND date - booked_on <= :lead AND NOT (status = 'cancelled' AND status_on < date)"
            ),
            {"k": kind, "s": since, "t": today, "lead": k["lead_days"]},
        ).all()
        if not rows:
            continue
        per_day: dict[date, int] = {}
        for r in rows:
            per_day[r[0]] = per_day.get(r[0], 0) + 1
        columns = [r[1] for r in rows if r[1]]
        column = max(set(columns), key=columns.count) if columns else k["column"]
        lengths = [(r[3].hour * 60 + r[3].minute) - (r[2].hour * 60 + r[2].minute) for r in rows if r[2] and r[3]]
        minutes = max(k["minutes_floor"], int(median(lengths)) if lengths else k["minutes_floor"])
        minutes += -minutes % 10
        starts = [r[2].hour * 60 + r[2].minute for r in rows if r[2]]
        prefer = int(median(starts)) if starts else to_min(k["prefer"])
        for wd in range(7):
            counts = [per_day.get(d, 0) for d in open_days if d.weekday() == wd]
            if not counts:
                continue
            n = min(k["max_per_day"], math.floor(float(np.quantile(counts, cfg["quantile"])) + 0.5))
            if n > 0:
                out[(kind, wd)] = {"holds": n, "minutes": minutes, "column": column, "prefer": prefer}
    return out


def place(planner: Planner, blocks: list[Row], today: date, need: dict[tuple[str, int], Row], cfg: Row) -> list[Row]:
    """Holds in open time for each day the plan covers that is not yet released; each is taken out of `blocks`."""
    holds: list[Row] = []
    first = today + timedelta(days=cfg["release_days"] + 1)  # days before this are released already
    by_day: dict[tuple[date, str], list[Row]] = {}
    for b in blocks:
        by_day.setdefault((b["date"], b["column"]), []).append(b)
    for (kind, wd), n in sorted(need.items()):
        for d in sorted({b["date"] for b in blocks}):
            if d < first or d.weekday() != wd:
                continue
            col = by_day.get((d, n["column"]), [])
            budget = cfg["max_share_of_open"] * sum(b["minutes"] for b in col)
            used = 0
            for _ in range(n["holds"]):
                fits = [b for b in col if b["minutes"] >= n["minutes"]]
                if not fits or used + n["minutes"] > budget:
                    break
                # the stretch that can start nearest when these visits usually start
                b = min(fits, key=lambda b: (abs(_start_in(b, n) - n["prefer"]), b["provider_id"], b["start"]))
                start = _start_in(b, n)
                holds.append({"date": d, "provider_id": b["provider_id"], "column": n["column"], "start": start,
                              "minutes": n["minutes"], "kind": kind,
                              "release_on": d - timedelta(days=cfg["release_days"])})  # fmt: skip
                used += n["minutes"]
                _cut(col, b, start, n["minutes"] + planner.cal.turnover)
    # take the held time out of the open stretches everyone else sees
    blocks[:] = sorted((b for col in by_day.values() for b in col),
                       key=lambda b: (b["date"], b["column"], b["provider_id"], b["start"]))  # fmt: skip
    return holds


def _start_in(b: Row, n: Row) -> int:
    """Where in this stretch the hold goes: as near its usual start as fits, on a 10-minute mark."""
    latest = b["start"] + b["minutes"] - n["minutes"]
    start = max(b["start"], min(n["prefer"], latest))
    start -= start % 10
    return start if start >= b["start"] else start + 10


def _cut(col: list[Row], b: Row, start: int, minutes: int) -> None:
    col.remove(b)
    end = b["start"] + b["minutes"]
    if start - b["start"] >= 10:
        col.append({**b, "minutes": start - b["start"]})
    if end - (start + minutes) >= 10:
        col.append({**b, "start": start + minutes, "minutes": end - (start + minutes)})


def save(conn: Connection, office_id: str, holds: list[Row], today: date, cfg: Row) -> None:
    """Replace the holds for days not yet released; keep released ones (the huddle lists them) until their day
    is past."""
    first = today + timedelta(days=cfg["release_days"] + 1)
    conn.execute(text("DELETE FROM slot_holds WHERE date >= :f OR date < :t"), {"f": first, "t": today})
    if holds:
        conn.execute(
            insert(slot_holds),
            [{"office_id": office_id, **h, "start": time.fromisoformat(hhmm(h["start"]))} for h in holds],
        )


def unreleased(conn: Connection, today: date) -> list[Row]:
    """Holds still kept back today (released the day before their date)."""
    return [
        dict(r)
        for r in conn.execute(
            text(
                "SELECT date, provider_id, \"column\", to_char(start, 'HH24:MI') AS start, minutes, kind, release_on "
                "FROM slot_holds WHERE release_on > :t ORDER BY date, start"
            ),
            {"t": today},
        ).mappings()
    ]


def released_on(conn: Connection, day: date) -> list[Row]:
    """Holds on `day`, released the day before: open for the desk to give anyone."""
    return [
        dict(r)
        for r in conn.execute(
            text(
                "SELECT provider_id, \"column\", to_char(start, 'HH24:MI') AS start, minutes, kind FROM slot_holds "
                "WHERE date = :d ORDER BY start, provider_id"
            ),
            {"d": day},
        ).mappings()
    ]
