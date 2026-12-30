"""The owner's section of the monthly report: facts for the decisions only the owner makes.

- Payer mix: what each plan brings in per chair hour, against the office's average (which plans to take, which to
  renegotiate). A low-paying plan can still bring patients the office wants: these are facts, not a verdict
- Work referred out: what the office sent elsewhere in the last year, its value, and what keeping it would take
  (a certification, a senior dentist, a specialist, equipment)
- Hygiene hours: how full the hygiene schedule ran, how far out the first opening is, and the overdue patients with
  nothing booked: when adding hours pays, and what an hour brings after the hygienist's pay
- Schedule template: weekdays that run full next to weekdays that run empty, by column
- New patients by source: how many, how many came back, and what they spent in their first year

All from the office's own records (configs/owner.json).
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from sadhana.data.queries import NEW_PATIENTS, office_fees
from sadhana.economics.engine import can_perform, inputs_for
from sadhana.office_calendar import Calendar, holidays

Row = dict[str, Any]
COLLECTED = "coalesce(primary_paid, 0) + coalesce(secondary_paid, 0) + coalesce(patient_portion, 0)"
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
COLUMNS = {"hygiene": "hygiene", "doctor": "dentist", "specialist": "specialist"}


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "owner.json").read_text())


def _cash(payer: str | None) -> str:
    return payer if payer and payer.lower() not in ("cash", "self pay", "self-pay", "uninsured") else "Cash"


def payer_mix(conn: Connection, today: date, cfg: Row) -> Row:
    """Each plan's collections per chair hour, last year. A visit's chair time goes to the plan that billed most of
    it; collections are what the plan and the patient paid (fee less write-off, as collected)."""
    start = today - timedelta(days=cfg["window_days"])
    hours = dict(
        conn.execute(
            text(
                'SELECT appt_id, extract(epoch FROM ("end" - start)) / 3600 FROM appointments '
                "WHERE status = 'completed' AND date > :s AND date <= :t"
            ),
            {"s": start, "t": today},
        ).all()
    )
    per: dict[str, Row] = {}
    main: dict[str, tuple[float, str]] = {}  # appt -> (fee, plan) of the plan that billed most of it
    for appt, pid, payer, fee, coll, wo in conn.execute(
        text(
            f"SELECT appt_id, patient_id, payer, sum(fee), sum({COLLECTED}), sum(coalesce(write_off, 0)) "
            "FROM ledger WHERE date > :s AND date <= :t AND appt_id IS NOT NULL GROUP BY 1, 2, 3"
        ),
        {"s": start, "t": today},
    ):
        plan = _cash(payer)
        p = per.setdefault(plan, {"payer": plan, "patients": set(), "visits": set(), "production": 0.0,
                                  "collected": 0.0, "write_off": 0.0, "chair_hours": 0.0})  # fmt: skip
        p["patients"].add(pid)
        p["visits"].add(appt)
        p["production"] += float(fee or 0)
        p["collected"] += float(coll or 0)
        p["write_off"] += float(wo or 0)
        if float(fee or 0) > main.get(appt, (-1.0, ""))[0]:
            main[appt] = (float(fee or 0), plan)
    for appt, (_, plan) in main.items():
        per[plan]["chair_hours"] += float(hours.get(appt) or 0)
    total_hours = sum(p["chair_hours"] for p in per.values())
    total_coll = sum(p["collected"] for p in per.values())
    if not total_hours:
        return {}
    average = total_coll / total_hours
    low_cut = cfg["payer_mix"]["low_vs_average"] * average
    rows = []
    for p in per.values():
        h = p["chair_hours"]
        rate = p["collected"] / h if h else None
        share = h / total_hours
        rows.append({
            "payer": p["payer"], "patients": len(p["patients"]), "visits": len(p["visits"]),
            "production": round(p["production"], 2), "collected": round(p["collected"], 2),
            "write_off_rate": round(p["write_off"] / p["production"], 4) if p["production"] else None,
            "chair_hours": round(h, 1), "chair_share": round(share, 4),
            "per_chair_hour": round(rate, 2) if rate is not None else None,
            "low": rate is not None and rate < low_cut and share >= cfg["payer_mix"]["min_share"],
            # what the same hours bring at the office's average, if other work filled them
            "gap_at_average": round((average - rate) * h, 2) if rate is not None and rate < average else 0.0,
        })  # fmt: skip
    rows.sort(key=lambda r: (-r["chair_hours"], r["payer"]))
    return {"per_chair_hour": round(average, 2), "payers": rows, "low": [r for r in rows if r["low"]]}


def referred_out(conn: Connection, office: Row, today: date, configs_dir: Path, cfg: Row) -> Row:
    """Work the office sent elsewhere in the last year, by kind, with its value (the office's fee, and what is left
    after lab and materials) and what keeping it would take. Items referred together (the same patient, tooth and
    day: an implant and its crown) go with the item no one on staff can do; only when someone could do all of them
    was it referred by choice."""
    inputs = inputs_for(office, configs_dir)
    catalog = {r["code"]: r for r in inputs.catalog}
    fees = office_fees(office, configs_dir)
    staff = [
        s for s in office.get("staff", []) if s.get("role") in ("owner_dentist", "associate_dentist", "specialist")
    ]
    groups: dict[tuple[str, str, date], list[str]] = {}
    for pid, tooth, on, code in conn.execute(
        text(
            "SELECT patient_id, coalesce(tooth, ''), status_on, code FROM treatment_plan WHERE status = 'referred' "
            "AND status_on > :s AND status_on <= :t ORDER BY plan_id"
        ),
        {"s": today - timedelta(days=cfg["window_days"]), "t": today},
    ):
        if code in catalog:
            groups.setdefault((pid, tooth, on), []).append(code)
    kinds: dict[str, Row] = {}
    for codes in groups.values():
        need = None  # what the group needs: the first item no one on staff can do
        for code in codes:
            reasons = [can_perform(s, catalog[code], office) for s in staff]
            if not any(ok for ok, _ in reasons):
                need = _what_it_takes(sorted({r for ok, r in reasons if not ok}), catalog[code], office)
                break
        for code in codes:
            proc = catalog[code]
            fee = fees.get(code, 0.0)
            k = kinds.setdefault(proc["category"], {"kind": proc["category"], "items": 0, "fees": 0.0, "net": 0.0,
                                                    "needs": {}, "by_choice": 0})  # fmt: skip
            k["items"] += 1
            k["fees"] += fee
            k["net"] += fee - float(proc.get("lab_cost") or 0) - float(proc.get("materials_cost") or 0)
            if need is None:
                k["by_choice"] += 1
            else:
                k["needs"][need] = k["needs"].get(need, 0) + 1
    rows = []
    for k in kinds.values():
        need = max(k["needs"].items(), key=lambda kv: (kv[1], kv[0]))[0] if k["needs"] else None
        rows.append({"kind": k["kind"], "items": k["items"], "fees": round(k["fees"], 2), "net": round(k["net"], 2),
                     "would_take": need, "by_choice": k["by_choice"]})  # fmt: skip
    rows.sort(key=lambda r: (-r["fees"], r["kind"]))
    return {"items": sum(r["items"] for r in rows), "fees": round(sum(r["fees"] for r in rows), 2), "kinds": rows}


def _what_it_takes(reasons: list[str], proc: Row, office: Row) -> str:
    """Everything missing, in plain words: a specialist, a certification, a senior dentist, equipment."""
    text_ = " ".join(reasons)
    if proc.get("specialty"):  # a specialist's own work (a staff specialist outside their scope says nothing here)
        return f"a {proc['specialty']} specialist"
    parts = []
    if "missing cert" in text_:
        parts.append(f"a dentist trained in {proc.get('required_cert', '').replace('_', ' ')}")
    elif "senior" in text_:
        parts.append("a senior dentist")
    # equipment is checked on its own: a missing certification is the first reason given and hides it
    if proc.get("equipment") and proc["equipment"] not in office.get("equipment", []):
        gear = proc.get("equipment", "").replace("_", " ")
        parts.append(f"a {gear.upper() if len(gear) <= 4 else gear}")  # a CBCT scanner reads as CBCT
    return " and ".join(parts) or "a provider with this skill"


def hygiene_hours(conn: Connection, office: Row, today: date, cfg: Row) -> Row:
    """How full hygiene ran, how far out the first open hour is, and overdue patients with nothing booked: when to
    add hours, how many, and what an hour brings after the hygienist's pay."""
    h = cfg["hygiene"]
    cal = Calendar(office, holidays(range(today.year - 1, today.year + 2)))
    start = today - timedelta(days=h["window_days"])
    cap = sum(cal.capacity(start + timedelta(days=i), "hygiene") for i in range(1, h["window_days"] + 1)) / 60
    booked, coll = conn.execute(
        text(
            'SELECT coalesce(sum(extract(epoch FROM (a."end" - a.start)) / 3600) FILTER (WHERE a.status IN '
            "('completed', 'no_show', 'late_cancel')), 0), (SELECT coalesce(sum("
            + COLLECTED
            + "), 0) FROM ledger l JOIN appointments b ON b.appt_id = l.appt_id WHERE b.\"column\" = 'hygiene' "
            "AND b.status = 'completed' AND b.date > :s AND b.date <= :t) FROM appointments a "
            "WHERE a.\"column\" = 'hygiene' AND a.date > :s AND a.date <= :t"
        ),
        {"s": start, "t": today},
    ).one()
    done = conn.execute(
        text(
            'SELECT coalesce(sum(extract(epoch FROM ("end" - start)) / 3600), 0) FROM appointments '
            "WHERE \"column\" = 'hygiene' AND status = 'completed' AND date > :s AND date <= :t"
        ),
        {"s": start, "t": today},
    ).scalar()
    if not cap:
        return {}
    full = float(booked) / cap
    # the first day ahead with an open hygiene hour
    ahead = {
        d: float(x)
        for d, x in conn.execute(
            text(
                'SELECT date, sum(extract(epoch FROM ("end" - start)) / 3600) FROM appointments '
                "WHERE \"column\" = 'hygiene' AND status = 'scheduled' AND date > :t AND date <= :e GROUP BY 1"
            ),
            {"t": today, "e": today + timedelta(days=120)},
        )
    }
    wait = None
    for i in range(1, 121):
        d = today + timedelta(days=i)
        if cal.capacity(d, "hygiene") / 60 - ahead.get(d, 0.0) >= 1:
            wait = i
            break
    overdue = (
        conn.execute(
            text(
                "SELECT count(*) FROM patient_status WHERE status = 'active' AND next_cleaning IS NULL "
                "AND last_cleaning < :d"
            ),
            {"d": today - timedelta(days=h["overdue_after_days"])},
        ).scalar()
        or 0
    )
    rates = [float(s["comp"]["rate"]) for s in office.get("staff", [])
             if s.get("role") == "hygienist" and (s.get("comp") or {}).get("type") == "hourly"]  # fmt: skip
    pay = sum(rates) / len(rates) if rates else 0.0
    per_hour = float(coll) / float(done) if done else 0.0
    backlog = overdue * h["visit_hours"] * h["book_share"]  # the overdue patients likely to book when asked
    extra = min(h["max_extra_hours_week"], backlog / h["spread_weeks"]) if backlog else 0.0
    add = (full >= h["full"] or (wait is not None and wait >= h["wait_days"])) and extra >= 1
    return {
        "chair_use": round(full, 3), "first_open_in_days": wait, "overdue_unbooked": int(overdue),
        "collected_per_hour": round(per_hour, 2), "hygienist_pay_per_hour": round(pay, 2),
        "net_per_hour": round(per_hour - pay, 2), "add_hours": add,
        "extra_hours_week": round(extra) if add else 0,
        "extra_net_year": round((per_hour - pay) * round(extra) * 48, 2) if add else 0.0,
        "full_at": h["full"], "wait_at": h["wait_days"],
    }  # fmt: skip


