"""The monthly office report: what Sadhana recovered, what it cost, how the schedule did, and what is next.

Recovered is counted only where it can be shown, never as everything booked by text:
- Outreach (recall, treatment follow-up, confirmations): the measured difference between the outreach group and
  the holdout group, times the people reached, times the value of a booking (or a kept visit). People who would
  have booked anyway are not counted
- Refills: slots freed by cancellations and filled by the agent, less the share the desk would have refilled
  anyway (an assumption until measured)
Value is what the office collects: for a cleaning visit, its average collected per hygiene visit over the last
year; for treatment, the expected collected for that code across its payers. Margin is shown next to it.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, text

from sadhana.agents import lift
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.data.queries import NEW_PATIENTS, not_back
from sadhana.economics import observed
from sadhana.economics.engine import build, inputs_for
from sadhana.market.build import insights as market_insights
from sadhana.messaging.templates import referral_marks
from sadhana.office_calendar import Calendar, holidays
from sadhana.optimizer.horizon import _appointments, forecast_office
from sadhana.practice import fees as fee_check
from sadhana.practice import owner as owner_section
from sadhana.practice import scorecards

Row = dict[str, Any]


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "reports.json").read_text())


AT_LEAST_Z = 1.645  # one-sided 95%: the headline the office can count on


@dataclass
class Report:
    office_id: str
    office_name: str
    period: tuple[date, date]
    fee: float
    recovered: list[Row] = field(default_factory=list)  # one row per source
    schedule: Row = field(default_factory=dict)
    outreach: Row = field(default_factory=dict)
    desk: Row = field(default_factory=dict)
    insurance: Row = field(default_factory=dict)
    next_90: Row = field(default_factory=dict)
    segments: list[Row] = field(default_factory=list)  # outreach lift for new, established and lapsed patients
    retention: Row = field(default_factory=dict)  # active patients likely to leave within a year, and their value
    market: list[Row] = field(default_factory=list)  # the office's area from public sources (make market)
    market_insights: list[str] = field(default_factory=list)
    year_end: Row = field(default_factory=dict)  # benefits resetting in the next 3 months, and what outreach did
    providers: list[Row] = field(default_factory=list)  # provider scorecards, last 90 days (for the owner)
    fees: Row = field(default_factory=dict)  # fee schedule check, last 12 months of claims
    uplift: list[Row] = field(default_factory=list)  # who outreach moves: each group's model, and if it is used
    funnel: list[Row] = field(default_factory=list)  # per outreach type: reached, replied, booked, kept
    owner: Row = field(default_factory=dict)  # payer mix, work referred out, hygiene hours, template, sources
    new_patients: Row = field(default_factory=dict)  # first visits kept, back for a second, first-exam acceptance
    notes: list[str] = field(default_factory=list)

    @property
    def recovered_total(self) -> float:
        return round(sum(r["collected"] for r in self.recovered), 2)

    @property
    def recovered_range(self) -> tuple[float, float]:
        """The 95% range on recovered, from the ranges on each measured lift."""
        return (round(sum(r["collected_low"] for r in self.recovered), 2),
                round(sum(r["collected_high"] for r in self.recovered), 2))  # fmt: skip

    @property
    def recovered_at_least(self) -> float:
        """The total the office can count on: the one-sided 95% lower bound on recovered, from each source's
        standard error combined (sources are measured on separate groups, so their errors add in quadrature). Leads
        the report, so one lucky month cannot double the headline."""
        se = math.sqrt(sum(r.get("collected_se", 0.0) ** 2 for r in self.recovered))
        return round(max(0.0, self.recovered_total - AT_LEAST_Z * se), 2)

    @property
    def roi_at_least(self) -> float:
        return round(self.recovered_at_least / self.fee, 1) if self.fee else 0.0

    @property
    def margin_total(self) -> float:
        return round(sum(r["margin"] for r in self.recovered), 2)

    @property
    def roi(self) -> float:
        return round(self.recovered_total / self.fee, 1) if self.fee else 0.0

    def as_dict(self) -> Row:
        return {
            "office_id": self.office_id,
            "office_name": self.office_name,
            "period": [self.period[0].isoformat(), self.period[1].isoformat()],
            "fee": self.fee,
            "recovered_total": self.recovered_total,
            "recovered_range": list(self.recovered_range),
            "recovered_at_least": self.recovered_at_least,
            "return_on_fee_at_least": self.roi_at_least,
            "margin_total": self.margin_total,
            "return_on_fee": self.roi,
            "recovered": self.recovered,
            "schedule": self.schedule,
            "outreach": self.outreach,
            "desk": self.desk,
            "insurance": self.insurance,
            "next_90": self.next_90,
            "retention": self.retention,
            "uplift": self.uplift,
            "funnel": self.funnel,
            "owner": self.owner,
            "new_patients": self.new_patients,
            "market": self.market,
            "market_insights": self.market_insights,
            "year_end": self.year_end,
            "providers": self.providers,
            "fees": self.fees,
            "segments": self.segments,
            "notes": self.notes,
        }


def _values(conn: Connection, office: Row, today: date) -> tuple[dict[str, tuple[float, float]], float, float]:
    """(collected, margin) per treatment code; collected and margin per hygiene visit."""
    econ = build(inputs_for(office, settings.configs_dir, observed.load(conn)))
    mix = office["payer_mix"]
    per_code: dict[str, list[float]] = {}
    for r in econ.detail:
        w = mix.get(r["payer"], 0.0)
        acc = per_code.setdefault(r["code"], [0.0, 0.0, 0.0])
        acc[0] += w * r["collected"]
        acc[1] += w * r["net_margin"]
        acc[2] += w
    values = {c: (a[0] / a[2], a[1] / a[2]) for c, a in per_code.items() if a[2]}
    hyg = conn.execute(
        text(
            "SELECT avg(paid) FROM (SELECT a.appt_id, sum(coalesce(l.primary_paid, 0) + coalesce(l.secondary_paid, 0) "
            "+ coalesce(l.patient_portion, 0)) AS paid FROM appointments a JOIN ledger l USING (appt_id) "
            "WHERE a.\"column\" = 'hygiene' AND a.status = 'completed' AND a.date > :d GROUP BY a.appt_id) x"
        ),
        {"d": today - timedelta(days=365)},
    ).scalar()
    hyg_collected = float(hyg or 0.0)
    cleaning = [values[c] for c in ("D1110", "D0120", "D0274") if c in values]
    cleaning_margin_share = sum(m for _, m in cleaning) / sum(c for c, _ in cleaning) if cleaning else 0.4
    return values, hyg_collected, hyg_collected * cleaning_margin_share


def _schedule(engine: Engine, office: Row, start: date) -> Row:
    """Chair use and missed visits for the month before the report period, against the month before that."""
    cal = Calendar(office, holidays(range(start.year - 2, start.year + 1)))
    with office_session(engine, office["office_id"]) as conn:
        appts = _appointments(conn)

    def month(m_start: date, m_end: date) -> Row:
        cap = 0.0
        d = m_start
        while d < m_end:
            for column in ("hygiene", "doctor", "specialist"):
                cap += cal.capacity(d, column) / 60
            d += timedelta(days=1)
        a = appts[(appts["date"] >= m_start) & (appts["date"] < m_end)]
        done = float(a.loc[a["status"] == "completed", "hours"].sum())
        due = a[a["status"].isin(("completed", "no_show", "late_cancel"))]
        missed = int(due["status"].isin(("no_show", "late_cancel")).sum())
        return {"chair_use": round(done / cap, 3) if cap else 0.0, "visits": len(due), "missed": missed,
                "missed_rate": round(missed / len(due), 3) if len(due) else 0.0}  # fmt: skip

    last_end = start.replace(day=1)
    last_start = (last_end - timedelta(days=1)).replace(day=1)
    prior_start = (last_start - timedelta(days=1)).replace(day=1)
    return {"month": last_start.strftime("%B %Y"), "last_month": month(last_start, last_end),
            "month_before": month(prior_start, last_start)}  # fmt: skip


def _year_end(conn: Any) -> Row:
    """The year-end push: who can still use a covered cleaning, what they booked, the dentist's notes."""
    checkups, left, visits = conn.execute(
        text("SELECT count(*), coalesce(sum(remaining), 0), coalesce(sum(visit_value), 0) FROM year_end_checkups")
    ).one()
    notes, open_value = conn.execute(text("SELECT count(*), coalesce(sum(open_value), 0) FROM year_end_notes")).one()
    cosmetic = conn.execute(text("SELECT count(*) FROM year_end_cosmetic")).scalar() or 0
    contacted, booked = conn.execute(
        text(
            "SELECT count(*), count(*) FILTER (WHERE r.success) FROM outreach_targets t "
            "JOIN outreach_results r USING (target_id) WHERE t.ref_id LIKE 'yearend-%' AND t.arm = 'outreach' "
            "AND t.status IN ('messaged', 'desk_call')"
        )
    ).one()
    if not (checkups or notes or contacted):
        return {}
    return {"covered_checkups": int(checkups), "benefits_left": round(float(left), 2),
            "visit_value": round(float(visits), 2), "contacted": int(contacted),
            "booked": int(booked), "notes": int(notes), "notes_open_value": round(float(open_value), 2),
            "cosmetic_for_review": int(cosmetic)}  # fmt: skip


