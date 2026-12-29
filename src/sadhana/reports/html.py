"""The monthly report as one self-contained HTML page, the way an office manager would read it: the headline
first, then where the money came from, the schedule, the desk, insurance and the next 90 days."""

from __future__ import annotations

from html import escape
from typing import Any

from sadhana.reports.monthly import Report

Row = dict[str, Any]

CSS = """
:root{--ink:#1d2433;--muted:#5b6475;--line:#e3e6ec;--bg:#ffffff;--card:#f6f7f9;--accent:#0b6e4f;--warn:#a34b00}
@media (prefers-color-scheme: dark){:root{--ink:#e8ebf1;--muted:#a3abba;--line:#2c3240;--bg:#141821;--card:#1c212c;
--accent:#3ccf91;--warn:#ffb067}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,
"Segoe UI",sans-serif}main{max-width:860px;margin:0 auto;padding:32px 16px 64px}h1{font-size:24px;margin:0 0 4px}
h2{font-size:17px;margin:32px 0 8px}.muted{color:var(--muted)}.hero{display:grid;grid-template-columns:repeat(3,1fr);
gap:12px;margin:20px 0}.tile{background:var(--card);border-radius:10px;padding:14px 16px}.tile b{display:block;
font-size:26px;color:var(--accent)}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line)}td.n,th.n{text-align:right}
.note{font-size:13px;color:var(--muted)}.flag{color:var(--warn)}.bar{height:10px;background:var(--accent);border-radius:3px}
@media (max-width:600px){.hero{grid-template-columns:1fr}}
"""


def _money(v: float) -> str:
    return f"${v:,.0f}"


def _pct(v: float) -> str:
    return f"{v:.0%}"


