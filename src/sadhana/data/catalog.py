"""The procedure catalog as the one list of what is cosmetic: everything in its `cosmetic` category. Cosmetic work
is offered only to patients who opted in, waits for the dentist's approval before any text, and is paid out of
pocket; the product, the planner and the simulator all read this list, and a test keeps messaging.json's copy the
same."""

from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path

from sadhana.config import settings

COSMETIC_PRIORITY = "cosmetic"  # an item whose code is also needed care (bonding, a tooth-colored replacement, gum
# contouring) is cosmetic when the dentist charts it so: the plan item's priority. At the pilot this maps from how the
# office marks elective work in its practice software


def is_cosmetic(code: str, priority: str | None = None) -> bool:
    """Cosmetic by its code (the catalog's cosmetic category) or by how it was charted (priority "cosmetic")."""
    return code in cosmetic_codes() or priority == COSMETIC_PRIORITY


@lru_cache
def cosmetic_codes(configs_dir: Path | None = None) -> frozenset[str]:
    path = (configs_dir or settings.configs_dir) / "catalog" / "service_catalog.csv"
    with path.open(newline="") as f:
        return frozenset(r["code"] for r in csv.DictReader(f) if r["category"] == "cosmetic")
