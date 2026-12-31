"""The walkthrough for showing the demo to a dentist: the order to open the pages in, and what to say at each.

Every number on it is quoted from the office's own monthly report (report.json): the walkthrough adds no numbers of
its own. What to say is short, plain and true of the product as built; the questions dentists ask come last, with
the answers the product supports today (STATUS has the rest).
"""

from __future__ import annotations

from html import escape
from typing import Any

from sadhana.reports.html import CSS

Row = dict[str, Any]


def _money(v: float) -> str:
    return f"${v:,.0f}"


def _pct(v: float) -> str:
    return f"{v:.0%}"


QUESTIONS: tuple[tuple[str, str], ...] = (
    (
        "How do you know the money came from you?",
        "About one patient in five on each list is held back and gets only the office's usual reminders. The report "
        "counts only the difference between the two groups, followed for 90 days, so visits a text only moved earlier "
        "are not counted. The headline is the low end of that range.",
    ),
    (
        "Do held-back patients miss out?",
        "No more than today: they get everything the office already does. They just do not get Sadhana's texts.",
    ),
    (
        "What about HIPAA?",
        "Patient data stays in the office's own database, and only vendors who sign a business associate agreement "
        "touch it. Texts carry no prices, balances or procedure names.",
    ),
    (
        "Will patients get spammed?",
        "Only patients who agreed to texts get them, a STOP is honored at once, outreach is capped at one text a day "
        "and two a week per person, and the same words never go out twice in a week. Cosmetic suggestions go to the "
        "dentist first, never straight to the patient.",
    ),
    (
        "What does setup take?",
        "A read-only connection to the practice software (Open Dental first). Bookings made by text wait in a list "
        "for the practice software, and the first report comes after the first month.",
    ),
    (
        "Are the insurance amounts exact?",
        "They are estimates from the office's own claims, labeled as such, and never put in a text. Exact remaining "
        "benefits from the insurers come with the eligibility check in the next version.",
    ),
)