FUNNEL_LABELS = {
    "recall": "Cleaning due",
    "treatment": "Treatment follow-up",
    "win_back": "Gone 18 months or more",
    "new_return": "New patients not back yet",
    "lab_ready": "Lab work ready",
    "confirm": "Visit confirmations",
}


def _funnel(conn: Connection) -> list[Row]:
    """Where each kind of outreach gains and loses people: of the patients messaged, how many replied, booked, and
    came; and how many of the group left alone booked and came anyway. Counts only targets with a result so far;
    kept counts only bookings whose visit has happened. A reply is any reply from that contact within 7 days of the
    message. Confirmations have no booking step: kept is whether the visit was kept."""
    rows = conn.execute(
        text(
            "SELECT t.lift_group, t.arm, count(*) AS n, "
            "count(*) FILTER (WHERE EXISTS (SELECT 1 FROM inbound_messages i WHERE i.contact_id = m.contact_id "
            "AND i.action = 'reply' AND i.received_on >= m.sent_on AND i.received_on <= m.sent_on + 7)) AS replied, "
            "count(*) FILTER (WHERE r.success) AS booked, "
            "count(*) FILTER (WHERE r.success AND r.kept IS NOT NULL) AS known, "
            "count(*) FILTER (WHERE r.kept) AS kept "
            "FROM outreach_targets t JOIN outreach_results r USING (target_id) "
            "LEFT JOIN messages m ON m.target_id = t.target_id AND m.kind = 'outreach' "
            "WHERE t.lift_group IN ('recall', 'treatment', 'win_back', 'new_return', 'lab_ready', 'confirm') "
            "AND ((t.arm = 'outreach' AND t.status = 'messaged') OR t.arm = 'holdout') GROUP BY 1, 2"
        )
    ).mappings()
    by: dict[str, dict[str, Row]] = {}
    for r in rows:
        by.setdefault(r["lift_group"], {})[r["arm"]] = dict(r)
    out = []
    for group, label in FUNNEL_LABELS.items():
        o, h = by.get(group, {}).get("outreach"), by.get(group, {}).get("holdout")
        if not o or not o["n"]:
            continue
        n = int(o["n"])
        visit = group == "confirm"  # the visit is already booked: kept is the visit itself
        row: Row = {
            "lift_group": group, "label": label, "messaged": n, "replied": int(o["replied"]),
            "reply_rate": round(o["replied"] / n, 4),
            "booked": None if visit else int(o["booked"]),
            "book_rate": None if visit else round(o["booked"] / n, 4),
            "kept": int(o["kept"]),
            # of bookings whose visit has happened, the share kept; a confirmation's kept is per patient
            "kept_share": (round(o["kept"] / n, 4) if visit
                           else round(o["kept"] / o["known"], 4) if o["known"] else None),
            "kept_rate": round(o["kept"] / n, 4),
            "held_out": int(h["n"]) if h else 0,
            "holdout_book_rate": round(h["booked"] / h["n"], 4) if h and h["n"] and not visit else None,
            "holdout_kept_rate": round(h["kept"] / h["n"], 4) if h and h["n"] else None,
        }  # fmt: skip
        out.append(row)
    return out


