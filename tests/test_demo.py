"""Demo mode: the steps run the make targets' modules in order, and the start page shows only what was made."""

import importlib.util

from sadhana.demo import PAGES, STEPS, DemoRun, index_page, latest_page, start_page

REPORT = {
    "period": ["2026-10-01", "2026-10-31"],
    "recovered_total": 12345.0,
    "recovered_range": [8000.0, 16000.0],
    "recovered_at_least": 9100.0,
    "return_on_fee": 24.7,
    "return_on_fee_at_least": 18.2,
    "fee": 500.0,
}


def test_every_step_is_a_real_module_in_pipeline_order() -> None:
    modules = [s.module for s in STEPS]
    for m in modules:
        assert importlib.util.find_spec(m) is not None, m
    order = ["sadhana.simulator", "sadhana.sync", "sadhana.models", "sadhana.optimizer", "sadhana.agents"]
    assert [modules.index(m) for m in order] == sorted(modules.index(m) for m in order)
    assert modules.index("sadhana.sync") < modules.index("sadhana.market") < modules.index("sadhana.reports")
    assert modules[-1] == "sadhana.reports"


def test_latest_page_picks_the_newest_dated_page(tmp_path) -> None:
    assert latest_page(tmp_path / "missing") is None
    for d in ("2026-11-02", "2026-11-09", "2026-10-26"):
        (tmp_path / f"{d}.html").write_text("x")
    (tmp_path / "2026-11-16_postcards.csv").write_text("x")
    assert latest_page(tmp_path).name == "2026-11-09.html"


def test_start_page_shows_the_report_headline_and_links() -> None:
    run = DemoRun("solo_small_uws", "Demo Small Practice", [(s.name, "done") for s in STEPS])
    links = {t: f"../../{f}/solo_small_uws/page.html" for t, f, _ in PAGES}
    html = start_page(run, REPORT, links)
    assert "at least $9,100" in html and "$12,345" in html and "$8,000 to $16,000" in html and "18x" in html
    assert html.count("<a href=") == len(PAGES)
    assert "not made" not in html and "class=flag" not in html


def test_start_page_never_links_a_page_that_was_not_made() -> None:
    run = DemoRun("solo_small_uws", "Demo <Small>", [("Train and score the models", "failed")])
    html = start_page(run, None, {})
    assert "<a href=" not in html
    assert html.count("(not made)") == len(PAGES)
    assert "no headline numbers" in html and "Demo &lt;Small&gt;" in html


def test_index_lists_each_office() -> None:
    html = index_page([("group_queens", "Demo Group"), ("solo_small_uws", "Demo Small Practice")])
    assert 'href="group_queens/index.html"' in html and 'href="solo_small_uws/index.html"' in html


FULL = {
    **REPORT,
    "recovered": [
        {"source": "Recall outreach", "lift_group": "recall", "extra_bookings": 40, "collected": 10481.0},
        {"source": "Treatment follow-up", "lift_group": "treatment", "extra_bookings": 19, "collected": 13521.0},
    ],
    "funnel": [{"lift_group": "recall", "book_rate": 0.41, "holdout_book_rate": 0.28}],
    "new_patients": {"first_visit_kept_rate": 0.87, "came_back_rate": 0.72, "not_back_yet": 40, "referred_share": 0.27},
    "owner": {
        "payer_mix": {"per_chair_hour": 231.0, "low": [{"payer": "NY Medicaid", "per_chair_hour": 130.0}]},
        "referred_out": {"items": 72, "fees": 142800.0, "kinds": [{"kind": "implant", "would_take": "a CBCT"}]},
        "hygiene": {"chair_use": 0.74, "add_hours": False, "extra_hours_week": 0},
    },
}


def test_walkthrough_quotes_the_report_in_showing_order() -> None:
    from sadhana.demo.walkthrough import QUESTIONS, stops, walkthrough_page

    links = {t: f"../../{f}/x/page.html" for t, f, _ in PAGES}
    s = stops(FULL, links, "texts.html")
    pages = [x["page"] for x in s]
    assert pages[0] == "Start page" and pages[1] == "What patients got" and pages[-1] == "The price"
    assert (
        pages.index("Morning huddle")
        < pages.index("Weekly digest")
        < pages.index("Monthly report: where the money came from")
    )
    html = walkthrough_page("Demo Solo", FULL, links, "texts.html")
    for quoted in ("$9,100", "18 times", "treatment follow-up ($13,521)", "41% booked", "28%", "NY Medicaid",
                   "$130", "$142,800", "a CBCT", "74% full", "$500 a month"):  # fmt: skip
        assert quoted in html, quoted
    assert html.count("<dt>") == len(QUESTIONS)


def test_walkthrough_skips_pages_that_were_not_made() -> None:
    from sadhana.demo.walkthrough import stops

    s = stops(None, {}, None)
    assert [x["page"] for x in s] == ["The price"]


def test_start_page_leads_with_the_walkthrough_and_the_texts() -> None:
    run = DemoRun("solo_small_uws", "Demo Small Practice", [(s.name, "done") for s in STEPS])
    links = {t: f"../../{f}/solo_small_uws/page.html" for t, f, _ in PAGES}
    html = start_page(run, REPORT, links, "walkthrough.html", "texts.html")
    assert "Start with the walkthrough" in html and 'href="texts.html"' in html
    assert html.count("<a href=") == len(PAGES) + 2


def test_texts_page_puts_the_office_left_and_the_patient_right() -> None:
    from datetime import date

    from sadhana.demo.texts import texts_page

    threads = [{"title": "A cleaning due", "first_name": "Ana", "lines": [
        {"on": date(2026, 11, 2), "who": "office", "body": "Hi, this is <Office>."},
        {"on": date(2026, 11, 2), "who": "patient", "body": "Yes"},
    ]}]  # fmt: skip
    html = texts_page("Demo", threads)
    assert "b office" in html and "b patient" in html and "&lt;Office&gt;" in html and "(Ana)" in html
    assert "No texts were sent" in texts_page("Demo", [])
