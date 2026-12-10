"""Rebooking when the office has to cancel: a storm closure or a provider out sick.

The office tells Sadhana (the API, or `make rebook`) which day and who: one provider, or the whole office. Every
visit affected is cancelled, and each patient gets a text with the next two times from the day after ("Reply 1 or
2"), their reply books it like any other. Patients texts cannot reach, or with nothing open to offer, go to the
front desk as calls. The day is recorded as out (`provider_out`), so nothing else is booked with that provider
that day: not by the plan, not by text.

Moving a visit the office cancelled is a service message, not outreach: no holdout group and no weekly cap, but
opt-outs and consent still apply.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import Connection, text

from sadhana.agents.replies import ReplyDesk

Row = dict[str, Any]
NOT_CANCELLED = "NOT IN (SELECT appt_id FROM pending_bookings WHERE kind = 'cancel' AND appt_id IS NOT NULL)"


def rebook(
    conn: Connection, office: Row, settings: Row, today: date, when: date, provider: str | None = None,
    reason: str = "provider_out", replies: ReplyDesk | None = None,
) -> Row:  # fmt: skip
    """Move every visit on `when` (one provider's, or the whole office's when `provider` is None)."""
    reason = "closure" if provider is None else reason
    conn.execute(
        text(
            "INSERT INTO provider_out (office_id, date, provider_id, reason, reported_on) VALUES (:o, :d, :p, :r, :t) "
            "ON CONFLICT (date, provider_id) DO NOTHING"
        ),
        {"o": office["office_id"], "d": when, "p": provider or "all", "r": reason, "t": today},
    )
    who = "AND (CAST(:p AS text) IS NULL OR provider_id = :p)"
    sql = (
        f"SELECT appt_id FROM appointments WHERE status = 'scheduled' AND date = :d AND appt_id {NOT_CANCELLED} {who} "
        f"UNION SELECT booking_id FROM pending_bookings WHERE kind = 'book' AND date = :d "
        f"AND booking_id {NOT_CANCELLED} {who} ORDER BY 1"
    )
    visits = [r[0] for r in conn.execute(text(sql), {"d": when, "p": provider})]
    rd = replies or ReplyDesk(conn, office, settings, today)
    rd.new_day(today)
    rd.sched.cal.take_out(when, provider or "all")
    counts: Row = {"visits": len(visits)}
    for appt in visits:
        out = rd.move(appt, when, reason)
        counts[out] = counts.get(out, 0) + 1
    return counts


def out_days(conn: Connection, after: date) -> list[tuple[date, str]]:
    """Days a provider (or "all") is out, from `after` on."""
    return [(d, p) for d, p in conn.execute(text("SELECT date, provider_id FROM provider_out WHERE date > :d"),
                                            {"d": after})]  # fmt: skip


def main() -> None:
    """make rebook o=group_queens date=2026-11-05 provider=H2 (no provider: the whole office is closed)."""
    import argparse

    from sadhana.config import settings
    from sadhana.data.db import get_engine, office_session
    from sadhana.messaging.policy import load_settings
    from sadhana.simulator.population import SIM_TODAY

    parser = argparse.ArgumentParser()
    parser.add_argument("office")
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--provider")
    args = parser.parse_args()
    engine = get_engine()
    with engine.connect() as conn:
        office, source = conn.execute(
            text("SELECT config, source FROM sadhana_meta.offices WHERE office_id = :o"), {"o": args.office}
        ).one()
    today = SIM_TODAY if source == "simulator" else date.today()
    with office_session(engine, args.office) as conn:
        r = rebook(conn, office, load_settings(settings.configs_dir), today, args.date, args.provider)
    who = args.provider or "the whole office"
    print(f"{args.office}: {who} out on {args.date}: {r}")


if __name__ == "__main__":
    main()
