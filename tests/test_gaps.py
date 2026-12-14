"""Care due on the huddle sheet: every flag follows its rule against the chart, and the simulator leaves real gaps."""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from sadhana.benefits.rules import add_months
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.data.queries import office_fees
from sadhana.practice import gaps
from sadhana.simulator.population import SIM_TODAY

OFFICE = "solo_manhattan"
CFG = gaps.load_settings(settings.configs_dir)


@pytest.fixture(scope="module")
def found(engine, synced):
    with office_session(engine, OFFICE) as conn:
        office = conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()
        pids = [p for (p,) in conn.execute(text("SELECT patient_id FROM patient_status WHERE status = 'active'"))]
        out = gaps.find(conn, pids, SIM_TODAY, office_fees(office, settings.configs_dir), settings.configs_dir)
        yield conn, out


def _age(conn, pid: str) -> int:
    b = conn.execute(text("SELECT birth_date FROM patients WHERE patient_id = :p"), {"p": pid}).scalar_one()
    return SIM_TODAY.year - b.year - ((SIM_TODAY.month, SIM_TODAY.day) < (b.month, b.day))


def _last(conn, pid: str, codes: list[str], tooth: str | None = None) -> date | None:
    return conn.execute(
        text(
            "SELECT max(date) FROM procedures WHERE patient_id = :p AND code = ANY(:c) "
            "AND (CAST(:t AS text) IS NULL OR tooth = :t)"
        ),  # fmt: skip
        {"p": pid, "c": codes, "t": tooth},
    ).scalar()


def test_the_simulated_office_leaves_gaps_of_every_kind(found) -> None:
    _, out = found
    codes = {g.code for items in out.values() for g in items}
    kinds = {g.kind for items in out.values() for g in items}
    assert {"D0274", "D0210", "D1206", "D1351", "D4341"} <= codes
    assert kinds == {"care_due", "re_present"}


def test_each_flag_follows_its_rule(found) -> None:
    conn, out = found
    for pid, items in list(out.items())[:400]:
        age = _age(conn, pid)
        for g in items:
            if g.code == "D0274" and g.kind == "care_due":
                last = _last(conn, pid, ["D0274", "D0210"])
                assert age >= 6 and (last is None or last <= add_months(SIM_TODAY, -12))
            elif g.code == "D0210" and g.kind == "care_due":
                last = _last(conn, pid, ["D0210", "D0330"])
                assert age >= 18 and (last is None or last <= add_months(SIM_TODAY, -60))
            elif g.code == "D1206":
                assert 0 <= age < CFG["fluoride"]["under_age"]
            elif g.code == "D1351":
                assert 6 <= age <= 15 and g.tooth in CFG["sealants"]["teeth"]
                t = conn.execute(
                    text(
                        "SELECT present, coalesce(restoration, 'none') FROM teeth WHERE patient_id = :p AND tooth = :t"
                    ),
                    {"p": pid, "t": g.tooth},
                ).one()
                assert t[0] and t[1] == "none" and _last(conn, pid, ["D1351"], g.tooth) is None
            elif g.code == "D4341" and g.kind == "care_due":
                stage, maint = conn.execute(
                    text("SELECT charted_stage, maintenance FROM perio WHERE patient_id = :p"), {"p": pid}
                ).one()
                last = _last(conn, pid, ["D4341", "D4342", "D4355"])
                assert stage in CFG["gum_disease"]["stages"] and not maint
                assert last is None or last <= add_months(SIM_TODAY, -24)
            elif g.kind == "re_present":
                on = conn.execute(
                    text(
                        "SELECT max(status_on) FROM treatment_plan WHERE patient_id = :p AND code = :c "
                        "AND coalesce(tooth, '') = :t AND status = 'declined'"
                    ),  # fmt: skip
                    {"p": pid, "c": g.code, "t": g.tooth},
                ).scalar()
                assert on is not None and on <= SIM_TODAY - timedelta(days=CFG["declined"]["after_days"])
            assert g.fee >= 0 and g.label


def test_care_already_booked_on_the_visit_is_not_a_gap(found) -> None:
    conn, out = found
    pid = next(p for p, items in out.items() if any(g.code == "D0274" for g in items))
    office = conn.execute(
        text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
    ).scalar_one()
    fees = office_fees(office, settings.configs_dir)
    again = gaps.find(conn, [pid], SIM_TODAY, fees, settings.configs_dir, {pid: {"D0274"}})
    assert not any(g.code == "D0274" for g in again.get(pid, []))


def test_summary_reads_as_one_line() -> None:
    items = [
        gaps.Gap("p", "care_due", "D0274", "", "bitewing x-rays", 95.0, True),
        gaps.Gap("p", "care_due", "D1351", "3", "sealant", 85.0, True),
        gaps.Gap("p", "care_due", "D1351", "14", "sealant", 85.0, True),
        gaps.Gap("p", "re_present", "D2740", "19", "declined D2740 on #19 in Mar 2026: present again", 1500.0, True),
    ]
    line = gaps.summary(items)
    assert line == "due: bitewing x-rays; sealant on #3, #14 (plan pays again, about $265)"
    assert gaps.summary(items[3:]) == ""
