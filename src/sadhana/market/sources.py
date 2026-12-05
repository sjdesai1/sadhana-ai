"""Downloaders for the free public sources behind the market report. Each takes the office's location and a
`get` function (url -> bytes), so tests run on saved samples and never touch the internet.

Each returns plain numbers for the office's area (its ZIP code, or its county for shortage areas). Nothing here is
about a patient, and none of it is a model input.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import math
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

Row = dict[str, Any]
Getter = Callable[[str], bytes]


def http_getter(user_agent: str, timeout: int) -> Getter:
    def get(url: str) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": user_agent})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310  (fixed https sources from config)
            return r.read()

    return get


def _url(base: str, params: dict[str, Any]) -> str:
    """Spaces as %20, not +: the Census API reads "zip+code" literally and returns nothing."""
    return f"{base}?{urllib.parse.urlencode(params, safe=':*,', quote_via=urllib.parse.quote)}"


def _json(data: bytes, what: str) -> Any:
    try:
        return json.loads(data)
    except json.JSONDecodeError:
        shown = data[:120].decode("utf-8", errors="replace").strip() or "an empty answer"
        raise ValueError(f"{what} sent back {shown!r}, not data") from None


def _num(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x < -1e8 else x  # the Census API marks missing values with large negative numbers


# ---- Census ACS: residents, movers, income, age, insurance ----


def census_acs(get: Getter, loc: Row, cfg: Row) -> Row:
    """Values for the ZIP code (ZCTA) and, for comparison, the county. Variables whose label no longer matches
    what is expected are dropped with a warning."""
    base = cfg["url"].format(year=cfg["year"])
    warnings, ok = [], {}
    for name, v in cfg["variables"].items():
        meta = _json(get(f"{base}{v['table']}/variables/{v['id']}.json"), f"Census label for {v['id']}")
        label = meta.get("label", "")
        if v["expect"].lower() in label.lower():
            ok[name] = v
        else:
            warnings.append(f"{v['id']} is now '{label}', expected '{v['expect']}'; skipped")
    out: Row = {"zip": {}, "county": {}, "warnings": warnings}
    for table in sorted({v["table"] for v in ok.values()}):
        names = [n for n, v in ok.items() if v["table"] == table]
        ids = ",".join(ok[n]["id"] for n in names)
        geos = {
            "zip": {"for": f"zip code tabulation area:{loc['zip']}"},
            "county": {"for": f"county:{loc['county_fips']}", "in": f"state:{loc['state_fips']}"},
        }
        for key, geo in geos.items():
            params = {"get": ids, **geo, **({"key": cfg["api_key"]} if cfg.get("api_key") else {})}
            rows = _json(get(_url(f"{base}{table}", params)), f"Census {key} values")
            header, values = rows[0], rows[1]
            for n in names:
                out[key][n] = _num(values[header.index(ok[n]["id"])])
    for key in ("zip", "county"):
        d = out[key]
        if d.get("mobility_total") and d.get("same_house") is not None:
            d["movers"] = d["mobility_total"] - d["same_house"]
            d["movers_pct"] = round(100 * d["movers"] / d["mobility_total"], 1)
    return out


# ---- LEHD LODES: jobs located in the ZIP code (daytime workers) ----


def _gz_rows(data: bytes) -> list[Row]:
    return list(csv.DictReader(io.StringIO(gzip.decompress(data).decode("utf-8"))))


def lehd_jobs(get: Getter, loc: Row, cfg: Row) -> Row:
    st = loc["state_abbr"]
    blocks = {r["tabblk2020"] for r in _gz_rows(get(cfg["xwalk_url"].format(st=st))) if r.get("zcta") == loc["zip"]}
    wac = _gz_rows(get(cfg["wac_url"].format(st=st, year=cfg["year"])))
    jobs = sum(int(r["C000"]) for r in wac if r["w_geocode"] in blocks)
    return {"jobs": jobs, "blocks": len(blocks), "year": cfg["year"]}


# ---- CDC PLACES: share of adults who saw a dentist in the past year ----


def cdc_dental(get: Getter, loc: Row, cfg: Row) -> Row:
    rows = json.loads(get(_url(cfg["url"], {"locationname": loc["zip"], "measureid": cfg["measure"]})))
    crude = [
        r for r in rows if r.get("datavaluetypeid") == "CrdPrv" or "crude" in str(r.get("data_value_type", "")).lower()
    ]
    r = (crude or rows or [None])[0]
    if r is None:
        return {"dental_visit_pct": None}
    return {"dental_visit_pct": _num(r.get("data_value")), "year": r.get("year"),
            "low": _num(r.get("low_confidence_limit")), "high": _num(r.get("high_confidence_limit"))}  # fmt: skip


# ---- HRSA: dental shortage areas in the county ----


def _col(header: list[str], *words: str) -> str | None:
    for h in header:
        if all(w.lower() in h.lower() for w in words):
            return h
    return None


def hrsa_dental_hpsa(get: Getter, loc: Row, cfg: Row) -> Row:
    text = get(cfg["url"]).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    header = reader.fieldnames or []
    fips_col = _col(header, "county", "fips")
    status_col = _col(header, "hpsa status")
    type_col = _col(header, "designation type")
    id_col = _col(header, "hpsa id") or _col(header, "hpsa source id")
    want = f"{loc['state_fips']}{loc['county_fips']}"
    found: dict[str, str] = {}
    for r in reader:
        if fips_col and r.get(fips_col, "").strip().zfill(5) != want:
            continue
        if status_col and r.get(status_col, "").strip().lower() not in ("designated", "proposed for withdrawal"):
            continue
        found[r.get(id_col, "") if id_col else str(len(found))] = r.get(type_col, "") if type_col else ""
    types: dict[str, int] = {}
    for t in found.values():
        types[t or "unspecified"] = types.get(t or "unspecified", 0) + 1
    return {"county_dental_hpsas": len(found), "by_type": types}


# ---- NPI registry: dentists and dental practices in the ZIP code ----


def npi_dentists(get: Getter, loc: Row, cfg: Row, as_of: date) -> Row:
    seen: dict[str, Row] = {}
    skip = 0
    while skip < cfg["max_records"]:
        page = json.loads(get(_url(cfg["url"], {"version": "2.1", "postal_code": loc["zip"],
                                                "taxonomy_description": cfg["taxonomy"], "limit": cfg["page"],
                                                "skip": skip})))  # fmt: skip
        results = page.get("results") or []
        for r in results:
            here = any(
                a.get("address_purpose") == "LOCATION" and str(a.get("postal_code", "")).startswith(loc["zip"])
                for a in r.get("addresses", [])
            )
            dental = any(str(t.get("code", "")).startswith("1223") for t in r.get("taxonomies", []))
            if here and dental:
                seen[str(r.get("number"))] = r
        if len(results) < cfg["page"]:
            break
        skip += cfg["page"]
    year_ago = as_of - timedelta(days=365)

    def new(r: Row) -> bool:
        d = (r.get("basic") or {}).get("enumeration_date")
        try:
            return datetime.strptime(d, "%Y-%m-%d").date() > year_ago
        except (TypeError, ValueError):
            return False

    people = [r for r in seen.values() if r.get("enumeration_type") == "NPI-1"]
    orgs = [r for r in seen.values() if r.get("enumeration_type") == "NPI-2"]
    return {"dentists": len(people), "practices": len(orgs), "new_dentists_12mo": sum(map(new, people)),
            "new_practices_12mo": sum(map(new, orgs))}  # fmt: skip


# ---- NYC: new building permits in the ZIP code ----


def nyc_new_buildings(get: Getter, loc: Row, cfg: Row, as_of: date) -> Row:
    rows = json.loads(get(_url(cfg["url"], {"zip_code": loc["zip"], "job_type": cfg["job_type"], "$limit": 50000})))
    year_ago = as_of - timedelta(days=365)
    jobs: set[str] = set()
    for r in rows:
        raw = str(r.get("issuance_date", ""))[:10]
        for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
            try:
                d = datetime.strptime(raw, fmt).date()
                break
            except ValueError:
                d = None
        if d and year_ago < d <= as_of:
            jobs.add(str(r.get("job__", r.get("job_number", len(jobs)))))
    return {"new_building_permits_12mo": len(jobs)}


# ---- MTA: subway stations near the office ----


def _miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(a))


def mta_stations(get: Getter, loc: Row, cfg: Row) -> Row:
    rows = json.loads(get(_url(cfg["url"], {"$limit": 5000})))
    near: dict[str, set[str]] = {}
    for r in rows:
        lat, lon = _num(r.get("gtfs_latitude")), _num(r.get("gtfs_longitude"))
        if lat is None or lon is None or _miles(loc["lat"], loc["lon"], lat, lon) > cfg["radius_miles"]:
            continue
        near.setdefault(r.get("stop_name", "?"), set()).update(str(r.get("daytime_routes", "")).split())
    return {"stations": len(near), "lines": sorted({x for v in near.values() for x in v}),
            "names": sorted(near)}  # fmt: skip