def _owner_section(o: Row) -> str:
    """Facts for the owner's own decisions: plans, referred-out work, hygiene hours, the weekly layout, new-patient
    sources. Never a verdict on a plan or a patient group."""
    parts = []
    pm = o.get("payer_mix") or {}
    if pm.get("payers"):
        rows = "".join(
            f"<tr><td>{escape(p['payer'])}</td><td class=n>{p['patients']:,}</td><td class=n>{p['chair_hours']:,.0f}"
            f"</td><td class=n>{_pct(p['chair_share'])}</td><td class=n>{_money(p['collected'])}</td><td class=n>"
            f"{_money(p['per_chair_hour']) if p['per_chair_hour'] is not None else ''}</td></tr>"
            for p in pm["payers"]
        )
        low = "".join(
            f"<li>{escape(p['payer'])}: {_money(p['per_chair_hour'])} an hour against {_money(pm['per_chair_hour'])} "
            f"on average. The same {p['chair_hours']:,.0f} chair hours at the average would bring "
            f"{_money(p['gap_at_average'])} more a year, if other work filled them.</li>"
            for p in pm["low"]
        )
        parts.append(
            "<h3>Plans: what each brings in per chair hour</h3><table><tr><th>Plan</th><th class=n>Patients</th>"
            "<th class=n>Chair hours</th><th class=n>Share</th><th class=n>Collected</th><th class=n>Per hour</th>"
            f"</tr>{rows}</table>" + (f"<ul>{low}</ul>" if low else "")
            + "<p class=note>Last 12 months. A plan that pays less per hour can still bring patients the office wants, "
            "or fill hours that would sit empty: weigh it before renegotiating or leaving a network.</p>"
        )  # fmt: skip
    ref = o.get("referred_out") or {}
    if ref.get("items"):
        rows = "".join(
            f"<tr><td>{escape(k['kind'].replace('_', ' '))}</td><td class=n>{k['items']:,}</td><td class=n>"
            f"{_money(k['fees'])}</td><td class=n>{_money(k['net'])}</td><td>"
            f"{escape(k['would_take']) if k['would_take'] else 'a provider on staff can do it (referred by choice)'}"
            "</td></tr>"
            for k in ref["kinds"]
        )
        parts.append(
            f"<h3>Work referred out: {ref['items']:,} items, {_money(ref['fees'])} in fees a year</h3><table><tr>"
            "<th>Kind</th><th class=n>Items</th><th class=n>Fees</th><th class=n>After lab and materials</th>"
            f"<th>Keeping it would take</th></tr>{rows}</table><p class=note>Referring out is often the right call "
            "for the patient; this shows what the work is worth if the office ever adds the skill.</p>"
        )
    h = o.get("hygiene") or {}
    if h:
        days = h["first_open_in_days"]
        wait = ("no open hour in the next four months" if days is None else "the first open hour is tomorrow"
                if days == 1 else f"the first open hour is {days} days out")  # fmt: skip
        verdict = (
            f"Adding about {h['extra_hours_week']} hygiene hours a week would bring about "
            f"{_money(h['extra_net_year'])} a year after the hygienist's pay."
            if h["add_hours"]
            else f"No need for more hours yet: add them when hygiene runs {_pct(h['full_at'])} full or the first "
            f"open hour is {h['wait_at']} days out, with overdue patients to fill them."
        )
        parts.append(
            f"<h3>Hygiene hours</h3><p>Hygiene ran {_pct(h['chair_use'])} full over the last 90 days; {wait}; "
            f"{h['overdue_unbooked']:,} active patients are overdue with nothing booked. An hour of hygiene brings "
            f"in {_money(h['collected_per_hour'])}, {_money(h['net_per_hour'])} after pay. {verdict}</p>"
        )
    tp = o.get("template") or {}
    if tp.get("use"):
        days = sorted({d for v in tp["use"].values() for d in v},
                      key=("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun").index)  # fmt: skip
        head = "".join(f"<th class=n>{d}</th>" for d in days)
        rows = "".join(
            f"<tr><td>{escape(c)}</td>" + "".join(f"<td class=n>{_pct(v[d]) if d in v else ''}</td>" for d in days)
            + "</tr>"
            for c, v in tp["use"].items()
        )  # fmt: skip
        moves = "".join(
            f"<li>{escape(m['column'])} runs {_pct(m['to_use'])} full on {m['to']} and {_pct(m['from_use'])} on "
            f"{m['from']}: hours could move from {m['from']} to {m['to']}.</li>"
            for m in tp["moves"]
        )
        parts.append(
            f"<h3>The week's layout: how full each day ran</h3><table><tr><th></th>{head}</tr>{rows}</table>"
            + (f"<ul>{moves}</ul>" if moves else "<p>No day runs full next to an empty one.</p>")
            + "<p class=note>Last 90 days, booked time (kept or missed) against open time.</p>"
        )  # fmt: skip
    srcs = o.get("sources") or []
    if srcs:
        rows = "".join(
            f"<tr><td>{escape(x['source'].replace('_', ' '))}</td><td class=n>{x['new_last_year']:,}</td>"
            f"<td class=n>{_pct(x['came_back_rate']) if x['came_back_rate'] is not None else ''}</td>"
            f"<td class=n>{_money(x['first_year_spend']) if x['first_year_spend'] is not None else ''}</td></tr>"
            for x in srcs
        )
        parts.append(
            "<h3>New patients by where they came from</h3><table><tr><th>Source</th><th class=n>Last 12 months</th>"
            "<th class=n>Came back</th><th class=n>First-year spend</th></tr>"
            f"{rows}</table><p class=note>From the referral source the front desk records. Came back: of those first "
            "seen 6 to 12 months ago, a second visit or one booked. First-year spend: what those first seen 12 to 24 "
            "months ago paid in their first year. Compare it with what each source costs.</p>"
        )
    if not parts:
        return ""
    return "<h2>For the owner</h2>" + "".join(parts)