def stops(report: Row | None, links: dict[str, str], texts_href: str | None) -> list[Row]:
    """Each stop: the page to open, what to point at, and what to say, with numbers from the report."""
    r = report or {}
    out: list[Row] = []
    if r:
        rec = sorted(r.get("recovered") or [], key=lambda x: -x.get("collected", 0))
        top = [x for x in rec if x.get("collected", 0) > 0][:2]
        say = [
            f"At least {_money(r['recovered_at_least'])} came back from outreach this month: "
            f"{r['return_on_fee_at_least']:.0f} times the {_money(r['fee'])} fee.",
            "It counts only the difference from patients held back, so it is money the office would not have had.",
        ]
        if top:
            say.append("Most of it: " + "; ".join(f"{x['source'].lower()} ({_money(x['collected'])})" for x in top)
                       + ".")  # fmt: skip
        out.append({"page": "Start page", "href": "index.html", "show": "The three numbers at the top.", "say": say})
    if texts_href:
        out.append({
            "page": "What patients got", "href": texts_href,
            "show": "Two or three threads, the cleaning reminder first, then lab work ready.",
            "say": ["Short and plain, in the patient's language. A yes gets times, a number books it.",
                    "No prices, no balances, no procedures named. STOP works at once."],
        })  # fmt: skip
    if links.get("Morning huddle"):
        out.append({
            "page": "Morning huddle", "href": links["Morning huddle"],
            "show": "The flags beside each visit, then the exams list at the bottom.",
            "say": ["Every morning, on one page: who is likely to miss, insurance to check, care the plan covers that "
                    "is due, lab work waiting to be placed, treatment to present again.",
                    "It is for the dentist and the team, never the patient."],
        })  # fmt: skip
    if links.get("Weekly digest"):
        out.append({
            "page": "Weekly digest", "href": links["Weekly digest"],
            "show": "The short list of things to act on.",
            "say": ["Every Monday: how last week went, what Sadhana did, next week's open hours, and a few things "
                    "worth doing, with the dollars next to them."],
        })  # fmt: skip
    report_href = links.get("Monthly report")
    if report_href and r:
        f = {x["lift_group"]: x for x in r.get("funnel") or []}
        say = []
        if "recall" in f and f["recall"].get("holdout_book_rate") is not None:
            say.append(f"Of patients due for a cleaning who got a text, {_pct(f['recall']['book_rate'])} booked; of "
                       f"those left alone, {_pct(f['recall']['holdout_book_rate'])}.")  # fmt: skip
        say.append("Each line is measured the same way, against its own held-back group.")
        out.append({"page": "Monthly report: where the money came from", "href": report_href,
                    "show": "The table of where it came from, then 'From message to visit'.", "say": say})  # fmt: skip
        n = r.get("new_patients") or {}
        if n:
            say = [f"{_pct(n['first_visit_kept_rate'])} of first visits were kept, and "
                   + (f"{_pct(n['came_back_rate'])} came back for a second." if n.get("came_back_rate") is not None
                      else "the second visit is tracked."),
                   f"{n['not_back_yet']:,} new patients from the last few months have not come back: each gets one "
                   "text asking them to book."]  # fmt: skip
            if n.get("referred_share") is not None:
                say.append(f"{_pct(n['referred_share'])} of new patients were referred by a patient.")
            out.append({"page": "Monthly report: new patients", "href": report_href,
                        "show": "The 'New patients' section.", "say": say})  # fmt: skip
        o = r.get("owner") or {}
        say = []
        pm = o.get("payer_mix") or {}
        if pm.get("low"):
            p = pm["low"][0]
            say.append(f"{p['payer']} brings {_money(p['per_chair_hour'])} per chair hour against "
                       f"{_money(pm['per_chair_hour'])} on average: facts for the next contract talk.")  # fmt: skip
        ref = o.get("referred_out") or {}
        if ref.get("items") and ref["kinds"][0].get("would_take"):
            k = ref["kinds"][0]
            say.append(f"{_money(ref['fees'])} a year of work goes to other offices; most of it is "
                       f"{k['kind'].replace('_', ' ')}, and keeping it would take {k['would_take']}.")  # fmt: skip
        h = o.get("hygiene") or {}
        if h:
            say.append(f"Hygiene ran {_pct(h['chair_use'])} full: "
                       + (f"adding about {h['extra_hours_week']} hours a week would pay." if h["add_hours"]
                          else "no need for more hours yet, and the page says when there will be."))  # fmt: skip
        if say:
            out.append({"page": "Monthly report: for the owner", "href": report_href,
                        "show": "The 'For the owner' section.", "say": say})  # fmt: skip
    out.append({
        "page": "The price", "href": None, "show": "",
        "say": [f"{_money(r.get('fee', 500))} a month for the first 30 offices, locked for as long as they stay.",
                "A pilot runs on the office's own data, and the first report comes after the first month."],
    })  # fmt: skip
    return out


def walkthrough_page(office_name: str, report: Row | None, links: dict[str, str], texts_href: str | None) -> str:
    rows = []
    for i, s in enumerate(stops(report, links, texts_href), 1):
        page = f'<a href="{escape(s["href"])}">{escape(s["page"])}</a>' if s["href"] else escape(s["page"])
        show = f"<p class=muted>Show: {escape(s['show'])}</p>" if s["show"] else ""
        say = "".join(f"<li>{escape(x)}</li>" for x in s["say"])
        rows.append(f"<section><h3>{i}. {page}</h3>{show}<ul>{say}</ul></section>")
    qa = "".join(f"<dt>{escape(q)}</dt><dd>{escape(a)}</dd>" for q, a in QUESTIONS)
    css = CSS + "dt{font-weight:600;margin-top:12px}dd{margin:4px 0 0 0}section{margin:16px 0}"
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport "
        f'content="width=device-width,initial-scale=1"><title>Walkthrough: {escape(office_name)}</title>'
        f"<style>{css}</style></head><body><main><h1>Walkthrough</h1><p class=muted>{escape(office_name)}: the "
        "order to show the pages in, and what to say at each. About ten minutes. Numbers are from this office's "
        f"report.</p>{''.join(rows)}<h2>Questions dentists ask</h2><dl>{qa}</dl></main></body></html>"
    )
