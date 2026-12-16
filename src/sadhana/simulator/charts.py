"""Dental charts for the synthetic population.

For every patient:
- teeth: which teeth are present (baby, mixed or permanent by age) and the work already done on each
- conditions (truth): what is actually wrong in the mouth right now
- diagnosed: the subset the dentist found and charted; some problems are missed, like in real exams
- perio: true gum disease stage and the stage on the chart
- treatment plan: diagnosed problems turned into catalog procedures, status "proposed"; this is the
  unscheduled treatment the product follows up on

Universal numbering: permanent teeth 1-32 (1, 16, 17, 32 are wisdom teeth), baby teeth A-T.
"""

from __future__ import annotations

import csv
import random
from dataclasses import asdict, dataclass
from pathlib import Path

from sadhana.simulator.population import Patient, Truth

MOLARS = {1, 2, 3, 14, 15, 16, 17, 18, 19, 30, 31, 32}
PREMOLARS = {4, 5, 12, 13, 20, 21, 28, 29}
WISDOM = {1, 16, 17, 32}
FIRST_MOLARS = {3, 14, 19, 30}
SECOND_MOLARS = {2, 15, 18, 31}
INCISORS = {7, 8, 9, 10, 23, 24, 25, 26}
UPPER = set(range(1, 17))
PRIMARY = [chr(c) for c in range(ord("A"), ord("T") + 1)]
QUADS = {1: range(1, 9), 2: range(9, 17), 3: range(17, 25), 4: range(25, 33)}
DETECTION = {"caries": 0.85, "cracked": 0.6, "failing_restoration": 0.8, "impacted": 0.95, "periapical": 0.9}


@dataclass
class Tooth:
    patient_id: str
    tooth: str
    kind: str  # molar, premolar, anterior, primary
    present: bool
    missing_reason: str  # extracted, never_erupted, congenital, ""
    restoration: str  # none, filling, crown, implant_crown
    filling_surfaces: int
    restoration_age_years: int
    root_canal: bool


@dataclass
class Condition:
    patient_id: str
    tooth: str
    condition: str  # caries, cracked, failing_restoration, impacted, periapical, missing_unreplaced, sensitivity
    severity: str  # early, moderate, deep, ""
    diagnosed: bool
    found_on: str = ""  # filled in by the history: exam or emergency where it was found
    treated_on: str = ""


@dataclass
class Perio:
    patient_id: str
    true_stage: str  # healthy, gingivitis, stage_1 .. stage_4
    charted_stage: str
    bleeding: bool
    grinding_wear: bool
    maintenance: bool = False  # already had scaling and root planing, now on perio maintenance


@dataclass
class PlanItem:
    patient_id: str
    tooth: str
    code: str
    reason: str
    priority: str  # urgent, needed, elective
    status: str  # proposed; the history moves it to accepted, scheduled, completed, declined or referred
    plan_id: str = ""
    diagnosed_on: str = ""
    status_on: str = ""
    appt_id: str = ""
    times_presented: int = 0


def _kind(t: int) -> str:
    return "molar" if t in MOLARS else "premolar" if t in PREMOLARS else "anterior"


def _teeth_for_age(age: int) -> list[str]:
    if age < 6:
        return PRIMARY
    if age < 12:
        keep_primary = PRIMARY[3:7] + PRIMARY[13:17] if age < 9 else PRIMARY[4:6] + PRIMARY[14:16]
        permanent = sorted(FIRST_MOLARS | INCISORS) + (sorted(SECOND_MOLARS) if age >= 11 else [])
        return [str(t) for t in permanent] + keep_primary
    return [str(t) for t in range(1, 33)]


def _missing_count(rng: random.Random, age: int, tier: str, compliance: float) -> int:
    """Average adult missing teeth (excluding wisdom) rises with age; lower income and poor care add more."""
    if age < 20:
        return 0
    base = 0.4 if age < 35 else 1.8 if age < 50 else 4.5 if age < 65 else 8.5
    base *= {"low": 1.5, "middle": 1.0, "upper": 0.7}[tier] * (1.4 - 0.6 * compliance)
    return min(24, max(0, round(rng.gauss(base, base * 0.6 + 0.3))))


