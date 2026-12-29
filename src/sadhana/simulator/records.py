"""Records a practice keeps alongside the chart, simulated after everything else so nothing earlier moves: lab cases
(work sent to a lab, back, placed) and how each patient found the office, with who referred them when a patient did.
Each draws from its own random stream."""

from __future__ import annotations

import csv
import json
import random
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sadhana.simulator.charts import PlanItem
from sadhana.simulator.population import SIM_TODAY


@dataclass
class LabCase:
    case_id: str
    patient_id: str
    plan_id: str
    code: str
    sent_on: str
    due_on: str
    received_on: str
    seated_on: str


@dataclass
class Referral:
    patient_id: str
    source: str
    referred_by: str


def load_settings(configs_dir: Path) -> dict[str, Any]:
    return json.loads((configs_dir / "simulator" / "records.json").read_text())


def lab_days(configs_dir: Path) -> dict[str, int]:
    """Catalog items made by a lab, with the lab's usual turnaround in days."""
    with (configs_dir / "catalog" / "service_catalog.csv").open(newline="") as f:
        return {r["code"]: int(r["lab_days"]) for r in csv.DictReader(f) if r["lab_days"] not in ("", "0")}


def lab_cases(plan: list[PlanItem], configs_dir: Path, seed: int, today: date = SIM_TODAY) -> list[LabCase]:
    """A case for each lab item placed (sent before the placing visit, back in about the lab's turnaround), for
    booked lab work whose preparation is done, and for a share of accepted lab work with no visit booked whose case is
    back and waiting: the work the office cannot bill until it is placed."""
    cfg, days = load_settings(configs_dir)["lab"], lab_days(configs_dir)
    rng = random.Random(f"{seed}|lab_cases")
    spread, (lo, hi) = cfg["turnaround_spread_days"], cfg["prep_before_seat_days"]
    out: list[LabCase] = []
    for item in sorted(plan, key=lambda x: x.plan_id):
        turnaround = days.get(item.code)
        if not turnaround or not item.plan_id:
            continue
        took = max(3, turnaround + rng.randint(-spread, spread))
        sent = received = seated = None
        if item.status == "completed" and item.status_on:
            seated = date.fromisoformat(item.status_on)
            sent = seated - timedelta(days=turnaround + rng.randint(lo, hi))
            received = min(sent + timedelta(days=took), seated)
        elif item.status == "scheduled" and rng.random() < cfg["scheduled_prepped"]:
            sent = today - timedelta(days=rng.randint(1, turnaround + hi))
            received = sent + timedelta(days=took) if sent + timedelta(days=took) <= today else None
        elif item.status == "accepted" and item.status_on and rng.random() < cfg["accepted_back_unbooked"]:
            accepted = date.fromisoformat(item.status_on)
            room = (today - accepted).days - took
            if room < 1:
                continue
            sent = today - timedelta(days=took + rng.randint(1, min(room, cfg["back_within_days"])))
            received = sent + timedelta(days=took)
        if sent is None:
            continue
        out.append(
            LabCase(
                f"L{len(out) + 1:06d}", item.patient_id, item.plan_id, item.code, sent.isoformat(),
                (sent + timedelta(days=turnaround)).isoformat(), received.isoformat() if received else "",
                seated.isoformat() if seated else "",
            )
        )  # fmt: skip
    return out


def referrals(patients: list[Any], first_visits: dict[str, str], configs_dir: Path, seed: int) -> list[Referral]:
    """How each patient with a visit found the office. A referred patient names an earlier patient from another
    household; with nobody earlier, the source is left unknown, as a desk would."""
    mix = {k: v for k, v in load_settings(configs_dir)["referral_sources"].items() if k != "note"}
    sources, weights = list(mix), list(mix.values())
    rng = random.Random(f"{seed}|referrals")
    household = {p.patient_id: p.household_id for p in patients}
    seen = sorted((d, pid) for pid, d in first_visits.items() if d)
    out: list[Referral] = []
    for i, (_, pid) in enumerate(seen):
        source = rng.choices(sources, weights)[0]
        by = ""
        if source == "referral":
            earlier = [p for _, p in seen[:i] if household.get(p) != household.get(pid)]
            if earlier:
                by = earlier[rng.randrange(len(earlier))]
            else:
                source = "unknown"
        out.append(Referral(pid, source, by))
    return out


def write(cases: list[LabCase], refs: list[Referral], out_dir: Path) -> None:
    for name, rows, cls in (("lab_cases.csv", cases, LabCase), ("referrals.csv", refs, Referral)):
        with (out_dir / name).open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(cls.__dataclass_fields__))
            writer.writeheader()
            writer.writerows(asdict(r) for r in rows)
