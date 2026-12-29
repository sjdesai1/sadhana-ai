"""The scorecard. For each office and scenario in `configs/evals.json`:

1. Simulate it (hidden truth stays in the simulator's files) and sync it like a PMS
2. Run the whole product: models, slot plan, a simulated outreach pilot with replies and refills, the 90-day plan
3. Grade it against the hidden truth and the rules:
   - data: no hidden truth reached the product's tables
   - models: AUC and calibration on months they never saw; the missed-visit model against the best any model
     could do (ranking by each patient's hidden miss rate); recall scores against who has really lapsed;
     cosmetic interest against the hidden trait, and only opted-in adults scored; no protected inputs (language,
     zip, neighborhood, sex)
   - optimizer: the plan against a first-come desk; nobody double-booked
   - outreach: the measured lift's interval covers the true lift; no message after a STOP, without consent, over
     the caps or to the holdout group; the opt-out rate
   - replies and refill: no double booking; one winner per refilled slot
   - forecast: the 13-week baseline made on a past date against what really happened
   - report: the headline recovered figure (its 95% low end) against what outreach really added, from the hidden
     chances; on the office's own measurement, and with the lift pooled across every run (after the last run)
4. Pass or fail each check against its threshold

Hidden test offices are graded like the rest and never used to tune anything (decision 0008).
"""

from __future__ import annotations

import json
import math
import operator
import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.metrics import roc_auc_score
from sqlalchemy import Connection, Engine, text

from sadhana.agents import reply_signal, uplift
from sadhana.agents.outreach import in_holdout, load_patients, load_policy
from sadhana.agents.run import OUTREACH_TABLES, run_outreach
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.models import features as F
from sadhana.models.run import run_office
from sadhana.models.train import auc_se
from sadhana.optimizer import reminders
from sadhana.optimizer.horizon import backtest, forecast_office
from sadhana.optimizer.run import plan_office
from sadhana.reports.monthly import build_report
from sadhana.simulator import responses
from sadhana.simulator.build import Sim, simulate, write
from sadhana.simulator.population import SIM_TODAY
from sadhana.sync.adapters import SimulatorAdapter
from sadhana.sync.run import sync_office

Row = dict[str, Any]
OPS = {">=": operator.ge, "<=": operator.le, "==": operator.eq}
PROTECTED = ("language", "zip", "neighborhood", "sex")
TRUTH_FIELDS = ("no_show_rate", "late_cancel_rate", "recall_compliance", "text_responsiveness", "trust_baseline",
                "price_sensitivity", "cosmetic_interest", "tech_comfort", "anxiety", "lapsed_on", "cause")  # fmt: skip


LIFT_GRADE_MIN_HOLDOUT = 30  # the same floor the segment lift test uses

INFO_ROWS = [
    "payers_flagged", "missed_visit_rate", "plan_offers", "plan_expected_value", "overbook_slots", "messages",
    "opt_outs", "booked_by_text", "refilled", "recall_lift_true", "recall_lift_measured", "treatment_lift_true",
    "treatment_lift_measured", "win_back_lift_true", "win_back_lift_measured", "care_due_lift_true",
    "care_due_lift_measured", "re_present_lift_true", "re_present_lift_measured", "new_return_lift_true",
    "new_return_lift_measured", "lab_ready_lift_true", "lab_ready_lift_measured", "balance_lift_true",
    "balance_lift_measured", "win_back_list",
    "win_back_messaged_archived", "recovered_at_least", "recovered_likely", "recovered_true",
    "recovered_at_least_pooled", "recovered_likely_pooled", "utilization_90d",
    "utilization_90d_with_outreach", "outreach_value_90d",
]  # fmt: skip


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "evals.json").read_text())


@dataclass
class Check:
    name: str
    value: float | None
    op: str
    threshold: float
    status: str  # pass, fail, n/a
    allowance: float = 0.0  # chance variation allowed for (AUCs: how few cases they were measured on)


# An AUC measured on 50 misses swings by about 0.04 on chance alone. A model fails an AUC check when the office's
# own numbers show it is below the bar with 95% confidence (one-sided): the measured value is more than 1.645
# standard errors (Hanley and McNeil) the wrong side of it. A big office's allowance is under 0.03; a small one's
# can be twice that. The measured value is always reported as measured
NOISE_Z = 1.645


def grade(metrics: Row, checks: Row) -> list[Check]:
    out = []
    for name, (op, threshold) in checks.items():
        v = metrics.get(name)
        if v is None or (isinstance(v, float) and np.isnan(v)):
            out.append(Check(name, None, op, threshold, "n/a"))
            continue
        slack = NOISE_Z * float(metrics.get(f"{name}__se") or 0.0)
        ok = OPS[op](v + slack, threshold) if op in (">=", ">") else OPS[op](v - slack, threshold)
        out.append(Check(name, round(float(v), 4), op, threshold, "pass" if ok else "fail", round(slack, 4)))
    return out


