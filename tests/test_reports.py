"""The monthly report: recovered counts only what the holdout comparison shows, and the page renders.

Needs Postgres (make up); skips locally without it, required in CI.
"""

import pytest
from sqlalchemy import text

from sadhana.agents.run import OUTREACH_TABLES, run_outreach
from sadhana.config import settings
from sadhana.data.db import office_session
from sadhana.models.run import run_office
from sadhana.optimizer.run import plan_office
from sadhana.reports.html import render
from sadhana.reports.monthly import build_report, load_settings
from sadhana.simulator.build import write
from sadhana.simulator.population import SIM_TODAY

OFFICE = "solo_manhattan"


@pytest.fixture(scope="module")
def report(engine, synced, solo_sim, tmp_path_factory):
    run_office(engine, OFFICE, SIM_TODAY)
    plan_office(engine, OFFICE, SIM_TODAY)
    run_outreach(engine, OFFICE, SIM_TODAY, days=20, sim_dir=write(solo_sim, tmp_path_factory.mktemp("sim")))
    return build_report(engine, OFFICE, SIM_TODAY)


def test_recovered_counts_only_the_measured_difference(engine, report) -> None:
    d = report.as_dict()
    assert d["recovered_total"] == pytest.approx(sum(r["collected"] for r in d["recovered"]), abs=0.01)
    assert d["return_on_fee"] == pytest.approx(
        d["recovered_total"] / load_settings(settings.configs_dir)["monthly_fee"], abs=0.1
    )
    measured = [r for r in d["recovered"] if r["measured"]]
    assert {r["source"] for r in measured} >= {"Recall outreach", "Treatment follow-up"}
    for r in measured:
        # a measured difference below zero counts as no extra bookings, never as fewer
        assert r["extra_bookings"] <= max(0.0, r["rate_with_outreach"] - r["rate_holdout"]) * r["people_reached"] + 0.1
        assert 0 <= r["margin"] <= r["collected"] + 1e-6
    booked = d["outreach"]["booked_by_text"]
    assert sum(r["extra_bookings"] for r in d["recovered"]) < booked + sum(r["people_reached"] for r in measured)
    assert d["outreach"]["messages"] > 0 and d["desk"]["hours_saved"] > 0
    assert any("backlog" in n for n in d["notes"])
    low, high = d["recovered_range"]
    assert low <= d["recovered_total"] <= high
    # the headline is the one-sided 95% low end of the total: never above the most likely figure
    assert 0 <= d["recovered_at_least"] <= d["recovered_total"]
    assert d["return_on_fee_at_least"] <= d["return_on_fee"]
    assert any("90 days" in n for n in d["notes"])


def test_nothing_is_claimed_without_a_holdout(engine, report) -> None:
    with engine.begin() as conn:
        saved = (
            conn.execute(text("SELECT * FROM sadhana_meta.lift_estimates WHERE office_id = :o"), {"o": OFFICE})
            .mappings()
            .all()
        )
        conn.execute(text("DELETE FROM sadhana_meta.lift_estimates WHERE office_id = :o"), {"o": OFFICE})
    try:
        bare = build_report(engine, OFFICE, SIM_TODAY).as_dict()
        assert all(not r["measured"] for r in bare["recovered"])  # only refills, flagged as not measured
    finally:
        with engine.begin() as conn:
            for r in saved:
                conn.execute(
                    text(
                        "INSERT INTO sadhana_meta.lift_estimates (office_id, lift_group, segment, as_of, n_outreach, "
                        "n_holdout, rate_outreach, rate_holdout, lift, ci_low, ci_high) VALUES (:office_id, "
                        ":lift_group, :segment, :as_of, :n_outreach, :n_holdout, :rate_outreach, :rate_holdout, :lift, "
                        ":ci_low, :ci_high)"
                    ),
                    dict(r),
                )


def test_pooled_lift_is_applied_to_this_offices_own_patients(engine, report) -> None:
    own = {
        r["lift_group"]: r for r in build_report(engine, OFFICE, SIM_TODAY, pool=[OFFICE]).recovered if r["measured"]
    }
    group = "recall" if "recall" in own else next(iter(own))
    peer = {"office_id": "pool_peer", "lift_group": group, "n_outreach": 400, "n_holdout": 100, "rate_outreach": 0.5,
            "rate_holdout": 0.4, "lift": 0.1667, "ci_low": 0.0, "ci_high": 0.3333}  # fmt: skip
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO sadhana_meta.lift_estimates (office_id, lift_group, as_of, n_outreach, n_holdout, "
                "rate_outreach, rate_holdout, lift, ci_low, ci_high) VALUES (:office_id, :lift_group, '2026-11-24', "
                ":n_outreach, :n_holdout, :rate_outreach, :rate_holdout, :lift, :ci_low, :ci_high)"
            ),
            peer,
        )
    try:
        pooled_report = build_report(engine, OFFICE, SIM_TODAY, pool=[OFFICE, "pool_peer"])
        both = {r["lift_group"]: r for r in pooled_report.recovered if r["measured"]}
        a, b = own[group], both[group]
        assert b["offices"] == 2 and b["held_out"] == a["held_out"] + 100
        assert min(a["lift"], peer["lift"]) - 1e-4 <= b["lift"] <= max(a["lift"], peer["lift"]) + 1e-4
        assert b["rate_holdout"] == a["rate_holdout"] and b["people_reached"] == a["people_reached"]  # its own people
        assert b["interval"][1] - b["interval"][0] < a["interval"][1] - a["interval"][0]
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM sadhana_meta.lift_estimates WHERE office_id = 'pool_peer'"))


