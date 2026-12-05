"""The market report on saved sample answers: the right numbers from each public source, one failed source never
stops the rest, and nothing from the market reaches a model. No internet needed."""

import csv
import gzip
import io
import json
import urllib.parse
from datetime import date

from sadhana.config import settings
from sadhana.market.build import build_facts, fetch, insights, load_raw, load_settings, save_raw
from sadhana.models import features as F

AS_OF = date(2026, 11, 1)
OFFICE = json.loads((settings.configs_dir / "offices" / "solo_manhattan.json").read_text())

LABELS = {
    "B01003_001E": "Estimate!!Total", "B07001_001E": "Estimate!!Total:",
    "B07001_017E": "Estimate!!Total:!!Same house 1 year ago:",
    "DP05_0018E": "Estimate!!SEX AND AGE!!Median age (years)",
    "DP03_0062E": "Estimate!!INCOME AND BENEFITS!!Median household income (dollars)",
    "DP03_0097PE": "Percent!!HEALTH INSURANCE COVERAGE!!With private health insurance",
    "DP03_0098PE": "Percent!!HEALTH INSURANCE COVERAGE!!With public coverage",
    "DP03_0099PE": "Percent!!HEALTH INSURANCE COVERAGE!!No health insurance coverage",
}  # fmt: skip
VALUES = {
    "zip": {"B01003_001E": 46000, "B07001_001E": 45500, "B07001_017E": 36400, "DP05_0018E": 37.2,
            "DP03_0062E": 118000, "DP03_0097PE": 74.0, "DP03_0098PE": 21.5, "DP03_0099PE": 4.5},
    "county": {"B01003_001E": 1600000, "B07001_001E": 1590000, "B07001_017E": 1380000, "DP05_0018E": 38.0,
               "DP03_0062E": 101000, "DP03_0097PE": 70.0, "DP03_0098PE": 26.0, "DP03_0099PE": 5.0},
}  # fmt: skip


def _gz(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    return gzip.compress(buf.getvalue().encode())


def sample_get(labels: dict | None = None, fail: str = ""):
    labels = labels or LABELS

    def get(url: str) -> bytes:
        if fail and fail in url:
            raise OSError("site down")
        parts = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(parts.query))
        if "/variables/" in url:
            return json.dumps({"label": labels[parts.path.rsplit("/", 1)[1].removesuffix(".json")]}).encode()
        if "api.census.gov" in url:
            ids = q["get"].split(",")
            geo = "zip" if "zip code" in q["for"] else "county"
            return json.dumps([ids, [VALUES[geo][i] for i in ids]]).encode()
        if "xwalk" in url:
            return _gz([{"tabblk2020": "A1", "zcta": "10019"}, {"tabblk2020": "A2", "zcta": "10019"},
                        {"tabblk2020": "B1", "zcta": "10036"}])  # fmt: skip
        if "_wac_" in url:
            return _gz([{"w_geocode": "A1", "C000": "90000"}, {"w_geocode": "A2", "C000": "30000"},
                        {"w_geocode": "B1", "C000": "50000"}])  # fmt: skip
        if "data.cdc.gov" in url:
            return json.dumps([{"year": "2022", "locationname": "10019", "measureid": "DENTAL",
                                "datavaluetypeid": "AgeAdjPrv", "data_value": "70.1"},
                               {"year": "2022", "locationname": "10019", "measureid": "DENTAL",
                                "datavaluetypeid": "CrdPrv", "data_value": "68.0", "low_confidence_limit": "65.9",
                                "high_confidence_limit": "70.0"}]).encode()  # fmt: skip
        if "hrsa.gov" in url:
            return (
                b"HPSA Name,HPSA ID,Designation Type,HPSA Status,Common State County FIPS Code\n"
                b"Low Income - Midtown,6361,Low Income Population HPSA,Designated,36061\n"
                b"Clinic A,6362,Federally Qualified Health Center,Designated,36061\n"
                b"Old area,6363,Geographic HPSA,Withdrawn,36061\n"
                b"Queens area,6364,Geographic HPSA,Designated,36081\n"
            )
        if "npiregistry" in url:

            def rec(n: str, kind: str, enumerated: str, zip_: str = "100191234", code: str = "1223G0001X") -> dict:
                return {"number": n, "enumeration_type": kind, "basic": {"enumeration_date": enumerated},
                        "addresses": [{"address_purpose": "MAILING", "postal_code": "100360000"},
                                      {"address_purpose": "LOCATION", "postal_code": zip_}],
                        "taxonomies": [{"code": code, "primary": True}]}  # fmt: skip

            pages = [
                [rec("1", "NPI-1", "2010-03-01"), rec("2", "NPI-1", "2026-05-01")],
                [rec("3", "NPI-2", "2026-02-10"), rec("4", "NPI-1", "2015-01-01", zip_="100360000")],
                [rec("5", "NPI-1", "2019-01-01", code="207Q00000X")],  # a family physician, not a dentist
            ]
            page = int(q["skip"]) // int(q["limit"])
            return json.dumps({"results": pages[page] if page < len(pages) else []}).encode()
        if "cityofnewyork" in url:
            return json.dumps([{"job__": "1", "issuance_date": "03/15/2026"},
                               {"job__": "1", "issuance_date": "04/01/2026"},
                               {"job__": "2", "issuance_date": "2026-09-30T00:00:00.000"},
                               {"job__": "3", "issuance_date": "01/10/2024"}]).encode()  # fmt: skip
        if "data.ny.gov" in url:
            return json.dumps([{"stop_name": "57 St-7 Av", "gtfs_latitude": "40.764664", "gtfs_longitude": "-73.980658",
                                "daytime_routes": "N Q R W"},
                               {"stop_name": "50 St", "gtfs_latitude": "40.761728", "gtfs_longitude": "-73.983849",
                                "daytime_routes": "C E"},
                               {"stop_name": "Flushing-Main St", "gtfs_latitude": "40.7596",
                                "gtfs_longitude": "-73.83003", "daytime_routes": "7"}]).encode()  # fmt: skip
        raise AssertionError(f"unexpected url {url}")

    return get


