"""The axiom step can fail in many ways. What the header reader found stays, and each failure is told as what it is."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

from ontology_catalog import axioms, catalog, evidence, history, process, register
from ontology_catalog.stops import STEP_FAULTS
from tests import test_jobs
from tests.practice import LEAF, ORIGIN, ROOT, turtle
from tests.test_evidence import simulated_reader

UNKNOWN = ("The header reader read the main file. The axiom step gave no result that the catalog could use, so nothing "
           "is said here of the file’s statements. The cause is not established.")
MIRROR, OAK = f"{ORIGIN}/mirror", f"{ORIGIN}/oak"


class AxiomStep(test_jobs.Jobs):
    """Only the Java process is stood in for. Everything around it is the program's own."""

    def run(self, result=None):
        # The other tests of this class run in their own module.
        return super().run(result) if self._testMethodName in vars(AxiomStep) else result

    @contextmanager
    def java(self, answers):
        """The real reader, with `answers((folder, documents))` in place of what Java would write."""
        really, asked = subprocess.run, []

        def start(command, **options):
            if command[0] == "javac":
                return subprocess.CompletedProcess(command, 0)
            if command[0] != "java":
                return really(command, **options)
            found = answers(asked[-1])
            return found if isinstance(found, subprocess.CompletedProcess) else subprocess.CompletedProcess(
                command, 0, found if isinstance(found, bytes) else json.dumps(found).encode())

        with patch.object(axioms, "check_isolation"), patch.object(axioms, "_check_jar"), \
                patch.object(subprocess, "run", side_effect=start), axioms.StructuralReader(Path(__file__)) as reader:
            def call(folder, documents):
                asked.append((folder, documents))
                return reader(folder, documents)

            yield call

    def latest(self, n=1):
        return catalog.submissions(self.data)[n]["latest"]

    def test_failure_of_java_keeps_what_was_found_before(self):
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF], version=ROOT + "/1")
        done = lambda code, text=b"": subprocess.CompletedProcess("java", code, text)
        sound = lambda asked: json.dumps(simulated_reader(*asked)).encode()
        for n, answer in enumerate((lambda asked: done(1), lambda asked: done(1, sound(asked)), lambda asked: done(0),
                                    lambda asked: done(0, b"{"),
                                    lambda asked: dict(simulated_reader(*asked), code="axiom-reader")), 1):
            with self.subTest(n=n), self.java(answer) as reader:
                address = f"{ORIGIN}/copy-{n}"
                self.source.routes[address] = self.source.routes[ROOT]
                report = self.submit(n, address, reader=reader)
                latest = catalog.submissions(self.data)[n]["submitted"]
                self.assertEqual((latest["outcome"], latest["stop"]), ("refused", latest["axiom_stop"]))
                self.assertEqual((latest["stop"]["code"], latest["stop"]["cause"]), ("axiom-reader-stop", UNKNOWN))
                self.assertNotIn("axiom_fault", latest)
                self.assertEqual((latest["ontology_iri"], latest["version_iri"]), (ROOT, ROOT + "/1"))
                self.assertEqual([len(doc["sha256"]) for doc in latest["documents"]], [64, 64])
                self.assertNotIn("refused", report)
                with self.assertRaises(ValueError):
                    evidence.validate(dict(latest, axiom_fault="none that the program knows"), address)
        # The file arrived. So the curator can list it, and the next good check is told as one.
        self.source.routes[OAK] = 200, turtle(OAK)
        with self.java(lambda asked: done(1)) as reader:
            self.submit(9, OAK, reader=reader)
        key = self.approve(9, OAK)
        self.assertTrue(key)
        with self.java(lambda asked: done(1)) as reader:
            self.assertEqual(self.submit(None, reader=reader)["catalog_errors"], 1)
        self.assertEqual(self.submit(None)["catalog_errors"], 0)
        row = register.active(self.records, self.data)[key]
        self.assertEqual((row["latest"]["outcome"], row["change"]), ("complete", "read-since-listing"))

    def test_fault_of_the_catalog_is_told_as_its_own(self):
        surplus = lambda asked: dict(simulated_reader(*asked), surplus=1)

        def first(**changes):
            def answers(asked):
                report = simulated_reader(*asked)
                report["documents"][0].update(changes)
                return report
            return answers

        for n, (fault, name, change, answers) in enumerate((
            ("not-isolated", "check_isolation", ValueError("hidden words"), None),
            ("copy-lost", "payload", ValueError("hidden words"), None),
            ("not-started", "subprocess.run", FileNotFoundError("hidden words"), None),
            ("report-refused", None, None, surplus), ("report-too-large", "MAX_REPORT", 10, lambda asked: b"x" * 11),
            # Java could not use the list of files that the catalog alone writes.
            ("input-refused", None, None, lambda asked: dict(simulated_reader(*asked), code="axiom-input")),
            ("report-refused", None, None, first(version_iri=ROOT + "/1?x")),
            ("report-refused", None, None, first(imports=None)),
            # No record can hold half of a sign.
            ("report-refused", None, None, first(undeclared_annotations=1, undeclared_examples=["<urn:x:\ud800>"])),
        ), 1):
            with self.subTest(fault=fault), self.java(answers) as reader:
                def call(folder, documents):
                    if name is None:
                        return reader(folder, documents)
                    target = (subprocess, "run") if "." in name else (axioms, name)
                    with patch.object(*target, change) if name == "MAX_REPORT" else patch.object(
                            *target, side_effect=change):
                        return reader(folder, documents)

                address = f"{ORIGIN}/copy-{n}"
                self.source.routes[address] = self.source.routes[ROOT]
                self.submit(n, address, reader=call)
                latest = catalog.submissions(self.data)[n]["submitted"]
                self.assertEqual((latest["axiom_fault"], latest["ontology_iri"]), (fault, ROOT))
                self.assertEqual((latest["stop"]["where"], latest["stop"]["cause"]), (
                    STEP_FAULTS[fault][0], "The header reader read the main file. " + STEP_FAULTS[fault][1]))
                self.assertEqual(latest["stop"]["remedy"], "This step calls for no change to the file.")
                # A reading names the readers that took part in it.
                took_part = fault not in ("not-isolated", "not-started", "copy-lost")
                self.assertEqual([reader["name"] for reader in latest["readers"]][1:], ["OWL API"] * took_part)
                self.assertNotIn("hidden words", str(latest))
                self.assertEqual(evidence.validate(latest, address), latest)
                for changes in ({"axiom_fault": "unknown"}, {"axiom_fault": None},
                                {"axiom_stop": dict(latest["axiom_stop"], code="axiom-time")}):
                    with self.assertRaises((ValueError, KeyError)):
                        evidence.validate(dict(latest, **changes), address)

    def test_stop_of_an_import_is_never_covered(self):
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF])
        self.source.routes[LEAF] = 404, b""
        self.submit()
        told = self.latest()["stop"]
        self.assertEqual(told["code"], "status-not-200")
        for n, (error, code) in enumerate(((ValueError(), "axiom-reader-stop"), (MemoryError(), "axiom-memory"),
                                           (subprocess.TimeoutExpired("java", 90), "axiom-time")), 2):
            def unable(folder, documents):
                raise error

            with self.subTest(code=code):
                address = f"{ORIGIN}/copy-{n}"
                self.source.routes[address] = self.source.routes[ROOT]
                self.submit(n, address, reader=unable)
                latest = catalog.submissions(self.data)[n]["submitted"]
                self.assertEqual((latest["stop"], latest["previous_stop"]), (told, told))
                self.assertEqual(latest["axiom_stop"]["code"], code)
                self.assertNotIn("read the file", str(latest["axiom_stop"]))
                if code != "axiom-reader-stop":
                    # The import did not arrive, so the axiom reader never had it.
                    self.assertEqual(latest["axiom_stop"]["where"],
                                     "The axiom reader stopped while checking the main file.")
        for n, files in ((1, "1 imported file"), (2, "2 imported files")):
            names = [f"{ORIGIN}/twig-{i}" for i in range(n)]
            self.source.routes |= {name: (200, turtle(name)) for name in names}
            self.source.routes[f"{OAK}-{n}"] = 200, turtle(f"{OAK}-{n}", [*names, LEAF])
            self.submit(9 + n, f"{OAK}-{n}", reader=unable)
            self.assertEqual(catalog.submissions(self.data)[9 + n]["latest"]["axiom_stop"]["where"],
                             f"The axiom reader stopped while checking the main file and {files}.")

    def test_fault_at_the_copy_says_nothing_of_the_submitted_file(self):
        self.source.routes[OAK] = 200, turtle(OAK)
        home = os.environ["HOME"]

        def at_the_copy(change):
            def reader(folder, documents):
                report = simulated_reader(folder, documents)
                if folder.name == "alternate":
                    change(report)
                return report
            return reader

        def private(report):
            report["documents"][0].update(unparsed=1, unparsed_examples=[f"<urn:x:{home}/work/onto.owl>"])
            report["code"] = "axiom-unparsed"

        for n, change in enumerate((dict.clear, private), 1):
            with self.subTest(change=change):
                address = f"{MIRROR}-{n}"
                self.source.routes[address] = self.source.routes[OAK]
                self.submit(n, address, reader=at_the_copy(change))
                row = catalog.submissions(self.data)[n]
                self.assertEqual(row["submitted"]["outcome"], "complete")
                self.assertEqual((row["alternate"]["stop"]["code"], row["alternate"]["axiom_fault"]),
                                 ("axiom-reader-stop", "report-refused"))
                self.assertEqual(row["alternate"]["documents"][0]["ontology_iri"], OAK)
                self.assertNotIn(home + "/work", str(row))

    def test_limit_of_the_reader_has_no_fault_beside_it(self):
        def slow(folder, documents):
            raise subprocess.TimeoutExpired("java", 90)

        self.submit(reader=slow)
        latest = self.latest()
        self.assertEqual(evidence.validate(latest, ROOT), latest)
        with self.assertRaises(ValueError):
            evidence.validate(dict(latest, axiom_fault="not-started"), ROOT)

    def test_examples_are_left_out_all_together_or_not_at_all(self):
        self.submit()
        latest = self.latest()
        row = dict(latest["owl"]["documents"][0], undeclared_annotations=1, undeclared_examples=["<urn:example:oak>"])
        owl = dict(latest["owl"], documents=[row, *latest["owl"]["documents"][1:]])
        for changes in ({"examples_left_out": True}, {"examples_left_out": False}, {"examples_left_out": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                evidence.combine(evidence.reading(latest["documents"], reader=evidence.HEADER), owl | changes)
        found = evidence.combine(evidence.reading(latest["documents"], reader=evidence.HEADER),
                                 evidence.without_examples(owl))
        self.assertEqual(found["owl"]["documents"][0]["undeclared_annotations"], 1)
        self.assertTrue(found["owl"]["examples_left_out"])

    def again(self, n, address, error=None):
        """A repeated check of a submission. The axiom step fails with this error, or ends well."""
        def unable(folder, documents):
            raise error

        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.submit(n, address, reader=unable if error else simulated_reader)
        return catalog.submissions(self.data)[n]

    def test_failed_step_replaces_no_earlier_reading_of_a_submission(self):
        """The attempt is told beside it. No label can take either of them until a check ends otherwise."""
        for n, error in enumerate((axioms.StepFault("not-started"), ValueError()), 1):
            with self.subTest(error=error):
                address = f"{OAK}-{n}"
                self.source.routes[address] = 200, turtle(address, [LEAF])
                self.submit(n, address)
                before = catalog.submissions(self.data)[n]
                # Two in a row leave it in place too, and so does one that finds another file there.
                for body in (turtle(address, [LEAF]), turtle(address, [LEAF], version=address + "/2")):
                    self.source.routes[address] = 200, body
                    row = self.again(n, address, error)
                    self.assertEqual([row[name] for name in ("submitted", "alternate", "listed_address")],
                                     [before[name] for name in ("submitted", "alternate", "listed_address")])
                    self.assertEqual(row["latest"]["axiom_stop"]["code"], "axiom-reader-stop")
                    self.assertFalse(register.can_be_listed(row) or register.can_be_listed(register.at_entered(row)))
                    self.assertNotIn("can now review", self.reply.read_text())
                    for label in ("listed", "listed as entered"):
                        self.assertIsNone(self.approve(n, address, "--label", label))
                        self.assertIn("own program stopped at the latest check", self.reply.read_text())
                    page = (self.site(f"kept-{n}-{len(body)}") / f"submissions/{n}/index.html").read_text()
                    self.assertIn("Earlier reading at the submitted address", page)
                row = self.again(n, address)
                self.assertEqual((row["submitted"]["version_iri"], row["latest"]), (address + "/2", row["submitted"]))
                self.assertTrue(self.approve(n, address))
        # A limit replaces it as before. Where no earlier attempt has a report, there is nothing to keep.
        for i, error in enumerate((ValueError(), ValueError(), None, subprocess.TimeoutExpired("java", 90))):
            self.source.routes[MIRROR] = 200, turtle(MIRROR, version=f"{MIRROR}/{i}")
            row = self.again(9, MIRROR, error)
            self.assertEqual(row["submitted"]["version_iri"], f"{MIRROR}/{i}")
            # A record of the local command keeps one reading alone.
            local = {k: v for k, v in row.items() if k not in ("submitted", "alternate")}
            self.assertTrue(register.can_be_listed(local))
            self.assertEqual(row["latest"], row["submitted"])
            self.assertTrue(register.can_be_listed(row))

    def test_failed_step_at_the_ontology_iri_replaces_no_earlier_reading_there(self):
        self.source.routes[MIRROR] = self.source.routes[OAK] = 200, turtle(OAK)
        self.submit(1, MIRROR)
        before = catalog.submissions(self.data)[1]
        self.assertEqual((before["listed_address"], before["latest"]), (OAK, before["alternate"]))

        def at_the_iri(folder, documents):
            if folder.name == "alternate":
                raise ValueError
            return simulated_reader(folder, documents)

        for _ in range(3):
            with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
                self.submit(1, MIRROR, reader=at_the_iri)
            row = catalog.submissions(self.data)[1]
            self.assertEqual([row[name] for name in ("submitted", "alternate", "listed_address")],
                             [before["submitted"], before["alternate"], OAK])
            self.assertEqual((row["retry_submitted"]["outcome"], row["latest"]["axiom_stop"]["code"]),
                             ("complete", "axiom-reader-stop"))
            # It is no failed check of the address. So the candidate address stays, however often it comes.
            self.assertNotIn("pending_iri_stop_at", row)
            self.assertFalse(register.can_be_listed(row))
        row = self.again(1, MIRROR)
        self.assertEqual((row["latest"], row["listed_address"]), (row["alternate"], OAK))
        self.assertNotIn("retry_submitted", row)
        # Two checks there that bring no file move the address. An axiom step that fails between them does not count.
        self.source.routes[OAK] = 404, b""
        failed_at = self.again(1, MIRROR)["latest"]["checked_at"]
        self.source.routes[OAK] = self.source.routes[MIRROR]
        row = self.again(1, MIRROR, ValueError())
        self.assertEqual((row["pending_iri_stop_at"], row["listed_address"]), (failed_at, OAK))
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.submit(1, MIRROR, reader=at_the_iri)
        row = catalog.submissions(self.data)[1]
        self.assertEqual((row["pending_iri_stop_at"], row["listed_address"]), (failed_at, OAK))
        self.source.routes[OAK] = 404, b""
        row = self.again(1, MIRROR)
        self.assertEqual((row["previous_iri_stop_at"], row["listed_address"]), (failed_at, MIRROR))

    def test_label_does_not_give_up_the_report_of_a_listing_for_a_failed_step(self):
        """Also if an import is away, so that the listed reading is none of all the files."""
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF, f"{ORIGIN}/gone"])
        self.submit()
        key = self.approve()

        def unable(folder, documents):
            raise axioms.StepFault("not-started")

        self.submit(None, reader=unable)
        self.assertIsNone(self.approve())
        self.assertIn("own program stopped at the latest check. The listing keeps its reading.", self.reply.read_text())
        row = register.active(self.records, self.data)[key]
        self.assertEqual([doc["axioms"] for doc in row["listed"]["owl"]["documents"]], [1, 1])
        # A listing that never had a report can take the newer reading.
        self.source.routes[OAK] = 200, turtle(OAK)
        self.submit(2, OAK, reader=unable)
        self.assertTrue(self.approve(2, OAK))
        self.source.routes[OAK] = 200, turtle(OAK, version=OAK + "/2")
        self.submit(None, reader=unable)
        self.assertTrue(self.approve(2, OAK))

    def test_reader_that_cannot_be_prepared_costs_no_fact_of_the_header(self):
        """Without Java nothing is said of the statements, and the run still fails in the eyes of a maintainer."""
        for n, (fault, where, name) in enumerate((("not-isolated", process, "check_isolation"),
                                                  ("not-started", axioms, "_check_jar"),
                                                  ("not-started", subprocess, "run")), 1):
            with self.subTest(fault=fault, name=name):
                address, really = f"{ORIGIN}/copy-{n}", process.read
                self.source.routes[address] = self.source.routes[ROOT]

                def read(work, robot, *, fixture_reader):
                    with patch.object(process, "check_isolation"), patch.object(axioms, "check_isolation"), \
                            patch.object(axioms, "_check_jar"), self.assertRaises(OSError), \
                            patch.object(where, name, side_effect=OSError("hidden")):
                        really(work, Path(__file__))

                with patch.object(process, "read", read):
                    self.submit(n, address)
                row = catalog.submissions(self.data)[n]
                for name in ("submitted", "alternate"):
                    self.assertEqual((row[name]["axiom_fault"], row[name]["ontology_iri"]), (fault, ROOT))

    def test_facts_of_the_header_stay_however_many_they_are(self):
        """What a failed step adds to the record has its room from the beginning."""
        self.source.routes[MIRROR] = self.source.routes[OAK] = 200, turtle(OAK)

        def unable(folder, documents):
            raise axioms.StepFault("copy-lost")

        self.prepare(1, MIRROR, reader=unable)
        size = (self.out.parent / "0/headers.json").stat().st_size + process.RESERVE
        for room, outcome in ((0, "refused"), (-1, "error")):
            with self.subTest(room=room), patch.object(evidence, "MAX_RESULT", size + room):
                self.submit(1 - room, MIRROR[:-1] + "xr"[room], reader=unable)
                self.assertEqual(self.latest(1 - room)["outcome"], outcome)

    def test_history_keeps_the_failed_step_beside_the_stop_of_an_import(self):
        """A line is never rewritten. So it has to tell both, and whose fault the failure was."""
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF])
        self.submit()
        key = self.approve()

        def own(folder, documents):
            raise axioms.StepFault("not-started")

        self.submit(None, reader=own)
        self.source.routes[LEAF] = 404, b""
        for error in (subprocess.TimeoutExpired("java", 90), ValueError()):
            def unable(folder, documents):
                raise error

            self.submit(None, reader=unable)
        self.submit(None)
        rows = register.active(self.records, self.data)[key]["history"]
        self.assertEqual([(row["code"], row.get("axiom_code"), row.get("axiom_fault")) for row in rows], [
            (None, None, None), ("axiom-reader-stop", "axiom-reader-stop", "not-started"),
            ("status-not-200", "axiom-time", None), ("status-not-200", "axiom-reader-stop", None),
            ("status-not-200", None, None)])
        own = "The header reader read the main file. The catalog could not start the reader."
        self.assertEqual((rows[1]["reason"], rows[1]["axiom_reason"]), (own, own))
        self.assertIn("HTTP 404", rows[2]["reason"])
        self.assertEqual([row.get("axiom_reason") for row in rows[2:]],
                         ["The axiom reader reached its time limit.", UNKNOWN, None])
        # Nobody can write such a line by hand.
        stored = history._stored(self.data / "history" / f"{key}.jsonl")
        for changes in ({"axiom_code": None}, {"axiom_fault": "Not a word"}, {"outcome": "incomplete"}, {}):
            line = {k: v for k, v in (stored[1] | changes).items() if k != "event_sha256"}
            if not changes:
                del line["axiom_code"]
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                history._verify(dict(line, event_sha256=evidence.digest(line)), stored[:1])

    def test_failed_step_is_no_other_reading_of_the_same_bytes(self):
        """A newer reader that gave no report has not read anything otherwise."""
        with patch.dict(evidence.READER, reader_version=evidence.READER["reader_version"] - 1):
            self.submit()
            key = self.approve()

        def unable(folder, documents):
            raise ValueError

        self.submit(None, reader=unable)
        self.assertEqual(history.read_otherwise(register.active(self.records, self.data)[key]), "")

        def more(folder, documents):
            report = simulated_reader(folder, documents)
            report["documents"][0]["axioms"] += 1
            report["closure_axioms"] += 1
            return report

        self.submit(None, reader=more)
        self.assertEqual(history.read_otherwise(register.active(self.records, self.data)[key]), "changed")

    def test_examples_of_either_reading_go_before_the_counts_of_the_other(self):
        """The larger report can have no examples at all."""
        names = [f"{ORIGIN}/{'part-' * 12}{i:02}" for i in range(36)]
        self.source.routes |= {name: (200, turtle(name, names[i + 1:])) for i, name in enumerate(names)}
        self.source.routes.update({MIRROR: (200, turtle(OAK, names)), OAK: (200, turtle(OAK))})
        with self.java(self.wordy(500, only="alternate")) as reader:
            self.prepare(1, MIRROR, reader=reader)
            size = (self.out / "result-0.json").stat().st_size
            with patch.object(evidence, "MAX_RESULT", size - 1000):
                self.submit(1, MIRROR, reader=reader)
        row = catalog.submissions(self.data)[1]
        first, second = (len(evidence.packed(row[name]["owl"])) for name in ("submitted", "alternate"))
        self.assertGreater(first, second + 30000)
        self.assertEqual(row["submitted"]["outcome"], "complete")
        self.assertNotIn("examples_left_out", row["submitted"]["owl"])
        self.assertEqual((row["alternate"]["owl"]["examples_left_out"], row["alternate"]["owl"]["code"]),
                         (True, "axiom-unparsed"))

    def wordy(self, length, masked=False, only=None):
        def answers(asked):
            folder, documents = asked
            report = simulated_reader(folder, documents)
            if only is None or folder.name == only:
                lines = [f"{i:02} " + "x" * length for i in range(20)]
                for row in report["documents"]:
                    row.update(unparsed=3000, unparsed_examples=list(lines))
                    if length == 500:
                        # Java can give three lists of a file, and then it says more than a record can hold.
                        row.update(guessed=3000, guessed_examples=list(lines),
                                   undeclared_annotations=3000, undeclared_examples=list(lines))
                if masked:
                    report["documents"][0]["unparsed_examples"][0] = "<urn:contact:oak@example.org>"
                report["code"] = "axiom-unparsed"
            return report
        return answers

    def test_report_that_is_too_large_loses_only_its_examples(self):
        names = [f"{ORIGIN}/part-{i}" for i in range(99)]
        self.source.routes |= {name: (200, turtle(name)) for name in names}
        for n, (length, kept) in enumerate(((400, True), (500, False)), 1):
            address = f"{ORIGIN}/oak-{n}"
            self.source.routes[address] = 200, turtle(address, names)
            with self.subTest(length=length), self.java(self.wordy(length, masked=True)) as reader:
                self.submit(n, address, reader=reader)
                row = catalog.submissions(self.data)[n]["submitted"]
                self.assertEqual((row["outcome"], row["stop"]["code"]), ("incomplete", "axiom-unparsed"))
                self.assertEqual({doc["unparsed"] for doc in row["owl"]["documents"]}, {3000})
                self.assertEqual(any(doc["unparsed_examples"] for doc in row["owl"]["documents"]), kept)
                self.assertEqual(row["owl"].get("examples_left_out", False), not kept)
                # A value that was withheld counts only if its example is there.
                self.assertEqual(row.get("withheld_values", 0), int(kept))
                self.assertLess((self.out / "result-0.json").stat().st_size, evidence.MAX_RESULT)

    def test_of_two_readings_the_larger_is_shortened_first(self):
        self.source.routes[MIRROR] = self.source.routes[OAK] = 200, turtle(OAK)
        with patch.object(evidence, "MAX_RESULT", 14000), self.java(self.wordy(499, only="alternate")) as reader:
            def small(folder, documents):
                report = reader(folder, documents)
                if folder.name != "alternate":
                    report["documents"][0].update(unparsed=1, unparsed_examples=["<urn:example:oak>"])
                    report["code"] = "axiom-unparsed"
                return report

            self.submit(1, MIRROR, reader=small)
        row = catalog.submissions(self.data)[1]
        self.assertEqual(row["submitted"]["owl"]["documents"][0]["unparsed_examples"], ["<urn:example:oak>"])
        self.assertTrue(row["alternate"]["owl"]["examples_left_out"])

    def test_report_that_is_too_large_without_examples_costs_only_itself(self):
        # Each file imports all later ones. So the report repeats many names.
        names = [f"{ORIGIN}/{'part-' * 12}{i:02}" for i in range(30)]
        self.source.routes[ROOT] = 200, turtle(ROOT, names)
        self.source.routes |= {name: (200, turtle(name, names[i + 1:])) for i, name in enumerate(names)}
        self.prepare()
        size = (self.out.parent / "0/headers.json").stat().st_size
        with patch.object(evidence, "MAX_RESULT", size + process.RESERVE):
            self.submit()
        latest = self.latest()
        self.assertEqual((latest["stop"]["code"], latest["axiom_fault"]), ("axiom-reader-stop", "record-too-large"))
        self.assertEqual((len(latest["documents"]), latest["ontology_iri"]), (31, ROOT))
        self.assertNotIn("owl", latest)
