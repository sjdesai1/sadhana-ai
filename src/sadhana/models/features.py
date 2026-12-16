"""Point-in-time features from the canonical tables, for one office.

Every feature for an event uses only what the office knew before that event. Two rules from the spec:
- language is used to pick the message language, never as a scoring input
- no zip code, neighborhood or sex, so scores cannot stand in for income, race or gender
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import Connection, text

HYGIENE_KINDS = ("new_patient", "recall_adult", "recall_child", "perio_maintenance")
MISSED = ("no_show", "late_cancel")


def _frame(conn: Connection, sql: str, **params) -> pd.DataFrame:
    result = conn.execute(text(sql), params)
    return pd.DataFrame(result.fetchall(), columns=list(result.keys()))


def load(conn: Connection) -> dict[str, pd.DataFrame]:
    """The tables the models read, already scoped to one office by the session. Sorted, so the same data trains
    the same model on every run (row order feeds the trees' sampling)."""
    patients = _frame(
        conn,
        """
        SELECT p.patient_id, p.household_id, p.birth_date, p.payer, p.secondary_payer, p.phone_type,
               p.email_on_file, p.sms_consent, p.marketing_consent, p.preferred_time, p.guardian_id,
               coalesce(pe.maintenance, false) AS perio_maintenance
        FROM patients p LEFT JOIN perio pe USING (patient_id)
        ORDER BY p.patient_id
        """,
    )
    appts = _frame(
        conn,
        """
        SELECT appt_id, patient_id, provider_id, "column", date, start, kind, booked_on, status, status_on, rebook_of
        FROM appointments
        ORDER BY appt_id
        """,
    )
    plan = _frame(
        conn,
        """
        SELECT plan_id, patient_id, tooth, code, priority, status, diagnosed_on, status_on, appt_id
        FROM treatment_plan
        ORDER BY plan_id
        """,
    )
    for col in ("birth_date",):
        patients[col] = pd.to_datetime(patients[col])
    for col in ("date", "booked_on", "status_on"):
        appts[col] = pd.to_datetime(appts[col])
    for col in ("diagnosed_on", "status_on"):
        plan[col] = pd.to_datetime(plan[col])
    appts["hour"] = appts["start"].map(lambda t: t.hour if t is not None else np.nan)
    return {"patients": patients, "appointments": appts, "plan": plan}


def office_cancelled(appts: pd.DataFrame, min_visits: int = 3) -> pd.Series:
    """Visits the office cancelled, not the patient: three or more of one provider's visits cancelled the morning
    of (a provider out sick, a storm closure), as practice software shows it. The forecast counts their hours as
    lost. Tried as a model feature fix too (left out of the patient's cancellations and rebookings): it did not
    move the office it was meant for and cost another a little, so the models still read them as before
    (docs/29_m26_rebooking_realism.md)."""
    out = pd.Series(False, index=appts.index)
    if appts.empty:
        return out
    same = appts["status"].eq("cancelled") & appts["status_on"].eq(appts["date"])
    n = appts[same].groupby(["date", "provider_id"])["appt_id"].transform("size")
    out.loc[n.index] = n >= min_visits
    return out


def _payer_type(payer: pd.Series) -> pd.Series:
    return np.select(
        [payer.eq("Cash"), payer.str.contains("Medicaid", na=False)], ["cash", "medicaid"], default="insured"
    )


def _patient_static(patients: pd.DataFrame) -> pd.DataFrame:
    out = patients[["patient_id", "birth_date", "perio_maintenance"]].copy()
    out["payer_type"] = _payer_type(patients["payer"])
    out["has_secondary"] = patients["secondary_payer"].fillna("").ne("").astype(int)
    out["cell_phone"] = patients["phone_type"].eq("cell").astype(int)
    out["email"] = patients["email_on_file"].fillna(False).astype(int)
    out["texts_ok"] = patients["sms_consent"].fillna(False).astype(int)
    out["is_child_record"] = patients["guardian_id"].fillna("").ne("").astype(int)
    out["perio_maintenance"] = out["perio_maintenance"].astype(int)
    return out


def _history(appts: pd.DataFrame, events: pd.DataFrame, at_col: str) -> pd.DataFrame:
    """For each event (patient_id, at), counts of that patient's visits resolved strictly before `at`."""
    past = appts[appts["status"].isin(("completed", *MISSED))][["patient_id", "date", "status"]]
    ev = pd.DataFrame({"patient_id": events["patient_id"].to_numpy(), "at": events[at_col].to_numpy()})
    ev["_row"] = np.arange(len(ev))
    merged = ev.merge(past, on="patient_id", how="inner")
    merged = merged[merged["date"] < merged["at"]]
    merged = merged.assign(
        completed=merged["status"].eq("completed"),
        no_show=merged["status"].eq("no_show"),
        late_cancel=merged["status"].eq("late_cancel"),
    )
    agg = merged.groupby("_row").agg(
        prior_visits=("status", "size"),
        prior_completed=("completed", "sum"),
        prior_no_shows=("no_show", "sum"),
        prior_late_cancels=("late_cancel", "sum"),
        last=("date", "max"),
        first=("date", "min"),
    )
    out = agg.reindex(np.arange(len(ev)))
    counts = ["prior_visits", "prior_completed", "prior_no_shows", "prior_late_cancels"]
    out[counts] = out[counts].fillna(0)
    at = pd.Series(ev["at"].to_numpy(), index=out.index)
    out["days_since_last_visit"] = (at - out["last"]).dt.days
    out["tenure_days"] = (at - out["first"]).dt.days
    # smoothed miss rate: two imaginary kept visits keep new patients from looking extreme
    out["prior_miss_rate"] = (out["prior_no_shows"] + out["prior_late_cancels"]) / (out["prior_visits"] + 2)
    out = out.drop(columns=["last", "first"])
    out.index = events.index
    return out


def _recent(appts: pd.DataFrame, events: pd.DataFrame, at_col: str) -> pd.DataFrame:
    """Recent behavior before `at`: was the last visit missed, misses in the last three, days since the last miss,
    and visits cancelled ahead of time."""
    past = appts[appts["status"].isin(("completed", "cancelled", *MISSED))][["patient_id", "date", "status_on",
                                                                             "status"]]  # fmt: skip
    ev = pd.DataFrame({"patient_id": events["patient_id"].to_numpy(), "at": events[at_col].to_numpy()})
    ev["_row"] = np.arange(len(ev))
    m = ev.merge(past, on="patient_id", how="inner")
    cancels = m[m["status"].eq("cancelled") & (m["status_on"] < m["at"])].groupby("_row").size()
    v = m[~m["status"].eq("cancelled") & (m["date"] < m["at"])].sort_values(["_row", "date"])
    v = v.assign(miss=v["status"].isin(MISSED).astype(int))
    last3 = v.groupby("_row").tail(3).groupby("_row")["miss"].sum()
    last = v.groupby("_row").tail(1).set_index("_row")["miss"]
    last_miss = v[v["miss"].eq(1)].groupby("_row")["date"].max()
    out = pd.DataFrame(index=np.arange(len(ev)))
    out["last_visit_missed"] = last.reindex(out.index).fillna(0)
    out["misses_last3"] = last3.reindex(out.index).fillna(0)
    at = pd.Series(ev["at"].to_numpy(), index=out.index)
    out["days_since_last_miss"] = (at - last_miss.reindex(out.index)).dt.days.fillna(9999).clip(upper=9999)
    out["prior_cancels"] = cancels.reindex(out.index).fillna(0)
    out.index = events.index
    return out


def missed_visit_frame(data: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """One row per appointment with point-in-time features; `missed` is set for visits already resolved."""
    appts = data["appointments"]
    rows = appts[appts["status"].isin(("completed", "scheduled", *MISSED))].copy()
    rows["missed"] = np.where(rows["status"].isin(MISSED), 1.0, np.where(rows["status"].eq("completed"), 0.0, np.nan))
    static = _patient_static(data["patients"])
    rows = rows.merge(static, on="patient_id", how="left")
    # what is known the day before the visit (or today, for visits further out): misses between booking and the
    # visit count; a recall booked six months ahead says little at booking time
    known = appts.loc[appts["status"].isin(("completed", *MISSED)), "date"].max() + pd.Timedelta(days=1)
    rows["seen_by"] = (rows["date"] - pd.Timedelta(days=1)).clip(upper=known)
    hist = _history(appts, rows, "seen_by")
    rows = pd.concat([rows, hist, _recent(appts, rows, "seen_by")], axis=1)
    rows["age"] = (rows["date"] - rows["birth_date"]).dt.days / 365.25
    rows["lead_days"] = (rows["date"] - rows["booked_on"]).dt.days
    rows["weekday"] = rows["date"].dt.day_of_week
    rows["month"] = rows["date"].dt.month
    rows["rebooked"] = rows["rebook_of"].fillna("").ne("").astype(int)
    rows["is_hygiene"] = rows["kind"].isin(HYGIENE_KINDS).astype(int)
    rows["is_new_patient"] = rows["kind"].eq("new_patient").astype(int)
    rows["is_emergency"] = rows["kind"].eq("emergency").astype(int)
    rows["is_treatment"] = rows["kind"].isin(("treatment", "srp", "followup")).astype(int)
    return rows


MISSED_FEATURES = [
    "age", "has_secondary", "cell_phone", "email", "texts_ok", "is_child_record", "perio_maintenance",
    "prior_visits", "prior_completed", "prior_no_shows", "prior_late_cancels", "prior_miss_rate",
    "days_since_last_visit", "tenure_days", "lead_days", "weekday", "month", "hour", "rebooked",
    "is_hygiene", "is_new_patient", "is_emergency", "is_treatment", "payer_cash", "payer_medicaid",
    "last_visit_missed", "misses_last3", "days_since_last_miss", "prior_cancels",
]  # fmt: skip


def recall_frame(data: dict[str, pd.DataFrame], snapshots: list[date], horizon_days: int = 60) -> pd.DataFrame:
    """One row per (patient, snapshot) where the patient is overdue for a cleaning with nothing booked.
    `booked` = they booked a cleaning within `horizon_days` on their own (NaN when that window is not over)."""
    appts = data["appointments"]
    hyg = appts[appts["kind"].isin(HYGIENE_KINDS)]
    done = hyg[hyg["status"].eq("completed")]
    static = _patient_static(data["patients"])
    frames = []
    for snap in snapshots:
        t = pd.Timestamp(snap)
        last = done[done["date"] < t].groupby("patient_id")["date"].max()
        live = hyg[(hyg["booked_on"] < t) & (hyg["date"] >= t)]
        live = live[~(live["status"].eq("cancelled") & (live["status_on"] < t))]
        has_booking = set(live["patient_id"])
        snap_df = static.merge(last.rename("last_cleaning"), left_on="patient_id", right_index=True)
        cycle = np.where(snap_df["perio_maintenance"].eq(1), 3, 6)
        due = snap_df["last_cleaning"] + pd.to_timedelta(cycle * 30.4 + 30, unit="D")
        snap_df = snap_df[(due < t) & ~snap_df["patient_id"].isin(has_booking)]
        snap_df = snap_df[(t - snap_df["last_cleaning"]).dt.days < 548]  # still an active patient
        snap_df = snap_df.assign(snapshot=t)
        future = hyg[(hyg["booked_on"] >= t) & (hyg["booked_on"] < t + pd.Timedelta(days=horizon_days))]
        booked = set(future["patient_id"])
        window_over = t + pd.Timedelta(days=horizon_days) <= appts["booked_on"].max()
        snap_df["booked"] = snap_df["patient_id"].isin(booked).astype(float) if window_over else np.nan
        frames.append(snap_df)
    rows = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if rows.empty:
        return rows
    hist = _history(appts, rows, "snapshot")
    rows = pd.concat([rows, hist], axis=1)
    rows["age"] = (rows["snapshot"] - rows["birth_date"]).dt.days / 365.25
    rows["days_overdue"] = (rows["snapshot"] - rows["last_cleaning"]).dt.days
    rows["month"] = rows["snapshot"].dt.month
    return rows


RECALL_FEATURES = [
    "age", "has_secondary", "cell_phone", "email", "texts_ok", "is_child_record", "perio_maintenance",
    "prior_visits", "prior_completed", "prior_no_shows", "prior_late_cancels", "prior_miss_rate",
    "days_since_last_visit", "tenure_days", "days_overdue", "month", "payer_cash", "payer_medicaid",
]  # fmt: skip


def churn_frame(data: dict[str, pd.DataFrame], snapshots: list[date], horizon_days: int = 365) -> pd.DataFrame:
    """One row per (patient, snapshot) for active patients: a completed visit in the 18 months before. `churned` =
    no completed visit in the next `horizon_days` (NaN when that window is not over yet)."""
    appts = data["appointments"]
    done = appts[appts["status"].eq("completed")]
    last_day = done["date"].max()
    plan = data["plan"]
    static = _patient_static(data["patients"])
    households = data["patients"][["patient_id", "household_id"]]
    frames = []
    for snap in snapshots:
        t = pd.Timestamp(snap)
        before = done[done["date"] < t]
        last = before.groupby("patient_id")["date"].max()
        active = last[(t - last).dt.days <= 548]
        if active.empty:
            continue
        snap_df = static[static["patient_id"].isin(active.index)].assign(snapshot=t)
        after = set(done[(done["date"] >= t) & (done["date"] < t + pd.Timedelta(days=horizon_days))]["patient_id"])
        over = t + pd.Timedelta(days=horizon_days) <= last_day
        snap_df["churned"] = (~snap_df["patient_id"].isin(after)).astype(float) if over else np.nan
        live = appts[(appts["booked_on"] < t) & (appts["date"] >= t)]
        live = live[~(live["status"].eq("cancelled") & (live["status_on"] < t))]
        snap_df["has_booking"] = snap_df["patient_id"].isin(set(live["patient_id"])).astype(int)
        # the rest of the household: share still active (families move and switch dentists together)
        hh = households.merge(last.rename("hh_last"), left_on="patient_id", right_index=True, how="left")
        hh["hh_active"] = ((t - hh["hh_last"]).dt.days <= 548).astype(int)
        size = hh.groupby("household_id")["patient_id"].transform("size")
        act = hh.groupby("household_id")["hh_active"].transform("sum")
        hh["household_others"] = size - 1
        hh["household_others_active"] = np.where(size > 1, (act - hh["hh_active"]) / (size - 1).clip(lower=1), 1.0)
        snap_df = snap_df.merge(hh[["patient_id", "household_others", "household_others_active"]], on="patient_id")
        p = plan[plan["diagnosed_on"] < t]
        declined = p[p["status"].eq("declined") & (p["status_on"] < t)].groupby("patient_id").size()
        open_ = p[~p["status"].isin(("completed", "declined", "referred")) | (p["status_on"] >= t)]
        snap_df["declined_items"] = snap_df["patient_id"].map(declined).fillna(0)
        snap_df["open_items"] = snap_df["patient_id"].map(open_.groupby("patient_id").size()).fillna(0)
        frames.append(snap_df)
    rows = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if rows.empty:
        return rows
    rows = pd.concat([rows, _history(appts, rows, "snapshot"), _recent(appts, rows, "snapshot")], axis=1)
    rows["age"] = (rows["snapshot"] - rows["birth_date"]).dt.days / 365.25
    return rows


CHURN_FEATURES = [
    "age", "has_secondary", "cell_phone", "email", "texts_ok", "is_child_record", "perio_maintenance",
    "prior_visits", "prior_completed", "prior_no_shows", "prior_late_cancels", "prior_miss_rate",
    "days_since_last_visit", "tenure_days", "last_visit_missed", "misses_last3", "days_since_last_miss",
    "prior_cancels", "has_booking", "household_others", "household_others_active", "declined_items", "open_items",
    "payer_cash", "payer_medicaid",
]  # fmt: skip


def uplift_frame(data: dict[str, pd.DataFrame], events: pd.DataFrame) -> pd.DataFrame:
    """Features for outreach targets: one row per event (patient_id, `at` = the day picked, segment), as known the
    day before. The same history as the other models plus open and declined treatment and the segment."""
    static = _patient_static(data["patients"])
    rows = events.reset_index(drop=True).merge(static, on="patient_id", how="left")
    rows["at"] = pd.to_datetime(rows["at"])
    plan = data["plan"]
    declined, open_ = np.zeros(len(rows)), np.zeros(len(rows))
    for t, idx in rows.groupby("at").groups.items():
        p = plan[plan["diagnosed_on"] < t]
        d = p[p["status"].eq("declined") & (p["status_on"] < t)].groupby("patient_id").size()
        o = p[~p["status"].isin(("completed", "declined", "referred")) | (p["status_on"] >= t)].groupby("patient_id")
        pids = rows.loc[idx, "patient_id"]
        declined[idx] = pids.map(d).fillna(0).to_numpy()
        open_[idx] = pids.map(o.size()).fillna(0).to_numpy()
    rows["declined_items"], rows["open_items"] = declined, open_
    rows = pd.concat([rows, _history(data["appointments"], rows, "at"), _recent(data["appointments"], rows, "at")],
                     axis=1)  # fmt: skip
    rows["age"] = (rows["at"] - rows["birth_date"]).dt.days / 365.25
    rows["days_since_last_visit"] = rows["days_since_last_visit"].fillna(3650).clip(upper=3650)
    rows["tenure_days"] = rows["tenure_days"].fillna(0)
    for seg in ("new", "lapsed"):
        rows[f"segment_{seg}"] = rows["segment"].eq(seg).astype(int)
    return with_payer_dummies(rows)


UPLIFT_FEATURES = [
    "age", "cell_phone", "email", "texts_ok", "is_child_record", "perio_maintenance", "has_secondary",
    "prior_completed", "prior_miss_rate", "days_since_last_visit", "tenure_days", "misses_last3", "prior_cancels",
    "declined_items", "open_items", "segment_new", "segment_lapsed", "payer_cash", "payer_medicaid",
]  # fmt: skip


def with_payer_dummies(rows: pd.DataFrame) -> pd.DataFrame:
    rows = rows.copy()
    rows["payer_cash"] = rows["payer_type"].eq("cash").astype(int)
    rows["payer_medicaid"] = rows["payer_type"].eq("medicaid").astype(int)
    return rows


def cosmetic_frame(data: dict[str, pd.DataFrame], today: date, cosmetic_codes: list[str]) -> pd.DataFrame:
    """One row per adult who opted in to hear about cosmetic options and has a completed visit, as of today.
    `interested` = a cosmetic item on their chart (asked about whitening, straightening or veneers). Features leave
    every cosmetic item out, so the model learns who is likely interested before they ask. Patients who did not opt
    in are never scored or used for training."""
    t = pd.Timestamp(today)
    pats = data["patients"]
    static = _patient_static(pats[pats["marketing_consent"].fillna(False).astype(bool)])
    static["age"] = (t - static["birth_date"]).dt.days / 365.25
    appts = data["appointments"]
    seen = set(appts[appts["status"].eq("completed") & (appts["date"] < t)]["patient_id"])
    rows = static[(static["age"] >= 18) & static["patient_id"].isin(seen)].reset_index(drop=True)
    if rows.empty:
        return rows
    rows["at"] = t
    plan = data["plan"][data["plan"]["diagnosed_on"] < t]
    cosmetic = plan["code"].isin(cosmetic_codes) | plan["priority"].eq("cosmetic")
    rows["interested"] = rows["patient_id"].isin(set(plan[cosmetic]["patient_id"])).astype(int)
    other = plan[~cosmetic]
    decided = other[other["status"].isin(("accepted", "scheduled", "completed", "declined"))]
    took = decided[~decided["status"].eq("declined")]
    elective = other[other["priority"].isin(("elective", "cosmetic"))]

    def count(df: pd.DataFrame) -> pd.Series:
        return rows["patient_id"].map(df.groupby("patient_id").size()).fillna(0)

    rows["plan_items"] = count(other)
    rows["accepted_items"] = count(took)
    rows["declined_items"] = count(decided[decided["status"].eq("declined")])
    rows["accept_share"] = (rows["accepted_items"] + 1) / (count(decided) + 2)  # smoothed, like the miss rate
    rows["elective_items"] = count(elective)
    rows["elective_accepted"] = count(elective[elective["status"].isin(("accepted", "scheduled", "completed"))])
    rows = pd.concat([rows, _history(appts, rows, "at")], axis=1)
    rows["days_since_last_visit"] = rows["days_since_last_visit"].fillna(3650).clip(upper=3650)
    rows["tenure_days"] = rows["tenure_days"].fillna(0)
    return with_payer_dummies(rows)


COSMETIC_FEATURES = [
    "age", "has_secondary", "email", "perio_maintenance", "prior_visits", "prior_completed", "prior_miss_rate",
    "days_since_last_visit", "tenure_days", "plan_items", "accepted_items", "declined_items", "accept_share",
    "elective_items", "elective_accepted",
]  # fmt: skip
# No payer type here: in the other models it is about how a visit gets paid, but for who hears about cosmetic options
# it stands in for income, and options are never steered by income (same reason as zip and neighborhood)


OPEN_STATUSES = ("proposed", "accepted")
BOOK_WITHIN_DAYS = 90


def treatment_frame(
    data: dict[str, pd.DataFrame], fees: dict[str, float], classes: dict[str, str], patient_cost: dict[tuple, float]
) -> pd.DataFrame:
    """One row per diagnosed treatment item (referred-out work excluded). `booked` = an appointment for it was
    booked within 90 days of diagnosis, under the office's usual follow-up; NaN while that window is open.
    `patient_cost` maps (payer, code) to the patient's estimated share."""
    plan = data["plan"]
    appts = data["appointments"]
    rows = plan[plan["status"].ne("referred") & plan["diagnosed_on"].notna()].copy()
    booked_on = appts.set_index("appt_id")["booked_on"]
    rows["first_booked_on"] = rows["appt_id"].map(booked_on)
    static = _patient_static(data["patients"])
    payer = data["patients"].set_index("patient_id")["payer"]
    rows = rows.merge(static, on="patient_id", how="left")
    rows["payer"] = rows["patient_id"].map(payer)
    first_known, last_known = appts["booked_on"].min(), appts["booked_on"].max()
    window_end = rows["diagnosed_on"] + pd.Timedelta(days=BOOK_WITHIN_DAYS)
    done = rows["first_booked_on"].notna() & (rows["first_booked_on"] <= window_end)
    # no label before the appointment history starts: a booking for a plan older than the export is not in it, so
    # the plan would read as never booked (every item before the history read "no" in the small-office study)
    seen = (window_end <= last_known) & (rows["diagnosed_on"] >= first_known)
    rows["booked"] = np.where(seen, done.astype(float), np.nan)
    # what the patient saw at diagnosis
    rows["fee"] = rows["code"].map(fees).fillna(0.0)
    keys = zip(rows["payer"], rows["code"], rows["fee"], strict=True)
    rows["patient_cost"] = [patient_cost.get((p, c), f) for p, c, f in keys]
    cls = rows["code"].map(classes).fillna("basic")
    for c in ("preventive", "basic", "major", "none"):
        rows[f"class_{c}"] = cls.eq(c).astype(int)
    rows["urgent"] = rows["priority"].eq("urgent").astype(int)
    rows["elective"] = rows["priority"].isin(("elective", "cosmetic")).astype(int)
    same_day = rows.groupby(["patient_id", "diagnosed_on"])
    rows["plan_items_that_day"] = same_day["plan_id"].transform("size")
    rows["plan_value_that_day"] = same_day["fee"].transform("sum")
    rows["plan_cost_that_day"] = same_day["patient_cost"].transform("sum")
    rows["month"] = rows["diagnosed_on"].dt.month
    rows["age"] = (rows["diagnosed_on"] - rows["birth_date"]).dt.days / 365.25
    hist = _history(appts, rows, "diagnosed_on")
    rows = pd.concat([rows, hist], axis=1)
    prior = _prior_acceptance(rows)
    return pd.concat([rows, prior], axis=1)


def _prior_acceptance(rows: pd.DataFrame) -> pd.DataFrame:
    """How often this patient booked earlier work, counting only bookings made before this diagnosis."""
    left = pd.DataFrame({"patient_id": rows["patient_id"].to_numpy(), "at": rows["diagnosed_on"].to_numpy()})
    left["_row"] = np.arange(len(left))
    right = rows[["patient_id", "diagnosed_on", "first_booked_on"]]
    m = left.merge(right, on="patient_id")
    m = m[m["diagnosed_on"] < m["at"]]
    m = m.assign(was_booked=m["first_booked_on"].notna() & (m["first_booked_on"] < m["at"]))
    agg = m.groupby("_row").agg(prior_items=("was_booked", "size"), prior_items_booked=("was_booked", "sum"))
    out = agg.reindex(np.arange(len(left))).fillna(0)
    out["prior_accept_rate"] = (out["prior_items_booked"] + 1) / (out["prior_items"] + 2)
    out.index = rows.index
    return out


TREATMENT_FEATURES = [
    "age", "has_secondary", "cell_phone", "email", "texts_ok", "is_child_record", "perio_maintenance",
    "prior_visits", "prior_miss_rate", "days_since_last_visit", "tenure_days",
    "fee", "patient_cost", "class_preventive", "class_basic", "class_major", "class_none", "urgent", "elective",
    "plan_items_that_day", "plan_value_that_day", "plan_cost_that_day", "month",
    "prior_items", "prior_accept_rate", "payer_cash", "payer_medicaid",
]  # fmt: skip
