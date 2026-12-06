"""Fee schedule check: where the office's fees leave money behind, from the last year of claims.

- Fees below what a payer allows: insurers pay the lesser of the fee and their schedule, so a fee under a payer's
  schedule throws away the difference on every claim (from `payer_rates`, the schedules on file and learned)
- Codes billed at more than one fee: usually a fee schedule entry error
- Where write-offs go: the codes and payers with the most written off, and payers allowing under 55% of the fee on
  average (candidates to renegotiate, or to weigh when deciding which plans to accept)

Comparing fees with the local market needs paid fee data (v4); this check uses only the office's own claims.
"""

from __future__ import annotations

from datetime import date, timedelta
from statistics import median
from typing import Any

from sqlalchemy import Connection, text

Row = dict[str, Any]


def check(conn: Connection, today: date, cfg: Row) -> Row:
    f = cfg["fees"]
    rows = conn.execute(
        text(
            "SELECT code, payer, fee, allowed, write_off FROM ledger WHERE date > :s AND date <= :t AND fee > 0 "
            "AND code IS NOT NULL ORDER BY code, payer"
        ),
        {"s": today - timedelta(days=f["window_days"]), "t": today},
    ).all()
    by_code: dict[str, Row] = {}
    by_payer: dict[str, Row] = {}
    pair: dict[tuple[str, str], int] = {}
    for code, payer, fee, allowed, wo in rows:
        fee, wo = float(fee), float(wo or 0)
        c = by_code.setdefault(code, {"code": code, "claims": 0, "fees": [], "write_off": 0.0})
        c["claims"] += 1
        c["fees"].append(fee)
        c["write_off"] += wo
        if payer and allowed is not None:
            p = by_payer.setdefault(payer, {"payer": payer, "fee": 0.0, "allowed": 0.0, "write_off": 0.0, "claims": 0})
            p["fee"] += fee
            p["allowed"] += float(allowed)
            p["write_off"] += wo
            p["claims"] += 1
            pair[(payer, code)] = pair.get((payer, code), 0) + 1
    office_fee = {c: round(median(v["fees"]), 2) for c, v in by_code.items()}
    below = []
    for payer, code, schedule in conn.execute(
        text("SELECT payer, code, schedule FROM payer_rates WHERE schedule IS NOT NULL ORDER BY payer, code")
    ):
        fee = office_fee.get(code)
        if fee is not None and float(schedule) > fee + 0.5:
            n = pair.get((payer, code), 0)
            below.append({"payer": payer, "code": code, "fee": fee, "schedule": float(schedule), "claims": n,
                          "lost": round(n * (float(schedule) - fee), 2)})  # fmt: skip
    below.sort(key=lambda r: (-r["lost"], r["payer"], r["code"]))
    mixed = sorted(
        ({"code": c, "fees": sorted(set(v["fees"]))} for c, v in by_code.items() if len(set(v["fees"])) > 1),
        key=lambda r: r["code"],
    )
    payers = []
    for p in by_payer.values():
        ratio = p["allowed"] / p["fee"] if p["fee"] else None
        payers.append({**p, "allowed_ratio": round(ratio, 4) if ratio is not None else None,
                       "low": ratio is not None and ratio < f["low_payer_ratio"],
                       "write_off": round(p["write_off"], 2), "fee": round(p["fee"], 2),
                       "allowed": round(p["allowed"], 2)})  # fmt: skip
    payers.sort(key=lambda r: (-r["write_off"], r["payer"]))
    top = sorted(by_code.values(), key=lambda v: (-v["write_off"], v["code"]))[: f["top_codes"]]
    return {
        "claims": len(rows),
        "write_off": round(sum(v["write_off"] for v in by_code.values()), 2),
        "below_schedule": below,
        "below_schedule_lost": round(sum(r["lost"] for r in below), 2),
        "mixed_fees": mixed,
        "payers": payers,
        "low_payers": [p for p in payers if p["low"]],
        "top_write_off_codes": [
            {
                "code": v["code"],
                "claims": v["claims"],
                "fee": office_fee[v["code"]],
                "write_off": round(v["write_off"], 2),
            }
            for v in top
        ],  # fmt: skip
    }