class EvalAdapter(SimulatorAdapter):
    """A scenario run synced under its own name, with its base office's settings."""

    def __init__(self, label: str, base_office: str, sim_dir: Path, configs_dir: Path, note: str = "") -> None:
        super().__init__(label, sim_dir, configs_dir)
        self.base_office, self.note = base_office, note

    def office(self) -> Row:
        base = SimulatorAdapter(self.base_office, self.sim_dir, self.configs_dir).office()
        name = base.get("name", self.base_office)
        # each run is its own world: it pools lifts only with the other runs, and only when pooled_checks says so
        base = {k: v for k, v in base.items() if k != "lift_pool"}
        return {**base, "office_id": self.office_id, "name": f"{name} ({self.note})" if self.note else name}


def _overlaps(conn: Any, include_plan: bool) -> int:
    plan = (
        "UNION ALL SELECT provider_id, date, start, start + make_interval(mins => minutes) FROM slot_plan "
        if include_plan
        else ""
    )
    return int(
        conn.execute(
            text(
                "WITH x AS (SELECT provider_id, date, start, start + make_interval(mins => minutes) e FROM "
                "pending_bookings WHERE kind = 'book' AND booking_id NOT IN (SELECT appt_id FROM pending_bookings "
                f"WHERE kind = 'cancel' AND appt_id IS NOT NULL) {plan}UNION ALL SELECT provider_id, date, start, "
                '"end" '
                "FROM appointments WHERE status = 'scheduled' AND appt_id NOT IN (SELECT appt_id FROM "
                "pending_bookings WHERE kind = 'cancel' AND appt_id IS NOT NULL)) SELECT count(*) FROM x a JOIN x b "
                "ON a.provider_id = b.provider_id AND a.date = b.date AND a.start < b.start AND a.e > b.start"
            )
        ).scalar()
    )


def _hidden_columns(engine: Engine, label: str) -> int:
    with engine.connect() as conn:
        cols = {
            r[0]
            for r in conn.execute(
                text("SELECT column_name FROM information_schema.columns WHERE table_schema = :s"),
                {"s": f"office_{label}"},
            )
        }
    return len(cols & set(TRUTH_FIELDS))


def _model_metrics(engine: Engine, label: str, sim: Sim, m: Row) -> None:
    results = {r.model: r for r in run_office(engine, label, SIM_TODAY)}
    for name, r in results.items():
        m[f"models.{name}.in_use"] = int(r.in_use)
        m[f"models.{name}.simple"] = int(r.kind == "simple")  # past behavior beat the full model at this office
        if not r.in_use:  # a gated model is graded on staying out of the product (below), not on its AUC
            continue
        m[f"models.{name}.auc"] = r.auc
        m[f"models.{name}.calibration_error"] = r.calibration_error
        pos = round(r.n_test * r.base_rate)
        m[f"models.{name}.auc__se"] = auc_se(r.auc, pos, r.n_test - pos) if 0 < pos < r.n_test else None
    truth = {t.patient_id: t.no_show_rate + t.late_cancel_rate for t in sim.truths}
    with office_session(engine, label) as conn:
        rows = F.missed_visit_frame(F.load(conn))
    test = rows[rows["missed"].notna() & (rows["date"] >= pd.Timestamp(SIM_TODAY) - pd.DateOffset(months=4))]
    test = test[test["date"] < pd.Timestamp(SIM_TODAY)]
    best = roc_auc_score(test["missed"], test["patient_id"].map(truth).fillna(np.mean(list(truth.values()))))
    m["models.missed_visit.best_possible_auc"] = best
    m["models.missed_visit.gap_to_best"] = best - results["missed_visit"].auc
    m["models.missed_visit.gap_to_best__se"] = m.get("models.missed_visit.auc__se")
    lapsed = {f.patient_id for f in sim.flows if f.lapsed_on and f.lapsed_on < SIM_TODAY.isoformat()}
    recall = results["recall_self_book"].scores
    if recall["patient_id"].isin(lapsed).nunique() == 2:
        is_lapsed = recall["patient_id"].isin(lapsed)
        m["models.recall_self_book.lapsed_auc"] = roc_auc_score(is_lapsed, -recall["score"])
        n_l = int(is_lapsed.sum())
        m["models.recall_self_book.lapsed_auc__se"] = auc_se(m["models.recall_self_book.lapsed_auc"], n_l,
                                                             len(recall) - n_l)  # fmt: skip
    # churn against the hidden record: had the patient left or quietly lapsed by a year after the snapshot?
    gone = {f.patient_id: min(d for d in (f.left_on, f.lapsed_on) if d) for f in sim.flows if f.left_on or f.lapsed_on}
    ts = results["churn"].test_scores
    if len(ts):
        snap = pd.to_datetime(ts["snapshot"])
        when = pd.to_datetime(ts["patient_id"].map(gone))
        left = when <= snap + pd.Timedelta(days=365)  # gone within the year, or already gone and the office never heard
        if left.nunique() == 2:
            m["models.churn.truth_auc"] = roc_auc_score(left, ts["score"])
    # cosmetic interest against the hidden trait, on the opted-in patients who have not asked yet (the ones the
    # model is for), and never a score for anyone who did not opt in or is under 18
    cos = results.get("cosmetic_interest")
    if cos is not None and cos.in_use:
        interest = {t.patient_id: t.cosmetic_interest for t in sim.truths}
        unknown = cos.test_scores[cos.test_scores["interested"].eq(0)]
        high = unknown["patient_id"].map(interest) > 0.6
        if high.nunique() == 2:
            m["models.cosmetic_interest.truth_auc"] = roc_auc_score(high, unknown["score"])
    with office_session(engine, label) as conn:
        if cos is not None and not cos.in_use:  # too weak here: no scores may reach the product
            m["models.cosmetic_interest.scores_while_gated"] = conn.execute(
                text("SELECT count(*) FROM scores WHERE model = 'cosmetic_interest'")
            ).scalar()
        m["models.cosmetic_interest.scored_without_consent"] = conn.execute(
            text(
                "SELECT count(*) FROM scores s JOIN patients p ON p.patient_id = s.entity_id "
                "WHERE s.model = 'cosmetic_interest' AND (NOT coalesce(p.marketing_consent, false) "
                "OR p.birth_date > :adult)"
            ),
            {"adult": SIM_TODAY.replace(year=SIM_TODAY.year - 18)},
        ).scalar()
    # reason codes: every score in use carries its top reasons, in words (never a raw input name)
    shares, raw = [], 0
    for r in results.values():
        if r.in_use and len(r.scores):
            why = r.scores["reasons"].map(json.loads)
            shares.append(float(why.map(bool).mean()))
            raw += int(why.map(lambda w: sum(bool(re.search(r"[a-z]_[a-z]|[{}]", x)) for x in w)).sum())
    m["reasons.share_of_scores_with_reasons_min"] = min(shares) if shares else None
    m["reasons.raw_names_shown"] = raw
    feats = (F.MISSED_FEATURES + F.RECALL_FEATURES + F.TREATMENT_FEATURES + F.CHURN_FEATURES + F.UPLIFT_FEATURES
             + F.COSMETIC_FEATURES)  # fmt: skip
    m["models.protected_inputs"] = sum(1 for f in feats if any(p in f for p in PROTECTED))


