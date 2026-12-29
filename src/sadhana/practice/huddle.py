"""The morning huddle sheet: the day's schedule with what each visit needs, and who left yesterday without a next
visit booked.

Flags per booked visit (for the desk and the clinical team, never sent to patients):
- At risk of missing: the missed-visit score is high, so confirm by phone
- Balance to collect: the family's own balance (not what insurance still owes), to ask for at check-in
- Insurance to re-check: a new plan year, no benefits on file for this year, last year's benefits used up, or the
  payer on file differs from the benefits on file
- Treatment to discuss: diagnosed work not yet booked, for the dentist (codes and value, never in a text)
- Likely to leave: the churn score is high, so book their next visit before they go
- Family due: others in the household are due for a cleaning with nothing booked
- Same-day treatment: open time that day next to this visit (found live from the schedule as it stands) for the
  patient's diagnosed work, to offer at check-in
- Usually late: the patient's check-ins over their last visits run 10 minutes late or more
- Care due: preventive and gum care the chart says is due and the plan pays for again (bitewings, full x-rays,
  children's fluoride, sealants, gum disease with no deep cleaning, Arestin, desensitizing), for the hygienist and
  dentist (practice/gaps.py)
- Present again: treatment the patient declined six months or more ago, for the dentist
- Cosmetic interest: an adult who opted in to hear about cosmetic options, ranked in the office's top fifth by the
  cosmetic interest model, with nothing cosmetic on their chart yet. For the dentist to mention if it fits; never
  a message to the patient

Then the day's scheduled production against the office's usual day, and yesterday's patients who left without a
next visit (due for their next cleaning, or with diagnosed work open) for the desk to call.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from sadhana.agents import desk
from sadhana.data.queries import CURRENT_PLAN, current_plan, office_fees
from sadhana.practice import exams, gaps

Row = dict[str, Any]


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "practice.json").read_text())["huddle"]


def _rows(conn: Connection, sql: str, params: Row | None = None) -> list[Row]:
    return [dict(r) for r in conn.execute(text(sql), params or {}).mappings()]


def next_day(conn: Connection, after: date) -> date | None:
    """The next day with visits booked, after the given day."""
    return conn.execute(
        text("SELECT min(date) FROM appointments WHERE status = 'scheduled' AND date > :d"), {"d": after}
    ).scalar()


def build(conn: Connection, office: Row, day: date, configs_dir: Path) -> Row:
    cfg = load_settings(configs_dir)
    fees = office_fees(office, configs_dir)
    visits = _rows(
        conn,
        "SELECT appt_id, to_char(start, 'HH24:MI') AS start, provider_id, \"column\", patient_id, "
        "coalesce(codes, '') AS codes FROM appointments WHERE status = 'scheduled' AND date = :d "
        "ORDER BY start, provider_id, appt_id",
        {"d": day},
    )
    pids = sorted({v["patient_id"] for v in visits})
    miss = {
        r["entity_id"]: float(r["score"])
        for r in _rows(conn, "SELECT entity_id, score FROM scores WHERE model = 'missed_visit'")
    }
    reasons = _reasons(conn, ("missed_visit", "churn", "cosmetic_interest"))  # the models' own top reasons
    # at risk: well above this office's own average chance of a missed visit (a fixed cut-off flags almost nobody
    # where missed visits are rare, and almost everybody where they are common)
    average = sum(miss.values()) / len(miss) if miss else 0.0
    miss_cut = max(cfg["miss_risk_floor"], cfg["miss_risk_vs_average"] * average)
    silent = _no_reply(conn, day, configs_dir, miss)  # texted to confirm, no reply: the chance is raised
    late = _usually_late(conn, day, cfg, pids)
    churn = {
        r["patient_id"]: float(r["churn_risk"])
        for r in _rows(conn, "SELECT patient_id, churn_risk FROM patient_value WHERE patient_id = ANY(:p)", {"p": pids})
    }
    people = {
        r["patient_id"]: r
        for r in _rows(
            conn,
            "SELECT patient_id, household_id, payer, marketing_consent FROM patients WHERE patient_id = ANY(:p)",
            {"p": pids},
        )
    }
    guarantor = {
        r["patient_id"]: r["guarantor_id"]
        for r in _rows(
            conn,
            "SELECT DISTINCT ON (patient_id) patient_id, guarantor_id FROM ledger WHERE patient_id = ANY(:p) "
            "AND guarantor_id IS NOT NULL ORDER BY patient_id, date DESC",
            {"p": pids},
        )
    }
    balances = {
        r["guarantor_id"]: max(0.0, float(r["balance"] or 0) - float(r["insurance_pending"] or 0))
        for r in _rows(conn, "SELECT guarantor_id, balance, insurance_pending FROM balances")
    }
    benefits: dict[str, list[Row]] = {}
    for r in _rows(
        conn,
        "SELECT patient_id, year, payer, rank, remaining, starts_on, resets_on FROM benefits b "
        f"WHERE patient_id = ANY(:p) AND {CURRENT_PLAN}",
        {"p": pids, **current_plan(day)},
    ):
        benefits.setdefault(r["patient_id"], []).append(r)
    open_tx: dict[str, list[str]] = {}
    for r in _rows(
        conn,
        "SELECT patient_id, code FROM treatment_plan WHERE status IN ('proposed', 'accepted') "
        "AND patient_id = ANY(:p) ORDER BY patient_id, diagnosed_on, plan_id",
        {"p": pids},
    ):
        open_tx.setdefault(r["patient_id"], []).append(r["code"])
    lab_waiting: dict[str, list[str]] = {}  # lab work back and not placed, with no visit booked to place it
    for r in _rows(
        conn,
        "SELECT l.patient_id, l.code FROM lab_cases l JOIN treatment_plan t ON t.plan_id = l.plan_id "
        "WHERE l.patient_id = ANY(:p) AND l.received_on <= :d AND l.seated_on IS NULL AND t.status = 'accepted' "
        "ORDER BY l.patient_id, l.received_on, l.case_id",
        {"p": pids, "d": day},
    ):
        lab_waiting.setdefault(r["patient_id"], []).append(r["code"])
    due_family: dict[str, int] = {}
    households = sorted({p["household_id"] for p in people.values() if p.get("household_id")})
    if households:
        for r in _rows(
            conn,
            "SELECT p.household_id, count(*) AS n FROM patients p JOIN patient_status s USING (patient_id) "
            "WHERE p.household_id = ANY(:h) AND s.status = 'active' AND (s.next_cleaning IS NULL OR "
            "s.next_cleaning < :d) AND (s.last_cleaning IS NULL OR s.last_cleaning < :due) GROUP BY 1",
            {"h": households, "d": day, "due": day - timedelta(days=cfg["cleaning_due_days"])},
        ):
            due_family[r["household_id"]] = int(r["n"])

    # cosmetic interest: opted-in adults the model ranks in the office's top share, with nothing cosmetic on their
    # chart yet. A note for the dentist to mention options if it fits; never a message to the patient
    cosmetic = {
        r["entity_id"]: float(r["score"])
        for r in _rows(conn, "SELECT entity_id, score FROM scores WHERE model = 'cosmetic_interest'")
    }
    ranked = sorted(cosmetic.values(), reverse=True)
    cosmetic_cut = ranked[max(0, int(len(ranked) * cfg["cosmetic_top_share"]) - 1)] if ranked else None
    asked = {
        r["patient_id"]
        for r in _rows(
            conn,
            "SELECT DISTINCT patient_id FROM treatment_plan WHERE (code = ANY(:c) OR priority = 'cosmetic') "
            "AND patient_id = ANY(:p)",
            {"c": cosmetic_codes(configs_dir), "p": pids},
        )
    }
    # same-day treatment: open time on this day next to the visit, for the patient's diagnosed work, found live
    held = {f.patient_id: {"start": f.start, "code": f.code} for f in same_day_options(conn, office, day, configs_dir)}
    due_now = _due_set(conn, day, cfg, pids)
    # care due and declined treatment to present again. A share of patients is held back (no flag) so the report can
    # measure what the flags add, like every other kind of outreach; the dentist still examines them as usual
    share = json.loads((configs_dir / "messaging.json").read_text())["holdout_share"]
    booked = {v["patient_id"]: set(v["codes"].split()) for v in visits}
    due_care = gaps.find(conn, pids, day, fees, configs_dir, booked)

    def why_of(model: str, entity: str) -> list[str]:
        return reasons.get((model, entity), [])

    out_visits = []
    for v in visits:
        pid, flags = v["patient_id"], []
        if miss_cut and miss.get(v["appt_id"], 0.0) >= miss_cut:
            why = "; no reply to the reminder" if v["appt_id"] in silent else ""
            flags.append({"kind": "at_risk", "text": f"{miss[v['appt_id']]:.0%} chance of missing{why}: confirm by "
                          "phone", "why": why_of("missed_visit", v["appt_id"])})  # fmt: skip
        owed = balances.get(guarantor.get(pid, pid), 0.0)
        if owed >= cfg["balance_min"]:
            flags.append({"kind": "balance", "text": f"collect ${owed:,.0f} at check-in (family's own balance)"})
        insured = bool((people.get(pid) or {}).get("payer")) and (people[pid]["payer"] or "").lower() not in (
            "cash", "self pay", "self-pay", "uninsured"
        )  # fmt: skip
        if insured:
            mine = benefits.get(pid, [])
            this_year = [b for b in mine if b["rank"] == "primary"]  # the plan year running that day
            started = this_year[0]["starts_on"] if this_year and this_year[0]["starts_on"] else date(day.year, 1, 1)
            reason = ""
            if 0 <= (day - started).days < cfg["new_year_days"]:
                reason = "new plan year"
            elif not this_year:
                reason = "no benefits on file for this year"
            elif float(this_year[0]["remaining"] or 0) <= 0:
                reason = "this year's benefits used up: the patient pays"
            elif this_year[0]["payer"] != people[pid]["payer"]:
                reason = "payer on file differs from the benefits on file"
            if reason:
                flags.append({"kind": "insurance", "text": f"re-check insurance: {reason}"})
        if open_tx.get(pid):
            codes = open_tx[pid]
            value = sum(fees.get(c, 0.0) for c in codes)
            flags.append({"kind": "treatment", "text": f"{len(codes)} diagnosed item{'s' if len(codes) > 1 else ''} "
                          f"not booked ({', '.join(codes[:4])}), about ${value:,.0f}: for the dentist"})  # fmt: skip
        if lab_waiting.get(pid):
            codes = lab_waiting[pid]
            flags.append({"kind": "lab_ready", "text": f"lab work back and not placed ({', '.join(codes)}), about "
                          f"${sum(fees.get(c, 0.0) for c in codes):,.0f}: place it today if there is time, or book "
                          "the visit before they leave"})  # fmt: skip
        if churn.get(pid, 0.0) >= cfg["churn_risk"]:
            flags.append({"kind": "likely_to_leave", "text": "likely to leave: book the next visit before they go",
                          "why": why_of("churn", pid)})  # fmt: skip
        hh = (people.get(pid) or {}).get("household_id")
        others = due_family.get(hh, 0) - (1 if pid in due_now else 0) if hh else 0
        if others > 0:
            flags.append({"kind": "family", "text": f"{others} other{'s' if others > 1 else ''} in the household due "
                          "for a cleaning: offer times together"})  # fmt: skip
        if (
            cosmetic_cut is not None
            and cosmetic.get(pid, -1.0) >= cosmetic_cut
            and pid not in asked
            and (people.get(pid) or {}).get("marketing_consent")
        ):
            flags.append({"kind": "cosmetic", "text": "opted in to hear about cosmetic options and likely interested: "
                          "the dentist may mention them if it fits",
                          "why": why_of("cosmetic_interest", pid)})  # fmt: skip
        shown = [g for g in due_care.get(pid, []) if not gaps.held_back(office["office_id"], g, share)]
        line = gaps.summary(shown)
        if line:
            flags.append({"kind": "care_due", "text": f"{line}: for the hygienist and dentist"})
        for g in (g for g in shown if g.kind == "re_present"):
            flags.append({"kind": "re_present", "text": f"{g.label} (about ${g.fee:,.0f}): for the dentist"})
        if pid in late:
            flags.append({"kind": "late", "text": f"usually arrives about {late[pid]} minutes late: a quick call "
                          "this morning, or ask them to come early"})  # fmt: skip
        if pid in held:
            flags.append({"kind": "same_day", "text": f"open at {held[pid]['start']} next to this visit for "
                          f"diagnosed work ({held[pid]['code']}): offer it at check-in"})  # fmt: skip
        out_visits.append({**v, "flags": flags, "p_missed": miss.get(v["appt_id"], 0.0),
                           "no_reply": v["appt_id"] in silent})  # fmt: skip

    produced = sum(fees.get(c, 0.0) for v in visits for c in v["codes"].split())
    # the usual day on the same footing: fees of the codes on each day's completed visits, last 90 days
    per_day: dict[date, float] = {}
    for d, codes in conn.execute(
        text(
            "SELECT date, coalesce(codes, '') FROM appointments WHERE status = 'completed' AND date > :s AND date < :d"
        ),
        {"s": day - timedelta(days=cfg["usual_days"]), "d": day},
    ):
        per_day[d] = per_day.get(d, 0.0) + sum(fees.get(c, 0.0) for c in codes.split())
    usual = sum(per_day.values()) / len(per_day) if per_day else None
    return {
        "date": day,
        "visits": out_visits,
        "production_scheduled": round(produced, 2),
        "usual_production": round(float(usual), 2) if usual else None,
        "miss_cut": round(miss_cut, 4),
        "counts": {
            k: sum(any(f["kind"] == k for f in v["flags"]) for v in out_visits)
            for k in (
                "at_risk",
                "balance",
                "insurance",
                "treatment",
                "likely_to_leave",
                "family",
                "cosmetic",
                "same_day",
                "late",
                "care_due",
                "re_present",
                "lab_ready",
            )
        },  # fmt: skip
        "left_unbooked": left_unbooked(conn, day, fees, cfg),
        # time kept back for emergencies and new patients, released yesterday: open for the desk to give anyone
        "released_holds": _released_holds(conn, day),
        # the desk's day: calls and follow-ups waiting, against about what today's front desk gets through
        "desk": {"open": desk.open_work(conn), "capacity": desk.capacity(office, day, _desk_per_person(configs_dir))},
        # which doctor checks each cleaning patient, and when, so the exam fits inside the cleaning
        "exams": exams.route(conn, office, day, configs_dir, cfg),
    }


def same_day_options(conn: Connection, office: Row, day: date, configs_dir: Path) -> list:
    """The same-day offers the plan would make on this day, from the schedule as it stands now."""
    from sadhana.optimizer import same_day
    from sadhana.optimizer.plan import Planner
    from sadhana.optimizer.run import gather

    cfg = same_day.load_settings(configs_dir)
    if not cfg["enabled"]:
        return []
    g = gather(conn, day - timedelta(days=1), day)
    planner = Planner(office, configs_dir, day)
    blocks = same_day.day_blocks(planner, g["booked"], day)
    return same_day.offers(planner, g["booked"], blocks, g["plan"], g["accept"], g["patients"], g["miss"], cfg)


def _usually_late(conn: Connection, day: date, cfg: Row, pids: list[str]) -> dict[str, int]:
    """Patients whose median check-in over their last visits is well past the booked start."""
    rows = conn.execute(
        text(
            "SELECT patient_id, percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM arrived - start) / 60), "
            "count(*) FROM (SELECT patient_id, arrived, start, row_number() OVER (PARTITION BY patient_id ORDER BY "
            "date DESC) AS n FROM appointments WHERE status = 'completed' AND arrived IS NOT NULL AND date < :d "
            "AND patient_id = ANY(:p)) x WHERE n <= 6 GROUP BY patient_id"
        ),
        {"d": day, "p": pids},
    ).all()
    return {p: int(round(float(m))) for p, m, n in rows if n >= cfg["late_min_visits"] and m >= cfg["late_minutes"]}


def _desk_per_person(configs_dir: Path) -> int:
    return json.loads((configs_dir / "practice.json").read_text())["desk"]["tasks_per_person_per_day"]


def _no_reply(conn: Connection, day: date, configs_dir: Path, miss: dict[str, float]) -> set[str]:
    """Visits on `day` texted to confirm with no reply yet: their missed-visit chance is raised in `miss`."""
    from sadhana.agents import reply_signal
    from sadhana.optimizer import reminders

    rows = _rows(conn, "SELECT appt_id FROM reminder_plan WHERE date = :d AND text_on < :d", {"d": day})
    done = reply_signal.confirmed(conn)
    silent = {r["appt_id"] for r in rows if r["appt_id"] not in done and r["appt_id"] in miss}
    if silent:
        r = reply_signal.ratio(conn, day, reminders.load_settings(configs_dir)["no_reply"])["ratio"]
        for a in silent:
            miss[a] = reply_signal.adjust(miss[a], r)
    return silent


def _released_holds(conn: Connection, day: date) -> list[Row]:
    from sadhana.optimizer import holds

    return holds.released_on(conn, day)


def _reasons(conn: Connection, models: tuple[str, ...]) -> dict[tuple[str, str], list[str]]:
    """(model, entity) to the score's top reasons in plain words, as the nightly models wrote them, where they
    explain why the score is high."""
    return {
        (r["model"], r["entity_id"]): json.loads(r["reasons"])
        for r in _rows(
            conn,
            "SELECT model, entity_id, reasons FROM scores WHERE model = ANY(:m) AND reasons IS NOT NULL "
            "AND coalesce(reasons_toward, 1) = 1",
            {"m": list(models)},
        )
    }  # flags here are all about a high score: only reasons for why it is high


def cosmetic_codes(configs_dir: Path) -> list[str]:
    return json.loads((configs_dir / "messaging.json").read_text())["cosmetic_codes"]


def _due_set(conn: Connection, day: date, cfg: Row, pids: list[str]) -> set[str]:
    return {
        r[0]
        for r in conn.execute(
            text(
                "SELECT patient_id FROM patient_status WHERE patient_id = ANY(:p) AND status = 'active' AND "
                "(next_cleaning IS NULL OR next_cleaning < :d) AND (last_cleaning IS NULL OR last_cleaning < :due)"
            ),
            {"p": pids, "d": day, "due": day - timedelta(days=cfg["cleaning_due_days"])},
        )
    }


def left_unbooked(conn: Connection, day: date, fees: dict[str, float], cfg: Row) -> list[Row]:
    """The last working day's patients who left with nothing booked, though due for a cleaning or with work open."""
    last = conn.execute(
        text("SELECT max(date) FROM appointments WHERE status = 'completed' AND date < :d"), {"d": day}
    ).scalar()
    if last is None:
        return []
    rows = _rows(
        conn,
        """
        SELECT a.patient_id, a."column", min(a.appt_id) AS appt_id,
               (SELECT count(*) FROM treatment_plan t WHERE t.patient_id = a.patient_id
                AND t.status IN ('proposed', 'accepted')) AS open_items
        FROM appointments a
        WHERE a.status = 'completed' AND a.date = :last
          AND NOT EXISTS (SELECT 1 FROM appointments b WHERE b.patient_id = a.patient_id AND b.status = 'scheduled'
                          AND b.date > :last)
        GROUP BY a.patient_id, a."column" ORDER BY a.patient_id
        """,
        {"last": last},
    )
    out, seen = [], set()
    for r in rows:
        if r["patient_id"] in seen:
            continue
        reasons = []
        if r["column"] == "hygiene":
            reasons.append("no next cleaning booked")
        if int(r["open_items"] or 0):
            reasons.append(f"{r['open_items']} diagnosed item{'s' if r['open_items'] > 1 else ''} not booked")
        if reasons:
            seen.add(r["patient_id"])
            out.append({"patient_id": r["patient_id"], "visit_date": last, "reason": "; ".join(reasons)})
    return out


