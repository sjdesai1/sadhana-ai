"""Demo mode: the whole product, start to finish, on one demo office, and one start page for showing it.

The demo runs the same commands as the make targets, in the same order a pilot office would go through them, so
what a dentist sees in the demo is what the pilot will show (STATUS: demo and pilot work the same way). The start
page only links the pages the product already writes (the monthly report, the morning huddle sheet, the weekly
digest) and puts the report's headline numbers on top; it adds no numbers of its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from typing import Any

from sadhana.reports.html import CSS

Row = dict[str, Any]


@dataclass(frozen=True)
class Step:
    name: str  # what it does, in the dentist's words
    module: str  # the python -m module, the same one the make target runs
    args: tuple[str, ...] = ()


# The order matters: each step reads what the one before it wrote.
STEPS: tuple[Step, ...] = (
    Step("Simulate the office's history", "sadhana.simulator", ("--seed", "42")),
    Step("Load it the way the practice software sync would", "sadhana.sync"),
    Step("The office's market from public sources", "sadhana.market"),
    Step("Train and score the models", "sadhana.models"),
    Step("Plan the next two weeks", "sadhana.optimizer"),
    Step("Run a month of outreach, with a holdout group", "sadhana.agents"),
    Step("Morning huddle sheet", "sadhana.practice"),
    Step("Weekly owner digest", "sadhana.practice.digest"),
    Step("Monthly report and the return on the fee", "sadhana.reports"),
)

# The pages the start page links, where each step writes them under outputs/.
PAGES: tuple[tuple[str, str, str], ...] = (
    ("Monthly report", "reports", "What came back this month, measured against the holdout, and the fee"),
    ("Morning huddle", "huddle", "Tomorrow's schedule: visits at risk, balances, insurance to re-check, exams"),
    ("Weekly digest", "digest", "Last week, what Sadhana did, next week, and what to act on"),
)


@dataclass
class DemoRun:
    office_id: str
    office_name: str
    steps: list[tuple[str, str]] = field(default_factory=list)  # (step name, "done" / "skipped: why")


def latest_page(folder: Path) -> Path | None:
    """The newest dated page in a folder (huddle and digest pages are named by date), or report.html."""
    pages = sorted(p for p in folder.glob("*.html")) if folder.is_dir() else []
    return pages[-1] if pages else None


def _money(v: float) -> str:
    return f"${v:,.0f}"


def start_page(
    run: DemoRun, report: Row | None, links: dict[str, str], walkthrough: str | None = None, texts: str | None = None
) -> str:
    """The demo's start page: the headline from the monthly report, then a link to each page and how it was made.

    `links` maps a page title from PAGES to a path relative to the start page; a page missing from it is shown as
    not made, never as an empty link. `walkthrough` and `texts` link the walkthrough for showing the demo and the
    example text threads, when they were made."""
    name = escape(run.office_name)
    if report:
        low, high = report["recovered_range"]
        start, end = report["period"]
        hero = (
            f"<div class=hero><div class=tile><b>at least {_money(report['recovered_at_least'])}</b>recovered from "
            f"outreach {escape(start)} to {escape(end)}</div><div class=tile>"
            f"<b>{_money(report['recovered_total'])}</b>most likely ({_money(low)} to {_money(high)})</div>"
            f"<div class=tile><b>"
            f"{report['return_on_fee_at_least']:.0f}x</b>the {_money(report['fee'])} fee, at least</div></div>"
            f"<p class=note>Recovered counts only the difference from patients held back from outreach, followed "
            f"for 90 days, so visits outreach only moved earlier are not counted. The office's history is "
            f"simulated; the product run on it is the one a pilot office gets.</p>"
        )
    else:
        hero = "<p class=flag>The monthly report was not made, so there are no headline numbers yet.</p>"
    lead = (
        f'<p><a href="{escape(walkthrough)}"><b>Start with the walkthrough</b></a>: the order to show the pages in '
        "and what to say at each.</p>"
        if walkthrough
        else ""
    )
    rows = []
    if texts:
        rows.append(f'<tr><td><a href="{escape(texts)}">What patients got</a></td><td>Real text threads from this '
                    "run, one of each kind</td></tr>")  # fmt: skip
    for title, _folder, what in PAGES:
        href = links.get(title)
        cell = (
            f'<a href="{escape(href)}">{escape(title)}</a>'
            if href
            else f"{escape(title)} <span class=flag>(not made)</span>"
        )
        rows.append(f"<tr><td>{cell}</td><td>{escape(what)}</td></tr>")
    steps = "".join(
        f"<tr><td>{i}</td><td>{escape(s)}</td><td{' class=flag' if not r.startswith('done') else ''}>"
        f"{escape(r)}</td></tr>"
        for i, (s, r) in enumerate(run.steps, 1)
    )
    return (
        f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport "
        f'content="width=device-width,initial-scale=1"><title>{name} demo</title><style>{CSS}</style></head><body>'
        f"<main><h1>{name}</h1><p class=muted>Sadhana demo</p>{hero}{lead}<h2>Pages</h2><table>{''.join(rows)}</table>"
        f"<h2>How it was made</h2><table><tr><th>#</th><th>Step</th><th>Result</th></tr>{steps}</table></main>"
        f"</body></html>"
    )


def index_page(offices: list[tuple[str, str]]) -> str:
    """The list of demo offices, each linking its start page. `offices` is (office_id, name)."""
    rows = "".join(f'<li><a href="{escape(o)}/index.html">{escape(n)}</a></li>' for o, n in offices)
    return (
        f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport "
        f'content="width=device-width,initial-scale=1"><title>Sadhana demo</title><style>{CSS}</style></head><body>'
        f"<main><h1>Sadhana demo</h1><p class=muted>Pick an office.</p><ul>{rows}</ul></main></body></html>"
    )