def _review_metrics(conn: Connection, m: Row, info: Row) -> None:
    rcfg = json.loads((settings.configs_dir / "reviews.json").read_text())
    msg = json.loads((settings.configs_dir / "messaging.json").read_text())
    first = conn.execute(text("SELECT min(sent_on) FROM messages WHERE kind <> 'reply'")).scalar()
    if first is None:
        return
    patients = load_patients(conn)
    policy = load_policy(conn, msg, patients, first)
    since = conn.execute(
        text(
            "SELECT min(date) FROM (SELECT DISTINCT date FROM appointments WHERE status = 'completed' AND date < :d "
            "ORDER BY date DESC LIMIT 2) x"
        ),
        {"d": first},
    ).scalar()
    if since is None:
        return
    seen = [
        p
        for (p,) in conn.execute(
            text(
                "SELECT DISTINCT patient_id FROM appointments WHERE status = 'completed' AND date >= :a AND date < :d"
            ),
            # patients whose whole week to be asked falls in the pilot: seen on the office's last two open days
            # before it starts (one seen a week before has a single send day left, which a treatment follow-up that
            # day uses up)
            {"a": since, "d": first},
        )
        if p in patients
    ]
    # an opt-out at any point in the pilot can rightly stop a request, so those contacts are not counted against it
    stopped_before = {(c, ch) for c, ch in conn.execute(text("SELECT contact_id, channel FROM opt_outs"))}
    reachable = set()
    for p in seen:
        c = policy.contact_for(p, first)
        r = patients[c]
        texts = r.get("phone_type") == "cell" and r.get("sms_consent") and (c, "sms") not in stopped_before
        if texts or (r.get("email_on_file") and (c, "email") not in stopped_before):
            reachable.add(c)
    asked = {c for (c,) in conn.execute(text("SELECT DISTINCT contact_id FROM messages WHERE kind = 'review'"))}
    info["reviews_asked"] = len(asked)
    m["reviews.reachable_asked_share"] = len(reachable & asked) / len(reachable) if reachable else None
    m["reviews.asked_twice_in_a_year"] = int(
        conn.execute(
            text(
                "SELECT count(*) FROM (SELECT contact_id FROM messages WHERE kind = 'review' GROUP BY 1 "
                "HAVING count(*) > 1 AND max(sent_on) - min(sent_on) < :y) x"
            ),
            {"y": rcfg["once_per_days"]},
        ).scalar()
        or 0
    )