def _perio_stage(rng: random.Random, age: int, truth: Truth) -> str:
    if age < 18:
        return "gingivitis" if rng.random() < 0.25 else "healthy"
    r = truth.perio_risk + rng.gauss(0, 0.12)
    if r < 0.2:
        return "healthy"
    if r < 0.4:
        return "gingivitis"
    if r < 0.55:
        return "stage_1"
    if r < 0.72:
        return "stage_2"
    if r < 0.88:
        return "stage_3"
    return "stage_4"


def _filling_code(tooth: int, surfaces: int) -> str:
    if _kind(tooth) == "anterior":
        return "D2330"
    return {1: "D2391", 2: "D2392"}.get(surfaces, "D2393")


def _root_canal_code(tooth: int) -> str:
    return {"anterior": "D3310", "premolar": "D3320", "molar": "D3330"}[_kind(tooth)]


def chart_patient(
    rng: random.Random, p: Patient, t: Truth
) -> tuple[list[Tooth], list[Condition], Perio, list[PlanItem]]:
    teeth: list[Tooth] = []
    conds: list[Condition] = []
    plan: list[PlanItem] = []
    age = p.age
    names = _teeth_for_age(age)

    def add_cond(tooth: str, condition: str, severity: str = "") -> bool:
        found = rng.random() < DETECTION.get(condition, 1.0)
        conds.append(Condition(p.patient_id, tooth, condition, severity, found))
        return found

    def propose(tooth: str, code: str, reason: str, priority: str) -> None:
        plan.append(PlanItem(p.patient_id, tooth, code, reason, priority, "proposed"))

    implant_proposed = False

    # which permanent teeth are missing
    missing: dict[int, str] = {}
    if age >= 12:
        for w in WISDOM:
            if age < 17:
                missing[w] = "never_erupted"
            elif rng.random() < (0.35 if age < 25 else 0.75):
                missing[w] = "extracted"
            elif rng.random() < 0.05:
                missing[w] = "congenital"
        candidates = [n for n in range(1, 33) if n not in WISDOM]
        rng.shuffle(candidates)
        # molars are lost first
        candidates.sort(key=lambda n: 0 if n in MOLARS else 1 if n in PREMOLARS else 2)
        for n in candidates[: _missing_count(rng, age, t.income_tier, t.recall_compliance)]:
            missing[n] = "extracted"

    for name in names:
        if not name.isdigit():
            teeth.append(Tooth(p.patient_id, name, "primary", True, "", "none", 0, 0, False))
            if rng.random() < 0.35 * t.caries_risk and add_cond(name, "caries", rng.choice(["early", "moderate"])):
                propose(name, "D2391", "decay on baby tooth", "needed")
            continue

        n = int(name)
        if n in missing:
            replaced = missing[n] == "extracted" and n not in WISDOM and rng.random() < 0.35
            teeth.append(
                Tooth(
                    p.patient_id,
                    name,
                    _kind(n),
                    replaced,
                    missing[n] if not replaced else "",
                    "implant_crown" if replaced else "none",
                    0,
                    rng.randint(1, 15) if replaced else 0,
                    False,
                )
            )
            if missing[n] == "extracted" and n not in WISDOM and not replaced and age >= 18:
                conds.append(Condition(p.patient_id, name, "missing_unreplaced", "", True))
                # offices propose an implant for one gap at a time, and less often for the very old
                if not implant_proposed and age < 80 and rng.random() < 0.07:
                    implant_proposed = True
                    for code in ("D6010", "D6057", "D6065"):
                        propose(name, code, "replace missing tooth", "elective")
            continue

        # existing work, more with age and caries risk
        years_exposed = max(0, age - 6)
        wear = years_exposed / 70
        restoration, surfaces, rest_age, rct = "none", 0, 0, False
        r = rng.random()
        if age >= 25 and r < 0.06 * wear * 3 * (n in MOLARS or n in PREMOLARS):
            restoration, rest_age = "crown", rng.randint(1, min(30, years_exposed))
            rct = rng.random() < 0.55
        elif r < (0.15 + 0.5 * t.caries_risk) * wear * (1.6 if n in MOLARS else 1.0):
            restoration, surfaces = "filling", rng.choice([1, 1, 2, 2, 3])
            rest_age = rng.randint(1, max(1, min(25, years_exposed)))
        teeth.append(Tooth(p.patient_id, name, _kind(n), True, "", restoration, surfaces, rest_age, rct))

        # active problems on this tooth
        if 6 <= age <= 15 and n in FIRST_MOLARS | SECOND_MOLARS and restoration == "none" and rng.random() < 0.3:
            propose(name, "D1351", "sealant on molar", "needed")
        if rng.random() < 0.022 * t.caries_risk * (2 if n in MOLARS else 1):
            sev = rng.choices(["early", "moderate", "deep"], [0.45, 0.35, 0.20])[0]
            if add_cond(name, "caries", sev):
                if sev == "deep":
                    propose(name, _root_canal_code(n), "deep decay into the nerve", "urgent")
                    propose(name, "D2950", "build up after root canal", "urgent")
                    propose(name, "D2740", "crown after root canal", "urgent")
                elif sev == "moderate" and surfaces >= 2:
                    propose(name, "D2740", "large decay under old filling", "needed")
                else:
                    propose(name, _filling_code(n, rng.choice([1, 2]) if sev == "early" else 2), "decay", "needed")
        old_work = restoration in ("filling", "crown") and rest_age >= (12 if restoration == "filling" else 15)
        if old_work and rng.random() < 0.10 and add_cond(name, "failing_restoration", "moderate"):
            propose(name, "D2740", f"failing old {restoration}", "needed")
        big_filling = n in MOLARS | PREMOLARS and restoration == "filling" and surfaces >= 2
        if big_filling and rng.random() < 0.04 and add_cond(name, "cracked", "moderate"):
            propose(name, "D2740", "cracked tooth", "needed")
        if n in WISDOM and 16 <= age <= 30 and rng.random() < 0.07 and add_cond(name, "impacted", ""):
            propose(name, "D7240", "impacted wisdom tooth", "needed")

    # gums
    true_stage = _perio_stage(rng, age, t)
    stages = ["healthy", "gingivitis", "stage_1", "stage_2", "stage_3", "stage_4"]
    charted = true_stage
    if rng.random() < 0.2:  # under- or over-charted by one stage
        i = stages.index(true_stage) + rng.choice([-1, 1])
        charted = stages[max(0, min(5, i))]
    perio = Perio(
        p.patient_id,
        true_stage,
        charted,
        true_stage != "healthy" and rng.random() < 0.8,
        t.grinding and rng.random() < 0.7,
    )
    # many perio patients were already treated and now come for maintenance instead
    already_treated = charted in ("stage_2", "stage_3", "stage_4") and rng.random() < 0.3 + 0.4 * t.recall_compliance
    perio.maintenance = already_treated
    if charted in ("stage_2", "stage_3", "stage_4") and not already_treated:
        present = {int(x.tooth) for x in teeth if x.tooth.isdigit() and x.present and x.restoration != "implant_crown"}
        for q, rng_q in QUADS.items():
            n_teeth = sum(1 for x in rng_q if x in present)
            if n_teeth:
                propose(f"Q{q}", "D4341" if n_teeth >= 4 else "D4342", "scaling and root planing", "needed")
        if charted == "stage_4" and rng.random() < 0.4:
            propose("Q1", "D4260", "perio surgery", "needed")

    # whole-mouth items
    if perio.grinding_wear and age >= 16:
        propose("", "D9944", "grinding wear, protect teeth", "needed")
    if age >= 18 and p.marketing_consent and t.cosmetic_interest > 0.6 and rng.random() < 0.5:
        propose("", "D9972", "asked about whitening", "elective")
    if 16 <= age <= 55 and t.cosmetic_interest > 0.55 and rng.random() < 0.12:
        propose("", "D8090", "crowding, interested in straightening", "elective")
    return teeth, conds, perio, plan


