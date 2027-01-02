"""One start of javac that is held up costs no listing its check, and the log says how each start went."""

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ontology_catalog import axioms, catalog, process
from ontology_catalog.__main__ import main
from tests import test_jobs
from tests.practice import ROOT
from tests.test_evidence import simulated_reader

# It notes each call in its own folder, and its first starts only wait.
JAVAC = """#!/bin/sh
here=$(dirname "$0")
echo "$@" >> "$here/asked"
[ $(wc -l < "$here/asked") -gt HELD ] || exec sleep 30
exit CODE
"""


class ReaderStart(test_jobs.Jobs):
    def run(self, result=None):
        # The other tests of this class run in their own module.
        return super().run(result) if self._testMethodName in vars(ReaderStart) else result

    def setUp(self):
        super().setUp()
        self.place = self.folder / "java"
        self.place.mkdir()
        self.enterContext(patch.dict(os.environ, PATH=f"{self.place}:{os.environ['PATH']}"))
        for module, name in ((axioms, "check_isolation"), (process, "check_isolation"), (axioms, "_check_jar")):
            self.enterContext(patch.object(module, name))

    def hold(self, starts, limits=(.4, .4, 20), code=0):
        javac = self.place / "javac"
        javac.write_text(JAVAC.replace("HELD", str(starts)).replace("CODE", str(code)))
        javac.chmod(0o700)
        self.enterContext(patch.object(axioms, "START_SECONDS", limits))

    def asked(self):
        return (self.place / "asked").read_text().splitlines()

    def read(self):
        """Check one submission, with the step that reads the axioms run by its own command line. Give its word for the log."""
        really, told = process.read, []

        def read(work, robot, *, fixture_reader):
            sound = lambda reader, folder, documents: simulated_reader(folder, documents)
            with redirect_stdout(StringIO()) as log, patch.object(process, "read", really), \
                    patch.object(axioms.StructuralReader, "__call__", sound):
                told.append(main(["read", "--work", str(work), "--robot", __file__]))
            told.append(json.loads(log.getvalue()))

        with patch.object(process, "read", read):
            self.submit()
        return *told, catalog.submissions(self.data)[1]["latest"]

    def test_start_that_is_held_up_is_given_up_for_another(self):
        self.hold(2)
        with axioms.StructuralReader(Path("reader.jar")) as reader:
            self.assertEqual(len(self.asked()), 3)
        self.assertEqual([start.keys() for start in reader.starts], [{"seconds", "processor_seconds"}] * 3)
        # A start that only waits shows it: time went by, and no processor was used.
        for start in reader.starts[:2]:
            self.assertGreaterEqual(start["seconds"], .4)
            self.assertLess(start["processor_seconds"], .3)

    def test_sound_start_is_made_once_and_spares_the_processor(self):
        self.hold(0)
        with axioms.StructuralReader(Path("reader.jar")) as reader:
            pass
        command, = self.asked()
        self.assertEqual(len(reader.starts), 1)
        for option in ("-J-XX:TieredStopAtLevel=1", "-J-XX:+UseSerialGC", "-J-XX:-UsePerfData", "-encoding UTF-8"):
            self.assertIn(option, command)

    def test_fault_of_the_source_is_not_tried_again(self):
        self.hold(0, code=1)
        with self.assertRaises(subprocess.CalledProcessError), axioms.StructuralReader(Path("reader.jar")):
            self.fail()
        self.assertEqual(len(self.asked()), 1)

    def test_run_goes_on_after_a_held_up_start_and_says_so_in_its_log(self):
        self.hold(1)
        code, told, latest = self.read()
        self.assertEqual((code, told["checked"], len(told["reader_starts"])), (0, 1, 2))
        self.assertEqual((latest["outcome"], latest["ontology_iri"]), ("complete", ROOT))

    def test_three_held_up_starts_cost_no_fact_of_the_header(self):
        self.hold(3, (.2, .2, .2))
        code, told, latest = self.read()
        self.assertEqual((code, told["error"], len(told["reader_starts"])), (1, "read-failed", 3))
        self.assertIn("TimeoutExpired", told["at"])
        self.assertEqual((latest["axiom_fault"], latest["ontology_iri"]), ("not-started", ROOT))

    def test_limits_grow_and_leave_the_step_its_time(self):
        self.assertEqual(list(axioms.START_SECONDS), sorted(set(axioms.START_SECONDS)))
        # A submission has two files at most.
        needed = sum(axioms.START_SECONDS) + 2 * axioms.READER["timeout_seconds"]
        text = (catalog.ROOT / ".github/workflows/intake.yml").read_text().split("python -m ontology_catalog read")[0]
        self.assertLess(needed, 60 * int(text.rsplit("timeout-minutes: ", 1)[1].split()[0]))
