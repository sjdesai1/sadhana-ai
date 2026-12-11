"""Build and save one office's slot plan and at-risk list from the latest scores (make models first)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import Connection, Engine, insert, text

from sadhana.agents import lift
from sadhana.config import settings
from sadhana.data.db import office_session, setup_office
from sadhana.data.schema import at_risk_visits, overbook_suggestions, slot_plan
from sadhana.economics import observed
from sadhana.economics.engine import inputs_for
from sadhana.models import features
from sadhana.optimizer import family, holds, insurance, new_year, reminders, same_day, win_back, year_end
from sadhana.optimizer.plan import AtRisk, Fill, Overbook, Planner, as_rows


@dataclass
class PlanResult:
    office_id: str
    today: date
    open_blocks: int
    open_hours: float
    fills: list[Fill] = field(default_factory=list)
    at_risk: list[AtRisk] = field(default_factory=list)
    overbook: list[Overbook] = field(default_factory=list)
    first_come_value: float = 0.0
    payers_flagged: list[str] = field(default_factory=list)
    outreach_lift: dict[str, float] = field(default_factory=dict)
    lift_source: dict[str, str] = field(default_factory=dict)
    year_end: dict[str, Any] = field(default_factory=dict)  # Oct-Dec: covered checkups, dentist notes, cosmetic
    new_year: dict[str, Any] = field(default_factory=dict)  # Dec-Feb: maxed out or put off, for new benefits
    win_back: dict[str, Any] = field(default_factory=dict)  # gone 18 months or more, ranked by value if back
    insurance_waits: dict[str, Any] = field(default_factory=dict)  # visits held until insurance pays
    holds: dict[str, Any] = field(default_factory=dict)  # time kept back for emergencies and new patients
    reminders: dict[str, Any] = field(default_factory=dict)  # reminders by risk: tiers, texts, desk calls

    @property
    def expected_value(self) -> float:
        return round(sum(f.expected_value for f in self.fills), 2)

    def summary(self) -> dict:
        by_column: dict[str, int] = {}
        for f in self.fills:
            by_column[f.column] = by_column.get(f.column, 0) + 1
        return {
            "as_of": self.today.isoformat(),
            "open_blocks": self.open_blocks,
            "open_hours": round(self.open_hours, 1),
            "filled_blocks": len(self.fills),
            "filled_by_column": by_column,
            "expected_value": self.expected_value,
            "first_come_value": round(self.first_come_value, 2),
            "payers_flagged": self.payers_flagged,
            "at_risk_visits": len(self.at_risk),
            "value_at_risk": round(sum(a.value_at_risk for a in self.at_risk), 2),
            "overbook": len(self.overbook),
            "overbook_net": round(sum(o.net for o in self.overbook), 2),
            "outreach_lift": self.outreach_lift,
            "lift_source": self.lift_source,
            "year_end": self.year_end,
            "new_year": self.new_year,
            "win_back": self.win_back,
            "family_offers": sum(f.reason.startswith("family:") for f in self.fills),
            "same_day_offers": sum(f.reason.startswith("same_day:") for f in self.fills),
            "insurance_waits": self.insurance_waits,
            "holds": self.holds,
            "reminders": self.reminders,
        }


def _scores(conn: Connection, model: str) -> pd.DataFrame:
    rows = conn.execute(
        text("SELECT entity_id, patient_id, score, coalesce(reasons, '[]'), coalesce(reasons_toward, 1) "
             "FROM scores WHERE model = :m ORDER BY entity_id"), {"m": model},
    ).all()  # fmt: skip
    cols = ["entity_id", "patient_id", "score", "reasons", "reasons_toward"]
    return pd.DataFrame(rows, columns=cols).astype({"score": float})


def gather(conn: Connection, today: date, end: date) -> dict[str, Any]:
    """What the planner reads: booked visits up to `end`, who already has something booked, miss rates, scores."""
    data = features.load(conn)
    booked = pd.DataFrame(
        conn.execute(
            text(
                'SELECT a.appt_id, a.patient_id, a.provider_id, a."column", a.date, '
                "to_char(a.start, 'HH24:MI') AS start, to_char(a.\"end\", 'HH24:MI') AS end, a.codes, p.payer "
                "FROM appointments a LEFT JOIN patients p USING (patient_id) "
                "WHERE a.status = 'scheduled' AND a.date > :t AND a.date <= :e ORDER BY a.date, a.start, a.appt_id"
            ),
            {"t": today, "e": end},
        ).all(),
        columns=["appt_id", "patient_id", "provider_id", "column", "date", "start", "end", "codes", "payer"],
    )
    # the agents' own bookings and cancellations count until the PMS shows them
    pending = conn.execute(
        text(
            "SELECT kind, booking_id, patient_id, appt_id, provider_id, \"column\", date, to_char(start, 'HH24:MI'), "
            "to_char(start + make_interval(mins => minutes), 'HH24:MI'), code FROM pending_bookings WHERE date > :t "
            "ORDER BY booking_id"
        ),
        {"t": today},
    ).all()
    cancelled = {r.appt_id for r in pending if r.kind == "cancel"}
    added = [
        {"appt_id": r.booking_id, "patient_id": r.patient_id, "provider_id": r.provider_id, "column": r.column,
         "date": r.date, "start": r[7], "end": r[8], "codes": r.code or "", "payer": None}
        for r in pending if r.kind == "book" and r.date <= end and r.booking_id not in cancelled
    ]  # fmt: skip
    booked = booked[~booked["appt_id"].isin(cancelled)]
    if added:
        booked = pd.concat([booked, pd.DataFrame(added)], ignore_index=True)
    future = {
        r[0]
        for r in conn.execute(
            text("SELECT DISTINCT patient_id FROM appointments WHERE status = 'scheduled' AND date > :t"),
            {"t": today},
        )
    } | {r.patient_id for r in pending if r.kind == "book" and r.booking_id not in cancelled}
    miss = {
        pid: (ns + lc) / (done + ns + lc + 2)
        for pid, done, ns, lc in conn.execute(
            text(
                "SELECT patient_id, coalesce(completed_visits, 0), coalesce(no_shows, 0), "
                "coalesce(late_cancels, 0) FROM patient_status"
            )
        )
    }
    return {
        "patients": data["patients"],
        "plan": data["plan"],
        "booked": booked,
        "future": future,
        "miss": miss,
        "recall": _scores(conn, "recall_self_book"),
        "accept": _scores(conn, "treatment_accept"),
        "missed": dict(_scores(conn, "missed_visit")[["entity_id", "score"]].itertuples(index=False)),
        "windows": insurance.load(conn),
        "out": [
            tuple(r)
            for r in conn.execute(text("SELECT date, provider_id FROM provider_out WHERE date > :t"), {"t": today})
        ],  # fmt: skip
    }


def plan_office(engine: Engine, office_id: str, today: date) -> PlanResult:
    with engine.begin() as conn:
        setup_office(conn, office_id)
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": office_id}
        ).scalar_one()
    with office_session(engine, office_id) as conn:  # what payers really allow, from paid claims
        rates = observed.learn(conn, inputs_for(office, settings.configs_dir), today,
                               observed.load_settings(settings.configs_dir))  # fmt: skip
        observed.save(conn, office_id, rates)
        # the first day insurance pays, for visits that should wait (cleaning frequency, next year's max)
        windows = insurance.build(conn, office, today, settings.configs_dir)
        insurance.save(conn, office_id, windows)
    planner = Planner(office, settings.configs_dir, today, rates.allowed)
    measured = lift.latest(engine, office_id, planner.cfg["min_holdout_for_lift"])
    planner.cfg["outreach_lift"] = {**planner.cfg["outreach_lift"], **measured}
    planner.lift_source = {k: ("measured" if k in measured else "assumed") for k in planner.cfg["outreach_lift"]}
    end = today + timedelta(days=planner.cfg["horizon_days"])
    with office_session(engine, office_id) as conn:
        g = gather(conn, today, end)
    planner.set_windows(g["windows"])
    for d, p in g["out"]:  # a provider out, or the office closed: no offers with them that day
        planner.cal.take_out(d, p)
    booked, missed = g["booked"], g["missed"]
    cands = planner.candidates(g["patients"], g["recall"], g["plan"], g["accept"], g["miss"], g["future"])
    blocks = planner.blocks(booked)
    hcfg = holds.load_settings(settings.configs_dir)
    kept: list = []
    if hcfg["enabled"]:  # short-notice emergencies and new patients: time kept back first, released the day before
        with office_session(engine, office_id) as conn:
            need = holds.demand(conn, today, hcfg)
        kept = holds.place(planner, blocks, today, need, hcfg)
    first_come = planner.first_come([dict(b) for b in blocks], cands)
    fam = family.load_settings(settings.configs_dir)
    together: list = []
    if fam["enabled"]:  # household members due too: back-to-back with a booked cleaning, placed first
        with office_session(engine, office_id) as conn:
            last = dict(conn.execute(text("SELECT patient_id, last_cleaning FROM patient_status")).tuples().all())
        together = family.offers(planner, booked, blocks, [], g["patients"], last, g["future"], g["miss"], fam)
    rest = family.carve(blocks, together, planner.cal.turnover) if together else blocks
    sd = same_day.load_settings(settings.configs_dir)
    here: list = []
    if sd["enabled"]:  # patients already coming in, with diagnosed work open: time next to their visit, placed first
        here = same_day.offers(planner, booked, rest, g["plan"], g["accept"], g["patients"], g["miss"], sd)
        rest = family.carve(rest, here, planner.cal.turnover) if here else rest
    taken = {f.patient_id for f in together + here}
    fills = together + here + planner.assign(rest, [c for c in cands if c["patient_id"] not in taken])
    used = {f.patient_id for f in fills}
    risky = planner.at_risk(booked, missed, cands, used)
    extra = planner.overbook(booked, missed, cands, used | {a.backup_patient_id for a in risky})
    result = PlanResult(
        office_id, today, len(blocks), sum(b["minutes"] for b in blocks) / 60, fills, risky,
        extra, first_come, sorted(rates.flagged()), dict(planner.cfg["outreach_lift"]), planner.lift_source,
    )  # fmt: skip
    wanted = getattr(planner, "holds_wanted", {})
    result.holds = {
        k: {"holds": sum(h["kind"] == k for h in kept), "wanted": wanted.get(k, 0),
            "hours": round(sum(h["minutes"] for h in kept if h["kind"] == k) / 60, 1)}
        for k in hcfg["kinds"]
    }  # fmt: skip
    moved = [w for w in windows if w["reason"] == "new_year"]
    result.insurance_waits = {
        "cleanings_waiting_for_coverage": sum(w["reason"] == "frequency" for w in windows),
        "items_moved_to_january": len(moved),
        "patients_saving_by_january": len({w["patient_id"] for w in moved}),
        "patient_savings": round(sum({w["patient_id"]: float(w["patient_saves"]) for w in moved}.values()), 2),
    }

    with office_session(engine, office_id) as conn:
        conn.execute(text("DELETE FROM slot_plan"))
        conn.execute(text("DELETE FROM at_risk_visits"))
        conn.execute(text("DELETE FROM overbook_suggestions"))
        if fills:
            # numbered 1..n on every run, so what refers to a slot (slot offers) is the same run to run
            rows = [{"office_id": office_id, "id": i + 1, **r} for i, r in enumerate(as_rows(fills))]
            conn.execute(insert(slot_plan), rows)
        if risky:
            conn.execute(insert(at_risk_visits), [{"office_id": office_id, **r} for r in as_rows(risky)])
        if extra:
            conn.execute(insert(overbook_suggestions), [{"office_id": office_id, **r} for r in as_rows(extra)])
        if hcfg["enabled"]:
            holds.save(conn, office_id, kept, today, hcfg)
        rcfg = reminders.load_settings(settings.configs_dir)
        if rcfg["enabled"]:  # more reminders for likely no-shows, fewer for reliable patients
            send_days = json.loads((settings.configs_dir / "messaging.json").read_text())["send_days"]
            rem = reminders.build(booked, missed, today, rcfg, send_days)
            reminders.save(conn, office_id, rem)
            result.reminders = reminders.summary(rem)
        ye = year_end.build(conn, office, today, settings.configs_dir)
        year_end.save(conn, office_id, ye)
        result.year_end = ye.summary()
        ny = new_year.build(conn, office, today, settings.configs_dir)
        new_year.save(conn, office_id, ny)
        result.new_year = ny.summary()
        wb = win_back.build(conn, office, today, settings.configs_dir)
        win_back.save(conn, office_id, wb)
        result.win_back = wb.summary()
    return result