def template(conn: Connection, office: Row, today: date, cfg: Row) -> Row:
    """How full each column ran by weekday, last 90 days, and where hours could move from an empty day to a full
    one."""
    t = cfg["template"]
    cal = Calendar(office, holidays(range(today.year - 1, today.year + 1)))
    start = today - timedelta(days=t["window_days"])
    cap: dict[tuple[str, str], float] = {}
    for i in range(1, t["window_days"] + 1):
        d = start + timedelta(days=i)
        for column in COLUMNS:
            minutes = cal.capacity(d, column)
            if minutes:
                key = (column, WEEKDAYS[d.weekday()])
                cap[key] = cap.get(key, 0.0) + minutes / 60
    booked: dict[tuple[str, str], float] = {}
    for column, d, hrs in conn.execute(
        text(
            'SELECT "column", date, sum(extract(epoch FROM ("end" - start)) / 3600) FROM appointments '
            "WHERE status IN ('completed', 'no_show', 'late_cancel') AND date > :s AND date <= :t GROUP BY 1, 2"
        ),
        {"s": start, "t": today},
    ):
        key = (column, WEEKDAYS[d.weekday()])
        booked[key] = booked.get(key, 0.0) + float(hrs)
    grid: dict[str, dict[str, float]] = {}
    for (column, day), c in cap.items():
        if c:
            grid.setdefault(column, {})[day] = round(min(booked.get((column, day), 0.0) / c, 1.5), 3)
    moves = []
    for column, days in grid.items():
        if len(days) < 2:
            continue
        hi = max(days.items(), key=lambda kv: (kv[1], kv[0]))
        lo = min(days.items(), key=lambda kv: (kv[1], kv[0]))
        if hi[1] >= t["full"] and lo[1] <= t["empty"]:
            moves.append({"column": column, "from": lo[0], "from_use": lo[1], "to": hi[0], "to_use": hi[1]})
    order = {d: i for i, d in enumerate(WEEKDAYS)}
    grid = {c: dict(sorted(v.items(), key=lambda kv: order[kv[0]])) for c, v in grid.items()}
    return {"use": grid, "moves": moves}