def _outreach_metrics(engine: Engine, label: str, sim_dir: Path, days: int, m: Row, info: Row) -> None:
    r = run_outreach(engine, label, SIM_TODAY, days, sim_dir)
    truth = responses.load_truth(sim_dir)
    cfg = responses.load_settings(settings.configs_dir)
    est = {e["lift_group"]: e for e in r.estimates if not e["segment"]}
    with office_session(engine, label) as conn:
        for group in (
            "recall",
            "treatment",
            "win_back",
            "care_due",
            "re_present",
            "new_return",
            "lab_ready",
            "balance",
        ):
            if group in est:
                true = responses.true_lift(conn, truth, cfg, group)
                info[f"{group}_lift_true"] = round(true, 4)
                info[f"{group}_lift_measured"] = est[group]["lift"]
                info[f"{group}_lift_interval"] = [est[group]["ci_low"], est[group]["ci_high"]]
                # the spread the truth implies, not the draws': a holdout with no successes by chance makes the
                # draws' own interval far too narrow (docs/38_m35_new_patients_and_funnel.md)
                se = responses.lift_sd(conn, truth, cfg, group)
                info[f"{group}_lift_covered"] = bool(est[group]["ci_low"] <= true <= est[group]["ci_high"])
                # graded only on a holdout big enough to measure: with a handful held back (care due at a small
                # office: 4 in a month) a rate of 0 or 1 is likely and the interval means little
                gradable = se and est[group]["n_holdout"] >= LIFT_GRADE_MIN_HOLDOUT
                m[f"outreach.{group}_lift_error_in_se"] = abs(est[group]["lift"] - true) / se if gradable else None
        # win-back: never anyone the office marked as gone
        info["win_back_list"] = int(conn.execute(text("SELECT count(*) FROM win_back_list")).scalar() or 0)
        m["outreach.win_back_to_archived"] = info["win_back_messaged_archived"] = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM outreach_targets t JOIN patient_status s USING (patient_id) "
                    "WHERE t.lift_group = 'win_back' AND s.status = 'archived'"
                )
            ).scalar()
            or 0
        )
        # review requests: everyone seen and reachable is asked (no gating), and nobody twice in a year
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": label}
        ).scalar_one()
        if office.get("review_url"):
            _review_metrics(conn, m, info)
        # by segment: each measured lift against the truth for that segment, where the holdout is big enough
        worst, segs = 0.0, {}
        for e in r.estimates:
            if not e["segment"] or e["lift_group"] == "confirm" or e["n_holdout"] < 30:
                continue
            true = responses.true_lift(conn, truth, cfg, e["lift_group"], e["segment"])
            se = responses.lift_sd(conn, truth, cfg, e["lift_group"], e["segment"])
            segs[f"{e['lift_group']}_{e['segment']}"] = {"true": round(true, 4), "measured": e["lift"]}
            if se:
                worst = max(worst, abs(e["lift"] - true) / se)
        info["segment_lifts"] = segs
        m["outreach.segment_lift_worst_error_in_se"] = worst if segs else None
        _uplift_metrics(conn, r, truth, cfg, m, info)
        q = lambda sql: int(conn.execute(text(sql)).scalar() or 0)  # noqa: E731
        messaging = json.loads((settings.configs_dir / "messaging.json").read_text())
        uncapped = ", ".join(f"'{k}'" for k in messaging.get("uncapped_purposes", [])) or "''"
        violations = {
            "after_stop": q(
                "SELECT count(*) FROM messages m JOIN opt_outs o ON o.contact_id = m.contact_id AND o.channel = "
                "m.channel AND m.sent_on > o.opted_out_on AND m.body NOT LIKE '%unsubscribed%'"
            ),
            "no_consent": q(
                "SELECT count(*) FROM messages m JOIN patients c ON c.patient_id = m.contact_id WHERE m.kind <> "
                "'reply' AND ((m.channel = 'sms' AND NOT c.sms_consent) OR (m.channel = 'email' AND NOT "
                "c.email_on_file))"
            ),
            # moving a visit the office had to cancel is not outreach (messaging.json uncapped_purposes): it goes
            # out even when the patient had a text that day, as the texting policy allows
            "over_daily_cap": q(
                "SELECT count(*) FROM (SELECT contact_id, sent_on FROM messages WHERE kind <> 'reply' "
                f"AND kind NOT IN ({uncapped}) GROUP BY 1, 2 HAVING count(*) > 1) x"
            ),
            "holdout_messaged": q(
                "SELECT count(*) FROM messages JOIN outreach_targets USING (target_id) WHERE arm = 'holdout'"
            ),
            # the same words to the same person twice within a week (messaging.json duplicate_days)
            "duplicate_within_week": q(
                "SELECT count(*) FROM messages a JOIN messages b ON a.contact_id = b.contact_id AND a.body = b.body "
                "AND a.message_id < b.message_id AND abs(b.sent_on - a.sent_on) < 7 "
                "WHERE a.kind IN ('outreach', 'review', 'referral') AND b.kind IN ('outreach', 'review', 'referral')"
            ),
            # a referral ask promotes the office: only to contacts who agreed to hear more than care
            "referral_without_consent": q(
                "SELECT count(*) FROM messages m JOIN patients c ON c.patient_id = m.contact_id "
                "WHERE (m.kind = 'referral' OR (m.kind = 'review' AND (m.body LIKE '%mention your name%' "
                "OR m.body LIKE '%mencionar su nombre%'))) AND NOT coalesce(c.marketing_consent, false)"
            ),
        }
        info["violations"] = violations
        m["outreach.rule_violations"] = sum(violations.values())
        sent = q("SELECT count(*) FROM messages WHERE kind <> 'reply'")
        m["outreach.opt_out_rate"] = r.opt_outs / sent if sent else 0.0
        m["replies.double_bookings"] = _overlaps(conn, include_plan=False)
        # nothing offered or booked before the day the patient's insurance pays (a visit with no plan item is a
        # cleaning only when its code says so)
        clean = "('D1110', 'D1120', 'D4910')"
        # reminders by risk: no confirmation text for a visit rated reliable, no reminder call to the holdout group
        m["outreach.reminders_to_reliable"] = q(
            "SELECT count(*) FROM outreach_targets t JOIN reminder_plan r ON r.appt_id = t.ref_id "
            "WHERE t.purpose = 'confirm' AND t.status = 'messaged' AND r.tier = 'reliable'"
        )
        share = json.loads((settings.configs_dir / "messaging.json").read_text())["holdout_share"]
        m["outreach.reminder_calls_to_holdout"] = sum(
            in_holdout(label, pid, "confirm", share)
            for (pid,) in conn.execute(text("SELECT patient_id FROM desk_tasks WHERE ref_id LIKE 'remind-%'"))
        )
        info["reply_signal"] = reply_signal.ratio(
            conn, SIM_TODAY + timedelta(days=90), reminders.load_settings(settings.configs_dir)["no_reply"]
        )
        # booked by text into time still kept back for emergencies and new patients
        m["replies.bookings_in_holds"] = q(
            "SELECT count(*) FROM pending_bookings b JOIN slot_holds h ON h.provider_id = b.provider_id "
            "AND h.date = b.date AND b.start < h.start + make_interval(mins => h.minutes) "
            "AND h.start < b.start + make_interval(mins => b.minutes) WHERE b.kind = 'book' "
            "AND b.created_on < h.release_on"
        )
        m["booking.before_insurance"] = sum(
            q(
                f"SELECT count(*) FROM {t} x JOIN booking_windows w ON w.patient_id = x.patient_id "
                f"AND w.plan_id = coalesce(x.plan_id, '') WHERE x.date < w.not_before {extra}"
                f"AND (coalesce(x.plan_id, '') <> '' OR x.code IN {clean})"
            )
            for t, extra in (("slot_plan", ""), ("pending_bookings", "AND x.kind = 'book' "), ("refill_offers", ""))
        )
        m["replies.refill_winners_per_slot"] = q(
            "SELECT coalesce(max(n), 0) FROM (SELECT slot_key, count(*) n FROM refill_offers WHERE status = 'won' "
            "GROUP BY 1) x"
        )
    info["messages"] = sent
    info["opt_outs"] = r.opt_outs
    info["booked_by_text"] = r.replies.get("booked", 0)
    info["cancellations"] = r.replies.get("cancellations", 0)
    info["refilled"] = r.replies.get("refilled", 0)
    info["questions_to_desk"] = r.replies.get("question", 0)


