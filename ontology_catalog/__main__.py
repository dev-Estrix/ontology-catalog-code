"""One machine-readable response for each invocation."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
import json
import logging
import os
from pathlib import Path
import re
import sys
import unittest

from . import catalog
from .stops import place


class _TestResult(unittest.TestResult):
    """Keep only the type of an exception. Never format messages, source lines or tracebacks."""

    def _exc_info_to_string(self, err, test):
        return err[0].__name__


def _problem(test, kind, outcome):
    # The subtest's own ID includes its arguments, which may contain file contents.
    name = getattr(test, "test_case", test).id()
    # unittest also reports errors in fixtures, e.g. setUpClass (tests.test_link.TransferEvidence).
    module = r"tests[.]test_[a-zA-Z_0-9]+"
    case = rf"(?:unittest[.]loader[.]_FailedTest[.])?{module}(?:[.][a-zA-Z_0-9]+)*"
    fixture = rf"(?:setUp|tearDown)(?:Class|Module) \({module}(?:[.][a-zA-Z_0-9]+)?\)"
    if not re.fullmatch(case, name) and not re.fullmatch(fixture, name):
        name = "unknown"
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,63}", kind):
        kind = "Exception"
    return {"outcome": outcome, "test": name, "exception": kind}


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
    for command in ("plan", "accept"):
        mode = commands.add_parser(command).add_subparsers(dest="kind", required=True)
        for kind in ("intake", "check"):
            job = mode.add_parser(kind)
            job.add_argument("--records", type=Path, required=True)
            job.add_argument("--data", type=Path, required=True)
            if command == "plan":
                job.add_argument("--out", type=Path, required=True)
            else:
                job.add_argument("--from", type=Path, required=True, dest="results")
            if kind == "intake":
                job.add_argument("--number", type=int, required=True)
                job.add_argument("--body-file", type=Path, required=True)
                job.add_argument("--open-by-account", type=int, required=True)
                if command == "accept":
                    job.add_argument("--comment", type=Path, required=True)
            else:
                job.add_argument("--only", default="")
    fetch = commands.add_parser("fetch")
    fetch.add_argument("--job", type=Path, required=True)
    fetch.add_argument("--work", type=Path, required=True)
    read = commands.add_parser("read")
    read.add_argument("--work", type=Path, required=True)
    read.add_argument("--robot", type=Path, required=True)
    approve = commands.add_parser("approve")
    approve.add_argument("--body-file", type=Path, required=True)
    approve.add_argument("--number", type=int, required=True)
    approve.add_argument("--records", type=Path, required=True)
    approve.add_argument("--data", type=Path, required=True)
    approve.add_argument("--comment", type=Path, required=True)
    approve.add_argument("--decided-at")
    approve.add_argument("--said", type=Path)
    approve.add_argument("--listed", type=Path, required=True)
    approve.add_argument("--label", choices=("listed", "listed as entered"), default="listed")
    withdraw = commands.add_parser("withdraw")
    withdraw.add_argument("--key", required=True)
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--records", type=Path, required=True)
    withdraw.add_argument("--data", type=Path, required=True)
    check = commands.add_parser("check")
    check.add_argument("--data", type=Path, required=True)
    check.add_argument("--records", type=Path, required=True)
    check.add_argument("--only", default="")
    check.add_argument("--robot", type=Path, required=True)
    build = commands.add_parser("build", help="Build a fresh static site")
    build.add_argument("--records", type=Path, required=True)
    build.add_argument("--data", type=Path, required=True)
    build.add_argument("--out", type=Path, required=True)
    build.add_argument("--base-url", default="")
    check = commands.add_parser("selfcheck", help="Screen source files for accidental disclosures")
    check.add_argument("target", choices=("tree",))
    check.add_argument("directory", type=Path)
    tests = commands.add_parser("selftest", help="Run the offline checks")
    tests.add_argument("--robot", type=Path, help="Run only the isolated integration tests on this pinned JAR")
    return parser.parse_args(argv)


def run(args, transport):
    if args.command == "selfcheck":
        from .sourcecheck import check_tree
        return 0, {"files": check_tree(args.directory)}
    if args.command == "selftest":
        if args.robot:
            from tests import test_live_reader
            test_live_reader.ROBOT = args.robot
            suite = unittest.defaultTestLoader.loadTestsFromModule(test_live_reader)
        else:
            suite = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
        result = suite.run(_TestResult())
        known = ("no Java reader at hand", "this OpenSSL speaks no TLS 1.1 at all, so the case shows little")
        report = {
            "tests": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
            "skipped": [reason if reason in known else "reason withheld" for _, reason in result.skipped]
        }
        if result.errors or result.failures:
            report["problems"] = [_problem(test, kind, outcome)
                                  for outcome, cases in (("error", result.errors), ("failure", result.failures))
                                  for test, kind in cases]
        return (0 if result.wasSuccessful() and result.testsRun and not (args.robot and result.skipped) else 1), report
    if args.command == "build":
        return 0, catalog.build(args.data, args.out, records=args.records, base_url=args.base_url)
    if args.command == "plan":
        from .jobs import plan
        from .files import save
        count = getattr(args, "open_by_account", 0)
        if count < 0:
            raise ValueError("Invalid count")
        job = plan(args, over=count > 25)
        save(args.out, job)
        return 0, {"kind": job["kind"], "items": len(job["items"])}
    if args.command == "withdraw":
        from .register import withdraw
        return 0, withdraw(args.key, args.reason, args.records, args.data)
    if args.command == "approve":
        from .jobs import form
        from .register import approve
        if os.getenv("GITHUB_ACTIONS") == "true" and transport is None and not args.decided_at:
            return 1, {"error": "approve-decision-time-required"}
        return 0, approve(args.number, form(args.body_file), args.records, args.data, args.comment, args.listed,
                          decided_at=args.decided_at,
                          said=args.said.read_text(encoding="utf-8") if args.said else "", as_entered=args.label == "listed as entered")
    if args.command == "accept":
        from .accept import CheckBatchTooOld, accept
        try:
            return 0, accept(args)
        except CheckBatchTooOld:
            return 1, {"error": "check-batch-too-old", "action": "Start a new Check run."}
    if args.command == "read":
        from .process import read
        return 0, read(args.work, args.robot)
    if args.command in ("intake", "check") and transport is None:
        return 1, {"error": "use-plan-fetch-isolated-read-and-accept"}
    if args.command == "check":
        from .axioms import check_isolation
        check_isolation()
    if transport is None:
        from .reading import repository
        if sys.platform != "linux" or os.getenv("GITHUB_ACTIONS") != "true" or not repository():
            return 1, {"error": "hosted-transport-required"}
        try:
            from . import fetch as transport
        except ImportError:
            return 1, {"error": "transport-unavailable"}
    if args.command == "fetch":
        from .evidence import MAX_PLAN, load
        from .process import fetch
        return 0, fetch(load(args.job, MAX_PLAN), args.work, transport)
    if args.command == "check":
        from tempfile import TemporaryDirectory
        from .accept import accept
        from .jobs import check_plan
        from .process import fetch, read
        with TemporaryDirectory() as directory:
            work = Path(directory) / "work"
            fetch(check_plan(args.records, args.data, args.only), work, transport)
            read(work, args.robot)
            args.kind, args.results = "check", work / "out"
            return 0, accept(args)
    row = catalog.intake(args.number, args.address, args.data, transport)
    if args.out:
        catalog.build(args.data, args.out)
    return 0, {
        "number": row["number"], "path": f"submissions/{row['number']}/",
        "outcome": row["latest"]["outcome"],
        "stop": (row["latest"]["stop"] or {}).get("code"),
    }


def main(argv=None, *, transport=None):
    step = "arguments"
    previous = logging.root.manager.disable
    try:
        args = parse(argv)
        step = args.command
        if step in ("plan", "accept"):
            step += "-" + args.kind
        logging.disable(logging.CRITICAL)
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            code, report = run(args, transport)
    except Exception as error:
        code, report = 1, {"error": step + "-failed", "at": place(error)}
        if starts := getattr(error, "reader_starts", None):
            report["reader_starts"] = starts
    finally:
        logging.disable(previous)
    print(json.dumps(report, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