def render(report: Report) -> str:
    r = report.as_dict()
    start, end = r["period"]
    rows = "".join(
        f"<tr><td>{escape(x['source'])}{'' if x['measured'] else ' *'}</td><td class=n>{x['people_reached']:,}</td>"
        f"<td class=n>{x['extra_bookings']:,.0f}</td><td class=n>{_money(x['collected'])}</td>"
        f"<td class=n>{_money(x['margin'])}</td></tr>"
        for x in r["recovered"]
    )
    s, o, d, ins, nx = r["schedule"], r["outreach"], r["desk"], r["insurance"], r["next_90"]
    lm, mb = s["last_month"], s["month_before"]
    payers = (
        "".join(
            f"<li class=flag>{escape(p['payer'])} pays {_pct(p['paid_vs_schedule'])} of its fee schedule"
            f"{' since ' + p['changed_on'][:7] if p['changed_on'] else ''}: update the schedule or take it to the payer"
            "</li>"
            for p in ins["payers_under_schedule"]
        )
        or "<li>Every payer is paying its fee schedule.</li>"
    )
    weeks = "".join(f"<li>Week of {w['week']}: {w['unfilled_hours']:.0f} chair hours still open</li>"
                    for w in nx["emptiest_weeks"])  # fmt: skip
    names = {"sms": "text", "email": "email"}
    channels = ", ".join(f"{n:,} by {names.get(c, c)}" for c, n in o["by_channel"].items())
    notes = "".join(f"<li>{escape(n)}</li>" for n in r["notes"])
    labels = {
        "recall": "Recall",
        "treatment": "Treatment",
        "confirm": "Confirmations",
        "win_back": "Win-back",
        "new_return": "New patients",
    }
    seg_rows = "".join(
        f"<tr><td>{labels.get(x['lift_group'], x['lift_group'])}</td><td>{escape(x['segment'])}</td>"
        f"<td class=n>{x['n_outreach'] + x['n_holdout']:,}</td><td class=n>{_pct(x['rate_outreach'])}</td>"
        f"<td class=n>{_pct(x['rate_holdout'])}</td><td class=n>{_pct(x['lift'])}</td></tr>"
        for x in r["segments"]
        if x["lift_group"] != "confirm"
    )
    segments = (
        "<h2>Who responds</h2><table><tr><th>Outreach</th><th>Patients</th><th class=n>Picked</th>"
        "<th class=n>Booked, reached</th><th class=n>Booked, left alone</th><th class=n>Moved by outreach</th></tr>"
        f"{seg_rows}</table><p class=note>New: first visit within a year. Established: regular patients. Lapsed: no "
        "visit in 18 months. Small groups move a lot from month to month.</p>"
        if seg_rows
        else ""
    )
    up = [x for x in r.get("uplift") or [] if x["top_half_lift"] is not None]
    uplift = (
        "<h2>Who outreach moves</h2><ul>"
        + "".join(
            f"<li>{labels.get(x['lift_group'], x['lift_group'])}: among the patients the model expects outreach to "
            f"move most, outreach added {_pct(x['top_half_lift'])} bookings; among the rest, "
            f"{_pct(x['bottom_half_lift'])}. "
            + (
                "Outreach now contacts the top of this list first."
                if x["trusted"]
                else "Not used yet: the usual order stays until the difference is clear."
            )  # fmt: skip
            + "</li>"
            for x in up
        )
        + "</ul><p class=note>Learned from the patients outreach reached and the holdout it left alone, tested on "
        "patients it did not learn from. It sharpens as months add up.</p>"
        if up
        else ""
    )

    def _rate(v: float | None) -> str:
        return "" if v is None else _pct(v)

    funnel_rows = "".join(
        f"<tr><td>{escape(f['label'])}</td><td class=n>{f['messaged']:,}</td><td class=n>{_rate(f['reply_rate'])}</td>"
        f"<td class=n>{_rate(f['book_rate'])}</td><td class=n>{_rate(f['kept_share'])}</td>"
        f"<td class=n>{_rate(f['holdout_book_rate'] if f['booked'] is not None else f['holdout_kept_rate'])}</td></tr>"
        for f in r.get("funnel") or []
    )
    funnel = (
        "<h2>From message to visit</h2><table><tr><th>Outreach</th><th class=n>Messaged</th><th class=n>Replied</th>"
        "<th class=n>Booked</th><th class=n>Came</th><th class=n>Left alone, booked</th></tr>"
        f"{funnel_rows}</table><p class=note>Came: of the bookings whose visit has happened, the share kept; for "
        "confirmations, the share who kept the visit (and, left alone, the share who kept it without a text). Left "
        "alone: patients held back on purpose, to show what would have happened anyway. Replied: any reply within a "
        "week.</p>"
        if funnel_rows
        else ""
    )
    np_ = r.get("new_patients") or {}
    new_items = []
    if np_:
        new_items.append(f"{_pct(np_['first_visit_kept_rate'])} of {np_['first_visits_booked']:,} first visits in the "
                         "last 12 months were kept.")  # fmt: skip
        if np_["came_back_rate"] is not None:
            new_items.append(
                f"Of {np_['seen_6_to_12_months_ago']:,} new patients first seen 6 to 12 months ago, "
                f"{_pct(np_['came_back_rate'])} came back for a second visit or have one booked."
            )
        if np_["first_exam_acceptance"] is not None:
            new_items.append(
                f"{_pct(np_['first_exam_acceptance'])} of the work found at their first exam was accepted"
                + (f", against {_pct(np_['all_acceptance'])} for all patients" if np_["all_acceptance"] is not None
                   else "") + "."
            )  # fmt: skip
        if np_.get("referred_share") is not None:
            new_items.append(
                f"{_pct(np_['referred_share'])} of {np_['new_last_year']:,} new patients in the last year were "
                f"referred by a patient. {np_['referral_asks']:,} thank-you and referral texts went to established "
                "patients who agreed to hear from the office, with no incentive."
            )
        new_items.append(f"{np_['not_back_yet']:,} new patients seen 2 to 6 months ago have not come back and have "
                         "nothing booked: outreach asks each of them once to book their next visit.")  # fmt: skip
    new_patients = (
        "<h2>New patients</h2><ul>" + "".join(f"<li>{x}</li>" for x in new_items) + "</ul>"
        "<p class=note>New patients are the costliest to win: a kept first visit and a second visit are what turn "
        "them into regular patients.</p>"
        if new_items
        else ""
    )
    shown = ("population", "movers", "new_residents_seeing_dentist_month", "daytime_jobs", "median_income",
             "dental_visit_pct", "dentists", "residents_per_dentist", "new_practices_12mo", "county_dental_hpsas",
             "new_building_permits_12mo", "subway_stations_nearby", "uninsured_pct")  # fmt: skip
    facts = {f["key"]: f for f in r.get("market") or []}

    def _fact(f: dict) -> str:
        if f["value"] is None:
            return escape(f["text_value"] or "")
        if f["unit"] == "$":
            return _money(f["value"])
        return f"{f['value']:,.0f}%" if f["unit"] == "%" else f"{f['value']:,.0f}"

    market_rows = "".join(
        f"<tr><td>{escape(facts[k]['label'])}</td><td class=n>{_fact(facts[k])}</td></tr>" for k in shown if k in facts
    )
    market = (
        "<h2>Your market</h2><ul>"
        + "".join(f"<li>{escape(x)}</li>" for x in r.get("market_insights") or [])
        + f"</ul><table>{market_rows}</table><p class=note>Public sources for the office's ZIP code and county: US "
        "Census (ACS, LEHD), CDC PLACES, HRSA, the NPI registry, NYC Open Data, MTA. About the area, never about a "
        "patient.</p>"
        if market_rows
        else ""
    )
    ye = r.get("year_end") or {}
    year_end = (
        "<h2>Insurance resetting in the next three months</h2><ul>"
        f"<li>{ye['covered_checkups']:,} patients can still use this plan year's covered cleaning and exam, about "
        f"{_money(ye['visit_value'])} of visits ({_money(ye['benefits_left'])} unused on their plans in total, "
        "estimated). "
        f"Outreach reached {ye['contacted']:,} of them first among cleanings due; {ye['booked']:,} booked.</li>"
        f"<li>{ye['notes']:,} booked visits have a note for the dentist: benefits left and diagnosed work not yet "
        f"booked ({_money(ye['notes_open_value'])}).</li>"
        f"<li>{ye['cosmetic_for_review']:,} cosmetic items wait for the dentist's review: only patients who agreed "
        "to marketing, paid out of pocket.</li></ul>"
        "<p class=note>Preventive and diagnosed care only. The booked count is what outreach reached, before "
        "comparing with the holdout; the recall lift above is the measured difference.</p>"
        if ye
        else ""
    )

    def _opt(v: float | None, kind: str) -> str:
        if v is None:
            return ""
        return _money(v) if kind == "$" else (f"{v:.0%}" if kind == "%" else f"{v:.1f}x")

    provider_rows = "".join(
        f"<tr><td>{escape(p['provider_id'])}</td><td>{escape(p['role'].replace('_', ' '))}</td>"
        f"<td class=n>{p['visits']:,}</td><td class=n>{_opt(p['production_per_hour'], '$')}</td>"
        f"<td class=n>{_opt(p['missed_rate'], '%')}</td><td class=n>{_opt(p['acceptance'], '%')}</td>"
        f"<td class=n>{_opt(p['recare'], '%')}</td><td class=n>{_opt(p['production_to_wage'], 'x')}</td></tr>"
        for p in r.get("providers") or []
    )
    provider_notes = "".join(
        f"<li>{escape(p['provider_id'])}: {escape(n)}</li>" for p in r.get("providers") or [] for n in p["notes"]
    )
    providers = (
        "<h2>Providers, last 90 days</h2><table><tr><th>Provider</th><th>Role</th><th>Visits</th><th>Per hour</th>"
        "<th>Missed</th><th>Treatment accepted</th><th>Cleanings back or booked</th><th>Production / wage</th></tr>"
        f"{provider_rows}</table>"
        + (f"<ul>{provider_notes}</ul>" if provider_notes else "")
        + "<p class=note>For the owner and providers, to coach and plan; never shown to patients.</p>"
        if provider_rows
        else ""
    )
    fz = r.get("fees") or {}
    fee_items = []
    if fz:
        fee_items.append(f"{_money(fz['write_off'])} written off over the last 12 months of claims.")
        if fz["below_schedule"]:
            lost = _money(fz["below_schedule_lost"])
            fee_items.append(f"{len(fz['below_schedule'])} fees are below what a payer allows, about {lost} lost: "
                             "raise them to at least the payer's schedule.")  # fmt: skip
        else:
            fee_items.append("No fee is below what a payer allows.")
        if fz["mixed_fees"]:
            fee_items.append(f"{len(fz['mixed_fees'])} codes were billed at more than one fee: check the fee schedule.")
        for p in fz["low_payers"]:
            fee_items.append(f"{escape(p['payer'])} allows {p['allowed_ratio']:.0%} of your fees on average "
                             f"({_money(p['write_off'])} written off): worth renegotiating.")  # fmt: skip
        if fz["top_write_off_codes"]:
            top = ", ".join(f"{escape(c['code'])} ({_money(c['write_off'])})" for c in fz["top_write_off_codes"][:3])
            fee_items.append(f"Most written off: {top}.")
    fee_section = (
        "<h2>Fee schedule</h2><ul>" + "".join(f"<li>{x}</li>" for x in fee_items) + "</ul>"
        "<p class=note>From the office's own claims. Comparing fees with the local market needs paid fee data.</p>"
        if fee_items
        else ""
    )
    owner = _owner_section(r.get("owner") or {})
    rt = r.get("retention") or {}
    retention = (
        f"<h2>Patients likely to leave</h2><p>{rt['high_risk']:,} of {rt['active_patients']:,} active patients have "
        f"at least an even chance of no visit in the next year. Together they bring in about "
        f"{_money(rt['high_risk_annual_value'])} in margin a year. Across all active patients, about "
        f"{_money(rt['value_at_risk'])} of future margin is at risk. The {rt['call_list']:,} patients with the most "
        f"at stake ({_money(rt['call_list_value'])}) are on the front desk's call list.</p>"
        "<p class=note>The chance of leaving comes from visit history, open treatment and whether a next visit is "
        "booked; never from language, address or sex. No patient sees a score.</p>"
        if rt
        else ""
    )
    return f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Monthly report</title><style>{CSS}</style>
