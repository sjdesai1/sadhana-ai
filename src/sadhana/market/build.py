"""The office's market: pull each free public source, keep the raw answers, turn them into facts.

Every source is optional: one that fails (site down, offline, renamed column) is recorded with the reason and the
rest still build. The facts go to the office's own `market_facts` table and the monthly report's "Your market"
section. They describe the office's area; none of them is ever a model input or attached to a patient.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, insert, text

from sadhana.data.schema import market_facts
from sadhana.market import sources as S

Row = dict[str, Any]

SOURCES = ("census_acs", "lehd_lodes", "cdc_places", "hrsa_hpsa", "npi", "nyc_permits", "mta_stations")


@dataclass
class Market:
    office_id: str
    as_of: date
    raw: Row = field(default_factory=dict)  # source -> its answer
    errors: dict[str, str] = field(default_factory=dict)  # source -> why it is missing
    facts: list[Row] = field(default_factory=list)


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "market.json").read_text())


def fetch(office: Row, cfg: Row, get: S.Getter, as_of: date) -> Market:
    loc = office["location"]
    cfg = {**cfg, "census_acs": {**cfg["census_acs"], "api_key": os.environ.get("CENSUS_API_KEY", "")}}
    m = Market(office["office_id"], as_of)
    calls = {
        "census_acs": lambda: S.census_acs(get, loc, cfg["census_acs"]),
        "lehd_lodes": lambda: S.lehd_jobs(get, loc, cfg["lehd_lodes"]),
        "cdc_places": lambda: S.cdc_dental(get, loc, cfg["cdc_places"]),
        "hrsa_hpsa": lambda: S.hrsa_dental_hpsa(get, loc, cfg["hrsa_hpsa"]),
        "npi": lambda: S.npi_dentists(get, loc, cfg["npi"], as_of),
        "nyc_permits": lambda: S.nyc_new_buildings(get, loc, cfg["nyc_permits"], as_of),
        "mta_stations": lambda: S.mta_stations(get, loc, cfg["mta_stations"]),
    }
    for name in SOURCES:
        only = cfg[name].get("cities")
        if only and loc.get("city") not in only:
            m.errors[name] = "not available for this city"
            continue
        try:
            m.raw[name] = calls[name]()
        except Exception as e:  # noqa: BLE001  one source down never stops the rest
            m.errors[name] = f"{type(e).__name__}: {e}"[:300]
    return m


def save_raw(m: Market, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "market.json"
    payload = {"office_id": m.office_id, "as_of": str(m.as_of), "fetched_at": datetime.now(UTC).isoformat(),
               "raw": m.raw, "errors": m.errors}  # fmt: skip
    path.write_text(json.dumps(payload, indent=2, default=str) + "\n")
    return path


def load_raw(path: Path) -> Market:
    d = json.loads(path.read_text())
    return Market(d["office_id"], date.fromisoformat(d["as_of"]), d["raw"], d["errors"])


def build_facts(m: Market, cfg: Row, own_new_patients_month: float | None = None) -> list[Row]:
    """Plain numbers with their source, plus the derived ones the report leans on."""
    facts: list[Row] = []

    def add(key: str, value: Any, label: str, source: str, unit: str = "", area: str = "zip") -> None:
        if value is None:
            return
        num = float(value) if isinstance(value, int | float) else None
        facts.append({"key": key, "value": num, "text_value": None if num is not None else str(value),
                      "unit": unit, "label": label, "source": source, "area": area})  # fmt: skip

    acs = m.raw.get("census_acs") or {}
    src = cfg["census_acs"]["source"]
    z, c = acs.get("zip", {}), acs.get("county", {})
    add("population", z.get("population"), "Residents", src, "people")
    add("median_age", z.get("median_age"), "Median age", src, "years")
    add("median_income", z.get("median_income"), "Median household income", src, "$")
    add("county_median_income", c.get("median_income"), "Median household income, county", src, "$", "county")
    add("movers", z.get("movers"), "Residents who moved here in the past year", src, "people")
    add("movers_pct", z.get("movers_pct"), "Share who moved in the past year", src, "%")
    add("county_movers_pct", c.get("movers_pct"), "Share who moved in the past year, county", src, "%", "county")
    for k, lab in (("private_insurance_pct", "Private health insurance"), ("public_coverage_pct", "Public coverage"),
                   ("uninsured_pct", "No health insurance")):  # fmt: skip
        add(k, z.get(k), lab, src, "%")
        add(f"county_{k}", c.get(k), f"{lab}, county", src, "%", "county")
    jobs = (m.raw.get("lehd_lodes") or {}).get("jobs")
    add("daytime_jobs", jobs, "Jobs located in the ZIP code (daytime workers)", cfg["lehd_lodes"]["source"], "jobs")
    if jobs and z.get("population"):
        add("jobs_per_resident", round(jobs / z["population"], 2), "Jobs per resident", "derived", "x")
    dental = (m.raw.get("cdc_places") or {}).get("dental_visit_pct")
    add("dental_visit_pct", dental, "Adults who saw a dentist in the past year", cfg["cdc_places"]["source"], "%")
    if z.get("movers") and dental:
        per_month = z["movers"] / 12 * dental / 100
        add("new_residents_seeing_dentist_month", round(per_month), "New residents a month who see a dentist",
            "derived", "people")  # fmt: skip
        if own_new_patients_month is not None:
            add("own_new_patients_month", round(own_new_patients_month, 1), "Your new patients a month", "office",
                "people")  # fmt: skip
    npi = m.raw.get("npi") or {}
    src = cfg["npi"]["source"]
    add("dentists", npi.get("dentists"), "Dentists practicing in the ZIP code", src, "dentists")
    add("practices", npi.get("practices"), "Dental practices (organizations) in the ZIP code", src, "practices")
    add("new_dentists_12mo", npi.get("new_dentists_12mo"), "Dentists new to the registry here, past year", src)
    add("new_practices_12mo", npi.get("new_practices_12mo"), "Dental practices new here, past year", src)
    if npi.get("dentists") and z.get("population"):
        add("residents_per_dentist", round(z["population"] / npi["dentists"]), "Residents per dentist", "derived",
            "people")  # fmt: skip
        add("benchmark_residents_per_dentist", round(100_000 / cfg["benchmarks"]["dentists_per_100k_us"]),
            "Residents per dentist, US", cfg["benchmarks"]["dentists_note"], "people", "us")  # fmt: skip
    hp = m.raw.get("hrsa_hpsa") or {}
    add("county_dental_hpsas", hp.get("county_dental_hpsas"), "Dental shortage areas designated in the county",
        cfg["hrsa_hpsa"]["source"], "areas", "county")  # fmt: skip
    nb = m.raw.get("nyc_permits") or {}
    add("new_building_permits_12mo", nb.get("new_building_permits_12mo"), "New building permits, past year",
        cfg["nyc_permits"]["source"], "buildings")  # fmt: skip
    st = m.raw.get("mta_stations") or {}
    if st:
        radius, msrc = cfg["mta_stations"]["radius_miles"], cfg["mta_stations"]["source"]
        add("subway_stations_nearby", st.get("stations"), f"Subway stations within {radius} miles", msrc, "stations")
        if st.get("lines"):
            add("subway_lines_nearby", " ".join(st["lines"]), "Subway lines nearby", msrc)
    return facts


def own_new_patients_month(conn: Connection, as_of: date) -> float:
    n = conn.execute(
        text("SELECT count(*) FROM patient_status WHERE first_visit > :d AND first_visit <= :t"),
        {"d": date(as_of.year - 1, as_of.month, min(as_of.day, 28)), "t": as_of},
    ).scalar()
    return float(n or 0) / 12


def save_facts(conn: Connection, office_id: str, as_of: date, facts: list[Row]) -> None:
    conn.execute(text("DELETE FROM market_facts"))
    if facts:
        conn.execute(insert(market_facts), [{"office_id": office_id, "as_of": as_of, **f} for f in facts])


def insights(facts: dict[str, Row]) -> list[str]:
    """What the numbers mean for the office, in plain words. Only from facts that are present."""
    v = {k: f["value"] for k, f in facts.items() if f["value"] is not None}
    out = []
    if "new_residents_seeing_dentist_month" in v:
        line = (f"About {v['new_residents_seeing_dentist_month']:,.0f} people a month move into the ZIP code and see a "
                "dentist within the year")  # fmt: skip
        if v.get("own_new_patients_month"):
            line += f"; the office gains about {v['own_new_patients_month']:,.0f} new patients a month"
        out.append(line + ". New movers are the largest pool of new patients: they have no dentist nearby yet.")
    if v.get("jobs_per_resident", 0) >= 1:
        out.append(f"{v['jobs_per_resident']:.1f} jobs per resident: many more people work here than live here. "
                   "Early morning, lunch and after-work times fit them.")  # fmt: skip
    if "residents_per_dentist" in v and "benchmark_residents_per_dentist" in v:
        ratio = v["residents_per_dentist"] / v["benchmark_residents_per_dentist"]
        if ratio < 0.7:
            out.append(f"{v['residents_per_dentist']:,.0f} residents per dentist against about "
                       f"{v['benchmark_residents_per_dentist']:,.0f} nationally: a crowded market, so keeping current "
                       "patients matters more than usual.")  # fmt: skip
        elif ratio > 1.3:
            out.append(f"{v['residents_per_dentist']:,.0f} residents per dentist against about "
                       f"{v['benchmark_residents_per_dentist']:,.0f} nationally: fewer dentists than usual for the "
                       "people here.")  # fmt: skip
    if v.get("new_practices_12mo"):
        out.append(f"{v['new_practices_12mo']:.0f} dental practices registered here in the past year.")
    if v.get("county_dental_hpsas"):
        out.append(f"{v['county_dental_hpsas']:.0f} dental shortage areas are designated in the county.")
    if v.get("new_building_permits_12mo"):
        out.append(f"{v['new_building_permits_12mo']:.0f} new buildings were permitted in the ZIP code in the past "
                   "year: more residents coming.")  # fmt: skip
    if "uninsured_pct" in v and "public_coverage_pct" in v:
        out.append(f"Insurance in the area: {v.get('private_insurance_pct', 0):.0f}% private, "
                   f"{v['public_coverage_pct']:.0f}% public, {v['uninsured_pct']:.0f}% uninsured.")  # fmt: skip
    return out
