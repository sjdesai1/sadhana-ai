"""Build the market report data for each demo office (needs the internet for the public sources).

Usage:
    python -m sadhana.market                   # download, keep the raw answers, save the facts
    python -m sadhana.market solo_manhattan
    python -m sadhana.market --offline         # rebuild facts from the answers downloaded last time
"""

import argparse
import json
from pathlib import Path

from sqlalchemy import text

from sadhana.config import settings
from sadhana.data.db import get_engine, office_session
from sadhana.market import sources
from sadhana.market.build import (
    build_facts,
    fetch,
    load_raw,
    load_settings,
    own_new_patients_month,
    save_facts,
    save_raw,
)
from sadhana.simulator.population import SIM_TODAY


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("offices", nargs="*")
    parser.add_argument("--offline", action="store_true", help="use the answers downloaded last time")
    args = parser.parse_args()
    cfg = load_settings(settings.configs_dir)
    get = sources.http_getter(cfg["user_agent"], cfg["timeout_seconds"])
    engine = get_engine()
    with engine.connect() as conn:
        synced = {r[0] for r in conn.execute(text("SELECT office_id FROM sadhana_meta.offices"))}
    ids = args.offices or sorted(p.stem for p in (settings.configs_dir / "offices").glob("*.json"))
    for office_id in ids:
        office = json.loads((settings.configs_dir / "offices" / f"{office_id}.json").read_text())
        out = Path(settings.outputs_dir) / "market" / office_id
        if args.offline:
            m = load_raw(out / "market.json")
        else:
            m = fetch(office, cfg, get, SIM_TODAY)
            save_raw(m, out)
        own = None
        if office_id in synced:
            with office_session(engine, office_id) as conn:
                own = own_new_patients_month(conn, m.as_of)
                m.facts = build_facts(m, cfg, own)
                save_facts(conn, office_id, m.as_of, m.facts)
        else:
            m.facts = build_facts(m, cfg, own)
        print(f"\n{office_id}: {len(m.facts)} facts from {len(m.raw)} of {len(m.raw) + len(m.errors)} sources")
        for f in m.facts:
            val = f["text_value"] if f["value"] is None else f"{f['value']:,.1f}".removesuffix(".0")
            print(f"  {f['label']}: {val}")
        for name, why in m.errors.items():
            print(f"  missing {name}: {why}")


if __name__ == "__main__":
    main()