</head><body><main>
<h1>{escape(r["office_name"])}</h1>
<div class=muted>Monthly report, {start} to {end}</div>
<div class=hero>
<div class=tile><b>at least {_money(r["recovered_at_least"])}</b>recovered from this month's outreach</div>
<div class=tile><b>{r["return_on_fee_at_least"]:.0f}x</b>the {_money(r["fee"])} fee, at least</div>
<div class=tile><b>{d["hours_saved"]:.0f} h</b>of front desk time saved</div>
</div>
<p>Counted only where it can be shown: patients reached against a group left alone, followed for 90 days, so
people who would have booked anyway, or only booked sooner, are not counted. Most likely
{_money(r["recovered_total"])}; the likely range is {_money(r["recovered_range"][0])} to
{_money(r["recovered_range"][1])}, and it narrows as more months come in.
Margin to the office after labor, lab and materials: {_money(r["margin_total"])}.</p>

<h2>Where it came from</h2>
<table><tr><th>Source</th><th class=n>Reached</th><th class=n>Extra visits</th><th class=n>Collected</th>
<th class=n>Margin</th></tr>{rows}</table>
<p class=note>* Not measured against a holdout yet; see the notes.</p>

{funnel}

{segments}

{uplift}

{new_patients}

{year_end}

{retention}

