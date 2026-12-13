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