def generate(
    patients: list[Patient], truths: list[Truth], seed: int = 42
) -> tuple[list[Tooth], list[Condition], list[Perio], list[PlanItem]]:
    teeth: list[Tooth] = []
    conds: list[Condition] = []
    perio: list[Perio] = []
    plan: list[PlanItem] = []
    for p, t in zip(patients, truths, strict=True):
        rng = random.Random(f"chart-{p.patient_id}-{seed}")
        a, b, c, d = chart_patient(rng, p, t)
        teeth += a
        conds += b
        perio.append(c)
        plan += d
    return teeth, conds, perio, plan


SRP_NOT_PROPOSED = 0.3  # charted gum disease with no deep cleaning ever proposed: under-treated perio, a common gap
SENSITIVITY = 0.12  # adults with gum disease or grinding who report sensitive teeth
SRP = ("D4341", "D4342")


def add_gaps(
    patients: list[Patient], truths: list[Truth], perio: list[Perio], conds: list[Condition], plan: list[PlanItem],
    seed: int,
) -> tuple[list[PlanItem], list[Condition]]:  # fmt: skip
    """Gaps a busy office leaves in its charts, applied after the history so every other draw in the simulation stays
    where it was: for some charted gum disease no deep cleaning was ever proposed (items never acted on are taken
    off, as if never charted), and some adults have sensitivity on the chart. Returns the plan, and the conditions
    added."""
    by_pid = {p.patient_id: (p, t) for p, t in zip(patients, truths, strict=True)}
    acted = {x.patient_id for x in plan if x.code in SRP and x.status != "proposed"}
    drop: set[str] = set()
    added: list[Condition] = []
    for pr in perio:
        p, t = by_pid[pr.patient_id]
        rng = random.Random(f"gaps-{pr.patient_id}-{seed}")
        stage2 = pr.charted_stage in ("stage_2", "stage_3", "stage_4") and not pr.maintenance
        if stage2 and pr.patient_id not in acted and rng.random() < SRP_NOT_PROPOSED:
            drop.add(pr.patient_id)
        if p.age >= 18 and (pr.true_stage != "healthy" or t.grinding) and rng.random() < SENSITIVITY:
            added.append(Condition(p.patient_id, "", "sensitivity", "", True))
    return [x for x in plan if not (x.patient_id in drop and x.code in SRP)], added


