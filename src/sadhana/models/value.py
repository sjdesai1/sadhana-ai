"""What each patient is worth to the office, and what is at risk if they leave.

- Annual value: what the office collected from the patient over the last two years, per year, times the office's
  margin share (margin over collected, across its procedures and payers)
- Lifetime value: annual value over the next three years, each year weighted by the chance they are still a
  patient (from the churn score) and discounted 10% a year
- Value at risk: chance of leaving in the next year x lifetime value

The list goes to the front desk and the dentist (who to call, who to see personally); no patient sees a score.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import Connection, insert, text

from sadhana.config import settings
from sadhana.data.schema import patient_value
from sadhana.economics import observed
from sadhana.economics.engine import build, inputs_for

Row = dict[str, Any]
YEARS, DISCOUNT = 3, 0.9


def margin_share(conn: Connection, office: Row) -> float:
    econ = build(inputs_for(office, settings.configs_dir, observed.load(conn)))
    mix = office["payer_mix"]
    collected = sum(mix.get(r["payer"], 0) * r["collected"] for r in econ.detail)
    margin = sum(mix.get(r["payer"], 0) * r["net_margin"] for r in econ.detail)
    return max(0.0, min(1.0, margin / collected)) if collected else 0.4


def compute(conn: Connection, office: Row, churn: pd.DataFrame, today: date) -> pd.DataFrame:
    """One row per scored patient: churn risk, annual value, lifetime value, value at risk."""
    paid = dict(
        conn.execute(
            text(
                "SELECT patient_id, sum(coalesce(primary_paid, 0) + coalesce(secondary_paid, 0) + "
                "coalesce(patient_portion, 0)) FROM ledger WHERE date > :d AND date <= :t GROUP BY patient_id"
            ),
            {"d": today - timedelta(days=730), "t": today},
        ).all()
    )
    share = margin_share(conn, office)
    out = churn.rename(columns={"score": "churn_risk"})[["patient_id", "churn_risk"]].copy()
    out["annual_value"] = out["patient_id"].map(lambda p: float(paid.get(p, 0.0)) / 2 * share)
    stay = 1 - out["churn_risk"]
    out["lifetime_value"] = out["annual_value"] * sum((stay**y) * DISCOUNT ** (y - 1) for y in range(1, YEARS + 1))
    out["value_at_risk"] = out["churn_risk"] * out["lifetime_value"]
    return out.round({"churn_risk": 4, "annual_value": 2, "lifetime_value": 2, "value_at_risk": 2})


def save(conn: Connection, office_id: str, values: pd.DataFrame) -> None:
    conn.execute(text("DELETE FROM patient_value"))
    if len(values):
        conn.execute(insert(patient_value), [{"office_id": office_id, **r} for r in values.to_dict("records")])
