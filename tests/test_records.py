"""Lab cases and how patients found the office, as the simulator records them (no database needed)."""

from datetime import timedelta

from sadhana.config import settings
from sadhana.simulator import records
from sadhana.simulator.charts import PlanItem
from sadhana.simulator.population import SIM_TODAY


def _item(i: int, code: str, status: str, status_on: str) -> PlanItem:
    return PlanItem(f"P{i}", "3", code, "", "needed", status, plan_id=f"T{i:05d}", status_on=status_on)


def test_lab_cases_follow_the_work() -> None:
    old = (SIM_TODAY - timedelta(days=200)).isoformat()
    plan = [_item(i, "D2740", "accepted", old) for i in range(400)]
    plan += [_item(1000 + i, "D2740", "completed", old) for i in range(50)]
    plan += [_item(2000, "D1110", "completed", old)]  # no lab
    cases = records.lab_cases(plan, settings.configs_dir, seed=1)
    by_plan = {c.plan_id: c for c in cases}
    assert "T02000" not in by_plan
    done = [c for c in cases if c.seated_on]
    assert len(done) == 50 and all(c.sent_on < c.received_on <= c.seated_on for c in done)
    waiting = [c for c in cases if not c.seated_on]
    share = len(waiting) / 400
    assert 0.08 < share < 0.25  # about the configured share of accepted work is back and waiting
    assert all(c.received_on and c.received_on <= SIM_TODAY.isoformat() for c in waiting)


def test_referred_patients_name_an_earlier_patient_from_another_household() -> None:
    class P:
        def __init__(self, pid: str, hh: str) -> None:
            self.patient_id, self.household_id = pid, hh

    patients = [P(f"P{i}", f"H{i // 2}") for i in range(300)]
    first = {p.patient_id: (SIM_TODAY - timedelta(days=1000 - i)).isoformat() for i, p in enumerate(patients)}
    refs = records.referrals(patients, first, settings.configs_dir, seed=1)
    hh = {p.patient_id: p.household_id for p in patients}
    referred = [r for r in refs if r.source == "referral"]
    assert referred and len(refs) == 300
    for r in referred:
        assert first[r.referred_by] < first[r.patient_id] and hh[r.referred_by] != hh[r.patient_id]
    assert all(r.referred_by == "" for r in refs if r.source != "referral")
