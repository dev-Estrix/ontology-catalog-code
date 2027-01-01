"""Name the import that stopped the check, including after a duplicate loses its evidence panel."""

from unittest import TestCase

from tests.practice import LEAF, ORIGIN, turtle
from tests.test_as_entered import Forest, NAME, NEW, OLD, version
from tests.test_live_reader import Discreet
from tests.test_pages import Markup


class ImportAddress(Forest, TestCase):
    def four_imports(self, address):
        self.both()
        self.on(1, self.submit, 1, NAME)
        self.on(1, self.approve, 1, NAME)
        imports = [f"{ORIGIN}/part_{i}_.owl" for i in range(1, 5)]
        for iri in imports:
            if iri != imports[2]:
                self.source.routes[iri] = 200, turtle(iri)
        self.source.routes[address] = 200, version(OLD if address == NAME else NEW, "Oak", imports=imports)
        self.on(2, self.submit, 2, NEW)
        issue = self.reply.read_text()
        self.assertIsNone(self.on(3, self.approve, 2, NEW))
        page = self.site("duplicate") / "submissions/2/index.html"
        text = Markup(page.read_text()).text
        for reply in (issue, text):
            self.assertIn("HTTP 404", reply)
            self.assertIn("Imported file 3 · " + imports[2], reply.replace("`", ""))
            for good in (imports[0], imports[1], imports[3]):
                self.assertNotIn(good, reply)
        self.assertIn(f"`{imports[2]}`", issue)

    def test_submitted_address(self):
        self.four_imports(NEW)

    def test_ontology_iri(self):
        self.four_imports(NAME)

    def test_query_stays_out_of_the_issue_and_duplicate(self):
        self.source = Discreet()
        self.both()
        self.on(1, self.submit, 1, NAME)
        self.on(1, self.approve, 1, NAME)
        self.source.routes[NEW] = 200, version(NEW, imports=[LEAF + "?example=omitted"])
        self.on(2, self.submit, 2, NEW)
        issue = self.reply.read_text()
        self.assertIsNone(self.on(3, self.approve, 2, NEW))
        page = self.site("duplicate") / "submissions/2/index.html"
        for text in (issue, Markup(page.read_text()).text):
            self.assertIn(LEAF, text)
            self.assertIn("A query was omitted", text)
            self.assertNotIn("example=omitted", text)
