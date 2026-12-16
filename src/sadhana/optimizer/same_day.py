"""Same-day treatment: a patient already coming in, with diagnosed work not booked, offered time next to that visit.

One trip instead of two: the patient takes one morning off, not two, and the doctor's open time is used by someone
certain to be in the building. For each patient with a booked visit in the next two weeks and diagnosed work still
open (urgent or needed, never elective or cosmetic), the plan looks for open time with a provider who can do that
work, right after the visit (within a short wait) or right before it, on the same day. One item per patient: the one
worth most. Same-day offers are placed first, before the rest of the plan, like family offers.

They join the slot plan, so the text, the booking and the holdout measurement work as for any other slot. The text
says only that the time is next to their visit and is for the care the dentist recommended; it never names the
procedure or a price. The huddle sheet shows the held time for the desk to offer at check-in.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from sadhana.office_calendar import hhmm, to_min
from sadhana.optimizer.plan import COSMETIC, ROOT_CANAL, Fill, Planner

Row = dict[str, Any]
NEEDS_FIRST = ("D2950", "D2740", "D6057", "D6065")  # a crown or implant crown waits for its root canal or implant


def load_settings(configs_dir: Path) -> Row:
    return json.loads((configs_dir / "same_day.json").read_text())


def day_blocks(planner: Planner, booked: pd.DataFrame, day: date) -> list[Row]:
    """Open stretches on one day after what is booked: for the huddle, which looks at a day the plan no longer
    covers (the plan starts a couple of days out)."""
    for r in booked.itertuples():
        planner.cal.book(r.date, r.provider_id, to_min(r.start), to_min(r.end) - to_min(r.start))
    out = []
    for column in ("hygiene", "doctor", "specialist"):
        for pid in planner.cal.providers(day, column):
            for start, usable in planner.cal.gaps(day, pid, planner.cfg["min_block_minutes"]):
                start += -start % 10
                usable -= start % 10
                out.append({"date": day, "provider_id": pid, "column": column, "start": start, "minutes": usable})
    return out


def offers(
    planner: Planner, booked: pd.DataFrame, blocks: list[Row], plan: pd.DataFrame, accept: pd.DataFrame,
    patients: pd.DataFrame, miss: dict[str, float], cfg: Row,
) -> list[Fill]:  # fmt: skip
    """Open time next to each patient's first booked visit, for their most valuable open diagnosed item."""
    if booked.empty or plan.empty:
        return []
    turnover = planner.cal.turnover
    open_: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for b in blocks:
        open_.setdefault((b["date"].isoformat(), b["provider_id"]), []).append((b["start"], b["start"] + b["minutes"]))
    occupied: dict[tuple[str, str], list[tuple[int, int]]] = {}

    def free(key: tuple[str, str], s: int, e: int) -> bool:
        inside = any(bs <= s and e <= be for bs, be in open_.get(key, []))
        return inside and not any(s < oe and os < e for os, oe in occupied.get(key, []))

    chance = dict(zip(accept["entity_id"], accept["score"], strict=True))
    items = plan[plan["status"].isin(("proposed", "accepted")) & plan["priority"].isin(cfg["priorities"])]
    items = items[
        ~items["code"].isin(COSMETIC) & ~items["priority"].eq("cosmetic") & items["code"].isin(planner.catalog)
    ]
    waits_for = {(r.patient_id, r.tooth) for r in items.itertuples() if r.code in ROOT_CANAL or r.code == "D6010"}
    payer = dict(zip(patients["patient_id"], patients["payer"], strict=True))
    first = booked.sort_values(["date", "start", "appt_id"]).drop_duplicates("patient_id")
    out: list[Fill] = []
    for v in first.itertuples():
        mine = items[items["patient_id"].eq(v.patient_id)]
        if mine.empty:
            continue
        day = v.date.isoformat()
        best = None
        for it in mine.itertuples():
            if it.code in NEEDS_FIRST and (it.patient_id, it.tooth) in waits_for:
                continue
            if not planner.allowed(it.patient_id, it.plan_id, v.date):
                continue  # better next year: this year's max is used up and January's covers it
            column = planner._column(it.code)
            # the visit's own provider first (often the same doctor), then anyone else who can do it that day
            who = sorted(p for p in planner.eligible.get(it.code, set()) if p in planner.cal.providers(v.date, column))
            who.sort(key=lambda p: p != v.provider_id)
            s_book = float(chance.get(it.plan_id, cfg["p_accept_default"]))
            p_book = s_book + (1 - s_book) * cfg["lift"]
            for p in who:
                margin = round(planner._margin(it.code, payer.get(v.patient_id), p), 2)
                if margin <= 0:
                    continue
                need = planner.cal.duration(p, planner._minutes(it.code))
                key = (day, p)
                after, before_end = to_min(v.end) + turnover, to_min(v.start) - turnover
                spots = [after + w for w in range(0, cfg["max_wait_minutes"] + 1, 10)] + [before_end - need]
                spot = next((s for s in spots if free(key, s, s + need)), None)
                if spot is None:
                    continue
                ev = round(p_book * (1 - miss.get(v.patient_id, 0.1)) * margin, 2)
                if best is None or ev > best[0]:
                    best = (ev, key, spot, need, it, column, p_book, margin)
                break  # the first provider with room is the one offered
        if best is None:
            continue
        ev, key, spot, need, it, column, p_book, margin = best
        occupied.setdefault(key, []).append((spot, spot + need + turnover))
        out.append(
            Fill(day, key[1], column, hhmm(spot), need, v.patient_id, it.plan_id, it.code, round(p_book, 4),
                 round(1 - miss.get(v.patient_id, 0.1), 4), margin, ev,
                 f"same_day:{v.appt_id} next to the patient's booked visit")
        )  # fmt: skip
    return out
