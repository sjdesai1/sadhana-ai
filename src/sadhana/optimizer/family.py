"""Family scheduling: when one member of a household has a cleaning booked, offer the rest back-to-back times.

Families come in together when they can: one trip, one morning off work or school. For each booked cleaning in
the next two weeks, household members who are due for their own cleaning and have nothing booked are offered the
open hygiene time right after (or right before) that visit with the same hygienist, or failing that, side by side in
another hygienist's chair starting within 30 minutes of it (a parent and child seen at once). Family offers are placed
first, before the rest of the plan fills open time: one trip for the family is worth more than the same slot to a
stranger. Offers join the slot plan, so booking, replies and the holdout measurement work as for any other slot.

Privacy: the text mentions the family's visit only when it goes to the person who has that visit (a parent booking
for a child they are guardian of). Another adult in the household gets a plain slot offer: one adult's appointment
is never told to another.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from sadhana.office_calendar import hhmm, to_min
from sadhana.optimizer.plan import Fill, Planner

Row = dict[str, Any]
CLEANING_CODES = ("D1110", "D1120", "D4910")


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "family.json").read_text())


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, min(d.day, 28))


def offers(
    planner: Planner, booked: pd.DataFrame, blocks: list[Row], fills: list[Fill], patients: pd.DataFrame,
    last_cleaning: dict[str, date | None], future: set[str], miss: dict[str, float], cfg: Row,
) -> list[Fill]:  # fmt: skip
    """Back-to-back cleaning offers for household members, in open hygiene time the plan has not used."""
    if booked.empty or patients.empty:
        return []
    turnover = planner.cal.turnover
    occupied: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for f in fills:
        s = to_min(f.start)
        occupied.setdefault((f.date, f.provider_id), []).append((s, s + f.minutes + turnover))
    open_: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for b in blocks:
        if b["column"] == "hygiene":
            key = (b["date"].isoformat(), b["provider_id"])
            open_.setdefault(key, []).append((b["start"], b["start"] + b["minutes"]))

    def free(key: tuple[str, str], s: int, e: int) -> bool:
        inside = any(bs <= s and e <= be for bs, be in open_.get(key, []))
        clash = any(s < oe and os < e for os, oe in occupied.get(key, []))
        return inside and not clash

    people = patients.set_index("patient_id")
    households: dict[str, list[str]] = {}
    for pid, hh in zip(patients["patient_id"], patients["household_id"], strict=True):
        if isinstance(hh, str) and hh:
            households.setdefault(hh, []).append(pid)
    taken = {f.patient_id for f in fills} | set(future)
    anchors = booked[booked["column"].eq("hygiene") & booked["patient_id"].isin(people.index)]
    anchors = anchors.sort_values(["date", "start", "appt_id"])
    out: list[Fill] = []
    for a in anchors.itertuples():
        hh = people.at[a.patient_id, "household_id"]
        members = [m for m in sorted(households.get(hh, [])) if m != a.patient_id and m not in taken]
        key = (a.date.isoformat(), a.provider_id)
        after, before = to_min(a.end) + turnover, to_min(a.start)
        placed = 0
        for m in members:
            if placed >= cfg["max_per_visit"]:
                break
            last = last_cleaning.get(m)
            if last is not None and _add_months(last, cfg["months_between_cleanings"]) > a.date:
                continue  # not due yet
            if not planner.allowed(m, "", a.date):
                continue  # the plan would not pay for this cleaning yet
            p = people.loc[m]
            age = (pd.Timestamp(a.date) - pd.Timestamp(p["birth_date"])).days / 365.25
            code = "D4910" if p["perio_maintenance"] else ("D1120" if age < 14 else "D1110")
            same = a.provider_id in planner.eligible.get(code, set())  # scope of practice for this cleaning
            same = same and planner._margin(code, p["payer"], a.provider_id) > 0
            need = planner.cal.duration(a.provider_id, planner._minutes(code))
            spot, where, how = None, key, "back-to-back with"
            if same and free(key, after, after + need):
                spot, after = after, after + need + turnover
            elif same and free(key, before - turnover - need, before - turnover):
                spot = before - turnover - need
                before = spot
            else:  # side by side: another hygienist's chair at the same time, as offices book families
                start = to_min(a.start)
                for h in sorted(planner.cal.providers(a.date, "hygiene")):
                    if h == a.provider_id or h not in planner.eligible.get(code, set()):
                        continue
                    if planner._margin(code, p["payer"], h) <= 0:
                        continue
                    hkey = (key[0], h)
                    hneed = planner.cal.duration(h, planner._minutes(code))
                    for shift in range(0, cfg["side_by_side_minutes"] + 1, 10):
                        hit = next((s for s in (start + shift, start - shift) if free(hkey, s, s + hneed)), None)
                        if hit is not None:
                            spot, where, how, need = hit, hkey, "side by side with", hneed
                            break
                    if spot is not None:
                        break
            if spot is None:
                continue
            margin = round(planner._margin(code, p["payer"], where[1]), 2)
            occupied.setdefault(where, []).append((spot, spot + need + turnover))
            taken.add(m)
            placed += 1
            p_show = round(1 - miss.get(m, 0.1), 4)
            out.append(
                Fill(where[0], where[1], "hygiene", hhmm(spot), need, m, "", code, cfg["p_book"], p_show, margin,
                     round(cfg["p_book"] * p_show * margin, 2),
                     f"family:{a.patient_id} {how} a household member's visit")
            )  # fmt: skip
    return out


def carve(blocks: list[Row], placed: list[Fill], turnover: int) -> list[Row]:
    """Open stretches with the family offers' time (and turnover) taken out, for the rest of the plan."""
    taken: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for f in placed:
        s = to_min(f.start)
        taken.setdefault((f.date, f.provider_id), []).append((s, s + f.minutes + turnover))
    out: list[Row] = []
    for b in blocks:
        pieces = [(b["start"], b["start"] + b["minutes"])]
        for ts, te in sorted(taken.get((b["date"].isoformat(), b["provider_id"]), [])):
            nxt = []
            for ps, pe in pieces:
                if te <= ps or ts >= pe:
                    nxt.append((ps, pe))
                    continue
                if ts > ps:
                    nxt.append((ps, ts))
                if te < pe:
                    nxt.append((te, pe))
            pieces = nxt
        out.extend({**b, "start": ps, "minutes": pe - ps} for ps, pe in pieces if pe - ps > 0)
    return out
