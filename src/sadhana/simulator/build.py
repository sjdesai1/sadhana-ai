"""Build one office's full synthetic practice: patients, charts and three years of history."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from sadhana.simulator import charts, events, history, money, records
from sadhana.simulator.population import SIM_TODAY, Patient, Truth, generate
from sadhana.simulator.population import write as write_population
from sadhana.simulator.schedule import Appointment, AppointmentTruth, Procedure


@dataclass
class Sim:
    office: dict[str, Any]
    patients: list[Patient]  # current and former
    truths: list[Truth]
    current_ids: set[str]
    former_ids: set[str]
    teeth: list[charts.Tooth]
    conditions: list[charts.Condition]
    chart_conditions: int  # conditions[:chart_conditions] came from the chart; the rest were found later
    perio: list[charts.Perio]
    plan: list[charts.PlanItem]
    appointments: list[Appointment]
    appointment_truth: list[AppointmentTruth]
    procedures: list[Procedure]
    history: list[history.PatientHistory]
    flows: list[history.FlowTruth]
    coverage: events.Coverage | None = None
    life_events: list[events.LifeEvent] | None = None
    money: money.Money | None = None
    lab_cases: list[records.LabCase] | None = None
    referrals: list[records.Referral] | None = None


def load_office(office_id: str, configs_dir: Path) -> dict[str, Any]:
    """Demo offices live in configs/offices; hidden test offices in configs/offices_holdout; study
    variants (scorecard runs only, never synced as demo offices) in configs/offices_study."""
    for folder in ("offices", "offices_holdout", "offices_study"):
        path = configs_dir / folder / f"{office_id}.json"
        if path.exists():
            return json.loads(path.read_text())
    raise FileNotFoundError(office_id)


def simulate(
    office_id: str,
    configs_dir: Path,
    seed: int = 42,
    scenarios: list[str] | None = None,
    overrides: dict[str, Any] | None = None,
    simulation: dict[str, Any] | None = None,
) -> Sim:
    """Build one office. `scenarios` (recession, payer_cut, competitor) and `overrides` (stress settings, any
    clock.json value) are added to what the office config already asks for; `simulation` replaces values in its
    simulation block (the patient population: how many, which neighborhood's mix) for a study run."""
    office = load_office(office_id, configs_dir)
    sim_cfg = {**office.get("simulation", {}), **(simulation or {})}
    if scenarios:
        sim_cfg["scenarios"] = [*sim_cfg.get("scenarios", []), *scenarios]
    if overrides:
        sim_cfg["overrides"] = events.deep_merge(sim_cfg.get("overrides", {}), overrides)
    office = {**office, "simulation": sim_cfg}
    with (configs_dir / "payers" / f"payers_{office['state']}.csv").open(newline="") as f:
        payers = {r["payer"]: r for r in csv.DictReader(f)}
    patients, truths = generate(office, configs_dir, payers, seed=seed)
    former, former_truths = history.former_patients(office, configs_dir, payers, patients, seed)
    everyone, all_truths = patients + former, truths + former_truths
    teeth, conds, perio, plan = charts.generate(everyone, all_truths, seed=seed)
    former_ids = {p.patient_id for p in former}
    n_chart = len(conds)
    years = events.load_clock(configs_dir, office)["history_years"]
    start = date(SIM_TODAY.year - years, SIM_TODAY.month, 1)
    coverage, life = events.generate(office, everyone, configs_dir, start, seed=seed)
    appts, appt_truth, procs, hist, flows = history.run(
        office, everyone, all_truths, teeth, conds, perio, plan, configs_dir, former_ids, seed=seed, coverage=coverage
    )
    # gaps a busy office leaves in its charts, after the history so nothing above moves (docs/35_m32_care_due.md)
    plan, sensitivity = charts.add_gaps(everyone, all_truths, perio, conds, plan, seed)
    conds[n_chart:n_chart] = sensitivity  # with the chart's own conditions, ahead of those found later
    n_chart += len(sensitivity)
    current = {p.patient_id for p in patients}
    # elective and cosmetic items noted at each patient's last exam, also after the history
    plan = charts.add_electives(everyone, all_truths, plan, procs, current, seed, teeth)
    sim = Sim(
        office,
        everyone,
        all_truths,
        current,
        former_ids,
        teeth,
        conds,
        n_chart,
        perio,
        plan,
        appts,
        appt_truth,
        procs,
        hist,
        flows,
    )
    sim.coverage, sim.life_events = coverage, life
    sim.money = money.run(sim, configs_dir, seed=seed)
    # lab cases and how patients found the office: after everything else, on their own streams
    # (docs/39_m36_labs_balances_referrals.md)
    sim.lab_cases = records.lab_cases(plan, configs_dir, seed)
    sim.referrals = records.referrals(everyone, {h.patient_id: h.first_visit for h in hist}, configs_dir, seed)
    return sim


def write(sim: Sim, out_dir: Path) -> Path:
    write_population(sim.patients, sim.truths, out_dir)
    charts.write(sim.teeth, sim.conditions, sim.perio, sim.plan, out_dir)
    history.write(sim.appointments, sim.appointment_truth, sim.procedures, sim.history, sim.flows, out_dir)
    if sim.money:
        money.write(sim.money, out_dir)
    if sim.life_events is not None:
        events.write(sim.life_events, out_dir)
    records.write(sim.lab_cases or [], sim.referrals or [], out_dir)
    return out_dir