def sources(conn: Connection, today: date, cfg: Row) -> list[Row]:
    """New patients by how they found the office: how many in the last year, of those first seen 6 to 12 months ago
    how many came back (a second visit, or one booked), and what those first seen 12 to 24 months ago paid in their
    first year."""
    s = cfg["sources"]
    rows = conn.execute(
        text(
            f"WITH np AS ({NEW_PATIENTS}) SELECT coalesce(r.source, 'unknown'), np.patient_id, np.first_visit, "
            "EXISTS (SELECT 1 FROM appointments a WHERE a.patient_id = np.patient_id AND ((a.status = 'completed' "
            "AND a.date > np.first_visit) OR (a.status = 'scheduled' AND a.date >= :t))), "
            f"(SELECT coalesce(sum({COLLECTED}), 0) FROM ledger l WHERE l.patient_id = np.patient_id "
            "AND l.date >= np.first_visit AND l.date < np.first_visit + 365) "
            "FROM np LEFT JOIN referrals r USING (patient_id) WHERE np.first_visit > :old"
        ),
        {"t": today, "old": today - timedelta(days=730)},
    ).all()
    by: dict[str, Row] = {}
    for source, _, first, back, spent in rows:
        b = by.setdefault(source, {"source": source, "new_last_year": 0, "seen": 0, "came_back": 0, "year_one": []})
        age = (today - first).days
        if age < 365:  # the same year the report's new-patient numbers count
            b["new_last_year"] += 1
        if 183 <= age <= 365:
            b["seen"] += 1
            b["came_back"] += int(bool(back))
        if 365 < age <= 730:
            b["year_one"].append(float(spent))
    out = []
    for b in by.values():
        y = b.pop("year_one")
        out.append({**b, "came_back_rate": round(b["came_back"] / b["seen"], 4) if b["seen"] else None,
                    "first_year_spend": round(sum(y) / len(y), 2) if len(y) >= s["min_patients"] else None,
                    "first_year_patients": len(y)})  # fmt: skip
    out.sort(key=lambda r: (-r["new_last_year"], r["source"]))
    return out


def build(conn: Connection, office: Row, today: date, configs_dir: Path) -> Row:
    cfg = load_settings(configs_dir)
    return {
        "payer_mix": payer_mix(conn, today, cfg),
        "referred_out": referred_out(conn, office, today, configs_dir, cfg),
        "hygiene": hygiene_hours(conn, office, today, cfg),
        "template": template(conn, office, today, cfg),
        "sources": sources(conn, today, cfg),
    }