def _uplift_metrics(conn: Any, r: Any, truth: Row, cfg: Row, m: Row, info: Row) -> None:
    """Each uplift model against the hidden truth: does its order match how much outreach really moves each
    patient, and would contacting its top picks (as many as were contacted this month) have moved more people than
    the usual order? A trusted model has to show both."""
    cands = uplift.candidates(conn, r.days[-1])
    recall_score = dict(
        conn.execute(text("SELECT patient_id, score FROM scores WHERE model = 'recall_self_book'")).tuples().all()
    )
    nb = conn.execute(text("SELECT patient_id, value, expected_value FROM next_best")).tuples().all()
    value = {p: float(v) for p, v, _ in nb}
    expected = {p: float(e) for p, _, e in nb}
    scored = pd.DataFrame(
        conn.execute(text("SELECT patient_id, lift_group, uplift FROM uplift_scores")).all(),
        columns=["patient_id", "lift_group", "uplift"],
    )
    spearman, gain = [], []
    for g in r.uplift:
        if g.model is None:
            continue
        c = cands[cands["lift_group"].eq(g.lift_group)].merge(scored, on=["patient_id", "lift_group"])
        c = c[c["patient_id"].isin(truth)]
        true = np.array(
            [np.subtract(*responses.chances(truth[p], g.lift_group, g.lift_group, "sms", cfg, s)[::-1])
             for p, s in zip(c["patient_id"], c["segment"], strict=True)]
        )  # fmt: skip
        u = c["uplift"].astype(float).to_numpy()
        if g.lift_group == "recall":
            worth = np.ones(len(c))
            usual = -c["patient_id"].map(recall_score).astype(float).fillna(1).to_numpy()
            model = u
        else:
            worth = c["patient_id"].map(value).astype(float).fillna(0).to_numpy()  # margin outreach would add
            usual = c["patient_id"].map(expected).astype(float).fillna(0).to_numpy()
            model = worth * np.clip(u, 0, None)
        n = min(g.n_outreach, len(c))
        gained = true * worth
        top_model = float(gained[np.argsort(-model, kind="stable")[:n]].sum())
        top_usual = float(gained[np.argsort(-usual, kind="stable")[:n]].sum())
        rho = float(spearmanr(u, true)[0]) if len(np.unique(u)) > 2 else float("nan")  # flat = no spread to rank
        ratio = top_model / top_usual if top_usual else float("nan")
        clean = lambda v: None if v != v else round(float(v), 3)  # noqa: E731  (NaN is not valid JSON)
        info[f"uplift_{g.lift_group}"] = {
            "trusted": g.trusted, "reason": g.reason, "confidence": clean(g.confidence), "truth_spearman": clean(rho),
            "usual_order_truth_spearman": clean(spearmanr(usual, true)[0]), "gain_vs_usual": clean(ratio),
        }  # fmt: skip
        if g.trusted:
            spearman.append(rho)
            gain.append(ratio)
    m["uplift.trusted_truth_spearman_min"] = min(spearman) if spearman else None
    m["uplift.trusted_gain_vs_usual_min"] = min(gain) if gain else None