def _new_patients(conn: Connection, today: date, configs_dir: Path) -> Row:
    """New patients, last 12 months: whether their first visit was kept; of those first seen 6 to 12 months ago,
    how many came back for a second visit or have one booked; how much of the work found at the first exam was
    accepted, against every patient's work diagnosed in the same months; and how many seen 60 to 180 days ago have
    not come back (the list new-patient outreach works from)."""
    year = today - timedelta(days=365)
    booked, kept = conn.execute(
        text(
            "SELECT count(*), count(*) FILTER (WHERE status = 'completed') FROM (SELECT DISTINCT ON (patient_id) "
            "patient_id, date, status FROM appointments WHERE kind = 'new_patient' "
            "AND status IN ('completed', 'no_show', 'late_cancel') ORDER BY patient_id, date, start) f "
            "WHERE date > :y AND date <= :t"
        ),
        {"y": year, "t": today},
    ).one()
    if not booked:
        return {}
    seen, back = conn.execute(
        text(
            f"WITH np AS ({NEW_PATIENTS}) SELECT count(*), count(*) FILTER (WHERE EXISTS (SELECT 1 FROM appointments a "
            "WHERE a.patient_id = np.patient_id AND ((a.status = 'completed' AND a.date > np.first_visit) "
            "OR (a.status = 'scheduled' AND a.date >= :t)))) FROM np WHERE np.first_visit > :y "
            "AND np.first_visit <= :h"
        ),
        {"y": year, "h": today - timedelta(days=183), "t": today},
    ).one()
    accept = (
        "count(*) FILTER (WHERE tp.status IN ('accepted', 'scheduled', 'completed')), "
        "count(*) FILTER (WHERE tp.status <> 'referred')"
    )
    new_acc, new_items = conn.execute(
        text(
            f"WITH np AS ({NEW_PATIENTS}) SELECT {accept} FROM treatment_plan tp JOIN np USING (patient_id) "
            "WHERE np.first_visit > :y AND tp.diagnosed_on = np.first_visit "
            "AND coalesce(tp.priority, '') <> 'cosmetic'"
        ),
        {"y": year},
    ).one()
    all_acc, all_items = conn.execute(
        text(
            f"SELECT {accept} FROM treatment_plan tp WHERE tp.diagnosed_on > :y "
            "AND coalesce(tp.priority, '') <> 'cosmetic'"
        ),
        {"y": year},
    ).one()
    referred, asks = conn.execute(
        text(
            f"WITH np AS ({NEW_PATIENTS}) SELECT (SELECT count(*) FROM np JOIN referrals r USING (patient_id) "
            "WHERE np.first_visit > :y AND r.source = 'referral'), (SELECT count(*) FROM messages "
            "WHERE kind = 'referral' OR (kind = 'review' AND body LIKE ANY(:marks)))"
        ),
        {"y": year, "marks": referral_marks()},
    ).one()
    new_year_n = conn.execute(
        text(f"WITH np AS ({NEW_PATIENTS}) SELECT count(*) FROM np WHERE first_visit > :y"), {"y": year}
    ).scalar()
    nr = json.loads((configs_dir / "new_return.json").read_text())
    return {
        "new_last_year": int(new_year_n or 0), "referred_by_a_patient": int(referred or 0),
        "referred_share": round(referred / new_year_n, 4) if new_year_n else None, "referral_asks": int(asks or 0),
        "first_visits_booked": int(booked), "first_visits_kept": int(kept),
        "first_visit_kept_rate": round(kept / booked, 4),
        "seen_6_to_12_months_ago": int(seen), "came_back": int(back),
        "came_back_rate": round(back / seen, 4) if seen else None,
        "first_exam_items": int(new_items), "first_exam_accepted": int(new_acc),
        "first_exam_acceptance": round(new_acc / new_items, 4) if new_items else None,
        "all_acceptance": round(all_acc / all_items, 4) if all_items else None,
        "not_back_yet": len(not_back(conn, today, nr["after_days"], nr["until_days"])),
    }  # fmt: skip


