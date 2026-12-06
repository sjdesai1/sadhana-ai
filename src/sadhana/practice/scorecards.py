"""Provider scorecards: one row per provider for the last 90 days, with notes where a number is off target.

- Everyone: completed visits, hours, production and collections, production per hour, missed-visit rate on their
  schedule (no-shows and late cancellations)
- Dentists: treatment they diagnosed and how much was accepted (items diagnosed at least 30 days ago, so patients
  had time to decide), and the average value of an accepted item
- Hygienists: share of their cleaning patients back or booked within seven months (pre-booking), share of visits
  with periodontal care, and production against their wage (rule of thumb: about 3x)

For coaching and planning; never shown to patients. Targets are in `configs/practice.json`.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

from sadhana.data.queries import office_fees

Row = dict[str, Any]


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "practice.json").read_text())


def _rate(n: float, d: float) -> float | None:
    return round(n / d, 4) if d else None


def build(conn: Connection, office: Row, today: date, configs_dir: Path) -> list[Row]:
    cfg = load_settings(configs_dir)
    t = cfg["targets"]
    start = today - timedelta(days=cfg["window_days"])
    staff = {
        r[0]: {"role": r[1], "comp": r[2] if isinstance(r[2], dict) else json.loads(r[2] or "{}")}
        for r in conn.execute(text("SELECT staff_id, role, comp FROM staff ORDER BY staff_id"))
    }
    visits = {
        r[0]: r[1:]
        for r in conn.execute(
            text(
                "SELECT provider_id, count(*) FILTER (WHERE status = 'completed'), "
                "count(*) FILTER (WHERE status IN ('no_show', 'late_cancel')), "
                "count(*) FILTER (WHERE status IN ('completed', 'no_show', 'late_cancel')), "
                "coalesce(sum(extract(epoch FROM (\"end\" - start)) / 3600) FILTER (WHERE status = 'completed'), 0) "
                "FROM appointments WHERE date > :s AND date <= :t GROUP BY provider_id"
            ),
            {"s": start, "t": today},
        )
    }
    money = {
        r[0]: (float(r[1] or 0), float(r[2] or 0))
        for r in conn.execute(
            text(
                "SELECT provider_id, sum(fee), sum(coalesce(primary_paid, 0) + coalesce(secondary_paid, 0) + "
                "coalesce(patient_portion, 0)) FROM ledger WHERE date > :s AND date <= :t GROUP BY provider_id"
            ),
            {"s": start, "t": today},
        )
    }
    dentists = [s for s, v in staff.items() if "dentist" in v["role"] or v["role"] in ("specialist", "endodontist")]
    fees = office_fees(office, configs_dir)
    diagnosed: dict[str, list[tuple[str, str]]] = {}
    if dentists:
        for _plan_id, prov, status, code in conn.execute(
            text(
                "SELECT DISTINCT ON (tp.plan_id) tp.plan_id, a.provider_id, tp.status, tp.code FROM treatment_plan tp "
                "JOIN appointments a ON a.patient_id = tp.patient_id AND a.date = tp.diagnosed_on "
                "AND a.status = 'completed' AND a.provider_id = ANY(:d) "
                "WHERE tp.diagnosed_on > :s AND tp.diagnosed_on <= :lag ORDER BY tp.plan_id, a.provider_id"
            ),
            {"d": dentists, "s": start - timedelta(days=cfg["acceptance_lag_days"]),
             "lag": today - timedelta(days=cfg["acceptance_lag_days"])},
        ):  # fmt: skip
            diagnosed.setdefault(prov, []).append((status, code))
    recare = {
        r[0]: (int(r[1]), int(r[2]), int(r[3]))
        for r in conn.execute(
            text(
                "SELECT a.provider_id, count(*), count(*) FILTER (WHERE EXISTS (SELECT 1 FROM appointments b "
                "WHERE b.patient_id = a.patient_id AND b.date > a.date AND b.date <= a.date + :m "
                "AND b.status IN ('scheduled', 'completed') AND b.\"column\" = 'hygiene')), "
                "count(*) FILTER (WHERE a.codes ~ :perio) "
                "FROM appointments a WHERE a.\"column\" = 'hygiene' AND a.status = 'completed' "
                "AND a.date > :s AND a.date <= :t GROUP BY a.provider_id"
            ),
            {"m": cfg["recare_months"] * 30, "perio": "|".join(cfg["perio_codes"]), "s": start, "t": today},
        )
    }
    out = []
    for pid, info in staff.items():
        if pid not in visits and pid not in money:
            continue
        done, missed, booked, hours = visits.get(pid, (0, 0, 0, 0))
        produced, collected = money.get(pid, (0.0, 0.0))
        hours = float(hours or 0)
        row: Row = {
            "provider_id": pid, "role": info["role"], "visits": int(done), "hours": round(hours, 1),
            "production": round(produced, 2), "collected": round(collected, 2),
            "production_per_hour": round(produced / hours, 2) if hours else None,
            "missed_rate": _rate(missed, booked), "treatment_diagnosed": None, "treatment_accepted": None,
            "acceptance": None, "avg_accepted_value": None, "recare": None, "perio_share": None,
            "production_to_wage": None, "notes": [],
        }  # fmt: skip
        if row["missed_rate"] is not None and row["missed_rate"] > t["missed_rate"]:
            row["notes"].append(f"{row['missed_rate']:.0%} of visits on this schedule were missed (target under "
                                f"{t['missed_rate']:.0%}): confirmations and reminders by risk help")  # fmt: skip
        items = diagnosed.get(pid, [])
        if items:
            accepted = [c for s, c in items if s in ("accepted", "scheduled", "completed")]
            row.update(treatment_diagnosed=len(items), treatment_accepted=len(accepted),
                       acceptance=_rate(len(accepted), len(items)),
                       avg_accepted_value=round(sum(fees.get(c, 0) for c in accepted) / len(accepted), 2)
                       if accepted else None)  # fmt: skip
            if row["acceptance"] < t["treatment_acceptance"]:
                target = t["treatment_acceptance"]
                row["notes"].append(f"{row['acceptance']:.0%} of diagnosed treatment accepted (target {target:.0%}): "
                                    "follow-up texts and same-day starts help")  # fmt: skip
        if pid in recare:
            n, back, perio = recare[pid]
            row.update(recare=_rate(back, n), perio_share=_rate(perio, n))
            if row["recare"] is not None and row["recare"] < t["hygiene_recare"]:
                row["notes"].append(f"{row['recare']:.0%} of cleaning patients back or booked within "
                                    f"{cfg['recare_months']} months (target {t['hygiene_recare']:.0%}): book the next "
                                    "cleaning before they leave")  # fmt: skip
            wage = float(info["comp"].get("rate", 0) or 0) if info["comp"].get("type") == "hourly" else 0.0
            if wage and row["production_per_hour"]:
                row["production_to_wage"] = round(row["production_per_hour"] / wage, 2)
                if row["production_to_wage"] < t["hygiene_production_to_wage"]:
                    row["notes"].append(f"production is {row['production_to_wage']:.1f}x wage (rule of thumb about "
                                        f"{t['hygiene_production_to_wage']:.0f}x): open hygiene time and perio "
                                        "follow-up help")  # fmt: skip
        out.append(row)
    return out
