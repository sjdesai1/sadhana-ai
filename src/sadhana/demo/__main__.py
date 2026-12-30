"""Run the whole product on the demo offices and write a start page for each (make up first).

Usage:
    python -m sadhana.demo                     # every demo office
    python -m sadhana.demo solo_small_uws      # one office

Writes outputs/demo/index.html and, for each office, outputs/demo/<office>/index.html (the start page),
walkthrough.html (what to show and say) and texts.html (example text threads).
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from sadhana.config import settings
from sadhana.data.db import get_engine, office_session
from sadhana.demo import PAGES, STEPS, DemoRun, Step, index_page, latest_page, start_page
from sadhana.demo.texts import examples, texts_page
from sadhana.demo.walkthrough import walkthrough_page


def _run(module: str, office_id: str, *args: str) -> bool:
    print(f"\n$ python -m {module} {office_id} {' '.join(args)}".rstrip(), flush=True)
    return subprocess.run([sys.executable, "-m", module, office_id, *args], check=False).returncode == 0


def demo_office(office_id: str, outputs: Path, steps: tuple[Step, ...]) -> DemoRun:
    office = json.loads((settings.configs_dir / "offices" / f"{office_id}.json").read_text())
    run = DemoRun(office_id, office.get("name", office_id))
    for step in steps:
        if step.module == "sadhana.market":
            # The answers downloaded last time when there are some (an area changes slowly, and a download with no
            # internet would save empty answers over them); otherwise download them. A market that fails never
            # stops the demo: the report shows the office without it.
            cached = (outputs / "market" / office_id / "market.json").exists()
            if _run(step.module, office_id, *(("--offline",) if cached else ())):
                run.steps.append((step.name, "done, from the answers downloaded last time" if cached else "done"))
            else:
                run.steps.append((step.name, "skipped: the public sources could not be reached"))
            continue
        if not _run(step.module, office_id, *step.args):
            run.steps.append((step.name, "failed"))
            print(f"\n{office_id}: stopped at '{step.name}'; the steps after it need its output", file=sys.stderr)
            break
        run.steps.append((step.name, "done"))
    return run


def write_start_page(run: DemoRun, outputs: Path) -> Path:
    here = outputs / "demo" / run.office_id
    here.mkdir(parents=True, exist_ok=True)
    report_json = outputs / "reports" / run.office_id / "report.json"
    report = json.loads(report_json.read_text()) if report_json.exists() else None
    links = {}
    for title, folder, _what in PAGES:
        page = latest_page(outputs / folder / run.office_id)
        if page is not None:
            links[title] = os.path.relpath(page, here)
    # example text threads from the run, then the walkthrough that quotes the report
    texts_href = None
    try:
        with office_session(get_engine(), run.office_id) as conn:
            threads = examples(conn)
        (here / "texts.html").write_text(texts_page(run.office_name, threads))
        texts_href = "texts.html"
    except Exception as e:  # noqa: BLE001 - the start page still links what was made
        print(f"{run.office_id}: the example texts were not made ({e})", file=sys.stderr)
    (here / "walkthrough.html").write_text(walkthrough_page(run.office_name, report, links, texts_href))
    path = here / "index.html"
    path.write_text(start_page(run, report, links, "walkthrough.html", texts_href))
    return path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("offices", nargs="*")
    args = parser.parse_args()
    demo = sorted(p.stem for p in (settings.configs_dir / "offices").glob("*.json"))
    unknown = [o for o in args.offices if o not in demo]
    if unknown:
        sys.exit(f"not a demo office: {', '.join(unknown)} (demo offices: {', '.join(demo)})")
    outputs = Path(settings.outputs_dir)
    # Every office through outreach first, then the reports: a report uses the lift measured across the demo
    # offices together, so it waits until each of them has measured its own.
    *first, last = STEPS
    runs = [demo_office(o, outputs, tuple(first)) for o in args.offices or demo]
    for r in runs:
        if any(result == "failed" for _, result in r.steps):
            continue
        r.steps.append((last.name, "done" if _run(last.module, r.office_id, *last.args) else "failed"))
    print()
    for r in runs:
        print(f"{r.office_id}: {write_start_page(r, outputs)}")
        for name, result in r.steps:
            if result != "done":
                print(f"  {name}: {result}")
    every = sorted(p.parent.name for p in (outputs / "demo").glob("*/index.html"))
    names = {
        o: json.loads((settings.configs_dir / "offices" / f"{o}.json").read_text()).get("name", o)
        for o in every
        if o in demo
    }
    (outputs / "demo" / "index.html").write_text(index_page([(o, names[o]) for o in every if o in names]))
    print(f"start here: {outputs / 'demo' / 'index.html'}")
    if any(result == "failed" for r in runs for _, result in r.steps):
        sys.exit(1)


if __name__ == "__main__":
    main()
