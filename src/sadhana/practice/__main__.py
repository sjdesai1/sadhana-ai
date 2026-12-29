"""The morning huddle sheet for each demo office, for the next day with visits booked.

Usage:
    python -m sadhana.practice                    # each office, next booked day after the simulator's today
    python -m sadhana.practice solo_manhattan --date 2026-11-03
"""

import argparse
from datetime import date
from pathlib import Path

from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.db import get_engine, office_session
from sadhana.practice import huddle
from sadhana.simulator.population import SIM_TODAY


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("offices", nargs="*")
    parser.add_argument("--date", type=date.fromisoformat)
    args = parser.parse_args()
    engine = get_engine()
    with engine.connect() as conn:
        offices = {r[0]: r[1] for r in conn.execute(text("SELECT office_id, config FROM sadhana_meta.offices"))}
    demo = sorted(p.stem for p in (settings.configs_dir / "offices").glob("*.json"))
    for office_id in args.offices or [o for o in demo if o in offices]:
        office = offices[office_id]
        with office_session(engine, office_id) as conn:
            day = args.date or huddle.next_day(conn, SIM_TODAY)
            if day is None:
                print(f"\n{office_id}: no visits booked ahead")
                continue
            h = huddle.build(conn, office, day, settings.configs_dir)
        out = Path(settings.outputs_dir) / "huddle" / office_id / f"{day}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(huddle.render(h, office.get("name", office_id)))
        c = h["counts"]
        usual = f" (usual day ${h['usual_production']:,.0f})" if h["usual_production"] else ""
        print(f"\n{office_id}: huddle for {day:%a %b %d}, {len(h['visits'])} visits, "
              f"${h['production_scheduled']:,.0f} scheduled{usual}")  # fmt: skip
        print(f"  at risk {c['at_risk']}, balances {c['balance']}, insurance {c['insurance']}, treatment "
              f"{c['treatment']}, likely to leave {c['likely_to_leave']}, family due {c['family']}, "
              f"cosmetic {c['cosmetic']}, same-day {c['same_day']}, lab work ready {c['lab_ready']}")  # fmt: skip
        print(f"  left last day without a next visit: {len(h['left_unbooked'])}")
        print(f"  holds released for today (emergencies, new patients): {len(h['released_holds'])}")
        dk = h["desk"]
        print(f"  desk: {dk['open']} calls and follow-ups waiting; today's front desk gets through about "
              f"{dk['capacity']}; usually late: {c['late']}")  # fmt: skip
        ex = h["exams"]
        print(f"  exams: {len(ex['exams'])} planned, {len(ex['conflicts'])} conflicts; patients wait "
              f"{ex['wait_minutes']} min after cleanings ({ex['usual_way_wait_minutes']} if the doctor is called "
              "at the end)")  # fmt: skip
        print(f"  sheet: {out}")


if __name__ == "__main__":
    main()
