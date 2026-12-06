"""Provider scorecards and the fee schedule check, on the synced demo office.

Needs Postgres (make up); skips locally without it, required in CI.
"""

from datetime import timedelta

import pytest
from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.practice import fees, scorecards
from sadhana.simulator.population import SIM_TODAY

OFFICE = "group_queens"


@pytest.fixture(scope="module")
def office(engine, synced):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT config FROM sadhana_meta.offices WHERE office_id = :o"), {"o": OFFICE}
        ).scalar_one()


def test_scorecards_add_up_and_stay_in_range(engine, office) -> None:
    cfg = scorecards.load_settings(settings.configs_dir)
    with office_session(engine, OFFICE) as conn:
        rows = scorecards.build(conn, office, SIM_TODAY, settings.configs_dir)
        total = conn.execute(
            text("SELECT coalesce(sum(fee), 0) FROM ledger WHERE date > :s AND date <= :t AND provider_id IN "
                 "(SELECT staff_id FROM staff)"),
            {"s": SIM_TODAY - timedelta(days=cfg["window_days"]), "t": SIM_TODAY},
        ).scalar()  # fmt: skip
    assert rows and abs(sum(r["production"] for r in rows) - float(total)) < 1.0
    for r in rows:
        for k in ("missed_rate", "acceptance", "recare", "perio_share"):
            assert r[k] is None or 0 <= r[k] <= 1, (r["provider_id"], k)
        assert all(isinstance(n, str) for n in r["notes"])
    assert any(r["acceptance"] is not None for r in rows), "dentists are scored on diagnosed treatment"
    hyg = [r for r in rows if r["role"] == "hygienist"]
    assert hyg and all(r["recare"] is not None for r in hyg)
    assert any(r["production_to_wage"] for r in hyg)


def test_fee_check_totals_and_low_payers(engine) -> None:
    cfg = scorecards.load_settings(settings.configs_dir)
    with office_session(engine, OFFICE) as conn:
        fz = fees.check(conn, SIM_TODAY, cfg)
        wo = conn.execute(
            text("SELECT coalesce(sum(write_off), 0) FROM ledger WHERE date > :s AND date <= :t AND fee > 0 "
                 "AND code IS NOT NULL"),
            {"s": SIM_TODAY - timedelta(days=cfg["fees"]["window_days"]), "t": SIM_TODAY},
        ).scalar()  # fmt: skip
    assert fz["claims"] > 1000 and abs(fz["write_off"] - float(wo)) < 1.0
    assert all(p["allowed_ratio"] < cfg["fees"]["low_payer_ratio"] for p in fz["low_payers"])
    assert len(fz["top_write_off_codes"]) == cfg["fees"]["top_codes"]


def test_a_fee_below_a_payers_schedule_is_flagged(engine) -> None:
    cfg = scorecards.load_settings(settings.configs_dir)
    with office_session(engine, OFFICE) as conn:
        code, payer, fee = conn.execute(
            text("SELECT code, payer, fee FROM ledger WHERE payer IS NOT NULL AND date > :s AND fee > 0 "
                 "ORDER BY code, payer LIMIT 1"),
            {"s": SIM_TODAY - timedelta(days=200)},
        ).one()  # fmt: skip
        conn.execute(
            text("INSERT INTO payer_rates (office_id, payer, code, schedule, observed, claims, allowed_used) "
                 "VALUES (:o, :p, :c, :s, NULL, 0, :s) ON CONFLICT (payer, code) DO UPDATE SET schedule = :s"),
            {"o": OFFICE, "p": payer, "c": code, "s": float(fee) + 50},
        )  # fmt: skip
        try:
            fz = fees.check(conn, SIM_TODAY, cfg)
        finally:
            conn.execute(text("DELETE FROM payer_rates"))
    hit = [r for r in fz["below_schedule"] if r["payer"] == payer and r["code"] == code]
    assert hit and hit[0]["schedule"] - hit[0]["fee"] >= 49 and hit[0]["lost"] >= 0
