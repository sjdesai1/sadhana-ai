"""The procedure catalog as the one list of what is cosmetic: everything in its `cosmetic` category. Cosmetic work
is offered only to patients who opted in, waits for the dentist's approval before any text, and is paid out of
pocket; the product, the planner and the simulator all read this list, and a test keeps messaging.json's copy the
same."""

from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path

from sadhana.config import settings


@lru_cache
def cosmetic_codes(configs_dir: Path | None = None) -> frozenset[str]:
    path = (configs_dir or settings.configs_dir) / "catalog" / "service_catalog.csv"
    with path.open(newline="") as f:
        return frozenset(r["code"] for r in csv.DictReader(f) if r["category"] == "cosmetic")