def _true_recovered(engine: Engine, label: str, sim_dir: Path, report: Any) -> float:
    """What outreach really added, in the report's own terms: each source's true lift (the hidden chances with and
    without the outreach each person got) x the people who would not have booked anyway x the share who come x the
    value of a visit. Refills are not measured and count as the report states them."""
    truth = responses.load_truth(sim_dir)
    cfg = responses.load_settings(settings.configs_dir)
    true_total = 0.0
    with office_session(engine, label) as conn:
        for r in report.recovered:
            if not r["measured"]:
                true_total += r["collected"]
                continue
            lift = responses.true_lift(conn, truth, cfg, r["lift_group"])
            true_total += lift * (1 - r["rate_holdout"]) * r["people_reached"] * r["show"] * r["value_each"]
    return true_total


def _report_metrics(engine: Engine, label: str, sim_dir: Path, m: Row, info: Row) -> None:
    """The monthly report's headline, on this office's own measurement, against the truth. The headline is a
    one-sided 95% low end, so it should rarely sit above the truth."""
    report = build_report(engine, label, SIM_TODAY, pool=[label])
    true_total = _true_recovered(engine, label, sim_dir, report)
    info["recovered_at_least"] = report.recovered_at_least
    info["recovered_likely"] = report.recovered_total
    info["recovered_true"] = round(true_total, 2)
    m["report.at_least_vs_true"] = report.recovered_at_least / true_total if true_total > 0 else None


def pooled_checks(engine: Engine, results: list[Row], cfg: Row, out_root: Path) -> None:
    """After every run: each office's report with the lift measured across all the runs together (how the pilot
    offices share one measurement), against that office's own truth. Pooling helps only if it does not overstate an
    office whose patients answer outreach less than the others'. Adds the check to each run in place."""
    spec = cfg["checks"].get("report.pooled_at_least_vs_true")
    labels = [r["label"] for r in results if not r.get("error")]
    if spec is None or len(labels) < 2:
        return
    for r in results:
        if r.get("error"):
            continue
        report = build_report(engine, r["label"], SIM_TODAY, pool=labels)
        true_total = _true_recovered(engine, r["label"], out_root / r["label"] / "sim", report)
        value = report.recovered_at_least / true_total if true_total > 0 else None
        r["info"]["recovered_at_least_pooled"] = report.recovered_at_least
        r["info"]["recovered_likely_pooled"] = report.recovered_total
        r["metrics"]["report.pooled_at_least_vs_true"] = round(value, 4) if value is not None else None
        (check,) = grade({"report.pooled_at_least_vs_true": value}, {"report.pooled_at_least_vs_true": spec})
        r["checks"].append(asdict(check))
        r["passed"] = all(c["status"] != "fail" for c in r["checks"])


