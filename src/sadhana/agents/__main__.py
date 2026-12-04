"""Run a simulated outreach pilot for every synced office (make optimize first), then measure the lift.

Usage:
    python -m sadhana.agents
    python -m sadhana.agents solo_manhattan --days 10
"""

import argparse
from datetime import date
from pathlib import Path

from sqlalchemy import text

from sadhana.agents.run import run_outreach
from sadhana.config import settings
from sadhana.data.db import get_engine
from sadhana.optimizer.plan import load_settings as optimizer_settings
from sadhana.simulator.population import SIM_TODAY


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("offices", nargs="*")
    parser.add_argument("--days", type=int, default=20, help="send days to run")
    args = parser.parse_args()
    engine = get_engine()
    with engine.connect() as conn:
        synced = conn.execute(text("SELECT office_id, source FROM sadhana_meta.offices ORDER BY office_id")).all()
    demo = {p.stem for p in (settings.configs_dir / "offices").glob("*.json")}
    wanted = set(args.offices) or demo
    assumed = optimizer_settings(settings.configs_dir)["outreach_lift"]
    for office_id, source in synced:
        if office_id not in wanted:
            continue
        sim = source == "simulator"
        today = SIM_TODAY if sim else date.today()
        sim_dir = Path(settings.outputs_dir) / office_id / "sim" if sim else None
        r = run_outreach(engine, office_id, today, args.days, sim_dir)
        print(f"\n{office_id}: {len(r.days)} send days from {r.days[0]} to {r.days[-1]}")
        print("  targets: " + ", ".join(f"{k} {v:,}" for k, v in sorted(r.by_status.items())))
        print("  messages: " + ", ".join(f"{k} {v:,}" for k, v in sorted(r.by_channel.items())))
        print(f"  opt-outs: {r.opt_outs}")
        print("  replies and actions: " + ", ".join(f"{k} {v:,}" for k, v in sorted(r.replies.items())))
        print(
            f"  escalations: {r.escalations}; still open: "
            + (", ".join(f"{k} {v}" for k, v in r.desk_open.items()) or "none")
        )
        for e in [e for e in r.estimates if not e["segment"]]:
            note = f" (optimizer assumed {assumed[e['lift_group']]:.0%})" if e["lift_group"] in assumed else ""
            print(
                f"  lift {e['lift_group']}: {e['lift']:.1%} [{e['ci_low']:.1%} to {e['ci_high']:.1%}]{note}; "
                f"outreach {e['rate_outreach']:.1%} of {e['n_outreach']:,} vs holdout {e['rate_holdout']:.1%} "
                f"of {e['n_holdout']:,}"
            )
        segs = [e for e in r.estimates if e["segment"] and e["lift_group"] != "confirm"]
        if segs:
            print("  by segment: " + "; ".join(f"{e['lift_group']} {e['segment']} {e['lift']:.0%}" for e in segs))
        for u in r.uplift:
            if u.model is None:
                print(f"  uplift {u.lift_group}: {u.reason}")
                continue
            terms = ", ".join(f"{k} {'+' if v > 0 else '-'}" for k, v in u.top_terms[:3])
            print(
                f"  uplift {u.lift_group}: top half {u.top_half_lift:+.1%} vs rest {u.bottom_half_lift:+.1%}, "
                f"sure {u.confidence:.0%}; {'used' if u.trusted else 'not used'} ({u.reason}); moves most: {terms}"
            )


if __name__ == "__main__":
    main()