def test_page_and_endpoints(report) -> None:
    from fastapi.testclient import TestClient

    from sadhana.api.main import app

    html = render(report)
    assert "recovered from this month's outreach" in html and "Where it came from" in html and "<script" not in html
    assert "at least" in html and "likely range" in html and ("Who responds" in html or not report.segments)
    client = TestClient(app)
    body = client.get(f"/offices/{OFFICE}/report").json()
    assert body["recovered_total"] == pytest.approx(report.recovered_total, rel=0.01)
    page = client.get(f"/offices/{OFFICE}/report.html")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")


def test_report_shows_who_is_likely_to_leave(report) -> None:
    rt = report.retention
    assert 0 < rt["high_risk"] < rt["active_patients"]
    assert 0 < rt["call_list_value"] <= rt["value_at_risk"]
    assert "Patients likely to leave" in render(report)


def test_report_is_empty_before_any_outreach(engine, report) -> None:
    with office_session(engine, OFFICE) as conn:
        for t in OUTREACH_TABLES:
            conn.execute(text(f"DELETE FROM {t}"))
    empty = build_report(engine, OFFICE, SIM_TODAY).as_dict()
    assert empty["recovered"] == [] and empty["recovered_total"] == 0 and empty["outreach"]["messages"] == 0


def test_report_shows_the_market_when_it_has_been_built(engine, report) -> None:
    from test_market import AS_OF, _cfg, sample_get
    from test_market import OFFICE as OFFICE_CONFIG

    from sadhana.market.build import build_facts, fetch, own_new_patients_month, save_facts

    cfg = _cfg()
    m = fetch(OFFICE_CONFIG, cfg, sample_get(), AS_OF)
    with office_session(engine, OFFICE) as conn:
        save_facts(conn, OFFICE, AS_OF, build_facts(m, cfg, own_new_patients_month(conn, AS_OF)))
    try:
        again = build_report(engine, OFFICE, SIM_TODAY)
        page = render(again)
        assert "Your market" in page and "Residents per dentist" in page
        assert any("new patients a month" in x for x in again.market_insights)
    finally:
        with office_session(engine, OFFICE) as conn:
            conn.execute(text("DELETE FROM market_facts"))


def test_funnel_goes_from_message_to_visit(report) -> None:
    funnel = {f["lift_group"]: f for f in report.funnel}
    assert {"recall", "treatment", "confirm"} <= set(funnel)
    for g, f in funnel.items():
        assert 0 <= f["replied"] <= f["messaged"], g
        assert f["held_out"] > 0 or g not in ("recall", "treatment", "confirm"), g
        if g == "confirm":  # the visit is already booked: no booking step
            assert f["booked"] is None and f["holdout_book_rate"] is None
            assert 0 < f["kept_share"] <= 1
        else:
            assert 0 <= f["kept"] <= f["booked"] <= f["messaged"], g
            assert f["kept_share"] is None or 0 <= f["kept_share"] <= 1
    assert funnel["recall"]["kept_share"] < 1  # some booked patients miss, as in any office
    page = render(report)
    assert "From message to visit" in page


def test_new_patient_numbers(engine, report) -> None:
    from sadhana.data.queries import not_back

    n = report.new_patients
    assert n and n["first_visits_booked"] > 0
    assert 0 < n["first_visit_kept_rate"] <= 1
    assert n["came_back_rate"] is None or 0 <= n["came_back_rate"] <= 1
    assert n["first_exam_acceptance"] is None or 0 <= n["first_exam_acceptance"] <= 1
    with office_session(engine, OFFICE) as conn:
        assert n["not_back_yet"] == len(not_back(conn, SIM_TODAY, 60, 180))
    assert "New patients" in render(report)


def test_owner_payer_mix_adds_up(report) -> None:
    pm = report.owner["payer_mix"]
    assert pm["payers"]
    assert sum(p["chair_share"] for p in pm["payers"]) == pytest.approx(1.0, abs=0.01)
    hours = sum(p["chair_hours"] for p in pm["payers"])
    collected = sum(p["collected"] for p in pm["payers"])
    assert pm["per_chair_hour"] == pytest.approx(collected / hours, rel=0.02)
    for p in pm["low"]:  # called out only past both thresholds
        assert p["per_chair_hour"] < 0.75 * pm["per_chair_hour"] and p["chair_share"] >= 0.03


def test_owner_referred_out_says_what_keeping_it_would_take(report) -> None:
    ref = report.owner["referred_out"]
    assert ref["items"] > 0, "the solo office refers work out"
    assert ref["fees"] == pytest.approx(sum(k["fees"] for k in ref["kinds"]), abs=1)
    assert all(k["net"] <= k["fees"] for k in ref["kinds"])
    # an implant crown referred with the implant goes with what the implant needs
    assert any(k["would_take"] for k in ref["kinds"])


def test_owner_hygiene_and_template(report) -> None:
    h = report.owner["hygiene"]
    assert 0 < h["chair_use"] < 1.5
    assert h["net_per_hour"] == pytest.approx(h["collected_per_hour"] - h["hygienist_pay_per_hour"], abs=0.01)
    assert (h["extra_hours_week"] >= 1) == h["add_hours"]
    tp = report.owner["template"]
    assert "hygiene" in tp["use"] and all(0 <= v <= 1.5 for d in tp["use"].values() for v in d.values())
    for m in tp["moves"]:
        assert m["to_use"] >= 0.9 and m["from_use"] <= 0.7


def test_owner_sources_match_the_new_patient_count(report) -> None:
    srcs = report.owner["sources"]
    assert srcs and sum(s["new_last_year"] for s in srcs) == report.new_patients["new_last_year"]
    assert all(s["came_back_rate"] is None or 0 <= s["came_back_rate"] <= 1 for s in srcs)
    assert "For the owner" in render(report)
