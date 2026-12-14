"""Elective and cosmetic work: one list in the catalog, noted in the simulated charts, timed to the seasons."""

import csv
import json

import pandas as pd

from sadhana.config import settings
from sadhana.data.catalog import cosmetic_codes
from sadhana.models import next_best as nb

NEW = ("D9975", "D2960", "D2961", "D9970", "D8080", "D9941", "D8703")


def test_the_catalog_is_the_one_list_of_cosmetic_codes() -> None:
    listed = json.loads((settings.configs_dir / "messaging.json").read_text())["cosmetic_codes"]
    assert set(listed) == cosmetic_codes()
    assert {"D9972", "D9975", "D8090", "D8080", "D2962", "D2960", "D2961", "D9970"} == cosmetic_codes()


def test_new_items_are_cash_and_not_covered_by_medicaid() -> None:
    with (settings.configs_dir / "catalog" / "service_catalog.csv").open(newline="") as f:
        catalog = {r["code"]: r for r in csv.DictReader(f)}
    with (settings.configs_dir / "payers" / "medicaid_fees_NY.csv").open(newline="") as f:
        medicaid = {r["code"]: r for r in csv.DictReader(f)}
    for code in NEW:
        assert catalog[code]["elective_cash"] == "1" and float(catalog[code]["office_fee"]) > 0
        assert medicaid[code]["covered"] == "0"


def test_simulated_charts_note_electives_for_the_right_patients(solo_sim) -> None:
    by_pid = {p.patient_id: p for p in solo_sim.patients}
    truth = {t.patient_id: t for t in solo_sim.truths}
    items = [x for x in solo_sim.plan if x.code in NEW]
    assert {"D9975", "D8080", "D9941"} <= {x.code for x in items}
    ids = [x.plan_id for x in solo_sim.plan]
    assert len(ids) == len(set(ids))
    for x in items:
        p = by_pid[x.patient_id]
        assert x.priority == "elective" and x.status == "proposed" and x.diagnosed_on
        assert x.patient_id in solo_sim.current_ids
        if x.code in ("D9975", "D2960", "D2961", "D9970"):
            assert truth[x.patient_id].cosmetic_interest > 0.5
        if x.code == "D8080":
            assert 12 <= p.age <= 17


def test_cosmetic_items_move_up_in_season() -> None:
    plan = pd.DataFrame(
        [
            {
                "patient_id": "p",
                "plan_id": "a",
                "code": "D9972",
                "tooth": "",
                "priority": "elective",
                "status": "proposed",
            },
            {
                "patient_id": "p",
                "plan_id": "b",
                "code": "D2391",
                "tooth": "3",
                "priority": "needed",
                "status": "proposed",
            },
        ]
    )
    accept = pd.DataFrame({"entity_id": ["a", "b"], "score": [0.5, 0.5]})
    fees = {"D9972": 700.0, "D2391": 650.0}
    seasons = json.loads((settings.configs_dir / "messaging.json").read_text())["cosmetic_seasons"]
    out_of_season = nb.pick(plan, accept, fees, {"p": True}, {}, 7, seasons)
    in_season = nb.pick(plan, accept, fees, {"p": True}, {}, 12, seasons)
    assert out_of_season.iloc[0]["code"] == "D2391" and in_season.iloc[0]["code"] == "D9972"
    assert nb.pick(plan, accept, fees, {"p": False}, {}, 12, seasons).iloc[0]["code"] == "D2391"  # opt-in only
