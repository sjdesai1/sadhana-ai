"""Plan the next two weeks and the next 13 weeks for every synced office (make models first).

Usage:
    python -m sadhana.optimizer
    python -m sadhana.optimizer solo_manhattan
"""

import argparse
from datetime import date

from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.db import get_engine
from sadhana.optimizer.horizon import forecast_office
from sadhana.optimizer.run import plan_office
from sadhana.simulator.population import SIM_TODAY


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("offices", nargs="*")
    args = parser.parse_args()
    engine = get_engine()
    with engine.connect() as conn:
        synced = conn.execute(text("SELECT office_id, source FROM sadhana_meta.offices ORDER BY office_id")).all()
    demo = {p.stem for p in (settings.configs_dir / "offices").glob("*.json")}
    wanted = set(args.offices) or demo
    for office_id, source in synced:
        if office_id not in wanted:
            continue
        today = SIM_TODAY if source == "simulator" else date.today()
        s = plan_office(engine, office_id, today).summary()
        lifts = ", ".join(f"{k} {v:.0%} ({s['lift_source'][k]})" for k, v in s["outreach_lift"].items())
        cols = ", ".join(f"{n} {c}" for c, n in sorted(s["filled_by_column"].items()))
        print(
            f"\n{office_id} (as of {today})\n"
            f"  open: {s['open_blocks']} blocks, {s['open_hours']} chair hours in the next two weeks\n"
            f"  plan: {s['filled_blocks']} offers ({cols}), expected ${s['expected_value']:,.0f}; "
            f"{s['family_offers']} of them next to or alongside a household member's cleaning, {s['same_day_offers']} "
            "next to the patient's own booked visit (same-day treatment)\n"
            f"  at risk: {s['at_risk_visits']} booked visits, ${s['value_at_risk']:,.0f} expected to be lost\n"
            f"  payers paying under their schedule: {', '.join(s['payers_flagged']) or 'none'}\n"
            f"  overbook: {s['overbook']} slots worth doubling up, expected net ${s['overbook_net']:,.0f}\n"
            f"  outreach lift used: {lifts}"
        )
        hd = s["holds"]
        if hd:
            names = {"emergency": "emergencies", "new_patient": "new patients"}
            parts = [
                f"{v['holds']} of {v.get('wanted', v['holds'])} wanted for {names.get(k, k)} ({v['hours']} hours)"
                + (" (no open stretch long enough for the rest)" if v.get("wanted", 0) > v["holds"] else "")
                for k, v in hd.items()
            ]
            print("  held back: " + "; ".join(parts) + ", released the day before")
        rm = s["reminders"]
        if rm:
            print(
                f"  reminders: {rm['reliable']:,} reliable visits get the office's own reminder only; {rm['usual']:,} "
                f"get one confirmation text; {rm['high']:,} likely to miss get a text and a call if no reply (others "
                "too when no reply pushes them into that tier)"
            )
        iw = s["insurance_waits"]
        if iw:
            print(
                f"  insurance: {iw['cleanings_waiting_for_coverage']:,} cleanings held until the plan covers them; "
                f"{iw['items_moved_to_january']:,} items wait for January's max ({iw['patients_saving_by_january']:,} "
                f"patients save about ${iw['patient_savings']:,.0f})"
            )
        ny = s["new_year"]
        if ny.get("active"):
            print(
                f"  new year: {ny['maxed_out']:,} patients maxed out last year's insurance and {ny['put_off']:,} put "
                f"off diagnosed work (${ny['open_value']:,.0f}); "
                f"{'outreach follows up now' if ny['outreach'] else 'for the desk to pre-book January'}"
            )
        ye = s["year_end"]
        if ye.get("active"):
            print(
                f"  year-end: {ye['covered_checkups']:,} patients can still use a covered cleaning and exam "
                f"(about ${ye['checkup_visit_value']:,.0f} of visits; ${ye['checkup_benefits_left']:,.0f} unused "
                f"(estimated) on their plans in total); {ye['notes']} notes for the dentist on "
                f"booked visits (${ye['notes_open_value']:,.0f} of diagnosed work not booked); "
                f"{ye['cosmetic_for_review']} cosmetic items for the dentist to review"
            )
        wb = s.get("win_back") or {}
        if wb.get("patients"):
            print(
                f"  win-back: {wb['patients']:,} patients gone 18 months or more (archived never), worth about "
                f"${wb['value_if_back']:,.0f} if they came back; the top 100 ${wb['top_100_value']:,.0f}; "
                f"{wb['with_open_items']:,} have diagnosed work not done"
            )
        q = forecast_office(engine, office_id, today).summary()
        empty = ", ".join(f"{w['week']} ({w['unfilled_hours']:.0f}h)" for w in q["emptiest_weeks"])
        print(
            f"  next 13 weeks: {q['capacity_hours']:,.0f} chair hours; usual booking fills {q['utilization']:.0%} "
            f"(${q['expected_value']:,.0f} margin)\n"
            f"    outreach adds {q['outreach_hours']:,.0f} hours (${q['outreach_value']:,.0f}), "
            f"to {q['utilization_with_outreach']:.0%}; "
            f"{q['unfilled_hours']:,.0f} hours still open\n"
            f"    emptiest weeks: {empty}\n"
            f"    insurance resetting in the next 3 months (estimated): ${q['benefits_expiring']:,.0f} across "
            f"{q['benefits_patients']:,} patients"
        )


if __name__ == "__main__":
    main()
