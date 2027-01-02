"""A curator can list any file that arrived. What a check finds in it is shown, and it never decides."""

from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import accept, evidence, process, reading, register
from ontology_catalog.evidence import load
from ontology_catalog.reading import inspect
from tests import practice, test_earlier_address, test_jobs
from tests.practice import LEAF, ORIGIN, ROOT, Practice, turtle

BROKEN = b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description>'
NAMELESS = b"@prefix owl: <http://www.w3.org/2002/07/owl#> .\n<#Oak> a owl:Class .\n"
PAGE = b"<!DOCTYPE html><html><body>Welcome</body></html>"
OTHER = ORIGIN + "/other"


class Files(TestCase):
    def test_only_a_file_that_arrived_can_be_listed(self):
        for answer, arrived in (
            ((404, b""), False), ((200, PAGE), False), ((200, b" \n"), False),
            ((200, BROKEN), True), ((200, b'{"@context": {}}'), True), ((200, b"Ontology(<urn:test:trees>)"), True),
            ((200, turtle(ROOT, [ORIGIN + "/gone"])), True), ((200, turtle(ROOT)), True),
        ):
            source = Practice()
            source.routes[ROOT] = answer
            with self.subTest(answer=answer):
                self.assertEqual(evidence.has_file(inspect(ROOT, source)), arrived)
        self.assertFalse(evidence.has_file(evidence.fault()))