# Elective and cosmetic work a dentist notes at an exam when the patient asks or it fits: (code, tooth, reason, ages,
# who, chance). "interest": the patient's hidden cosmetic interest over 0.5; "any": anyone that age
ELECTIVES = (
    ("D9975", "", "asked about whitening at home", (18, 80), "interest", 0.20),
    ("D2960", "8", "chipped front tooth, interested in a veneer", (25, 65), "interest", 0.04),
    ("D2961", "9", "uneven front teeth, interested in veneers", (25, 65), "interest", 0.03),
    ("D9970", "", "white spots on front teeth", (12, 60), "interest", 0.04),
    ("D8080", "", "crowding, parent interested in aligners", (12, 17), "any", 0.06),
    ("D9941", "", "plays contact sports", (8, 30), "any", 0.05),
    ("D8703", "", "lost or broken retainer", (15, 40), "any", 0.02),
)


FRONT = {"6", "7", "8", "9", "10", "11"}
BACK = {str(n) for n in (*range(2, 6), *range(12, 16), *range(18, 22), *range(27, 32))}  # premolars and molars
COMPOSITE = {1: "D2391", 2: "D2392", 3: "D2393"}


def _by_reason(
    p: Patient, t: Truth, teeth: list[Tooth], busy: set[str], rng: random.Random
) -> list[tuple[str, str, str]]:
    """Cosmetic work whose codes are also needed care, charted as cosmetic (priority "cosmetic"): (code, tooth,
    reason). Only for adults with a cosmetic interest, and never on a tooth with work already open."""
    if t.cosmetic_interest <= 0.5 or p.age < 18:
        return []
    out = []
    mine = [x for x in teeth if x.present and x.tooth not in busy]
    front_bare = [x for x in mine if x.tooth in FRONT and x.restoration == "none"]
    if p.age <= 70 and front_bare and rng.random() < 0.05:
        out.append(("D2330", rng.choice(front_bare).tooth, "chipped front tooth, wants it bonded"))
    old_fillings = [x for x in mine if x.tooth in BACK and x.restoration == "filling" and x.restoration_age_years >= 10]
    if 25 <= p.age <= 75 and old_fillings and rng.random() < 0.12:
        x = rng.choice(old_fillings)
        code = COMPOSITE[min(3, max(1, x.filling_surfaces))]
        out.append((code, x.tooth, "old silver filling, still sound, wants it tooth-colored"))
    old_crowns = [x for x in mine if x.tooth in FRONT and x.restoration == "crown" and x.restoration_age_years >= 15]
    if old_crowns and rng.random() < 0.10:
        out.append(("D2740", rng.choice(old_crowns).tooth, "old crown, sound, shows a dark line at the gum"))
    if 20 <= p.age <= 60 and rng.random() < 0.02:
        out.append(("D4211", "Q1", "uneven gum line, wants it evened out"))
    return out