def build_report(engine: Engine, office_id: str, today: date, pool: list[str] | None = None) -> Report:
    """`pool`: the offices whose lifts combine with this one's (default: the office's `lift_pool`)."""
    cfg = load_settings(settings.configs_dir)
    with engine.connect() as conn:
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": office_id}
        ).scalar_one()
        pool = sorted(set(pool or lift.pool_of(conn, office_id)) | {office_id})
        latest = lift.latest_by_office(conn, pool)
    lifts = {}  # group -> (this office's estimate, the lift used: pooled when other offices measured it too)
    for group, rows in latest.items():
        own = next((r for r in rows if r["office_id"] == office_id), None)
        if own is None:
            continue
        both = lift.pooled(rows) if len(rows) > 1 else None
        lifts[group] = (own, both if both else {**own, "offices": 1})
    with office_session(engine, office_id) as conn:
        span = conn.execute(text("SELECT min(targeted_on), max(targeted_on) FROM outreach_targets")).one()
        start, end = (span[0], span[1]) if span[0] else (today, today)
        values, hyg_collected, hyg_margin = _values(conn, office, today)
        report = Report(office_id, office.get("name", office_id), (start, end), float(cfg["monthly_fee"]))
        kept = conn.execute(
            text(
                "SELECT avg((status = 'completed')::int) FROM appointments WHERE date > :d AND date <= :t "
                "AND status IN ('completed', 'no_show', 'late_cancel')"
            ),
            {"d": today - timedelta(days=365), "t": today},
        ).scalar()
        show = float(kept or 0.88)  # a booking is worth something only if the patient comes

        # recovered: outreach, by group, from the measured difference against the holdout
        at_visit = ("confirm", "care_due", "balance")  # measured on the visit (or the payment) itself: no show rate
        for group, label in (("recall", "Recall outreach"), ("treatment", "Treatment follow-up"),
                             ("confirm", "Confirmations of at-risk visits"),
                             ("care_due", "Care due, flagged on the huddle sheet"),
                             ("re_present", "Declined treatment presented again"),
                             ("new_return", "New patients back for a second visit"),
                             ("lab_ready", "Lab work placed after a ready text"),
                             ("balance", "Balances paid after a reminder")):  # fmt: skip
            if group not in lifts:
                continue
            own, est = lifts[group]
            targets = conn.execute(
                text("SELECT code, patient_id FROM outreach_targets WHERE arm = 'outreach' AND lift_group = :g "
                     "ORDER BY target_id"),
                {"g": group},
            ).all()  # fmt: skip
            if not targets:
                continue
            # the lift (pooled when other offices measured it too) applied to this office's own people: of those
            # reached, the share who would not have booked anyway (this office's holdout rate), times the lift
            rate_holdout, lift_used = float(own["rate_holdout"]), float(est["lift"])
            extra = max(0.0, lift_used) * (1 - rate_holdout) * len(targets)
            if group not in at_visit:  # confirmations and care due are measured on the visit already
                extra *= show
            if group in ("treatment", "care_due", "re_present", "lab_ready"):  # the value of the item itself
                vals = [values.get(c, (0.0, 0.0)) for c, _ in targets]
                coll = sum(v[0] for v in vals) / len(vals)
                marg = sum(v[1] for v in vals) / len(vals)
            elif group == "balance":  # the family's own balance, as it stood: cash in, no chair time
                owed = dict(
                    conn.execute(
                        text("SELECT guarantor_id, greatest(balance - coalesce(insurance_pending, 0), 0) "
                             "FROM balances WHERE guarantor_id = ANY(:p)"),
                        {"p": [p for _, p in targets]},
                    ).all()
                )  # fmt: skip
                coll = marg = sum(float(owed.get(p) or 0) for _, p in targets) / len(targets)
            else:
                coll, marg = hyg_collected, hyg_margin
            # the 95% range on the lift, in the same terms: extra visits at the low and high end
            scale = (1 - rate_holdout) * len(targets) * (show if group not in at_visit else 1.0)
            low, high = max(0.0, float(est["ci_low"])) * scale, max(0.0, float(est["ci_high"])) * scale
            se = (float(est["ci_high"]) - float(est["ci_low"])) / (2 * 1.96) * scale * coll  # in dollars
            report.recovered.append(
                {"source": label, "lift_group": group, "measured": True, "people_reached": len(targets),
                 "value_each": round(coll, 2), "show": show if group not in at_visit else 1.0,
                 "collected_se": round(se, 2), "lift": round(lift_used, 4), "offices": est["offices"],
                 "held_out": int(est["n_holdout"]), "own_lift": round(float(own["lift"]), 4),
                 "own_held_out": int(own["n_holdout"]),
                 "rate_with_outreach": round(rate_holdout + lift_used * (1 - rate_holdout), 4),
                 "rate_holdout": rate_holdout,
                 "extra_bookings": round(extra, 1), "collected": round(extra * coll, 2),
                 "collected_low": round(low * coll, 2), "collected_high": round(high * coll, 2),
                 "margin": round(extra * marg, 2),
                 "interval": [round(float(est["ci_low"]), 3), round(float(est["ci_high"]), 3)]}
            )  # fmt: skip
            if est["offices"] > 1:
                report.notes.append(
                    f"{label}: lift {lift_used:.1%}, measured across {est['offices']} offices together "
                    f"({est['n_holdout']} patients held back) and applied to this office's own patients; this office "
                    f"alone measured {float(own['lift']):.1%} with {own['n_holdout']} held back."
                )
            if est["n_holdout"] < 100:
                report.notes.append(
                    f"{label}: the holdout group is still small ({est['n_holdout']}), so this figure will move as "
                    "more months come in."
                )
        # recovered: refills, less what the desk would have filled anyway
        refills = conn.execute(text("SELECT code FROM refill_offers WHERE status = 'won' ORDER BY offer_id")).all()
        if refills:
            share = (1 - cfg["refill_without_sadhana"]) * show
            coll = sum(values.get(c, (hyg_collected, hyg_margin))[0] for (c,) in refills) * share
            marg = sum(values.get(c, (hyg_collected, hyg_margin))[1] for (c,) in refills) * share
            report.recovered.append(
                {"source": "Cancelled slots refilled", "measured": False, "people_reached": len(refills),
                 "extra_bookings": round(len(refills) * share, 1), "collected": round(coll, 2),
                 "collected_low": round(coll, 2), "collected_high": round(coll, 2), "collected_se": 0.0,
                 "margin": round(marg, 2)}
            )  # fmt: skip
            report.notes.append(
                f"Refills count {1 - cfg['refill_without_sadhana']:.0%} of their value: the desk might have filled "
                "the rest itself. That share is an assumption until it is measured."
            )

        report.notes.append(
            f"Extra visits count only patients who come: {show:.0%} of booked visits are kept here. The first month "
            "also works through the backlog of overdue patients, so later months will be smaller."
        )
        if report.recovered:
            report.notes.append(
                "Each patient is followed for 90 days after the message, so a visit outreach only moved earlier "
                "(one the patient would have booked within those 90 days anyway) is not counted. The headline is "
                "the amount the comparison supports with 95% confidence; the most likely figure is higher."
            )
        q = lambda sql, **p: conn.execute(text(sql), p).scalar() or 0  # noqa: E731
        by_channel = dict(
            conn.execute(
                text("SELECT channel, count(*) FROM messages WHERE kind <> 'reply' GROUP BY channel ORDER BY channel")
            ).all()
        )
        sent = sum(by_channel.values())
        replies = q("SELECT count(*) FROM inbound_messages")
        handled = q("SELECT count(*) FROM messages WHERE kind = 'reply'")
        booked = q("SELECT count(*) FROM pending_bookings WHERE kind = 'book'")
        opt_outs = q("SELECT count(*) FROM opt_outs")
        confirmed = q("SELECT count(*) FROM desk_tasks WHERE kind = 'fyi' AND summary LIKE 'Confirmed%'")
        report.outreach = {"messages": sent, "by_channel": by_channel, "replies": replies, "booked_by_text": booked,
                           "opt_outs": opt_outs, "opt_out_rate": round(opt_outs / sent, 4) if sent else 0.0,
                           "held_out": q("SELECT count(*) FROM outreach_targets WHERE arm = 'holdout'")}  # fmt: skip
        m = cfg["minutes_saved"]
        minutes = handled * m["reply_handled"] + sent * m["message_sent"] + confirmed * m["confirmation"]
        report.funnel = _funnel(conn)
        report.new_patients = _new_patients(conn, today, settings.configs_dir)
        report.desk = {
            "replies_handled": handled,
            "hours_saved": round(minutes / 60, 1),
            "tasks": q("SELECT count(*) FROM desk_tasks WHERE kind <> 'fyi'"),
            "tasks_done": q("SELECT count(*) FROM desk_tasks WHERE kind <> 'fyi' AND status = 'done'"),
            "escalated": q("SELECT count(*) FROM desk_tasks WHERE escalations > 0"),
            "still_open": q("SELECT count(*) FROM desk_tasks WHERE status = 'open'"),
        }
        flagged = [
            dict(r)
            for r in conn.execute(
                text("SELECT payer, paid_vs_schedule, changed_on FROM payer_schedule_check WHERE flag ORDER BY payer")
            ).mappings()
        ]
        benefits = conn.execute(
            text("SELECT coalesce(sum(benefits_this_year), 0), count(*) FROM next_best WHERE benefits_this_year > 0")
        ).one()
        report.insurance = {
            "payers_under_schedule": [
                {
                    "payer": f["payer"],
                    "paid_vs_schedule": float(f["paid_vs_schedule"]),
                    "changed_on": f["changed_on"].isoformat() if f["changed_on"] else None,
                }
                for f in flagged
            ],  # fmt: skip
            "benefits_resetting_dec_31": round(float(benefits[0]), 2),
            "patients_with_benefits_left": int(benefits[1]),
        }
        r = conn.execute(
            text(
                "SELECT count(*), count(*) FILTER (WHERE churn_risk >= :h), coalesce(sum(value_at_risk), 0), "
                "coalesce(sum(value_at_risk) FILTER (WHERE churn_risk >= :h), 0), "
                "coalesce(sum(annual_value) FILTER (WHERE churn_risk >= :h), 0) FROM patient_value"
            ),
            {"h": cfg["churn_high_risk"]},
        ).one()
        if r[0]:
            top = conn.execute(
                text(
                    "SELECT count(*), coalesce(sum(value_at_risk), 0) FROM (SELECT value_at_risk FROM patient_value "
                    "ORDER BY value_at_risk DESC LIMIT :n) x"
                ),
                {"n": cfg["churn_call_list"]},
            ).one()
            report.retention = {"active_patients": int(r[0]), "high_risk": int(r[1]),
                                "value_at_risk": round(float(r[2]), 2), "high_risk_value": round(float(r[3]), 2),
                                "high_risk_annual_value": round(float(r[4]), 2), "call_list": int(top[0]),
                                "call_list_value": round(float(top[1]), 2),
                                "high_risk_threshold": cfg["churn_high_risk"]}  # fmt: skip
    with engine.connect() as conn:
        report.segments = [
            {
                k: (float(v) if k not in ("lift_group", "segment", "n_outreach", "n_holdout") else v)
                for k, v in r.items()
            }
            for r in conn.execute(
                text(
                    "SELECT DISTINCT ON (lift_group, segment) lift_group, segment, n_outreach, n_holdout, "
                    "rate_outreach, rate_holdout, lift, ci_low, ci_high FROM sadhana_meta.lift_estimates "
                    "WHERE office_id = :o AND segment IS NOT NULL "
                    "ORDER BY lift_group, segment, measured_at DESC, id DESC"
                ),
                {"o": office_id},
            ).mappings()
        ]
        report.uplift = [
            {k: (float(v) if isinstance(v, Decimal) else v) for k, v in r.items()}
            for r in conn.execute(
                text(
                    "SELECT DISTINCT ON (lift_group) lift_group, n_outreach, n_holdout, top_half_lift, "
                    "bottom_half_lift, confidence, trusted, reason FROM sadhana_meta.uplift_models "
                    "WHERE office_id = :o ORDER BY lift_group, id DESC"
                ),
                {"o": office_id},
            ).mappings()
        ]
    with office_session(engine, office_id) as conn:
        report.market = [
            {k: (float(v) if isinstance(v, Decimal) else v) for k, v in r.items()}
            for r in conn.execute(
                text("SELECT key, value, text_value, unit, label, source, area FROM market_facts ORDER BY key")
            ).mappings()
        ]
    report.market_insights = market_insights({f["key"]: f for f in report.market})
    with office_session(engine, office_id) as conn:
        report.year_end = _year_end(conn)
        report.providers = scorecards.build(conn, office, today, settings.configs_dir)
        report.fees = fee_check.check(conn, today, scorecards.load_settings(settings.configs_dir))
        report.owner = owner_section.build(conn, office, today, settings.configs_dir)
    report.schedule = _schedule(engine, office, start)
    plan = forecast_office(engine, office_id, today).summary()
    report.next_90 = {k: plan[k] for k in ("utilization", "utilization_with_outreach", "outreach_value",
                                           "unfilled_hours", "emptiest_weeks", "expected_value")}  # fmt: skip
    return report
