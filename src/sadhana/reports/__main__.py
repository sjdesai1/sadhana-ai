"""Write the monthly report for every synced demo office (make outreach first).

Usage:
    python -m sadhana.reports
    python -m sadhana.reports solo_manhattan
"""

import argparse
import json
from datetime import date
from pathlib import Path

from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.db import get_engine
from sadhana.reports.html import render
from sadhana.reports.monthly import build_report
from sadhana.simulator.population import SIM_TODAY


def _print_owner(o: dict) -> None:
    """The owner's section in a few lines: payer mix, referred-out work, hygiene hours, template, sources."""
    pm = o.get("payer_mix") or {}
    if pm:
        low = ", ".join(f"{p['payer']} ${p['per_chair_hour']:,.0f}" for p in pm["low"]) or "none"
        print(f"  payers: ${pm['per_chair_hour']:,.0f} collected per chair hour on average; under 75% of it: {low}")
    ref = o.get("referred_out") or {}
    if ref.get("items"):
        top = ref["kinds"][0]
        need = (f"keeping it would take {top['would_take']}" if top["would_take"]
                else "a provider on staff can do it: referred by choice")  # fmt: skip
        print(f"  referred out: {ref['items']:,} items, ${ref['fees']:,.0f} in fees a year; most is "
              f"{top['kind'].replace('_', ' ')} (${top['fees']:,.0f}): {need}")  # fmt: skip
    h = o.get("hygiene") or {}
    if h:
        days = h["first_open_in_days"]
        wait = ("no opening in four months" if days is None else "first opening tomorrow" if days == 1
                else f"first opening in {days} days")  # fmt: skip
        verdict = (f"add about {h['extra_hours_week']} hours a week (about ${h['extra_net_year']:,.0f} a year after "
                   "pay)" if h["add_hours"] else "no need for more hours yet")  # fmt: skip
        print(f"  hygiene: {h['chair_use']:.0%} full, {wait}, {h['overdue_unbooked']:,} overdue with nothing booked; "
              f"{verdict}")  # fmt: skip
    for m in (o.get("template") or {}).get("moves", []):
        print(f"  template: {m['column']} runs {m['to_use']:.0%} full on {m['to']} and {m['from_use']:.0%} on "
              f"{m['from']}: move hours from {m['from']} to {m['to']}")  # fmt: skip
    srcs = o.get("sources") or []
    if srcs:
        print("  new patients by source: " + "; ".join(
            f"{r['source'].replace('_', ' ')} {r['new_last_year']}"
            + (f" (${r['first_year_spend']:,.0f} first year)" if r["first_year_spend"] is not None else "")
            for r in srcs[:5]))  # fmt: skip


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
        report = build_report(engine, office_id, today)
        out = Path(settings.outputs_dir) / "reports" / office_id
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.html").write_text(render(report))
        (out / "report.json").write_text(json.dumps(report.as_dict(), indent=2, default=str) + "\n")
        low, high = report.recovered_range
        print(f"\n{office_id}: recovered at least ${report.recovered_at_least:,.0f} ({report.roi_at_least:.0f}x "
              f"the ${report.fee:,.0f} fee); most likely ${report.recovered_total:,.0f} (range ${low:,.0f} to "
              f"${high:,.0f}); margin ${report.margin_total:,.0f}")  # fmt: skip
        for r in report.recovered:
            unit = {"care_due": "items done", "balance": "balances paid"}.get(r.get("lift_group") or "", "visits")
            print(f"  {r['source']}: {r['extra_bookings']:,.0f} extra {unit}, ${r['collected']:,.0f}")
        for u in report.uplift:
            if u["top_half_lift"] is not None:
                print(
                    f"  who outreach moves, {u['lift_group']}: top half {u['top_half_lift']:+.1%}, rest "
                    f"{u['bottom_half_lift']:+.1%}; {'used' if u['trusted'] else 'not used yet'}"
                )
        for f in report.funnel:
            steps = [f"{f['messaged']:,} messaged", f"{f['reply_rate']:.0%} replied"]
            if f["booked"] is not None:
                steps.append(f"{f['book_rate']:.0%} booked")
                if f["kept_share"] is not None:
                    steps.append(f"{f['kept_share']:.0%} of them came")
                left = f["holdout_book_rate"]
                left_text = f"; left alone: {left:.0%} booked" if left is not None else ""
            else:
                steps.append(f"{f['kept_share']:.0%} kept the visit")
                left = f["holdout_kept_rate"]
                left_text = f"; left alone: {left:.0%} kept" if left is not None else ""
            print(f"  funnel, {f['label'].lower()}: {', '.join(steps)}{left_text}")
        if report.new_patients:
            n = report.new_patients
            back = f"{n['came_back_rate']:.0%}" if n["came_back_rate"] is not None else "n/a"
            acc = f"{n['first_exam_acceptance']:.0%}" if n["first_exam_acceptance"] is not None else "n/a"
            print(
                f"  new patients: {n['first_visit_kept_rate']:.0%} of {n['first_visits_booked']:,} first visits kept; "
                f"{back} back for a second visit; {acc} of first-exam work accepted"
                + (f" (all patients {n['all_acceptance']:.0%})" if n["all_acceptance"] is not None else "")
                + f"; {n['not_back_yet']:,} seen 2 to 6 months ago not back yet"
            )
            if n["referred_share"] is not None:
                print(f"  referrals: {n['referred_share']:.0%} of {n['new_last_year']:,} new patients in the last year "
                      f"were referred by a patient; {n['referral_asks']:,} referral asks sent")  # fmt: skip
        _print_owner(report.owner)
        if report.year_end:
            ye = report.year_end
            print(
                f"  year-end: {ye['contacted']:,} reached for a covered cleaning, {ye['booked']:,} booked; "
                f"{ye['notes']} notes for the dentist"
            )
        for p in report.providers:
            for n in p["notes"][:1]:
                print(f"  provider {p['provider_id']}: {n}")
        if report.fees:
            fz = report.fees
            low = ", ".join(f"{p['payer']} {p['allowed_ratio']:.0%}" for p in fz["low_payers"]) or "none"
            print(
                f"  fees: ${fz['write_off']:,.0f} written off in 12 months; {len(fz['below_schedule'])} fees below a "
                f"payer's schedule; payers allowing under 55%: {low}"
            )
        for line in report.market_insights[:2]:
            print(f"  market: {line}")
        if report.retention:
            rt = report.retention
            print(
                f"  likely to leave: {rt['high_risk']:,} of {rt['active_patients']:,} active patients, "
                f"${rt['high_risk_annual_value']:,.0f} margin a year; ${rt['value_at_risk']:,.0f} at risk overall"
            )
        print(f"  front desk time saved: {report.desk['hours_saved']:.0f} hours\n  report: {out / 'report.html'}")


if __name__ == "__main__":
    main()