def _cfg() -> dict:
    cfg = load_settings(settings.configs_dir)
    cfg["npi"]["page"] = 2
    return cfg


def test_every_source_gives_the_right_numbers() -> None:
    cfg = _cfg()
    m = fetch(OFFICE, cfg, sample_get(), AS_OF)
    assert m.errors == {}
    facts = {f["key"]: f for f in build_facts(m, cfg, own_new_patients_month=40)}
    v = {k: f["value"] if f["value"] is not None else f["text_value"] for k, f in facts.items()}
    assert v["population"] == 46000 and v["movers"] == 45500 - 36400 and v["movers_pct"] == 20.0
    assert v["daytime_jobs"] == 120000 and v["jobs_per_resident"] == round(120000 / 46000, 2)
    assert v["dental_visit_pct"] == 68.0  # the crude rate, not the age-adjusted one
    assert v["new_residents_seeing_dentist_month"] == round(9100 / 12 * 0.68)
    assert v["dentists"] == 2 and v["practices"] == 1  # a dentist mailing from here but practicing elsewhere is out
    assert v["new_dentists_12mo"] == 1 and v["new_practices_12mo"] == 1
    assert v["residents_per_dentist"] == 23000
    assert v["county_dental_hpsas"] == 2  # designated in this county only
    assert v["new_building_permits_12mo"] == 2  # job 1 counted once; the 2024 permit is too old
    assert v["subway_stations_nearby"] == 2 and v["subway_lines_nearby"] == "C E N Q R W"
    assert v["uninsured_pct"] == 4.5 and v["county_median_income"] == 101000


def test_a_failed_source_is_recorded_and_the_rest_still_build() -> None:
    cfg = _cfg()
    m = fetch(OFFICE, cfg, sample_get(fail="npiregistry"), AS_OF)
    assert set(m.errors) == {"npi"} and "site down" in m.errors["npi"]
    keys = {f["key"] for f in build_facts(m, cfg)}
    assert "dentists" not in keys and "population" in keys and "daytime_jobs" in keys


def test_a_renumbered_census_variable_is_dropped_not_misread() -> None:
    cfg = _cfg()
    labels = {**LABELS, "DP05_0018E": "Estimate!!SEX AND AGE!!Under 5 years"}
    m = fetch(OFFICE, cfg, sample_get(labels), AS_OF)
    assert "median_age" not in m.raw["census_acs"]["zip"]
    assert any("DP05_0018E" in w for w in m.raw["census_acs"]["warnings"])
    assert m.raw["census_acs"]["zip"]["median_income"] == 118000


def test_census_addresses_use_percent_20_for_spaces() -> None:
    urls = []

    def get(url: str) -> bytes:
        urls.append(url)
        return sample_get()(url)

    fetch(OFFICE, _cfg(), get, AS_OF)
    census = [u for u in urls if "api.census.gov" in u and "variables" not in u]
    assert census and all("+" not in u and "zip%20code%20tabulation%20area:10019" in u or "county:" in u
                          for u in census)  # fmt: skip


def test_a_bad_answer_says_what_came_back() -> None:
    def get(url: str) -> bytes:
        return b"" if "api.census.gov" in url and "variables" not in url else sample_get()(url)

    m = fetch(OFFICE, _cfg(), get, AS_OF)
    assert "empty answer" in m.errors["census_acs"]


def test_nyc_only_sources_are_skipped_elsewhere() -> None:
    office = {**OFFICE, "location": {**OFFICE["location"], "city": "boston"}}
    m = fetch(office, _cfg(), sample_get(), AS_OF)
    assert m.errors == {"nyc_permits": "not available for this city", "mta_stations": "not available for this city"}


def test_raw_answers_are_kept_for_an_offline_rebuild(tmp_path) -> None:
    cfg = _cfg()
    m = fetch(OFFICE, cfg, sample_get(), AS_OF)
    again = load_raw(save_raw(m, tmp_path))
    assert build_facts(again, cfg) == build_facts(m, cfg)


def test_insights_say_what_the_numbers_mean() -> None:
    cfg = _cfg()
    facts = {f["key"]: f for f in build_facts(fetch(OFFICE, cfg, sample_get(), AS_OF), cfg, 40)}
    text = " ".join(insights(facts))
    assert "people a month move into the ZIP code" in text and "40 new patients a month" in text
    assert "jobs per resident" in text and "residents per dentist" in text
    assert "2 dental shortage areas" in text and "2 new buildings" in text


def test_market_facts_never_reach_a_model() -> None:
    cfg = _cfg()
    keys = {f["key"] for f in build_facts(fetch(OFFICE, cfg, sample_get(), AS_OF), cfg, 40)}
    feats = set(F.MISSED_FEATURES + F.RECALL_FEATURES + F.TREATMENT_FEATURES + F.CHURN_FEATURES + F.UPLIFT_FEATURES)
    assert not keys & feats
    assert not {f for f in feats if any(w in f for w in ("zip", "income", "market", "census", "neighborhood"))}
