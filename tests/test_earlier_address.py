"""An entry without an earlier IRI is known by its addresses. The register and the earlier keys work together here."""

from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import catalog, keys, register
from tests import test_jobs
from tests.practice import ORIGIN, ROOT, turtle
from tests.test_evidence import simulated_reader

NAME, MIRROR = ORIGIN + "/name", "https://files.example.org/copy"


class EarlierAddress(TestCase):
    setUp, command, prepare, submit, site = (getattr(test_jobs.Jobs, name) for name in (
        "setUp", "command", "prepare", "submit", "site"))

    def approve(self, n=1, address=ROOT, said=None):
        """Set the label. The catalog's newest answer stands on the issue, unless another text is given."""
        comments = self.folder / "said"
        comments.write_text(self.reply.read_text() if said is None else said)
        return test_jobs.Jobs.approve(self, n, address, "--said", comments)

    def entries(self, *rows):
        """Put invented entries on record, each with its former name, its IRI and its two addresses."""
        made = [dict(key=keys.draw({}), former_id=name, ontology_iri=iri, submit_first=first, submit_second=second)
                for name, iri, first, second in rows]
        for change in (patch("ontology_catalog.earlier._load", return_value=made),
                       patch.object(register, "practice", return_value=False)):
            change.start()
            self.addCleanup(change.stop)
        return [row["key"] for row in made]

    def listed(self, *, own=True):
        """Submit one address. The file names itself, and its own address gives the same file if `own` is true."""
        self.source.routes = {ROOT: (200, turtle(NAME))} | ({NAME: (200, turtle(NAME))} if own else {})
        self.submit()
        self.before_approval = self.reply.read_text()
        self.page = (self.site("waiting") / "submissions/1/index.html").read_text()
        key = self.approve()
        return key and register.active(self.records, self.data)[key]

    def keeps_by_the_entered_address(self, own, address):
        key, = self.entries(("trees", None, None, ROOT))
        row = self.listed(own=own)
        self.assertIn("Only the address matches the November entry", self.before_approval)
        self.assertIn(key, self.before_approval)
        self.assertIn("Before listing", self.before_approval)
        self.assertIn("Only the address matches the November entry", self.page)
        self.assertIn(key, self.page)
        self.assertNotIn("Only the address matches", (self.site("approved") / "submissions/1/index.html").read_text())
        self.assertEqual((row["key"], row["former_ids"]), (key, ["trees"]))
        self.assertEqual((row["listed"]["ontology_iri"], row["listed_address"]), (NAME, address))
        # A home page may one day serve one part of a family. The curator has to see whose key goes to it.
        self.assertIn("issued earlier for ‘trees’. Only the address matches", self.reply.read_text())

    def test_entry_without_an_iri_keeps_its_key_by_the_entered_address(self):
        self.keeps_by_the_entered_address(False, ROOT)

    def test_it_also_keeps_it_when_the_listing_takes_the_name_as_its_address(self):
        self.keeps_by_the_entered_address(True, NAME)

    def test_entry_without_an_iri_keeps_its_key_by_the_name_of_the_file(self):
        key, = self.entries(("trees", None, NAME, MIRROR))
        self.assertEqual(self.listed()["key"], key)
        self.assertIn("Only the address matches the November entry", self.before_approval)

    def test_declared_address_of_an_entry_is_no_address_of_the_file(self):
        """The file stands elsewhere, and the entry's own address gives a web page."""
        self.entries(("trees", None, NAME, None))
        self.assertIsNone(self.listed(own=False))
        self.assertIn("does not agree with an earlier entry of the catalog: ‘trees’", self.reply.read_text())

    def test_key_follows_the_header_that_the_catalog_chose(self):
        """A file can declare the name of another entry too, and the axiom reader can take that one."""
        trees, another = self.entries(("trees", ROOT, ROOT, None), ("another", NAME, NAME, None))

        def reader(folder, documents):
            report = simulated_reader(folder, documents)
            self.assertEqual(documents[0]["other_headers"], [NAME])
            report["documents"][0]["ontology_iri"] = NAME
            return report

        for n, address, entry in ((1, ROOT, trees), (2, ORIGIN + "/copy", None)):
            with self.subTest(address=address):
                self.source.routes = {address: (200, turtle(address) + f"<{NAME}> a owl:Ontology .\n".encode())}
                self.submit(n, address, reader=reader)
                self.assertTrue(self.reply.read_text().startswith("Complete as read."))
                page = (self.site(f"waiting-{n}") / f"submissions/{n}/index.html").read_text()
                self.assertIn("the identifier and version rest on the header reader alone", page)
                key = self.approve(n, address)
                self.assertTrue(key)
                self.assertNotEqual(key, another)
                self.assertEqual(key == trees, entry == trees)
                row = register.active(self.records, self.data)[key]
                self.assertEqual(row["listed"]["ontology_iri"], address)
                self.assertEqual(row["former_ids"], ["trees"] if entry else [])

    def test_another_header_that_names_something_known_is_told_to_the_curator(self):
        """The key does not follow that header. But one file must not become two listings without a word."""
        self.entries(("another", NAME, NAME, None))
        second = f"<{NAME}> a owl:Ontology .\n".encode()
        places = [f"{ORIGIN}/copy-{n}" for n in range(5)]

        def told(n, address, body):
            self.source.routes = {address: (200, body), NAME: (200, turtle(NAME))}
            self.submit(n, address)
            page = (self.site(f"told-{n}") / f"submissions/{n}/index.html").read_text()
            answer = self.reply.read_text()
            self.assertEqual("Another ontology header" in answer, "Another ontology header" in page)
            self.assertNotIn("rest on the header reader alone", page)
            return answer

        self.assertIn("names the November entry ‘another’", told(1, places[1], turtle(places[1]) + second))
        self.assertNotIn("Another ontology header", told(2, NAME, turtle(NAME)))
        key = self.approve(2, NAME)
        self.assertIn(f"names the ontology of the listing for submission #2 ({key})",
                      told(3, places[3], turtle(places[3]) + second))
        # A file that imports an ontology can type it as one.
        self.assertNotIn("Another ontology header", told(4, places[4], turtle(places[4], [NAME]) + second))

    def test_file_elsewhere_that_declares_the_iri_is_told_to_the_curator(self):
        key, = self.entries(("trees", NAME, NAME, MIRROR))
        row = self.listed(own=False)
        self.assertEqual((row["key"], row["listed_address"]), (key, ROOT))
        self.assertIn("issued earlier for ‘trees’. Only the ontology IRI matches", self.reply.read_text())
        self.assertIn("this address is not on record for it", self.reply.read_text())

    def test_other_ending_of_the_iri_does_not_hide_the_file_at_the_iri(self):
        key, = self.entries(("trees", NAME, NAME, None))
        self.source.routes = {ROOT: (200, turtle(NAME + "#")), NAME: (200, turtle(NAME, version=NAME + "/real"))}
        self.submit()
        self.assertEqual(self.approve(), key)
        row = register.active(self.records, self.data)[key]
        self.assertEqual((row["listed_address"], row["listed"]["version_iri"]), (NAME + "#", NAME + "/real"))
        self.assertNotIn("issued earlier", self.reply.read_text())

    def test_two_names_are_compared_as_written_before_their_forms(self):
        def chosen(one, other):
            return register.candidate({"ontology_iri": one}, {"syntax": "Turtle", "ontology_iri": other})[0]

        for name in ("urn:example:a", "https://files.example.org:8443/a", NAME):
            self.assertEqual(chosen(name, name), name)
            self.assertIsNone(chosen(name, name + "b"))
            self.assertIsNone(chosen(name, None))
        self.assertEqual(chosen(NAME + "#", NAME + "/"), NAME + "#")

    def test_other_file_at_the_iri_is_named_as_read_elsewhere(self):
        """The key would go to a file that the catalog never read at the recorded address."""
        self.entries(("trees", None, None, ROOT))
        self.source.routes = {ROOT: (200, turtle(NAME)), NAME: (200, turtle(NAME, version=NAME + "/other"))}
        self.submit()
        page = (self.site("before") / "submissions/1/index.html").read_text()
        for reply in (self.reply.read_text(), page):
            self.assertIn(f"The recorded address is {ROOT}. The file for listing was read elsewhere", reply)
            self.assertIn("November recorded no ontology IRI for it.", reply)

    def test_other_spelling_of_the_candidate_address_is_told(self):
        for n, ending, told in ((1, "/", True), (2, "#", False), (3, "", False)):
            with self.subTest(ending=ending):
                site, iri = ORIGIN + f"/{n}", ORIGIN + f"/name{n}"
                self.source.routes = {site: (200, turtle(iri + ending)), iri: (200, turtle(iri)),
                                      iri + "/": (200, turtle(iri))}
                self.submit(n, site)
                row = catalog.submissions(self.data)[n]
                self.assertEqual((row["listed_address"], row["latest"]["ontology_iri"]), (iri + ending, iri))
                page = (self.site(f"before-{n}") / f"submissions/{n}/index.html").read_text()
                for reply in (self.reply.read_text(), page):
                    self.assertEqual("another way than the submitted file" in reply, told)
                self.assertTrue(self.approve(n, site))
                self.assertNotIn("another way than the submitted file",
                                 (self.site(f"after-{n}") / f"submissions/{n}/index.html").read_text())
        # Without a file at the IRI, the entered address is the one for listing. It need not look like the IRI.
        self.source.routes = {ROOT: (200, turtle(NAME))}
        self.submit(4)
        self.assertEqual(catalog.submissions(self.data)[4]["listed_address"], ROOT)
        self.assertNotIn("another way than the submitted file", self.reply.read_text())

    def test_name_that_is_no_address_gets_a_listing_of_its_own(self):
        """Nobody can request such a name, so the entered address is the listed one. The name keeps out a second key."""
        self.entries(("trees", NAME, NAME, None))
        for n, (name, other) in enumerate((
            ("urn:example:trees", "urn:example:trees#"), ("doi:10.1000/1", "doi:10.1000/1/"),
            ("https://bäume.example.org/trees", "http://BÄUME.example.org/trees#"),
            ("http://[2001:db8::1]/trees", "https://[2001:DB8::1]/trees/"),
            ("https://files.example.org:8443/trees", "http://FILES.example.org:8443/trees/"),
            ("ftp://Files.example.org/trees", "ftp://files.example.org/trees"),
        ), 1):
            with self.subTest(name=name):
                first, second = ORIGIN + f"/{n}", ORIGIN + f"/copy{n}"
                self.source.routes = {first: (200, turtle(name)), second: (200, turtle(other))}
                self.submit(n, first)
                self.assertNotIn("cannot compare", self.reply.read_text())
                key = self.approve(n, first)
                row = register.active(self.records, self.data)[key]
                self.assertEqual((row["listed"]["ontology_iri"], row["listed_address"]), (name, first))
                self.assertEqual(row["former_ids"], [])
                self.submit(n + 10, second)
                self.assertIn(f"already has a listing under submission #{n}", self.reply.read_text())
                self.assertIsNone(self.approve(n + 10, second))
                self.assertIn(f"Review the existing listing at #{n}", self.reply.read_text())

    def test_entry_with_the_same_iri_needs_no_remark(self):
        key, = self.entries(("trees", NAME, None, ROOT))
        self.assertEqual(self.listed()["key"], key)
        self.assertNotIn("issued earlier", self.reply.read_text())
        self.assertNotIn("Only the address matches", self.before_approval)
        self.assertNotIn("Only the address matches", self.page)

    def test_entry_with_another_iri_needs_a_curator(self):
        self.entries(("trees", ORIGIN + "/earlier", None, ROOT))
        self.assertIsNone(self.listed())
        self.assertIn("A curator must check the identity", self.reply.read_text())
        self.assertIn("‘trees’", self.reply.read_text())

    def test_two_entries_need_a_curator(self):
        self.entries(("trees", None, None, ROOT), ("shrubs", None, NAME, None))
        self.assertIsNone(self.listed())
        self.assertIn("‘shrubs’ and ‘trees’", self.reply.read_text())

    def test_no_entry_draws_a_new_key(self):
        earlier, = self.entries(("trees", None, None, MIRROR))
        row = self.listed()
        self.assertTrue(keys.valid(row["key"]))
        self.assertNotEqual(row["key"], earlier)
        self.assertEqual(row["former_ids"], [])
        self.assertNotIn("issued earlier", self.reply.read_text())

    def test_a_partial_match_needs_the_catalogs_word_before_the_label(self):
        key, = self.entries(("trees", NAME, MIRROR, None))
        self.source.routes = {ROOT: (200, turtle(NAME))}
        self.submit()
        path = self.data / "submissions/1.json"
        before, answer = path.read_bytes(), self.reply.read_text()
        checked = catalog.submissions(self.data)[1]["latest"]["checked_at"]
        self.assertIn(checked, answer)
        for said in ("", "Complete as read. A curator can now review the reading.",
                     answer.replace(checked, "2020-01-01T00:00:00Z"), answer.replace("‘trees’", "‘shrubs’")):
            with self.subTest(said=said):
                self.assertIsNone(self.approve(said=said))
                self.assertIn("The ontology IRI matches the November entry ‘trees’", self.reply.read_text())
                self.assertIn("Nothing is listed yet. After that check, set the label again.", self.reply.read_text())
                self.assertEqual(path.read_bytes(), before)
                self.assertFalse((self.records / "ontologies").exists())
        # The refusal says it too. A label after it counts, and so does one after the answer to the check.
        self.assertIn(self.reply.read_text().partition(" Nothing is listed yet")[0], answer)
        self.assertEqual(self.approve(), key)

    def test_the_word_also_stands_in_the_answer_on_a_limitation(self):
        def limited(folder, documents):
            report = simulated_reader(folder, documents)
            report["documents"][0].update(unparsed=1, unparsed_examples=["urn:example:note"])
            return dict(report, code="axiom-unparsed")

        key, = self.entries(("trees", NAME, MIRROR, None))
        self.source.routes = {ROOT: (200, turtle(NAME))}
        self.submit(reader=limited)
        self.assertIn("Incomplete as read", self.reply.read_text())
        self.assertEqual(self.approve(), key)

    def test_a_whole_match_needs_no_word(self):
        key, = self.entries(("trees", NAME, NAME, ROOT))
        self.source.routes = {ROOT: (200, turtle(NAME))}
        self.submit()
        self.assertEqual(self.approve(said=""), key)

    def test_a_key_that_another_listing_holds_is_named_with_that_listing(self):
        # One entry without an IRI can have two addresses, and two files can stand there.
        key, = self.entries(("trees", None, NAME, ROOT))
        self.source.routes = {ROOT: (200, turtle(ORIGIN + "/one")), NAME: (200, turtle(NAME))}
        self.submit(1, ROOT)
        self.assertEqual(self.approve(1, ROOT), key)
        self.submit(2, NAME)
        before = (self.data / "submissions/2.json").read_bytes()
        for state in ("", ", withdrawn"):
            self.assertIsNone(self.approve(2, NAME))
            self.assertIn("matches the November entry ‘trees’, and the key", self.reply.read_text())
            self.assertIn(f"belongs to the listing at #1 ({key}{state}). A key cannot move", self.reply.read_text())
            self.assertEqual((self.data / "submissions/2.json").read_bytes(), before)
            if not state:
                register.withdraw(key, "identity", self.records, self.data)

    def test_iri_alone_warns_before_the_curator_decides(self):
        key, = self.entries(("trees", NAME, MIRROR, None))
        self.source.routes = {ROOT: (200, turtle(NAME))}
        self.submit()
        page = (self.site("before") / "submissions/1/index.html").read_text()
        for reply in (self.reply.read_text(), page):
            self.assertIn("The ontology IRI matches the November entry ‘trees’", reply)
            self.assertIn(key, reply)
            self.assertIn("not among the addresses recorded", reply)
            self.assertIn("Before listing", reply)
            self.assertNotIn("Only the address matches", reply)

    def test_conflict_names_the_earlier_entry_before_a_decision(self):
        self.entries(("trees", ORIGIN + "/earlier", None, ROOT))
        self.source.routes = {ROOT: (200, turtle(NAME))}
        self.submit()
        page = (self.site("before") / "submissions/1/index.html").read_text()
        for reply in (self.reply.read_text(), page):
            self.assertIn("conflicts with the November catalog", reply)
            self.assertIn("‘trees’", reply)
            self.assertNotIn("cannot compare this form", reply)
            self.assertNotIn("A curator can now review", reply)

    def test_name_of_another_form_is_held_against_the_entry_at_its_address(self):
        self.entries(("trees", NAME, None, ROOT))
        self.source.routes = {ROOT: (200, turtle("https://bäume.example.org/trees"))}
        self.submit()
        page = (self.site("before") / "submissions/1/index.html").read_text()
        for reply in (self.reply.read_text(), page):
            self.assertIn("conflicts with the November catalog", reply)
            self.assertNotIn("A curator can now review", reply)

    def test_default_port_makes_no_second_place(self):
        """Two files without a name stand at two addresses only if these lead to two places."""
        self.entries(("trees", NAME, NAME, None))
        bare = f"<{ROOT}#Tree> a <http://www.w3.org/2002/07/owl#Class> .".encode()
        again = ROOT.replace(".org/", ".org:80/")
        self.source.routes = {ROOT: (200, bare), again: (200, bare)}
        self.submit()
        self.assertTrue(self.approve())
        with patch.object(self.source, "check_address", return_value=None):
            self.submit(2, again)
        self.assertIn("already has a listing under submission #1", self.reply.read_text())

    def test_key_already_taken_is_not_offered_for_a_second_listing(self):
        copy = ORIGIN + "/second"
        key, = self.entries(("trees", None, ROOT, copy))
        self.source.routes = {ROOT: (200, turtle(NAME)), copy: (200, turtle(ORIGIN + "/unrelated"))}
        self.submit()
        self.assertEqual(self.approve(), key)
        self.submit(2, copy)
        page = (self.site("assigned") / "submissions/2/index.html").read_text()
        for reply in (self.reply.read_text(), page):
            self.assertIn(key, reply)
            self.assertIn("already belongs to a listing", reply)
            self.assertNotIn("A curator can now review", reply)
            self.assertNotIn("Before listing", reply)
        self.assertIsNone(self.approve(2, copy))
