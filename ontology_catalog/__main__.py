"""One machine-readable response for each invocation."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
import json
import logging
import os
from pathlib import Path
import sys
import unittest

from . import catalog


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("Invalid arguments")


def parse(argv):
    parser = Parser(prog="ontology_catalog")
    commands = parser.add_subparsers(dest="command", required=True)
    intake = commands.add_parser("intake", help="Check one submission and optionally build its page")
    intake.add_argument("--number", type=int, required=True)
    intake.add_argument("--address", required=True)
    intake.add_argument("--data", type=Path, required=True)
    intake.add_argument("--out", type=Path)
    build = commands.add_parser("build", help="Build a fresh static site")
    build.add_argument("--records", type=Path, required=True)
    build.add_argument("--data", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    check = commands.add_parser("selfcheck", help="Screen source files for accidental disclosures")
    check.add_argument("target", choices=("tree",))
    check.add_argument("directory", type=Path)
    commands.add_parser("selftest", help="Run the offline checks")
    return parser.parse_args(argv)


def run(args, transport):
    if args.command == "selfcheck":
        from .sourcecheck import check_tree
        return 0, {"files": check_tree(args.directory)}
    if args.command == "selftest":
        suite = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
        result = unittest.TextTestRunner().run(suite)
        return (0 if result.wasSuccessful() and result.testsRun else 1), {
            "tests": result.testsRun, "failures": len(result.failures), "errors": len(result.errors)
        }
    if args.command == "build":
        return 0, catalog.build(args.data, args.out)
    if transport is None:
        try:
            from . import fetch as transport
        except ImportError:
            return 1, {"error": "transport-unavailable"}
    row = catalog.intake(args.number, args.address, args.data, transport)
    if args.out:
        catalog.build(args.data, args.out)
    return 0, {
        "number": row["number"], "path": f"submissions/{row['number']}/",
        "outcome": row["latest"]["outcome"],
        "stop": (row["latest"]["stop"] or {}).get("code"),
    }


def main(argv=None, *, transport=None):
    previous = logging.root.manager.disable
    try:
        args = parse(argv)
        logging.disable(logging.CRITICAL)
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            code, report = run(args, transport)
    except Exception:
        code, report = 1, {"error": "command-failed"}
    finally:
        logging.disable(previous)
    print(json.dumps(report, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
