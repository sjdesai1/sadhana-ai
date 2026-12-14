"""Care due: what the chart says a patient on the schedule is due for and has not had, for the dentist and
hygienist. Never a message to a patient; the clinician decides at the visit.

- Bitewings (from age 6) and full x-rays (adults), when the catalog's frequency says the plan pays again
- Children's fluoride under the plans' usual age limit, at the plan's frequency
- Sealants, ages 6 to 15: a permanent molar that is present, has no filling or crown, has never been sealed, and has
  nothing open on the chart
- Gum disease charted at stage 2 or worse, not on maintenance, with no deep cleaning in two years and none proposed:
  for the dentist to diagnose
- A local antimicrobial (Arestin) for maintenance patients charted at stage 3 or 4 who still bleed
- Desensitizing treatment for sensitivity on the chart, at the plan's frequency
- Declined treatment, six months or more ago, to present again (the largest few)

Frequencies come from the procedure catalog, the plans' usual limits; the benefits check at check-in still applies.
Insured patients see "plan pays again"; cash patients see the fee.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from sadhana.benefits.rules import add_months, next_eligible, parse_freq

Row = dict[str, Any]
CASH = ("cash", "self pay", "self-pay", "uninsured", "")
LABELS = {
    "D0274": "bitewing x-rays",
    "D0210": "full x-rays",
    "D1206": "fluoride",
    "D1351": "sealant",
    "D4341": "deep cleaning",
    "D4381": "local antimicrobial (Arestin) where pockets are still deep",
    "D9910": "desensitizing treatment",
}


@dataclass(frozen=True)
class Gap:
    patient_id: str
    kind: str  # care_due or re_present
    code: str
    tooth: str
    label: str
    fee: float
    covered: bool  # an insured patient whose plan pays again (the catalog's frequency); False for cash patients


def held_back(office_id: str, g: Gap, share: float) -> bool:
    """Held back item by item, not patient by patient: items differ a lot in how often they are done anyway (bitewings
    most visits, an undiagnosed deep cleaning rarely), and holding back whole patients put a few patients' mix of
    items on each side, which a small holdout could not average out. Fixed per item, so the huddle sheet and the
    measurement agree."""
    key = f"{office_id}|{g.patient_id}|{g.code}|{g.tooth}|{g.kind}"
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF < share


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "gaps.json").read_text())


def _freq(configs_dir: Path) -> dict[str, tuple[int, int | None, bool] | None]:
    with (configs_dir / "catalog" / "service_catalog.csv").open(newline="") as f:
        return {r["code"]: parse_freq(r["freq_limit"]) for r in csv.DictReader(f)}


def _age(birth: date | None, day: date) -> int:
    if birth is None:
        return -1
    return day.year - birth.year - ((day.month, day.day) < (birth.month, birth.day))


def find(
    conn: Connection, pids: list[str], day: date, fees: dict[str, float], configs_dir: Path,
    booked: dict[str, set[str]] | None = None,
) -> dict[str, list[Gap]]:  # fmt: skip
    """Care due for each patient in `pids` as of `day`. `booked`: codes already on the patient's visit that day,
    which are not gaps."""
    cfg, freq = load_settings(configs_dir), _freq(configs_dir)
    booked = booked or {}
    if not pids:
        return {}
    people = {
        r.patient_id: r
        for r in conn.execute(
            text(
                "SELECT patient_id, birth_date, coalesce(payer, '') AS payer FROM patients WHERE patient_id = ANY(:p)"
            ),
            {"p": pids},
        )
    }
    done: dict[tuple[str, str], list[tuple[date, str]]] = {}
    for pid, code, d, tooth in conn.execute(
        text(
            "SELECT patient_id, code, date, coalesce(tooth, '') FROM procedures "
            "WHERE patient_id = ANY(:p) AND date <= :d"
        ),
        {"p": pids, "d": day},
    ):
        done.setdefault((pid, code), []).append((d, tooth))
    open_items: dict[str, list[Row]] = {}
    declined: dict[str, list[Row]] = {}
    for r in conn.execute(
        text(
            "SELECT plan_id, patient_id, coalesce(tooth, '') AS tooth, code, status, status_on FROM treatment_plan "
            "WHERE patient_id = ANY(:p) ORDER BY patient_id, plan_id"
        ),
        {"p": pids},
    ).mappings():
        if r["status"] in ("proposed", "accepted", "scheduled"):
            open_items.setdefault(r["patient_id"], []).append(dict(r))
        elif r["status"] == "declined":
            declined.setdefault(r["patient_id"], []).append(dict(r))
    teeth: dict[str, list[Row]] = {}
    for r in conn.execute(
        text(
            "SELECT patient_id, tooth, present, coalesce(restoration, 'none') AS restoration FROM teeth "
            "WHERE patient_id = ANY(:p)"
        ),  # fmt: skip
        {"p": pids},
    ).mappings():
        teeth.setdefault(r["patient_id"], []).append(dict(r))
    perio = {
        r["patient_id"]: dict(r)
        for r in conn.execute(
            text("SELECT patient_id, charted_stage, bleeding, maintenance FROM perio WHERE patient_id = ANY(:p)"),
            {"p": pids},
        ).mappings()
    }
    sensitive = {
        pid
        for (pid,) in conn.execute(
            text(
                "SELECT DISTINCT patient_id FROM conditions WHERE condition = :c AND patient_id = ANY(:p) "
                "AND treated_on IS NULL"
            ),  # fmt: skip
            {"c": cfg["desensitizing"]["condition"], "p": pids},
        )
    }

    def dates(pid: str, *codes: str) -> list[date]:
        return [d for c in codes for d, _ in done.get((pid, c), [])]

    def due(pid: str, code: str, also: tuple[str, ...] = ()) -> bool:
        """The plan pays again, and the last one is at least its share of the period ago ("2 per 12 months": six
        months), so a child who had fluoride last month is not flagged just because the plan would pay."""
        if code in booked.get(pid, set()):
            return False
        rule, past = freq.get(code), dates(pid, code, *also)
        when = next_eligible(rule, past, day)
        if when is None or when > day:
            return False
        if rule and rule[1] and past:
            return max(past) <= add_months(day, -(rule[1] // rule[0]))
        return True

    out: dict[str, list[Gap]] = {}
    for pid in pids:
        p = people.get(pid)
        if p is None:
            continue
        age = _age(p.birth_date, day)
        insured = p.payer.lower() not in CASH
        gaps: list[Gap] = []

        def add(
            code: str, tooth: str = "", kind: str = "care_due", label: str = "",
            pid: str = pid, found: list[Gap] = gaps, insured: bool = insured,
        ) -> None:  # fmt: skip
            found.append(Gap(pid, kind, code, tooth, label or LABELS.get(code, code), fees.get(code, 0.0), insured))

        bw, fmx, fl = cfg["bitewings"], cfg["full_xrays"], cfg["fluoride"]
        if age >= bw["min_age"] and due(pid, bw["code"], tuple(bw["also_counts"])):
            add(bw["code"])
        if age >= fmx["min_age"] and due(pid, fmx["code"], tuple(fmx["also_counts"])):
            add(fmx["code"])
        if 0 <= age < fl["under_age"] and due(pid, fl["code"]):
            add(fl["code"])

        se = cfg["sealants"]
        if se["ages"][0] <= age <= se["ages"][1] and se["code"] not in booked.get(pid, set()):
            sealed = {t for _, t in done.get((pid, se["code"]), [])}
            charted = {i["tooth"] for i in open_items.get(pid, [])}
            for t in teeth.get(pid, []):
                if (
                    t["tooth"] in se["teeth"]
                    and t["present"]
                    and t["restoration"] == "none"
                    and t["tooth"] not in sealed
                    and t["tooth"] not in charted
                ):
                    add(se["code"], t["tooth"])

        pr, gd, la = perio.get(pid), cfg["gum_disease"], cfg["local_antimicrobial"]
        if pr and age >= 18:
            srp_open = any(i["code"] in gd["codes"] for i in open_items.get(pid, []))
            recent = [d for d in dates(pid, *gd["codes"]) if d > add_months(day, -gd["within_months"])]
            if pr["charted_stage"] in gd["stages"] and not pr["maintenance"] and not srp_open and not recent:
                add(gd["codes"][0], kind="care_due",
                    label=f"gum disease charted ({pr['charted_stage'].replace('_', ' ')}), no deep cleaning in "
                    f"{gd['within_months'] // 12} years: for the dentist to diagnose")  # fmt: skip
            if pr["charted_stage"] in la["stages"] and pr["maintenance"] and pr["bleeding"] and due(pid, la["code"]):
                add(la["code"])

        ds = cfg["desensitizing"]
        if pid in sensitive and due(pid, ds["code"]):
            add(ds["code"])

        dc = cfg["declined"]
        cutoff = day - timedelta(days=dc["after_days"])
        latest: dict[tuple[str, str], Row] = {}  # the last time each item was declined: a recent no stands
        for r in declined.get(pid, []):
            k = (r["code"], r["tooth"])
            if r["status_on"] and (k not in latest or r["status_on"] > latest[k]["status_on"]):
                latest[k] = r
        again = [
            r
            for k, r in latest.items()
            if r["status_on"] <= cutoff and not any((i["code"], i["tooth"]) == k for i in open_items.get(pid, []))
        ]
        again.sort(key=lambda r: (-fees.get(r["code"], 0.0), r["plan_id"]))
        for r in again[: dc["most"]]:
            when = r["status_on"].strftime("%b %Y")
            add(r["code"], r["tooth"], "re_present", f"declined {r['code']}"
                + (f" on #{r['tooth']}" if r["tooth"] else "") + f" in {when}: present again")  # fmt: skip
        if gaps:
            out[pid] = gaps
    return out


def summary(gaps: list[Gap]) -> str:
    """One line for the huddle: what is due, and what it is worth."""
    care = [g for g in gaps if g.kind == "care_due"]
    if not care:
        return ""
    names: dict[str, list[str]] = {}
    for g in care:
        names.setdefault(g.label, []).append(g.tooth)
    parts = []
    for label, teeth in names.items():
        on = [t for t in teeth if t]
        parts.append(f"{label} on #{', #'.join(on)}" if on else label)
    value = sum(g.fee for g in care)
    pays = "plan pays again" if care[0].covered else "cash"
    return f"due: {'; '.join(parts)} ({pays}, about ${value:,.0f})"