def add_electives(
    patients: list[Patient], truths: list[Truth], plan: list[PlanItem], procedures: list, current: set[str],
    seed: int, teeth: list[Tooth] | None = None,
) -> list[PlanItem]:  # fmt: skip
    """Elective and cosmetic items noted at one of each current patient's exams, any of them, so they build up over
    time as in a real chart (noting them all at the last exam made the cosmetic model's label jump in the most
    recent months and its calibration fail). Applied after the history like the gaps, so nothing else moves.
    Proposed, never acted on yet: the treatment follow-up (opt-in and the dentist's approval for anything cosmetic)
    is where they are worked."""
    exams: dict[str, list[str]] = {}
    for x in procedures:
        if x.code in ("D0120", "D0150"):
            exams.setdefault(x.patient_id, []).append(x.date)
    last_exam = {pid: sorted(d) for pid, d in exams.items()}  # every exam, oldest first
    have = {(x.patient_id, x.code) for x in plan}
    open_teeth: dict[str, set[str]] = {}
    for x in plan:
        if x.status in ("proposed", "accepted", "scheduled"):
            open_teeth.setdefault(x.patient_id, set()).add(x.tooth)
    teeth_of: dict[str, list[Tooth]] = {}
    for x in teeth or []:
        teeth_of.setdefault(x.patient_id, []).append(x)
    n = max((int(x.plan_id[1:]) for x in plan if x.plan_id[1:].isdigit()), default=0)  # ids carry on past the last
    out = list(plan)
    for p, t in zip(patients, truths, strict=True):
        if p.patient_id not in current or p.patient_id not in last_exam:
            continue
        rng = random.Random(f"electives-{p.patient_id}-{seed}")
        for code, tooth, reason, (lo, hi), who, chance in ELECTIVES:
            if not lo <= p.age <= hi or (p.patient_id, code) in have:
                continue
            if who == "interest" and t.cosmetic_interest <= 0.5:
                continue
            if rng.random() < chance:
                n += 1
                out.append(PlanItem(p.patient_id, tooth, code, reason, "elective", "proposed", f"T{n:06d}",
                                    rng.choice(last_exam[p.patient_id])))  # fmt: skip
        busy = open_teeth.get(p.patient_id, set())
        for code, tooth, reason in _by_reason(p, t, teeth_of.get(p.patient_id, []), busy, rng):
            n += 1
            out.append(PlanItem(p.patient_id, tooth, code, reason, "cosmetic", "proposed", f"T{n:06d}",
                                rng.choice(last_exam[p.patient_id])))  # fmt: skip
    return out


def write(teeth: list[Tooth], conds: list[Condition], perio: list[Perio], plan: list[PlanItem], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    tables: dict[str, list] = {
        "teeth.csv": teeth,
        "conditions.csv": conds,
        "perio.csv": perio,
        "treatment_plan.csv": plan,
    }
    for name, rows in tables.items():
        with (out_dir / name).open("w", newline="") as f:
            dicts = [asdict(r) for r in rows]
            writer = csv.DictWriter(f, fieldnames=list(dicts[0]))
            writer.writeheader()
            writer.writerows(dicts)
    return out_dir
