"""The weekly owner digest: how last week went, what Sadhana did, what next week looks like, and what to act on.

One page for the owner, sent Monday for the week ending Sunday. Four parts:
- The office's week (from the practice software): production and missed visits against the usual week, collections,
  new patients, how many cleaning patients left with their next visit booked
- Practice health: production pace for the month, new patient retention, insurance claims waiting by age, perio
  maintenance on schedule, and overdue patients who cannot get texts (the postcard list)
- Sadhana's week: messages, replies, visits booked by text, cancelled slots refilled, opt-outs, front desk tasks.
  Booked by text is activity, not value recovered; what counts as recovered (against the holdout) is in the
  monthly report
- Next week: booked hours against chair time by column, the open hygiene hours and the emptiest day

Then up to a handful of things to act on, each only where the numbers call for it. The office's week is the latest
week the practice software has results for, so a late sync shows an older week rather than an empty one.
For the owner only; nothing here is sent to patients.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from sadhana.data.queries import office_fees
from sadhana.office_calendar import Calendar, holidays

Row = dict[str, Any]
DUE = ("completed", "no_show", "late_cancel")
NOT_CANCELLED = "NOT IN (SELECT appt_id FROM pending_bookings WHERE kind = 'cancel' AND appt_id IS NOT NULL)"


def load_settings(configs_dir: Path) -> Row:
    p = json.loads((configs_dir / "practice.json").read_text())
    return {**p["digest"], "targets": p["targets"], "perio_codes": p["perio_codes"]}


def default_end(today: date, simulated: bool) -> date:
    """The week the digest covers ends on a Sunday: the last one for a live office; for a simulated office, the
    first Sunday after its fixed today (the pilot's first week)."""
    if simulated:
        return today + timedelta(days=6 - today.weekday() or 7)
    return today - timedelta(days=today.weekday() + 1)


def _fee(fees: dict[str, float], codes: str) -> float:
    return sum(fees.get(c, 0.0) for c in codes.split())


def _rate(a: float, b: float) -> float | None:
    return round(a / b, 3) if b else None


def office_week(conn: Connection, fees: dict[str, float], end: date, cfg: Row) -> Row:
    """The latest week with results, against the weeks before it."""
    oe = conn.execute(
        text(
            "SELECT max(date) FROM appointments WHERE status IN ('completed', 'no_show', 'late_cancel') AND date <= :e"
        ),
        {"e": end},
    ).scalar()
    if oe is None:
        return {}
    n = cfg["compare_weeks"]
    first = oe - timedelta(days=7 * (n + 1))
    weeks = [{"production": 0.0, "kept": 0, "missed": 0, "collected": 0.0} for _ in range(n + 1)]
    for d, status, codes in conn.execute(
        text("SELECT date, status, coalesce(codes, '') FROM appointments WHERE status IN ('completed', 'no_show', "
             "'late_cancel') AND date > :s AND date <= :e"),
        {"s": first, "e": oe},
    ):  # fmt: skip
        w = weeks[(oe - d).days // 7]
        if status == "completed":
            w["production"] += _fee(fees, codes)
            w["kept"] += 1
        else:
            w["missed"] += 1
    for d, amount in conn.execute(
        text("SELECT date, amount FROM payments WHERE date > :s AND date <= :e"), {"s": first, "e": oe}
    ):
        weeks[(oe - d).days // 7]["collected"] += float(amount or 0)
    this, before = weeks[0], weeks[1:]
    start = oe - timedelta(days=6)
    new = conn.execute(
        text("SELECT count(*) FROM patient_status WHERE first_visit BETWEEN :s AND :e"), {"s": start, "e": oe}
    ).scalar()

    def prebooked(s: date) -> tuple[int, int]:
        r = conn.execute(
            text(
                "SELECT count(*), count(*) FILTER (WHERE EXISTS (SELECT 1 FROM appointments b WHERE "
                "b.patient_id = a.patient_id AND b.date > a.date AND b.booked_on <= a.date AND NOT "
                "(b.status = 'cancelled' AND b.status_on <= a.date))) FROM appointments a "
                "WHERE a.\"column\" = 'hygiene' AND a.status = 'completed' AND a.date >= :s AND a.date <= :e"
            ),
            {"s": s, "e": oe},
        ).one()
        return int(r[0]), int(r[1])

    seen, booked = prebooked(start)
    seen_4, booked_4 = prebooked(oe - timedelta(days=7 * n - 1))
    due = this["kept"] + this["missed"]
    due_before = sum(w["kept"] + w["missed"] for w in before)
    return {
        "start": start,
        "end": oe,
        "production": round(this["production"], 2),
        "usual_production": round(sum(w["production"] for w in before) / n, 2),
        "visits": due,
        "missed": this["missed"],
        "missed_rate": _rate(this["missed"], due),
        "usual_missed_rate": _rate(sum(w["missed"] for w in before), due_before),
        "collected": round(this["collected"], 2),
        "usual_collected": round(sum(w["collected"] for w in before) / n, 2),
        "new_patients": int(new or 0),
        "cleanings": seen,
        "prebooked": booked,
        "prebook_rate": _rate(booked, seen),
        "prebook_rate_4_weeks": _rate(booked_4, seen_4),
    }


def health(conn: Connection, fees: dict[str, float], oe: date, cfg: Row) -> Row:
    """Month pace, new patient retention, claims waiting, perio upkeep and the postcard list, as of `oe`."""
    month = oe.replace(day=1)
    next_month = (month + timedelta(days=32)).replace(day=1)
    last_month = (month - timedelta(days=1)).replace(day=1)

    def produced(s: date, e: date) -> float:
        rows = conn.execute(
            text(
                "SELECT coalesce(codes, '') FROM appointments WHERE status = 'completed' AND date >= :s AND date <= :e"
            ),
            {"s": s, "e": e},
        )
        return sum(_fee(fees, c) for (c,) in rows)

    mtd = produced(month, oe)
    ahead = sum(
        _fee(fees, c)
        for (c,) in conn.execute(
            text(f"SELECT coalesce(codes, '') FROM appointments WHERE status = 'scheduled' AND date > :s AND date < :e "
                 f"AND appt_id {NOT_CANCELLED}"),
            {"s": oe, "e": next_month},
        )
    )  # fmt: skip
    kept = conn.execute(
        text("SELECT avg((status = 'completed')::int) FROM appointments WHERE status IN ('completed', 'no_show', "
             "'late_cancel') AND date > :s AND date <= :e"),
        {"s": oe - timedelta(days=90), "e": oe},
    ).scalar()  # fmt: skip
    show = float(kept or 0.9)

    # new patients first seen 6 to 12 months ago: back for another visit, or booked for one
    cohort, back = conn.execute(
        text(
            "SELECT count(*), count(*) FILTER (WHERE completed_visits >= 2 OR next_appointment > :e) "
            "FROM patient_status WHERE first_visit > :s AND first_visit <= :m"
        ),
        {"s": oe - timedelta(days=365), "m": oe - timedelta(days=cfg["new_patient_days"]), "e": oe},
    ).one()

    aging = {b: {"claims": 0, "expected": 0.0} for b in ("0-30", "31-60", "61-90", "90+")}
    for submitted, expected in conn.execute(
        text("SELECT submitted_on, expected FROM claims WHERE status = 'pending' AND submitted_on <= :e"), {"e": oe}
    ):
        age = (oe - submitted).days
        b = "0-30" if age <= 30 else "31-60" if age <= 60 else "61-90" if age <= 90 else "90+"
        aging[b]["claims"] += 1
        aging[b]["expected"] = round(aging[b]["expected"] + float(expected or 0), 2)

    perio, on_schedule = conn.execute(
        text(
            "SELECT count(*), count(*) FILTER (WHERE last_perio > :since OR s.next_appointment > :e) FROM perio p "
            "JOIN patient_status s USING (patient_id) LEFT JOIN (SELECT patient_id, max(date) AS last_perio "
            "FROM procedures WHERE code = ANY(:codes) GROUP BY patient_id) x USING (patient_id) "
            "WHERE p.maintenance AND s.status = 'active'"
        ),
        {"since": oe - timedelta(days=cfg["perio_days"]), "e": oe, "codes": cfg["perio_codes"]},
    ).one()

    return {
        "month": month.strftime("%B %Y"),
        "month_to_date": round(mtd, 2),
        "booked_rest_of_month": round(ahead, 2),
        "projected_month": round(mtd + ahead * show, 2),
        "last_month": round(produced(last_month, month - timedelta(days=1)), 2),
        "new_patient_cohort": int(cohort),
        "new_patients_back": int(back),
        "new_patient_retention": _rate(back, cohort),
        "claims_waiting": aging,
        "perio_patients": int(perio),
        "perio_on_schedule": int(on_schedule),
        "perio_rate": _rate(on_schedule, perio),
        "postcards": postcards(conn, oe, cfg),
    }


def postcards(conn: Connection, oe: date, cfg: Row) -> list[Row]:
    """Active patients overdue for a cleaning, nothing booked, whom texts cannot reach (a child's contact is the
    guardian). A care reminder by mail; the office prints names and addresses from its practice software by
    patient ID."""
    adult = date(oe.year - 18, oe.month, min(oe.day, 28))  # born after this: under 18, the guardian is the contact
    rows = conn.execute(
        text(
            "SELECT s.patient_id, s.last_cleaning, coalesce(g.sms_consent, p.sms_consent), "
            "coalesce(g.phone_type, p.phone_type), EXISTS (SELECT 1 FROM opt_outs o WHERE o.channel = 'sms' "
            "AND o.contact_id = coalesce(g.patient_id, p.patient_id)) AS opted_out "
            "FROM patient_status s JOIN patients p USING (patient_id) "
            "LEFT JOIN patients g ON g.patient_id = p.guardian_id AND p.birth_date > :adult WHERE s.status = 'active' "
            "AND s.last_cleaning < :due AND (s.next_appointment IS NULL OR s.next_appointment <= :e) "
            "ORDER BY s.last_cleaning, s.patient_id"
        ),
        {"due": oe - timedelta(days=cfg["cleaning_due_days"]), "e": oe, "adult": adult},
    ).all()
    out = []
    for pid, last, consent, phone, opted_out in rows:
        why = "opted out of texts" if opted_out else "no text consent" if not consent else (
            "no cell phone" if phone != "cell" else "")  # fmt: skip
        if why:
            overdue = round((oe - last).days / 30.4 - 6, 1)
            out.append({"patient_id": pid, "last_cleaning": last, "months_overdue": overdue, "why": why})
    return out


def sadhana_week(conn: Connection, fees: dict[str, float], start: date, end: date) -> Row:
    p = {"s": start, "e": end}
    q = lambda sql: conn.execute(text(sql), p).scalar() or 0  # noqa: E731
    booked = conn.execute(
        text(f"SELECT coalesce(code, '') FROM pending_bookings WHERE kind = 'book' AND created_on BETWEEN :s AND :e "
             f"AND booking_id {NOT_CANCELLED}"),
        p,
    ).all()  # fmt: skip
    sent = q("SELECT count(*) FROM messages WHERE kind <> 'reply' AND sent_on BETWEEN :s AND :e")
    opt_outs = q("SELECT count(*) FROM opt_outs WHERE opted_out_on BETWEEN :s AND :e")
    return {
        "start": start,
        "end": end,
        "messages": int(sent),
        "replies": int(
            q("SELECT count(*) FROM inbound_messages WHERE action = 'reply' AND received_on BETWEEN :s AND :e")
        ),
        "booked_by_text": len(booked),
        "booked_value": round(sum(_fee(fees, c) for (c,) in booked), 2),
        "refills": int(q("SELECT count(*) FROM refill_offers WHERE status = 'won' AND offered_on BETWEEN :s AND :e")),
        "opt_outs": int(opt_outs),
        "opt_out_rate": _rate(opt_outs, sent),
        "desk_tasks": int(q("SELECT count(*) FROM desk_tasks WHERE kind <> 'fyi' AND created_on BETWEEN :s AND :e")),
        "desk_open": int(q("SELECT count(*) FROM desk_tasks WHERE kind <> 'fyi' AND status = 'open'")),
    }


def next_week(conn: Connection, office: Row, fees: dict[str, float], start: date) -> Row:
    """Booked hours against chair time for the seven days after the digest's week, the agents' bookings included."""
    end = start + timedelta(days=6)
    cal = Calendar(office, holidays(range(start.year - 1, start.year + 2)))
    days = [start + timedelta(days=i) for i in range(7)]
    cap = {(d, c): cal.capacity(d, c) / 60 for d in days for c in cal.columns}
    booked: dict[tuple[date, str], float] = {}
    production = 0.0
    p = {"s": start, "e": end}
    for col, d, s, e, codes in conn.execute(
        text('SELECT "column", date, start, "end", coalesce(codes, \'\') FROM appointments '
             f"WHERE status = 'scheduled' AND date BETWEEN :s AND :e AND appt_id {NOT_CANCELLED}"),
        p,
    ):  # fmt: skip
        booked[(d, col)] = booked.get((d, col), 0.0) + (e.hour * 60 + e.minute - s.hour * 60 - s.minute) / 60
        production += _fee(fees, codes)
    for col, d, minutes, code in conn.execute(
        text(f'SELECT "column", date, minutes, coalesce(code, \'\') FROM pending_bookings WHERE kind = \'book\' '
             f"AND date BETWEEN :s AND :e AND booking_id {NOT_CANCELLED}"),
        p,
    ):  # fmt: skip
        booked[(d, col)] = booked.get((d, col), 0.0) + (minutes or 0) / 60
        production += _fee(fees, code)
    columns = {}
    for c in cal.columns:
        total = sum(cap[(d, c)] for d in days)
        if total:
            used = min(sum(booked.get((d, c), 0.0) for d in days), total)
            columns[c] = {"chair_hours": round(total, 1), "booked_hours": round(used, 1), "fill": _rate(used, total)}
    open_hyg = {d: max(0.0, cap[(d, "hygiene")] - booked.get((d, "hygiene"), 0.0)) for d in days}
    emptiest = max((d for d in days if cap[(d, "hygiene")]), key=lambda d: (open_hyg[d], -d.toordinal()), default=None)
    return {
        "start": start,
        "end": end,
        "columns": columns,
        "open_hygiene_hours": round(sum(open_hyg.values()), 1),
        "emptiest_day": emptiest,
        "emptiest_day_open_hours": round(open_hyg[emptiest], 1) if emptiest else 0.0,
        "production_booked": round(production, 2),
    }


def accepted_not_booked(conn: Connection, fees: dict[str, float], oe: date, days: int) -> tuple[int, float]:
    """Diagnosed work accepted in the last year by active patients, with no visit booked. Older acceptances and
    patients who left are history, not something the desk can act on this week."""
    codes = [
        c
        for (c,) in conn.execute(
            text(
                "SELECT t.code FROM treatment_plan t JOIN patient_status s USING (patient_id) WHERE t.status = "
                "'accepted' AND s.status = 'active' AND t.status_on > :since AND t.status_on <= :e"
            ),
            {"since": oe - timedelta(days=days), "e": oe},
        )
    ]
    return len(codes), round(sum(fees.get(c, 0.0) for c in codes), 2)


def lab_waiting(conn: Connection, fees: dict[str, float], oe: date) -> tuple[int, float]:
    """Lab work back from the lab and not placed, with no visit booked to place it: the office usually cannot bill
    for it until it is in the patient's mouth."""
    codes = [
        c
        for (c,) in conn.execute(
            text(
                "SELECT l.code FROM lab_cases l JOIN treatment_plan t ON t.plan_id = l.plan_id "
                "JOIN patient_status s ON s.patient_id = l.patient_id WHERE l.received_on <= :e "
                "AND l.seated_on IS NULL AND t.status = 'accepted' AND s.status NOT IN ('archived', 'deceased')"
            ),
            {"e": oe},
        )
    ]
    return len(codes), round(sum(fees.get(c, 0.0) for c in codes), 2)


def actions(d: Row, cfg: Row) -> list[str]:
    """Things to act on, most pressing first, each only where the numbers call for it."""
    out: list[str] = []
    t, w, h, s, nw = cfg["targets"], d["office"], d["health"], d["sadhana"], d["next_week"]
    if w and w["missed_rate"] is not None and w["missed_rate"] > t["missed_rate"]:
        out.append(
            f"Missed visits ran {w['missed_rate']:.0%} last week, against a target under {t['missed_rate']:.0%}."
        )
    if nw["open_hygiene_hours"] >= cfg["open_hygiene_hours"] and nw["emptiest_day"]:
        out.append(f"{nw['open_hygiene_hours']:.0f} hygiene hours still open next week, most on "
                   f"{nw['emptiest_day']:%A} ({nw['emptiest_day_open_hours']:.0f} hours).")  # fmt: skip
    if w and w["prebook_rate"] is not None and w["prebook_rate"] < cfg["prebook_target"]:
        out.append(f"{w['prebook_rate']:.0%} of cleaning patients left with their next visit booked, against a target "
                   f"of {cfg['prebook_target']:.0%}: book it at checkout.")  # fmt: skip
    lab_n, lab_value = d.get("lab_waiting", (0, 0.0))
    if lab_n:
        out.append(f"{lab_n} lab case{'s' if lab_n > 1 else ''} back from the lab with no visit booked to place "
                   f"{'them' if lab_n > 1 else 'it'} (${lab_value:,.0f}, not billable until placed).")  # fmt: skip
    n, value = d["accepted_not_booked"]
    if value >= cfg["accepted_min_value"]:
        out.append(f"${value:,.0f} of treatment accepted in the last year has no visit booked ({n} items).")
    if h:
        late = [h["claims_waiting"][b] for b in ("61-90", "90+")]
        if sum(x["claims"] for x in late):
            out.append(f"{sum(x['claims'] for x in late)} insurance claims waiting over 60 days "
                       f"(${sum(x['expected'] for x in late):,.0f} expected): follow up with the payers.")  # fmt: skip
        overdue = h["perio_patients"] - h["perio_on_schedule"]
        if h["perio_rate"] is not None and h["perio_rate"] < cfg["perio_target"]:
            out.append(f"{overdue} of {h['perio_patients']} perio maintenance patients are past due, with nothing "
                       "booked.")  # fmt: skip
        if h["postcards"]:
            out.append(f"{len(h['postcards'])} overdue patients cannot get texts: the postcard list is ready.")
    if s["desk_open"]:
        out.append(f"{s['desk_open']} front desk tasks still open.")
    if s["opt_out_rate"] is not None and s["opt_out_rate"] > cfg["opt_out_rate"]:
        out.append(f"Opt-outs ran {s['opt_out_rate']:.1%} of messages this week; worth a look at timing and wording.")
    return out[: cfg["max_actions"]]


def build(conn: Connection, office: Row, end: date, configs_dir: Path) -> Row:
    cfg = load_settings(configs_dir)
    fees = office_fees(office, configs_dir)
    d: Row = {"week_end": end, "office": office_week(conn, fees, end, cfg)}
    d["health"] = health(conn, fees, d["office"]["end"], cfg) if d["office"] else {}
    d["sadhana"] = sadhana_week(conn, fees, end - timedelta(days=6), end)
    d["next_week"] = next_week(conn, office, fees, end + timedelta(days=1))
    oe = d["office"]["end"] if d["office"] else end
    d["accepted_not_booked"] = accepted_not_booked(conn, fees, oe, cfg["accepted_days"])
    d["lab_waiting"] = lab_waiting(conn, fees, oe)
    d["actions"] = actions(d, cfg)
    return d


def _vs(now: float | None, usual: float | None, money: bool = True) -> str:
    if now is None:
        return "n/a"
    shown = f"${now:,.0f}" if money else f"{now:.0%}"
    if not usual:
        return shown
    return f"{shown} (usual {f'${usual:,.0f}' if money else f'{usual:.0%}'})"


def _pct_vs(now: float | None, usual: float | None) -> str:
    """8%, usual 10%: one pair of brackets, never two."""
    if now is None:
        return "n/a"
    return f"{now:.0%}, usual {usual:.0%}" if usual else f"{now:.0%}"


def render(d: Row, office_name: str) -> str:
    """The digest as a page that reads well in an email."""
    from html import escape

    def table(title: str, pairs: list[tuple[str, str]]) -> str:
        body = "".join(f"<tr><td>{escape(k)}</td><td>{escape(v)}</td></tr>" for k, v in pairs)
        return f"<h2>{escape(title)}</h2><table>{body}</table>"

    w, h, s, nw = d["office"], d["health"], d["sadhana"], d["next_week"]
    parts = ["<h2>To act on</h2><ul>"
             + ("".join(f"<li>{escape(a)}</li>" for a in d["actions"]) or "<li>Nothing needs attention this week.</li>")
             + "</ul>"]  # fmt: skip
    if w:
        missed = f"{w['missed']} of {w['visits']} ({_pct_vs(w['missed_rate'], w['usual_missed_rate'])})"
        prebook = f"{w['prebooked']} of {w['cleanings']} ({_pct_vs(w['prebook_rate'], w['prebook_rate_4_weeks'])})"
        parts.append(table(f"The office, {w['start']:%b %-d} to {w['end']:%b %-d}", [
            ("Production", _vs(w["production"], w["usual_production"])),
            ("Collections", _vs(w["collected"], w["usual_collected"])),
            ("Visits missed", missed),
            ("New patients", str(w["new_patients"])),
            ("Cleanings with the next visit booked", prebook),
        ]))  # fmt: skip
    if h:
        pace = (f"${h['month_to_date']:,.0f}; ${h['booked_rest_of_month']:,.0f} booked for the rest of the month; on "
                f"pace for ${h['projected_month']:,.0f} (last month ${h['last_month']:,.0f})")  # fmt: skip
        retention = "n/a"
        if h["new_patient_retention"] is not None:
            retention = f"{h['new_patients_back']} of {h['new_patient_cohort']} ({h['new_patient_retention']:.0%})"
        perio = f"{h['perio_on_schedule']} of {h['perio_patients']}"
        if h["perio_rate"] is not None:
            perio += f" ({h['perio_rate']:.0%})"
        claims = ", ".join(f"{b} days: {x['claims']} (${x['expected']:,.0f})" for b, x in h["claims_waiting"].items())
        parts.append(table("Practice health", [
            (f"{h['month']} so far", pace),
            ("New patients from 6 to 12 months ago who came back or booked", retention),
            ("Insurance claims waiting", claims),
            ("Perio maintenance patients on schedule", perio),
            ("Overdue patients for a postcard (no texts)", str(len(h["postcards"]))),
        ]))  # fmt: skip
    opt = f"{s['opt_outs']}" + (f" ({s['opt_out_rate']:.1%})" if s["opt_out_rate"] is not None else "")
    parts.append(table(f"Sadhana, {s['start']:%b %-d} to {s['end']:%b %-d}", [
        ("Messages sent, replies", f"{s['messages']:,}, {s['replies']:,}"),
        ("Visits booked by text", f"{s['booked_by_text']} (${s['booked_value']:,.0f} scheduled)"),
        ("Cancelled slots refilled", str(s["refills"])),
        ("Opt-outs", opt),
        ("Front desk tasks", f"{s['desk_tasks']} new, {s['desk_open']} open"),
    ]))  # fmt: skip
    parts.append('<p class=note>Booked by text is activity, not value recovered. The monthly report counts only what '
                 "beats the holdout group.</p>")  # fmt: skip
    cols = [(f"{c.title()} chairs", f"{x['booked_hours']:.0f} of {x['chair_hours']:.0f} hours booked ({x['fill']:.0%})")
            for c, x in nw["columns"].items()]  # fmt: skip
    empt = f", most on {nw['emptiest_day']:%A}" if nw["emptiest_day"] and nw["open_hygiene_hours"] else ""
    parts.append(table(f"Next week, {nw['start']:%b %-d} to {nw['end']:%b %-d}", [
        *cols,
        ("Hygiene hours open", f"{nw['open_hygiene_hours']:.0f}{empt}"),
        ("Production booked", f"${nw['production_booked']:,.0f}"),
    ]))  # fmt: skip
    body = "\n".join(parts)
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1"><title>Weekly digest {d["week_end"]}</title>
<style>body{{font:14px/1.45 system-ui,sans-serif;margin:16px;max-width:680px;color:#1d1d1f;background:#fff}}
table{{border-collapse:collapse;width:100%}}td{{border-bottom:1px solid #ddd;padding:4px 6px;vertical-align:top}}
td:first-child{{color:#555;width:45%}}h2{{font-size:16px;margin:20px 0 6px}}.note{{color:#555}}</style></head><body>
<h1 style="font-size:20px">{escape(office_name)}: week ending {d["week_end"]:%b %-d}</h1>
{body}
<p class=note>For the owner. Patient names are in the practice software; nothing here is sent to patients.</p>
</body></html>"""


def main() -> None:
    """Write the digest for each demo office (make digest; make digest o=solo_manhattan end=2026-11-08)."""
    import argparse
    import csv

    from sadhana.config import settings
    from sadhana.data.db import get_engine, office_session
    from sadhana.simulator.population import SIM_TODAY

    parser = argparse.ArgumentParser()
    parser.add_argument("offices", nargs="*")
    parser.add_argument("--end", type=date.fromisoformat)
    args = parser.parse_args()
    engine = get_engine()
    with engine.connect() as conn:
        synced = {
            r[0]: (r[1], r[2]) for r in conn.execute(text("SELECT office_id, config, source FROM sadhana_meta.offices"))
        }
    demo = sorted(p.stem for p in (settings.configs_dir / "offices").glob("*.json"))
    for office_id in args.offices or [o for o in demo if o in synced]:
        office, source = synced[office_id]
        simulated = source == "simulator"
        end = args.end or default_end(SIM_TODAY if simulated else date.today(), simulated)
        with office_session(engine, office_id) as conn:
            d = build(conn, office, end, settings.configs_dir)
        out = Path(settings.outputs_dir) / "digest" / office_id
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{end}.html").write_text(render(d, office.get("name", office_id)))
        cards = d["health"].get("postcards", [])
        with (out / f"{end}_postcards.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["patient_id", "last_cleaning", "months_overdue", "why"])
            writer.writeheader()
            writer.writerows(cards)
        w, s, nw = d["office"], d["sadhana"], d["next_week"]
        print(f"\n{office_id}: week ending {end:%a %b %d}")
        if w:
            print(f"  office {w['start']:%b %d}-{w['end']:%b %d}: production ${w['production']:,.0f} (usual "
                  f"${w['usual_production']:,.0f}), missed {w['missed_rate'] or 0:.0%}, {w['new_patients']} new, "
                  f"next visit booked {w['prebook_rate'] or 0:.0%}")  # fmt: skip
        print(f"  sadhana: {s['messages']} messages, {s['booked_by_text']} booked by text, {s['refills']} refills, "
              f"{s['opt_outs']} opt-outs")  # fmt: skip
        print(f"  next week: {nw['open_hygiene_hours']:.0f} hygiene hours open, ${nw['production_booked']:,.0f} booked")
        for a in d["actions"]:
            print(f"  - {a}")
        print(f"  digest: {out / f'{end}.html'} (postcards: {len(cards)})")


if __name__ == "__main__":
    main()
