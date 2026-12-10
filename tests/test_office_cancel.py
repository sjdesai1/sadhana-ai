"""Visits the office cancelled (a provider out sick, a storm closure), told apart from the patient's own."""

import pandas as pd

from sadhana.models import features as F


def _appts() -> pd.DataFrame:
    d = pd.Timestamp("2026-03-10")
    week = pd.Timedelta(days=7)
    rows = [  # D1 out sick on Mar 10: three visits cancelled that morning, then rebooked
        ("A1", "P1", "D1", d, "cancelled", d, ""),
        ("A2", "P2", "D1", d, "cancelled", d, ""),
        ("A3", "P3", "D1", d, "cancelled", d, ""),
        ("A4", "P1", "D1", d + week, "scheduled", pd.NaT, "A1"),
        # P4 cancelled their own visit the week before; P5 cancelled their own the same morning, alone
        ("A5", "P4", "D2", d, "cancelled", d - week, ""),
        ("A6", "P5", "D2", d, "cancelled", d, ""),
        ("A7", "P4", "D2", d + week, "scheduled", pd.NaT, "A5"),
    ]
    cols = ["appt_id", "patient_id", "provider_id", "date", "status", "status_on", "rebook_of"]
    return pd.DataFrame(rows, columns=cols)


def test_a_provider_out_day_is_the_offices_doing() -> None:
    a = _appts()
    flagged = set(a.loc[F.office_cancelled(a), "appt_id"])
    assert flagged == {"A1", "A2", "A3"}  # one cancellation on a morning, or one ahead of time, is the patient's
    assert F.office_cancelled(a.iloc[0:0]).empty