class Courses(TestCase):
    setUp, command, prepare, submit, approve, site = (getattr(test_jobs.Jobs, name) for name in (
        "setUp", "command", "prepare", "submit", "approve", "site"))

    def row(self, key):
        return register.active(self.records, self.data)[key]

    def told(self, key):
        """What the listing says of a change, whether it has a successful reading, and which check shows the change."""
        row = self.row(key)
        times = {row[name]["checked_at"]: name for name in ("last_successful", "latest") if row[name]}
        return row["change"], row["last_successful"] is not None, times.get(row["compared_at"], "earlier")

    def on(self, day, act, *args):
        """Do one act as on another day, so that no two checks share their second."""
        with ExitStack() as stack:
            for module in (accept, process, reading, register, practice):
                stack.enter_context(patch.object(module, "utc_now", return_value=f"2099-01-{day:02}T05:17:00Z"))
            return act(*args)

    def test_a_missing_import_is_listed_and_its_arrival_is_told(self):
        self.source.routes = {ROOT: (200, turtle(ROOT, [LEAF]))}
        self.submit()
        key = self.approve()
        self.assertIn("The listing shows what the readers found", self.reply.read_text())
        self.assertEqual(self.row(key)["listed"]["stop"]["code"], "status-not-200")
        self.assertEqual(self.told(key), ("main-unchanged", False, "latest"))
        self.submit(None)
        self.assertEqual(self.told(key), ("main-unchanged", False, "latest"))
        self.source.routes[LEAF] = 200, turtle(LEAF)
        self.submit(None)
        row = self.row(key)
        self.assertEqual((row["change"], row["last_successful"]), ("read-since-listing", row["latest"]))
        self.assertEqual(self.approve(), key)
        row = self.row(key)
        self.assertEqual((row["change"], row["listed"]), ("unchanged", row["last_successful"]))

    def test_a_file_that_does_not_parse_is_listed_by_its_address_until_it_gives_a_name(self):
        self.source.routes = {ROOT: (200, BROKEN)}
        self.submit()
        key = self.approve()
        reference = load(self.records / "ontologies" / f"{key}.json")
        self.assertEqual((reference["ontology_iri"], reference["address"], reference["name"]), (None, ROOT, "grove"))
        self.assertEqual(self.told(key), ("main-unchanged", False, "latest"))
        self.source.routes[ROOT] = 200, turtle(OTHER)
        self.submit(None)
        row = self.row(key)
        self.assertEqual((row["change"], row["last_successful"]), ("root", row["latest"]))
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit(None)
        self.assertEqual(self.row(key)["change"], "identity")
        self.assertEqual(self.row(key)["last_successful"]["ontology_iri"], OTHER)
        self.assertIsNone(self.approve())
        self.assertIn("identifier changed", self.reply.read_text())
        self.source.routes[ROOT] = 200, turtle(OTHER)
        self.submit(None)
        self.assertEqual(self.approve(), key)
        self.assertEqual(load(self.records / "ontologies" / f"{key}.json")["ontology_iri"], OTHER)
        self.source.routes[ROOT] = 200, BROKEN
        self.submit(None)
        self.assertIsNone(self.approve())
        self.assertIn("could not read the header", self.reply.read_text())

    def test_a_name_read_later_cannot_be_one_that_another_listing_holds(self):
        self.source.routes = {ROOT: (200, BROKEN), LEAF: (200, turtle(LEAF))}
        self.submit()
        first = self.approve()
        self.submit(2, LEAF)
        second = self.approve(2, LEAF)
        self.source.routes[ROOT] = 200, turtle(LEAF + "#")
        self.submit(None)
        self.assertIsNone(self.approve())
        known = register.active(self.records, self.data)
        notice = register.identity_notice(self.records, known, known[first])
        self.assertIn(f"now states the ontology IRI of the listing at #2 ({second})", notice)
        self.assertEqual(self.reply.read_text().strip(), f"{notice} No listing changed.")
        self.assertIsNone(known[first]["listed"]["ontology_iri"])
        self.assertEqual(register.identity_notice(self.records, known, known[second]), "")
        register.withdraw(second, "retired", self.records, self.data)
        self.assertIsNone(self.approve())
        self.assertIn("The key of that listing stays reserved", self.reply.read_text())

    def test_a_listing_that_changes_its_name_can_make_room_for_another(self):
        self.source.routes = {ROOT: (200, turtle(ROOT)), LEAF: (200, turtle(LEAF))}
        self.submit()
        self.submit(2, LEAF)
        first, second = self.approve(), self.approve(2, LEAF)
        for name, words in ((LEAF, f"now states the ontology IRI of the listing at #2 ({second})"),
                            (OTHER, "The ontology identifier changed.")):
            self.source.routes[ROOT] = 200, turtle(name)
            self.submit(None, only=first)
            self.assertIsNone(self.approve())
            self.assertIn(words, self.reply.read_text())
            self.assertEqual(self.row(first)["change"], "identity")
        # Only a withdrawal for this very reason frees the address, and only for a file with another name.
        before = {path: path.read_bytes() for tree in (self.data, self.records) for path in tree.rglob("*.json")}
        register.withdraw(first, "publisher-request", self.records, self.data)
        self.submit(3)
        self.assertIn("The earlier listing was withdrawn", self.reply.read_text())
        for path, content in before.items():
            path.write_bytes(content)
        register.withdraw(first, "identity", self.records, self.data)
        self.submit(3)
        third = self.approve(3)
        self.assertEqual(self.row(third)["listed"]["ontology_iri"], OTHER)
        self.source.routes[ROOT] = 200, turtle(ROOT)
        register.withdraw(third, "identity", self.records, self.data)
        self.submit(4)
        self.assertIsNone(self.approve(4))
        self.assertIn(f"The ontology IRI is that of the listing at #1 ({first}, withdrawn)", self.reply.read_text())

    def test_a_name_read_later_already_belongs_to_the_listing(self):
        self.source.routes = {ROOT: (200, BROKEN)}
        self.submit()
        key = self.approve()
        self.source.routes = {address: (200, turtle(OTHER)) for address in (ROOT, LEAF)}
        self.submit(None)
        self.submit(2, LEAF)
        self.assertIsNone(self.approve(2, LEAF))
        self.assertIn("Review the existing listing at #1", self.reply.read_text())
        self.assertEqual(self.approve(), key)

    def test_a_new_main_file_is_told_and_can_be_chosen_while_its_import_is_missing(self):
        self.source.routes = {ROOT: (200, turtle(ROOT))}
        self.submit()
        key = self.approve()
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF])
        self.on(1, self.submit, None)
        self.assertEqual(self.told(key), ("root", True, "latest"))
        del self.source.routes[ROOT]
        self.on(2, self.submit, None)
        self.assertEqual(self.told(key), ("root", True, "earlier"))
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF])
        self.on(3, self.submit, None)
        self.assertEqual(self.on(3, self.approve), key)
        row = self.row(key)
        self.assertLess(row["last_successful"]["checked_at"], row["listed"]["checked_at"])
        self.assertEqual(self.told(key), ("main-unchanged", True, "latest"))
        self.source.routes[ROOT] = 200, PAGE
        self.on(4, self.submit, None)
        self.assertEqual(self.told(key), ("main-unchanged", True, "earlier"))
        self.source.routes = {ROOT: (200, turtle(ROOT, [LEAF])), LEAF: (200, turtle(LEAF))}
        self.on(5, self.submit, None)
        self.assertEqual(self.told(key), ("read-since-listing", True, "latest"))

    def test_a_file_that_states_its_first_name_keeps_its_listing(self):
        for n, imports in ((1, []), (2, [ORIGIN + "/gone"])):
            address = f"{ORIGIN}/{n}"
            with self.subTest(imports=imports):
                self.source.routes = {address: (200, NAMELESS)}
                self.submit(n, address)
                key = self.approve(n, address)
                self.source.routes[address] = 200, turtle(address + "#", imports)
                self.submit(None, only=key)
                self.assertEqual(self.told(key), ("identity", True, "latest"))
                self.assertEqual(self.approve(n, address), key)
                row = self.row(key)
                self.assertEqual(row["listed"]["ontology_iri"], address + "#")
                self.assertEqual(row["last_successful"], None if imports else row["latest"])
                self.assertEqual(row["change"], "main-unchanged" if imports else "unchanged")
                self.source.routes[address] = 200, NAMELESS
                self.submit(None, only=key)
                self.assertEqual(self.row(key)["change"], "identity-missing")
                self.assertIsNone(self.approve(n, address))

    def test_a_first_name_can_be_chosen_while_an_import_is_away(self):
        self.source.routes = {ROOT: (200, NAMELESS), LEAF: (200, turtle(LEAF))}
        self.submit()
        key = self.approve()
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF])
        self.submit(None)
        leaf = self.source.routes.pop(LEAF)
        self.submit(None)
        self.assertEqual([event["read"] for event in self.row(key)["history"]], [True, True, False])
        self.assertEqual(self.approve(), key)
        row = self.row(key)
        self.assertEqual((row["listed"]["ontology_iri"], row["last_successful"]), (ROOT, None))
        self.source.routes[LEAF] = leaf
        self.submit(None)
        self.assertEqual(self.told(key), ("read-since-listing", True, "latest"))

    def test_a_new_version_can_be_chosen_after_its_import_went_away(self):
        self.submit()
        key = self.approve()
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF], version=ROOT + "/v2")
        self.submit(None)
        whole = self.row(key)["latest"]
        del self.source.routes[LEAF]
        self.submit(None)
        self.assertEqual(self.approve(), key)
        row = self.row(key)
        self.assertEqual(row["listed"]["version_iri"], ROOT + "/v2")
        self.assertEqual((row["listed"], row["last_successful"]), (row["latest"], whole))

    def test_an_outage_does_not_replace_a_fuller_reading(self):
        self.submit()
        key = self.approve()
        listed = self.row(key)["listed"]
        del self.source.routes[LEAF]
        self.submit(None)
        self.assertIsNone(self.approve())
        self.assertIn("read less of the same main file", self.reply.read_text())
        self.assertEqual(self.row(key)["listed"], listed)

    def test_an_import_that_was_read_both_times_can_change(self):
        gone = ORIGIN + "/gone"
        self.source.routes = {ROOT: (200, turtle(ROOT, [LEAF, gone])), LEAF: (200, turtle(LEAF))}
        self.submit()
        key = self.approve()
        self.source.routes.update({LEAF: (200, turtle(LEAF, version=LEAF + "/v2")), gone: (200, turtle(gone))})
        self.submit(None)
        self.assertEqual(self.row(key)["change"], "imports")

    def test_a_run_stops_before_it_records_what_the_next_one_would_refuse(self):
        """No rule of this program is known to fail so. These stand for one that does."""
        self.source.routes = {ROOT: (200, BROKEN), LEAF: (200, turtle(LEAF))}
        self.submit()
        key = self.approve()
        self.submit(2, LEAF)
        self.approve(2, LEAF)
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit(None)
        before = {path: path.read_bytes() for tree in (self.data, self.records) for path in tree.rglob("*") if path.is_file()}
        with patch.object(register, "identity_notice", return_value=""), self.assertRaises(ValueError):
            self.approve()
        for path, content in before.items():
            path.write_bytes(content)
        self.assertEqual(self.row(key)["change"], "root")
        with patch.object(register, "successful", return_value=False), self.assertRaises(ValueError):
            self.on(2, self.submit, None)

    def test_what_did_not_arrive_is_not_listed(self):
        for n, answer in enumerate(((404, b""), (200, PAGE), (200, b"")), 1):
            address = f"{ORIGIN}/{n}"
            self.source.routes[address] = answer
            self.submit(n, address)
            self.assertIsNone(self.approve(n, address))
            self.assertIn("received no complete ontology file. Nothing is listed yet.", self.reply.read_text())
        with patch.object(process, "_readings", side_effect=RuntimeError):
            self.submit(4, ROOT)
        self.assertIsNone(self.approve(4, ROOT))
        self.assertIn("own program stopped at the latest check", self.reply.read_text())
        self.assertEqual(register.active(self.records, self.data), {})

    def test_a_missing_or_an_invented_successful_reading_is_refused(self):
        self.source.routes[OTHER] = 200, turtle(OTHER, [ORIGIN + "/gone"])
        self.submit()
        self.submit(2, OTHER)
        whole, part = (self.data / "readings" / key for key in (self.approve(), self.approve(2, OTHER)))
        for path, other in ((whole / "last-successful.json", None), (part / "last-successful.json", part / "latest.json")):
            before = path.read_bytes() if path.exists() else None
            path.write_bytes(other.read_bytes()) if other else path.unlink()
            with self.subTest(path=path.parent.name), self.assertRaises(ValueError):
                register.active(self.records, self.data)
            path.write_bytes(before) if before else path.unlink()
        self.assertEqual(len(register.active(self.records, self.data)), 2)


class EarlierEntries(TestCase):
    setUp, command, prepare, submit, site, approve, entries = (
        getattr(test_earlier_address.EarlierAddress, name) for name in (
            "setUp", "command", "prepare", "submit", "site", "approve", "entries"))

    def test_a_name_read_later_cannot_be_that_of_an_earlier_entry(self):
        earlier, = self.entries(("trees", OTHER, LEAF, None))
        self.source.routes = {ROOT: (200, BROKEN)}
        self.submit()
        key = self.approve()
        self.assertNotEqual(key, earlier)
        self.source.routes[ROOT] = 200, turtle(OTHER)
        self.submit(None)
        self.assertIsNone(self.approve(said=""))
        self.assertIn(f"‘trees’, whose key is {earlier}", self.reply.read_text())
        self.assertIsNone(register.active(self.records, self.data)[key]["listed"]["ontology_iri"])
        # The notice names a way to that key, and it leads there.
        register.withdraw(key, "identity", self.records, self.data)
        self.submit(2)
        self.assertIsNone(self.approve(2, said=""))
        self.assertEqual(self.approve(2), earlier)
        self.assertEqual(len(register.active(self.records, self.data)), 2)
        self.submit(3, ROOT)
        self.assertIn("already listed", self.reply.read_text())
