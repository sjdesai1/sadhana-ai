"""The reply signal: a visit whose patient has not answered the confirmation text is more likely to be missed.

How much more is measured on the office's own confirmations: the missed-visit rate of visits with no reply, against
the rate across all confirmed-by-text visits, once their outcomes are known. Until enough are known it leans on an
assumed ratio (no reply: about twice as likely to miss), shrunk toward the measured one as outcomes come in, so a
handful of early visits cannot swing it.

The day before a visit, the score of a visit with no reply is raised by that ratio. The outreach agent uses it to
decide the day-before desk call, and the huddle uses it to flag visits at risk.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import Connection, text

Row = dict[str, Any]


def ratio(conn: Connection, day: date, cfg: Row) -> Row:
    """{"ratio", "known", "source"}: how much likelier a visit with no reply is to be missed, as of `day`."""
    rows = conn.execute(
        text(
            "SELECT r.success, EXISTS (SELECT 1 FROM desk_tasks d WHERE d.summary = 'Confirmed visit ' || t.ref_id) "
            "FROM outreach_targets t JOIN outreach_results r USING (target_id) "
            "WHERE t.purpose = 'confirm' AND t.status = 'messaged' AND r.observed_on <= :d"
        ),
        {"d": day},
    ).all()
    prior, k = cfg["prior_ratio"], cfg["prior_weight"]
    n = len(rows)
    if not n:
        return {"ratio": prior, "known": 0, "source": "assumed"}
    miss_all = (sum(not s for s, _ in rows) + 1) / (n + 2)
    silent = [s for s, confirmed in rows if not confirmed]
    miss_silent = (sum(not s for s in silent) + 1) / (len(silent) + 2)
    measured = miss_silent / miss_all
    return {
        "ratio": round((n * measured + k * prior) / (n + k), 3),
        "known": n,
        "source": "measured" if n >= cfg["min_known"] else "assumed",
    }


def adjust(p: float, r: float) -> float:
    """A missed-visit chance raised for a visit with no reply (capped well short of certain)."""
    return min(0.95, p * r)


def confirmed(conn: Connection) -> set[str]:
    """Visits confirmed by text."""
    return {
        r[0].removeprefix("Confirmed visit ")
        for r in conn.execute(text("SELECT summary FROM desk_tasks WHERE summary LIKE 'Confirmed visit %'"))
    }
