"""Doctor exam routing during hygiene visits: which doctor checks each cleaning patient, and when.

Most cleanings end with an exam by a dentist (periodic, comprehensive or perio). In most offices the hygienist
finishes and then waits for whichever doctor gets free; the patient sits in the chair, the next cleaning starts
late. Routing plans the day instead: for each cleaning with an exam, the doctor with a free stretch near the end of
that visit, so the exam fits inside the cleaning (in its last 20 minutes) rather than after it.

- Order: cleanings by when they end; each takes the doctor who can do it with the least wait, the patient's own
  dentist first on a tie (continuity), then whoever has done fewer exams that day
- A doctor is busy during their own booked visits, lunch and exams already planned, except one step-out window in
  each longer visit (40 minutes or more): from 5 to 20 minutes in, while the anesthetic takes effect, as dentists
  do; an office that does not work this way turns it off
- Exam length from the procedure catalog (periodic 10 minutes, perio 15, new patient 20)
- A cleaning with no doctor free until well after it ends is a conflict on the huddle sheet, with the best time
  there is, so the desk can move a visit or warn the patient

Against the usual way (the patient's own dentist called when the cleaning ends, waiting until free), the sheet
shows the minutes of waiting saved.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from sadhana.office_calendar import Calendar, hhmm, holidays

Row = dict[str, Any]
EXAMS = ("D0150", "D0180", "D0120")  # the longest first when a visit lists more than one


def _exam_minutes(configs_dir: Path) -> dict[str, int]:
    with (configs_dir / "catalog" / "service_catalog.csv").open(newline="") as f:
        return {r["code"]: int(r["doctor_min"] or 0) for r in csv.DictReader(f) if r["code"] in EXAMS}


def _first_free(busy: list[tuple[int, int]], start: int, minutes: int, close: int) -> int | None:
    t = start
    for b_start, b_end in sorted(busy):
        if b_end <= t:
            continue
        if t + minutes <= b_start:
            return t
        t = max(t, b_end)
    return t if t + minutes <= close else None


def route(conn: Connection, office: Row, day: date, configs_dir: Path, cfg: Row) -> Row:
    cal = Calendar(office, holidays(range(day.year - 1, day.year + 2)))
    hrs = cal.hours(day)
    doctors = cal.providers(day, "doctor") if hrs else []
    empty = {"exams": [], "conflicts": [], "wait_minutes": 0, "usual_way_wait_minutes": 0}
    if not doctors:
        return empty
    minutes = _exam_minutes(configs_dir)
    cancelled = "NOT IN (SELECT appt_id FROM pending_bookings WHERE kind = 'cancel' AND appt_id IS NOT NULL)"
    visits = conn.execute(
        text(
            f"SELECT appt_id, patient_id, provider_id, start, \"end\", coalesce(codes, '') FROM appointments "
            f"WHERE status = 'scheduled' AND date = :d AND \"column\" = 'hygiene' AND appt_id {cancelled} "
            f'ORDER BY "end", start, appt_id'
        ),
        {"d": day},
    ).all()
    busy: dict[str, list[tuple[int, int]]] = {d: ([cal.lunch] if cal.lunch else []) for d in doctors}
    for pid, s, e in conn.execute(
        text(
            f"SELECT provider_id, start, \"end\" FROM appointments WHERE status = 'scheduled' AND date = :d "
            f"AND appt_id {cancelled} UNION ALL SELECT provider_id, start, start + make_interval(mins => minutes) "
            f"FROM pending_bookings WHERE kind = 'book' AND date = :d AND booking_id {cancelled}"
        ),
        {"d": day},
    ):
        if pid in busy:
            a, b = s.hour * 60 + s.minute, e.hour * 60 + e.minute
            so = cfg["step_out"]
            if so["enabled"] and b - a >= so["min_visit_minutes"]:
                # the dentist numbs the patient and steps out while the anesthetic takes effect: one exam fits
                busy[pid] += [(a, a + so["from_minute"]), (a + so["to_minute"], b)]
            else:
                busy[pid].append((a, b))
    usual_busy = {d: list(b) for d, b in busy.items()}
    own = {
        p: d
        for p, d in conn.execute(
            text(
                "SELECT DISTINCT ON (patient_id) patient_id, provider_id FROM appointments WHERE \"column\" = 'doctor' "
                "AND status = 'completed' AND provider_id = ANY(:d) ORDER BY patient_id, date DESC"
            ),
            {"d": doctors},
        )
    }
    load = dict.fromkeys(doctors, 0)
    out, conflicts, wait, usual_wait = [], [], 0, 0
    close = hrs[1]
    for appt, patient, hygienist, s, e, codes in visits:
        code = next((c for c in EXAMS if c in codes.split()), None)
        if code is None:
            continue
        need = minutes.get(code) or int(office.get("doctor_check_min_in_hygiene", 10))
        end = e.hour * 60 + e.minute
        start = s.hour * 60 + s.minute
        earliest = max(start, end - cfg["exam_window_minutes"])
        best = None
        for d in doctors:
            t = _first_free(busy[d], earliest, need, close)
            if t is None:
                continue
            key = (max(0, t + need - end), d != own.get(patient), load[d], d)
            if best is None or key < best[0]:
                best = (key, d, t)
        # the usual way: the patient's own dentist (or the first doctor) is called when the cleaning ends
        usual = own.get(patient) if own.get(patient) in usual_busy else doctors[0]
        ut = _first_free(usual_busy[usual], end, need, close + 120)
        if ut is not None:
            usual_wait += ut + need - end
            usual_busy[usual].append((ut, ut + need))
        if best is None:
            note = "no doctor free before closing: move the visit or the exam"
            conflicts.append({"appt_id": appt, "patient_id": patient, "hygienist": hygienist, "visit_end": hhmm(end),
                              "code": code, "note": note})  # fmt: skip
            continue
        (late, _, _, _), d, t = best
        busy[d].append((t, t + need))
        load[d] += 1
        wait += late
        row = {"appt_id": appt, "patient_id": patient, "hygienist": hygienist, "doctor": d, "start": hhmm(t),
               "minutes": need, "code": code, "visit_end": hhmm(end), "wait": late,
               "own_dentist": d == own.get(patient)}  # fmt: skip
        out.append(row)
        if late > cfg["conflict_wait_minutes"]:
            conflicts.append({**row, "note": f"no doctor free near the end of this cleaning: {late} minutes' wait"})
    return {"exams": out, "conflicts": conflicts, "wait_minutes": wait, "usual_way_wait_minutes": usual_wait}