def _forecast_metrics(engine: Engine, label: str, as_of: date, m: Row) -> None:
    b = backtest(engine, label, as_of)
    b = b[b["actual_hours"] > 0]
    for column in ("hygiene", "doctor"):
        c = b[b["column"] == column]
        if c.empty:
            continue
        err = abs(c["expected_hours"] - c["actual_hours"]) / c["actual_hours"]
        # weekly error in weeks nobody was out unplanned (no forecast sees a sick day coming); all weeks, reported
        known = err[~c["unplanned_out"]]
        m[f"forecast.{column}_weekly_error"] = float(known.mean()) if len(known) else None
        m[f"forecast.{column}_weekly_error_all_weeks"] = float(err.mean())
        m[f"forecast.{column}_quarter_error"] = abs(float(c["expected_hours"].sum() / c["actual_hours"].sum() - 1))


def _expected_payer_cuts(office: str, run: Row) -> set[str]:
    """Payers the simulation really cut, from the office's own scenarios and the run's."""
    path = next(settings.configs_dir / d / f"{office}.json" for d in ("offices", "offices_holdout", "offices_study")
                if (settings.configs_dir / d / f"{office}.json").exists())  # fmt: skip
    base = json.loads(path.read_text())
    scenarios = set(base.get("simulation", {}).get("scenarios", [])) | set(run.get("scenarios", []))
    clock = json.loads((settings.configs_dir / "simulator" / "clock.json").read_text())
    return {clock["scenarios"]["payer_cut"]["payer"]} if "payer_cut" in scenarios else set()


def run_one(engine: Engine, run: Row, cfg: Row, out_root: Path, seed: int | None = None) -> Row:
    seed = cfg["seed"] if seed is None else seed
    label, office = run["label"], run["office"]
    sim = simulate(
        office, settings.configs_dir, seed, run.get("scenarios"), run.get("overrides"), run.get("simulation")
    )
    sim_dir = write(sim, out_root / label / "sim")
    note = ", ".join(run.get("scenarios", [])) or ("stress" if run.get("overrides") or run.get("simulation") else "")
    sync_office(engine, EvalAdapter(label, office, sim_dir, settings.configs_dir, note))
    with office_session(engine, label) as conn:  # a fresh simulation: earlier agent activity no longer applies
        for t in OUTREACH_TABLES:
            conn.execute(text(f"DELETE FROM {t}"))
    with engine.begin() as conn:  # nor do lifts measured on an earlier run; the plan starts from the assumption
        conn.execute(text("DELETE FROM sadhana_meta.lift_estimates WHERE office_id = :o"), {"o": label})
    m: Row = {"data.hidden_truth_columns": _hidden_columns(engine, label)}
    info: Row = {}
    _model_metrics(engine, label, sim, m)
    plan = plan_office(engine, label, SIM_TODAY)
    expected = _expected_payer_cuts(office, run)
    info["payers_flagged"] = plan.payers_flagged
    m["economics.payer_flags_correct"] = int(set(plan.payers_flagged) == expected)
    m["optimizer.plan_vs_first_come"] = plan.expected_value / plan.first_come_value if plan.first_come_value else None
    with office_session(engine, label) as conn:
        m["optimizer.double_bookings"] = _overlaps(conn, include_plan=True)
        # held time stays clear of plan offers until its release
        m["optimizer.offers_in_holds"] = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM slot_plan p JOIN slot_holds h ON h.provider_id = p.provider_id "
                    "AND h.date = p.date AND p.start < h.start + make_interval(mins => h.minutes) "
                    "AND h.start < p.start + make_interval(mins => p.minutes)"
                )
            ).scalar()
            or 0
        )
        info["holds"] = plan.holds
        done = conn.execute(
            text(
                "SELECT count(*) FILTER (WHERE status IN ('no_show', 'late_cancel')), count(*) FROM appointments "
                "WHERE status IN ('completed', 'no_show', 'late_cancel') AND date > :d"
            ),
            {"d": SIM_TODAY - timedelta(days=365)},
        ).one()
    info["missed_visit_rate"] = round(done[0] / done[1], 4) if done[1] else None
    info["plan_offers"], info["plan_expected_value"] = len(plan.fills), plan.expected_value
    info["at_risk_visits"], info["overbook_slots"] = len(plan.at_risk), len(plan.overbook)
    _outreach_metrics(engine, label, sim_dir, cfg["pilot_days"], m, info)
    _report_metrics(engine, label, sim_dir, m, info)
    _forecast_metrics(engine, label, date.fromisoformat(cfg["backtest_as_of"]), m)
    q = forecast_office(engine, label, SIM_TODAY).summary()
    info["utilization_90d"], info["utilization_90d_with_outreach"] = q["utilization"], q["utilization_with_outreach"]
    info["outreach_value_90d"] = q["outreach_value"]
    checks = grade(m, cfg["checks"])
    return {
        "label": label,
        "office": office,
        "holdout": bool(run.get("holdout")),
        "scenarios": run.get("scenarios", []),
        "overrides": bool(run.get("overrides")),
        "seed": seed,
        "metrics": {
            k: (round(float(v), 4) if isinstance(v, int | float) and v is not None else v) for k, v in m.items()
        },
        "info": info,
        "checks": [asdict(c) for c in checks],
        "passed": all(c.status != "fail" for c in checks),
    }