def render(h: Row, office_name: str) -> str:
    """A one-page sheet for the morning huddle."""
    from html import escape

    def li(v: Row) -> str:
        flags = "".join(
            f"<li class={escape(f['kind'])}>{escape(f['text'])}"
            + (f"<br><small>why: {escape(', '.join(f['why']))}</small>" if f.get("why") else "")
            + "</li>"
            for f in v["flags"]
        )
        return (f"<tr><td>{escape(v['start'])}</td><td>{escape(v['provider_id'])}</td><td>{escape(v['patient_id'])}"
                f"</td><td>{escape(v['codes'])}</td><td><ul>{flags}</ul></td></tr>")  # fmt: skip

    usual = h["usual_production"]
    pace = f" against a usual day of ${usual:,.0f} ({h['production_scheduled'] / usual:.0%})" if usual else ""
    left = (
        "".join(f"<li>{escape(r['patient_id'])}: {escape(r['reason'])}</li>" for r in h["left_unbooked"])
        or "<li>Everyone left with a next visit booked.</li>"
    )
    rows = "".join(li(v) for v in h["visits"] if v["flags"])
    ex = h.get("exams") or {"exams": [], "conflicts": [], "wait_minutes": 0, "usual_way_wait_minutes": 0}
    exam_rows = "".join(
        f"<tr><td>{escape(x['start'])}</td><td>{escape(x['doctor'])}</td><td>{escape(x['hygienist'])}</td>"
        f"<td>{escape(x['patient_id'])}</td><td>{escape(x['code'])}, {x['minutes']} min"
        f"{', ' + str(x['wait']) + ' min after the cleaning' if x['wait'] else ''}</td></tr>"
        for x in ex["exams"]
    )
    exam_conflicts = (
        "".join(
            f"<li>{escape(x['patient_id'])} with {escape(x['hygienist'])}, ends {escape(x['visit_end'])}: "
            f"{escape(x['note'])}</li>"
            for x in ex["conflicts"]
        )
        or "<li>None.</li>"
    )
    kinds = {"emergency": "emergencies", "new_patient": "new patients"}
    held = (
        "".join(f"<li>{escape(r['start'])} with {escape(r['provider_id'])}, {r['minutes']} min (kept for "
                f"{kinds.get(r['kind'], r['kind'])})</li>" for r in h.get("released_holds", []))
        or "<li>None today.</li>"
    )  # fmt: skip
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1"><title>Huddle {h["date"]}</title>
<style>body{{font:14px/1.4 system-ui,sans-serif;margin:16px;color:#1d1d1f;background:#fff}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #ddd;padding:4px 6px;vertical-align:top;
text-align:left}}ul{{margin:0;padding-left:16px}}.at_risk,.balance{{color:#9a3412}}
.treatment,.care_due,.re_present{{color:#1e40af}}
@media print{{body{{margin:0}}}}</style></head><body>
<h1>{escape(office_name)}: huddle for {h["date"]:%A %b %-d}</h1>
<p>{len(h["visits"])} visits booked, ${h["production_scheduled"]:,.0f} scheduled{pace}.
{h["counts"]["at_risk"]} at risk of missing, {h["counts"]["balance"]} balances to collect,
{h["counts"]["insurance"]} insurance to re-check, {h["counts"]["treatment"]} with diagnosed work to discuss,
{h["counts"]["cosmetic"]} opted in and likely interested in cosmetic options (for the dentist),
{h["counts"].get("care_due", 0)} due for care the plan pays for, {h["counts"].get("re_present", 0)} with declined
treatment to present again, {h["counts"].get("lab_ready", 0)} with lab work back and not placed.</p>
<table><tr><th>Time</th><th>Provider</th><th>Patient</th><th>Booked</th><th>Needs</th></tr>{rows}</table>
<h2>Left without a next visit ({h["left_unbooked"][0]["visit_date"] if h["left_unbooked"] else "last day"})</h2>
<ul>{left}</ul>
<h2>Doctor exams in hygiene</h2>
<p>{len(ex["exams"])} exams planned; patients wait {ex["wait_minutes"]} minutes in all after their cleanings
({ex["usual_way_wait_minutes"]} if the doctor is called when each cleaning ends).</p>
<table><tr><th>Time</th><th>Doctor</th><th>Hygienist</th><th>Patient</th><th>Exam</th></tr>{exam_rows}</table>
<p>Conflicts:</p><ul>{exam_conflicts}</ul>
<p>Front desk: {h.get("desk", {}).get("open", 0)} calls and follow-ups waiting; today's front desk gets through about
{h.get("desk", {}).get("capacity", 0)}.</p>
<h2>Released holds: open for anyone today</h2>
<ul>{held}</ul>
<p style="color:#555">For the office team. Patient names are in the PMS; nothing here is sent to patients.</p>
</body></html>"""
