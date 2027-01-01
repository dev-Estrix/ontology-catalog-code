"""What the records say of the versions of one ontology, and of what its own IRI returned."""

from copy import deepcopy
from functools import partial
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import register, versions
from ontology_catalog.reading import utc_now
from tests.practice import LEAF, ORIGIN, turtle
from tests.test_as_entered import CHOICE, NAME, NEW, OLD, UNREAD, Forest, version
from tests.test_jobs import Patient
from tests.test_live_reader import Discreet

PARK = ORIGIN + "/park.ttl"
NAMELESS = b"@prefix owl: <http://www.w3.org/2002/07/owl#> . <> a owl:Ontology . <#Oak> a owl:Class ."


class Versions(Forest, TestCase):
    def told(self, key):
        rows = register.active(self.records, self.data)
        book = versions.Book(rows, register.submissions(self.data))
        return book.seen(rows[key]), book.returned(rows[key])

    def alone(self, *routes):
        """List the ontology at its own IRI."""
        self.source.routes = {NAME: (200, version(OLD, "Oak")), **dict(routes)}
        self.submit(1, NAME)
        return self.approve(1, NAME)

    def test_both_versions_are_told_with_the_places_where_they_were_found(self):
        key = self.listed()
        self.on(2, self.approve, 2, NEW, *CHOICE)
        self.on(3, self.submit, None)
        files, iri = self.told(key)
        self.assertEqual([(file["version_iri"], file["listed"], file["unreviewed"]) for file in files],
                         [(NEW, True, False), (OLD, False, False)])
        self.assertEqual([(spot["address"], spot["how"], spot["by"], spot["first_seen"], spot["last_seen"])
                          for spot in files[0]["places"]],
                         [(NEW, "listing", [key], "2099-01-01T05:17:00Z", "2099-01-03T05:17:00Z"),
                          (NEW, "submission", [2], "2099-01-01T05:17:00Z", "2099-01-01T05:17:00Z")])
        self.assertEqual({(spot["address"], spot["how"]) for spot in files[1]["places"]},
                         {(NAME, "listing"), (NAME, "submission")})
        # The listing stands elsewhere, and the submission that moved it asked the ontology IRI.
        self.assertEqual((iri["address"], iri["checked_at"], iri["received"], iri["version_iri"], iri["code"]),
                         (NAME, "2099-01-01T05:17:00Z", True, OLD, None))

    def test_an_import_of_another_listing_shows_a_version_from_its_first_day_on(self):
        key = self.alone((NEW, (200, version(NEW, "Oak", "Elm"))), (PARK, (200, turtle(PARK, [NEW]))))
        self.on(1, self.submit, 2, PARK)
        other = self.on(1, self.approve, 2, PARK)
        for day in (2, 3):
            self.on(day, self.submit, None)
        # The curator takes the newest reading. What the older lines of that history saw still counts.
        self.on(4, self.approve, 2, PARK)
        files, iri = self.told(key)
        files = {(file["ontology_iri"], file["version_iri"]): file for file in files}
        self.assertEqual({pair: file["listed"] for pair, file in files.items()}, {(NAME, NEW): False, (NAME, OLD): True})
        spot = next(spot for spot in files[NAME, NEW]["places"] if spot["how"] == "import")
        self.assertEqual((spot["address"], spot["by"], spot["first_seen"], spot["last_seen"]),
                         (NEW, [other], "2099-01-01T05:17:00Z", "2099-01-03T05:17:00Z"))
        self.assertEqual((iri["address"], iri["version_iri"]), (NAME, OLD))
        # The importer has a name of its own, and the file that it imports is no version of it.
        self.assertEqual([file["version_iri"] for file in self.told(other)[0]], [None])

    def test_one_version_iri_can_stand_for_two_files(self):
        key = self.alone()
        self.source.routes[NAME] = 200, version(OLD, "Oak", "Ash")
        self.on(1, self.submit, None)
        files, _ = self.told(key)
        self.assertEqual([file["version_iri"] for file in files], [OLD, OLD])
        self.assertEqual(len({file["sha256"] for file in files}), 2)
        self.assertEqual([file["listed"] for file in files], [False, True])

    def test_a_file_that_nobody_reviewed_is_marked(self):
        """Anybody can write the name of any ontology into a file and submit it."""
        key = self.alone()
        self.source.routes[LEAF] = 200, version(ORIGIN + "/forest/9999", "Fake")
        self.on(1, self.submit, 2, LEAF)
        marked = {file["version_iri"]: file["unreviewed"] for file in self.told(key)[0]}
        self.assertEqual(marked, {ORIGIN + "/forest/9999": True, OLD: False})
        # The ontology IRI is its publisher's. What it returns needs no curator.
        self.source.routes[NAME] = 200, version(NEW, "Oak", "Elm")
        self.source.routes[LEAF + "2"] = 200, version(ORIGIN + "/forest/2", "Fir")
        self.on(2, self.submit, 3, LEAF + "2")
        marked = {file["version_iri"]: file["unreviewed"] for file in self.told(key)[0]}
        self.assertEqual((marked[NEW], marked[ORIGIN + "/forest/2"]), (False, True))

    def test_an_iri_that_returned_no_file_is_told_as_that(self):
        self.source.routes = {NEW: (200, version(NEW, "Oak"))}
        self.submit(1, NEW)
        files, iri = self.told(self.approve(1, NEW))
        self.assertEqual([file["version_iri"] for file in files], [NEW])
        self.assertEqual((iri["address"], iri["received"], iri["version_iri"], iri["status"], iri["code"]),
                         (NAME, False, None, 404, "status-not-200"))

    def test_a_check_that_asked_nobody_is_no_answer_of_the_iri(self):
        key = self.alone()
        with patch.object(type(self.source), "fetch", side_effect=OSError("the program's own fault")):
            self.on(1, self.submit, None)
        self.assertEqual(self.row(key)["latest"]["outcome"], "error")
        _, iri = self.told(key)
        self.assertEqual((iri["received"], iri["version_iri"]), (True, OLD))
        self.assertLess(iri["checked_at"], "2099")

    def test_a_query_that_was_left_out_is_told_and_is_no_answer_of_the_iri(self):
        """The record shows an address without its query, and another file can stand at the address with it."""
        self.source = Discreet()
        key = self.alone((PARK, (200, turtle(PARK, [NAME + "?v=2"]))))
        self.source.routes[NAME + "?v=2"] = 200, version(NEW, "Oak", "Elm")
        self.on(1, self.submit, 2, PARK)
        files, iri = self.told(key)
        cut = {(file["version_iri"], spot["address"], spot["how"]): spot["query_omitted"]
               for file in files for spot in file["places"]}
        self.assertEqual((cut[NEW, NAME, "submitted-import"], cut[OLD, NAME, "listing"]), (True, False))
        self.assertEqual(iri["version_iri"], OLD)

    def test_a_relative_name_is_another_name_at_another_address(self):
        """The same bytes stand at two addresses, and each gives the pair its own two IRIs."""
        body = b"@prefix owl: <http://www.w3.org/2002/07/owl#> . <> a owl:Ontology ; owl:versionIRI <#one> . <#Oak> a owl:Class ."
        self.source.routes = {NAME: (200, body), LEAF: (200, body)}
        self.submit(1, NAME)
        self.submit(2, LEAF)
        for n, address in ((1, NAME), (2, LEAF)):
            self.assertEqual([(file["ontology_iri"], file["version_iri"], file["listed"])
                              for file in self.told(self.approve(n, address))[0]], [(address, address + "#one", True)])

    def test_the_same_bytes_from_two_final_addresses_keep_their_own_days(self):
        """The file names itself by the address where it stands, and each line of a history keeps that name."""
        first, second, third = (ORIGIN + "/" + name for name in "abc")
        self.source = Patient()
        self.source.routes = {PARK: (200, turtle(PARK, [LEAF])), **dict.fromkeys((first, second, third), (200, NAMELESS))}
        self.source.routes[LEAF] = 302, first
        self.submit(1, PARK)
        self.approve(1, PARK)
        self.submit(2, first)
        self.submit(3, second)
        names = {address: self.approve(n, address) for n, address in ((2, first), (3, second))}
        for day, final in ((1, first), (2, second), (3, third), (4, second)):
            self.source.routes[LEAF] = 302, final
            self.on(day, self.submit, None)
        days = {}
        for address, key in names.items():
            (file,), _ = self.told(key)
            self.assertEqual(file["ontology_iri"], address)
            days[address] = [(spot["address"], spot["first_seen"][:10], spot["last_seen"][:10])
                             for spot in file["places"] if spot["how"] == "import"]
        self.assertEqual(days, {first: [(LEAF, utc_now()[:10], "2099-01-01")], second: [(LEAF, "2099-01-02", "2099-01-04")]})

    def test_an_older_line_takes_a_name_only_where_it_is_certain(self):
        """It names no import. Only the same file, read whole and from the same places, can name it."""
        key = self.alone((NEW, (200, version(NEW, "Oak", "Elm"))), (PARK, (200, turtle(PARK, [NEW]))))
        self.submit(2, PARK)
        other = self.approve(2, PARK)
        self.on(1, self.submit, None)
        rows = register.active(self.records, self.data)
        for row in rows.values():
            for doc in row["history"][0]["imports"]:
                del doc["ontology_iri"], doc["status"], doc["code"]

        def last(change=lambda row: None, others=()):
            """Let only the line of the last check tell of it, and give the last day on which the import was seen."""
            changed = deepcopy(rows)
            row = changed[other]
            change(row)
            row.update(latest=row["listed"], last_successful=row["listed"])
            book = versions.Book(changed, {**register.submissions(self.data), **dict(others)})
            new = next(file for file in book.seen(rows[key]) if file["version_iri"] == NEW)
            return next(spot["last_seen"] for spot in new["places"] if spot["how"] == "import")[:10]

        self.assertEqual(last(), "2099-01-01")
        today = utc_now()[:10]
        self.assertEqual(last(lambda row: row["history"][-1].update(answered_sha256="0" * 64)), today)
        self.assertEqual(last(lambda row: row["history"][0]["imports"][0].update(header_read=False)), today)
        self.assertEqual(last(lambda row: row["history"][0]["imports"][0].update(query_omitted=True)), today)
        # Another reader found another name in the same file, and the records hold both readings.
        twice = deepcopy(rows[other]["listed"])
        twice["documents"][1]["ontology_iri"] = LEAF
        self.assertEqual(last(others={9: dict(rows[other], number=9, key=None, latest=twice)}), today)

    def test_an_import_that_was_dropped_was_an_answer_of_its_iri(self):
        """The listing stands elsewhere, and an import of another one asks its ontology IRI."""
        self.source.routes = {NEW: (200, version(NEW, "Oak")), NAME: (200, version(OLD, "Oak")),
                              PARK: (200, turtle(PARK, [NAME]))}
        self.submit(1, NEW)
        key = self.approve(1, NEW, *CHOICE)
        self.submit(2, PARK)
        check = partial(self.submit, None, only=self.approve(2, PARK))
        for day in (1, 2):
            self.on(day, check)
        self.source.routes[PARK] = 200, turtle(PARK)
        self.on(3, check)
        files, iri = self.told(key)
        old = next(file for file in files if file["version_iri"] == OLD)
        self.assertEqual((old["last_seen"], iri["checked_at"], iri["version_iri"], iri["status"]),
                         ("2099-01-02T05:17:00Z", "2099-01-02T05:17:00Z", OLD, 200))

        # A version that one check alone saw there stays, and the next check of the importer does not take it away.
        third = ORIGIN + "/forest/3"
        self.source.routes.update({PARK: (200, turtle(PARK, [NAME])), NAME: (200, version(third, "Yew"))})
        self.on(4, check)
        self.source.routes[PARK] = 200, turtle(PARK)
        self.on(5, check)
        files, iri = self.told(key)
        seen = {file["version_iri"]: (file["last_seen"][:10], file["unreviewed"]) for file in files}
        self.assertEqual((seen[third], seen[OLD][0]), (("2099-01-04", False), "2099-01-02"))
        self.assertEqual((iri["checked_at"], iri["version_iri"]), ("2099-01-04T05:17:00Z", third))

        # An import that did not come is an answer too.
        self.source.routes.update({PARK: (200, turtle(PARK, [NAME])), NAME: (404, b"")})
        self.on(6, check)
        self.source.routes[PARK] = 200, turtle(PARK)
        self.on(7, check)
        _, iri = self.told(key)
        self.assertEqual((iri["checked_at"], iri["received"], iri["status"], iri["code"]),
                         ("2099-01-06T05:17:00Z", False, 404, "status-not-200"))

    def test_a_listing_without_a_name_has_no_versions(self):
        self.source.routes = {LEAF: (200, b"@prefix owl: <http://www.w3.org/2002/07/owl#> . <#Oak> a owl:Class .")}
        self.submit(1, LEAF)
        self.assertEqual(self.told(self.approve(1, LEAF)), ([], None))

    def test_another_ontology_at_the_same_address_is_no_version(self):
        key = self.alone()
        self.source.routes[NAME] = 200, turtle(LEAF)
        self.on(1, self.submit, None)
        files, iri = self.told(key)
        self.assertEqual([file["version_iri"] for file in files], [OLD])
        self.assertEqual((iri["checked_at"], iri["ontology_iri"]), ("2099-01-01T05:17:00Z", LEAF))

    def test_a_file_without_a_name_takes_no_key_at_an_address_that_a_listing_left(self):
        key = self.listed()
        self.on(2, self.approve, 2, NEW, *CHOICE)
        self.source.routes[NAME] = 200, UNREAD
        self.on(3, self.submit, 3, NAME)
        for options in ((), CHOICE):
            self.assertIsNone(self.on(4, self.approve, 3, NAME, *options))
            self.assertIn(f"The listing at #1 ({key}) stood at this address before it moved", self.reply.read_text())
        self.assertEqual((self.choice(3), list(register.active(self.records, self.data))), ("", [key]))