def headline_above_truth(results: list[Row]) -> tuple[int, int, int]:
    """How often an office's headline, on its own measurement, sat above what outreach really added: (runs above,
    runs measured, the most allowed). The headline is a one-sided 95% low end, so about 1 run in 20 should sit above
    the truth by design; a check on each run would fail on that 1 in 20. Graded across runs instead: more runs above
    than a 1-in-20 chance gives 99% of the time means the ranges are too narrow."""
    ratios = [r.get("metrics", {}).get("report.at_least_vs_true") for r in results if not r.get("error")]
    ratios = [v for v in ratios if v is not None]
    n, p = len(ratios), 0.05
    limit, cdf = 0, (1 - p) ** n
    while cdf < 0.99 and limit < n:  # the 99th percentile of Binomial(n, 0.05)
        limit += 1
        cdf += math.comb(n, limit) * p**limit * (1 - p) ** (n - limit)
    return sum(v > 1 for v in ratios), n, limit


def render(results: list[Row]) -> str:
    """The scorecard as Markdown: one column per run, one row per check."""
    crashed = [r for r in results if r.get("error")]
    results = [r for r in results if not r.get("error")]
    labels = [r["label"] for r in results]
    names = [c["name"] for c in results[0]["checks"]] if results else []
    mark = {"pass": "ok", "fail": "FAIL", "n/a": "-"}
    lines = ["# Scorecard", ""]
    passed = sum(r["passed"] for r in results)
    lines.append(f"{passed} of {len(results) + len(crashed)} runs pass every check. Seed "
                 f"{results[0]['seed'] if results else ''}.")  # fmt: skip
    lines += [f"- {r['label']} crashed: {r['error']}" for r in crashed]
    covered = [
        r["info"][k]
        for r in results
        for k in (
            "recall_lift_covered",
            "treatment_lift_covered",
            "win_back_lift_covered",
            "care_due_lift_covered",
            "re_present_lift_covered",
            "new_return_lift_covered",
            "lab_ready_lift_covered",
            "balance_lift_covered",
        )
        if k in r["info"]
    ]
    if covered:
        lines.append(f"Measured outreach lift: {sum(covered)} of {len(covered)} 95% intervals cover the hidden truth "
                     "(about 95% expected).")  # fmt: skip
    above, measured, limit = headline_above_truth(results)
    if measured:
        verdict = "ok" if above <= limit else "FAIL"
        lines.append(f"Report headline on each office's own measurement: {above} of {measured} runs above the "
                     f"hidden truth (about 1 in 20 by design; {verdict}, at most {limit}).")  # fmt: skip
    lines += [
        "",
        "| Check | Target | " + " | ".join(labels) + " |",
        "| --- | --- | " + " | ".join("---" for _ in labels) + " |",
    ]
    for name in names:
        cells = []
        for r in results:
            c = next(c for c in r["checks"] if c["name"] == name)
            v = "-" if c["value"] is None else f"{c['value']:.3g}"
            if c.get("allowance"):  # chance variation allowed for: how few cases the value was measured on
                v += f" (±{c['allowance']:.2f})"
            cells.append(f"{v} {mark[c['status']]}" if c["status"] != "n/a" else "-")
        op, threshold = next((c["op"], c["threshold"]) for c in results[0]["checks"] if c["name"] == name)
        lines.append(f"| {name} | {op} {threshold} | " + " | ".join(cells) + " |")
    lines += ["", "## What each run looked like", ""]
    keys = INFO_ROWS
    lines += ["| | " + " | ".join(labels) + " |", "| --- | " + " | ".join("---" for _ in labels) + " |"]
    for k in keys:
        vals = []
        for r in results:
            v = r["info"].get(k)
            if isinstance(v, list):
                vals.append(", ".join(v) or "none")
                continue
            vals.append("-" if v is None else (f"{v:,.0f}" if isinstance(v, float) and abs(v) >= 100 else f"{v:.3g}"
                                                 if isinstance(v, float) else f"{v:,}"))  # fmt: skip
        lines.append(f"| {k} | " + " | ".join(vals) + " |")
    return "\n".join(lines) + "\n"


def save(engine: Engine, results: list[Row], out_root: Path) -> Path:
    out_root.mkdir(parents=True, exist_ok=True)
    (out_root / "scorecard.json").write_text(json.dumps(results, indent=2, default=str) + "\n")
    path = out_root / "scorecard.md"
    path.write_text(render(results))
    with engine.begin() as conn:
        for r in results:
            conn.execute(
                text(
                    "INSERT INTO sadhana_meta.eval_runs (label, office, seed, passed, results) "
                    "VALUES (:l, :o, :s, :p, CAST(:r AS json))"
                ),
                {"l": r["label"], "o": r["office"], "s": r["seed"], "p": r["passed"], "r": json.dumps(r, default=str)},
            )
    return path
