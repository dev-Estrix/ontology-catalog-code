"""Render invented practice pages offline. The axiom reader is simulated."""

import argparse
from contextlib import ExitStack
from itertools import cycle
import json
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from ontology_catalog import accept, catalog, jobs, keys, process, reading, register
from ontology_catalog.files import save
from tests import practice
from tests.test_evidence import simulated_reader


CASES = (
    ("forest", "Forest habitats", "Matches the listed reading"),
    ("coast", "Coastal birds", "Only the imported file changed"),
    ("river", "River systems", "No file received at the latest check"),
    ("meadow", "Meadow plants", "File received again after one attempt that received none"),
    ("orchard", "Orchard trees", "Waiting for review"),
)
TIDES = practice.ORIGIN + "/tides"


def _document(address, title, *, imports=(), version=1):
    text = practice.turtle(address, imports, address + f"/v{version}")
    return 200, text + f'<{address}> <http://purl.org/dc/terms/title> "{title}"@en .\n'.encode()


def build(out):
    """Return the five example routes after building a new, self-contained folder."""
    out = Path(out)
    if out.exists() or out.is_symlink():
        raise ValueError("Choose a new folder for the practice catalog")
    source = practice.Practice()
    source.routes.clear()
    source.routes[TIDES] = _document(TIDES, "Tides")
    addresses = [practice.ORIGIN + "/" + slug for slug, _, _ in CASES]
    examples = []
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        folder = Path(tmp)
        data = folder / "data"
        records = folder / "catalog"
        records.mkdir()
        copyfile(catalog.ROOT / "catalog/november-keys.json", records / "november-keys.json")
        stack.enter_context(patch.dict(os.environ, GITHUB_RUN_ID="", GITHUB_RUN_ATTEMPT="",
                                      GITHUB_REPOSITORY="", CATALOG_BASE_URL=""))

        # Exercise the actual check digits, collision checks and reservations.
        draw = keys.draw
        digits = cycle("prvw01prvw02prvw03prvw04")
        stack.enter_context(patch.object(keys, "draw", lambda used: draw(used, choose=lambda _: next(digits))))
        day = 1

        def clock():
            return f"2026-04-{day:02d}T09:00:00Z"

        for module in (accept, process, reading, register, practice):
            stack.enter_context(patch.object(module, "utc_now", clock))

        def execute(plan, **options):
            here = folder / str(day)
            work = here / "work"
            process.fetch(plan, work, source)
            process.read(work, None, fixture_reader=simulated_reader)
            args = SimpleNamespace(
                data=data, records=records, kind=plan["kind"], results=work / "out",
                comment=here / "reply", only="", **options,
            )
            if args.kind == "intake":
                args.body_file = here / "issue"
                args.body_file.write_text("### Address\n\n" + addresses[args.number - 1] + "\n", encoding="utf-8")
            return accept.accept(args)

        for number, (slug, title, scenario) in enumerate(CASES, 1):
            day = number
            address = addresses[number - 1]
            imports = [TIDES] if slug == "coast" else []
            source.routes[address] = _document(address, title, imports=imports)
            execute(jobs.intake_plan(data, number, address), number=number)
            row = catalog.submissions(data)[number]
            if not row["practice"] or row["latest"]["outcome"] != "complete":
                raise ValueError("The invented practice submission did not finish")
            row.update(simulated=True)
            save(data / "submissions" / f"{number}.json", row)
            key = None
            if slug != "orchard":
                key = register.approve(number, address, records, data, None, None)["listed"]
                if not key:
                    raise ValueError("The practice submission could not be listed")
            examples.append({"number": number, "key": key, "scenario": scenario})

        day = 6
        meadow = source.routes.pop(addresses[3])
        execute(jobs.check_plan(records, data))
        day = 7
        source.routes[addresses[3]] = meadow
        source.routes[TIDES] = _document(TIDES, "Tides", version=2)
        del source.routes[addresses[2]]
        execute(jobs.check_plan(records, data))
        result = catalog.build(data, out, records=records, preview=True)
        if result["unavailable_submissions"]:
            raise ValueError("A practice page is unavailable")
    return examples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New folder for the practice site")
    args = parser.parse_args()
    examples = build(args.out)
    print(json.dumps({"practice": True, "simulated": True, "reader": "Simulated axiom reader",
                      "start": "index.html", "examples": examples}))


if __name__ == "__main__":
    main()