{providers}

{fee_section}

{owner}

{market}

<h2>The schedule in {escape(s["month"])}</h2>
<table><tr><th></th><th class=n>{escape(s["month"])}</th><th class=n>Month before</th></tr>
<tr><td>Chair time used</td><td class=n>{_pct(lm["chair_use"])}</td><td class=n>{_pct(mb["chair_use"])}</td></tr>
<tr><td>Visits due</td><td class=n>{lm["visits"]:,}</td><td class=n>{mb["visits"]:,}</td></tr>
<tr><td>Missed (no-show or late cancel)</td><td class=n>{_pct(lm["missed_rate"])}</td>
<td class=n>{_pct(mb["missed_rate"])}</td></tr></table>

<h2>Outreach and the front desk</h2>
<ul><li>{o["messages"]:,} messages ({channels}); {o["replies"]:,} replies; {o["booked_by_text"]:,} visits booked by
text</li><li>{o["opt_outs"]:,} opt-outs ({o["opt_out_rate"]:.1%} of messages), each honored at once</li>
<li>{d["replies_handled"]:,} replies answered by the agent; {d["tasks"]:,} items needed a person, {d["tasks_done"]:,}
done, {d["escalated"]:,} escalated, {d["still_open"]:,} still open</li>
<li>{o["held_out"]:,} patients left alone on purpose, to measure what outreach changes</li></ul>

<h2>Insurance</h2>
<ul>{payers}<li>{_money(ins["benefits_resetting_dec_31"])} of insurance (estimated) resets in the next three
months for
{ins["patients_with_benefits_left"]:,} patients with diagnosed work still open</li></ul>

<h2>The next 90 days</h2>
<p>The office's usual booking fills about {_pct(nx["utilization"])} of chair time; with outreach, about
{_pct(nx["utilization_with_outreach"])}, worth about {_money(nx["outreach_value"])} more in margin.
{nx["unfilled_hours"]:,.0f} chair hours would still be open.</p>
<ul>{weeks}</ul>

{f"<h2>Notes</h2><ul class=note>{notes}</ul>" if notes else ""}
</main></body></html>
"""
