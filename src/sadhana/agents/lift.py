"""Measuring what outreach changes: success rates of the outreach group against the holdout group.

lift = (outreach rate - holdout rate) / (1 - holdout rate): the share of people who would not have acted on their
own that outreach moved. Same terms as the optimizer's `outreach_lift`, which uses the measured value once the
holdout is big enough, and its own assumption until then.
"""

from __future__ import annotations

import math
from datetime import date

from sqlalchemy import Connection, Engine, insert, text

from sadhana.data.schema import lift_estimates

Row = dict


SEGMENTS = ("new", "established", "lapsed")


def _estimate(n1: int, p1: float, n0: int, p0: float) -> Row:
    """Lift and its 95% interval. The interval uses the Agresti-Caffo adjustment (one success and one failure added
    to each arm): with a small holdout and no successes in it, the plain formula claims no uncertainty about the
    holdout rate and gives an interval far too narrow. The lift itself is the plain difference."""
    a1, a0 = (p1 * n1 + 1) / (n1 + 2), (p0 * n0 + 1) / (n0 + 2)
    se = math.sqrt(a1 * (1 - a1) / (n1 + 2) + a0 * (1 - a0) / (n0 + 2))
    scale = 1 - p0 if p0 < 1 else 1.0
    return {
        "n_outreach": n1,
        "n_holdout": n0,
        "rate_outreach": round(p1, 4),
        "rate_holdout": round(p0, 4),
        "lift": round((p1 - p0) / scale, 4),
        "ci_low": round((a1 - a0 - 1.96 * se) / scale, 4),
        "ci_high": round((a1 - a0 + 1.96 * se) / scale, 4),
    }


def pooled(estimates: list[Row]) -> Row | None:
    """One lift from several offices' estimates of the same group: the fixed-effect (inverse-variance) average, the
    way a trial run at many sites is combined. Each office's lift is weighted by how precisely it was measured (one
    over its standard error squared, from its 95% interval), so an office with 3 people held back barely counts and
    one with 300 counts a lot. Offices keep their own holdout rates; only the lift, a share of the people who would
    not have acted anyway, is combined. Only counts and rates cross between offices, never a patient."""
    weights = []
    for e in estimates:
        se = (float(e["ci_high"]) - float(e["ci_low"])) / (2 * 1.96)
        if se > 0:
            weights.append((1 / se**2, float(e["lift"])))
    if not weights:
        return None
    total = sum(w for w, _ in weights)
    lift = sum(w * v for w, v in weights) / total
    se = 1 / math.sqrt(total)
    return {
        "offices": len(weights),
        "n_outreach": sum(int(e["n_outreach"]) for e in estimates),
        "n_holdout": sum(int(e["n_holdout"]) for e in estimates),
        "lift": round(lift, 4),
        "ci_low": round(lift - 1.96 * se, 4),
        "ci_high": round(lift + 1.96 * se, 4),
    }


def measure(conn: Connection) -> list[Row]:
    """Lift and a 95% interval per group, and per group and segment (new, established, lapsed), from every target
    with a result so far (by arm, intention to treat). Segment rows need at least 10 people in each arm."""
    rows = conn.execute(
        text(
            "SELECT t.lift_group, coalesce(t.segment, ''), t.arm, count(*) AS n, avg(r.success::int) AS rate "
            "FROM outreach_targets t JOIN outreach_results r USING (target_id) GROUP BY 1, 2, 3"
        )
    ).all()
    by: dict[tuple[str, str], dict[str, tuple[int, float]]] = {}
    totals: dict[str, dict[str, list[float]]] = {}
    for group, segment, arm, n, rate in rows:
        by.setdefault((group, segment), {})[arm] = (int(n), float(rate))
        t = totals.setdefault(group, {}).setdefault(arm, [0, 0.0])
        t[0] += int(n)
        t[1] += int(n) * float(rate)
    out = []
    for group, arms in sorted(totals.items()):
        if "outreach" in arms and "holdout" in arms:
            (n1, s1), (n0, s0) = arms["outreach"], arms["holdout"]
            out.append({"lift_group": group, "segment": None, **_estimate(int(n1), s1 / n1, int(n0), s0 / n0)})
    for (group, segment), arms in sorted(by.items()):
        if segment and "outreach" in arms and "holdout" in arms and min(arms["outreach"][0], arms["holdout"][0]) >= 10:
            (n1, p1), (n0, p0) = arms["outreach"], arms["holdout"]
            out.append({"lift_group": group, "segment": segment, **_estimate(n1, p1, n0, p0)})
    return out


def save(engine: Engine, office_id: str, as_of: date, estimates: list[Row]) -> None:
    with engine.begin() as conn:
        for e in estimates:
            conn.execute(insert(lift_estimates).values(office_id=office_id, as_of=as_of, **e))


def pool_of(conn: Connection, office_id: str) -> list[str]:
    """The offices whose lifts are measured together with this one: every office with the same `lift_pool` in its
    settings (the demo offices share one; at the pilot, the pilot offices), or the office alone."""
    name = conn.execute(
        text("SELECT config->>'lift_pool' FROM sadhana_meta.offices WHERE office_id = :o"), {"o": office_id}
    ).scalar()
    if not name:
        return [office_id]
    ids = conn.execute(
        text("SELECT office_id FROM sadhana_meta.offices WHERE config->>'lift_pool' = :p"), {"p": name}
    ).scalars()
    return sorted(set(ids) | {office_id})


def latest_by_office(conn: Connection, offices: list[str]) -> dict[str, list[Row]]:
    """Each office's most recent whole-group estimate, by group."""
    out: dict[str, list[Row]] = {}
    for r in conn.execute(
        text(
            "SELECT DISTINCT ON (office_id, lift_group) office_id, lift_group, n_outreach, n_holdout, "
            "rate_outreach, rate_holdout, lift, ci_low, ci_high FROM sadhana_meta.lift_estimates "
            "WHERE office_id = ANY(:ids) AND segment IS NULL "
            "ORDER BY office_id, lift_group, measured_at DESC, id DESC"
        ),
        {"ids": offices},
    ).mappings():
        out.setdefault(r["lift_group"], []).append(dict(r))
    return out


def latest(engine: Engine, office_id: str, min_holdout: int) -> dict[str, float]:
    """The measured lift per group the planner uses: pooled across the office's `lift_pool` (the same lift the
    report applies), only where the people held back behind it are enough to trust, and only for groups this
    office has measured itself."""
    with engine.connect() as conn:
        by_group = latest_by_office(conn, pool_of(conn, office_id))
    out = {}
    for group, rows in by_group.items():
        if not any(r["office_id"] == office_id for r in rows):
            continue
        est = pooled(rows) if len(rows) > 1 else rows[0]
        if est is not None and int(est["n_holdout"]) >= min_holdout:
            out[group] = max(0.0, float(est["lift"]))
    return out
