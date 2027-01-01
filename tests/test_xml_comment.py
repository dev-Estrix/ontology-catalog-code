"""Keep the suggested XML declaration visible in the issue and on the submission page."""

from unittest import TestCase

from tests.practice import LEAF
from tests.test_as_entered import Forest, NEW, version
from tests.test_pages import Markup


class DeclarationAdvice(Forest, TestCase):
    def check_reply(self, address):
        self.both()
        self.source.routes[NEW] = 200, version(NEW, "Ash", imports=[LEAF])
        self.source.routes[LEAF] = 200, b'\n<?xml version="1.0"?>\n<leaf/>'
        self.on(1, self.submit, 1, address)
        example = '<?xml version="1.0" encoding="NAME"?>'
        self.assertIn(f"`{example}`", self.reply.read_text())
        page = self.site("preview") / "submissions/1/index.html"
        self.assertIn(example, Markup(page.read_text()).text)

    def test_main_file(self):
        self.check_reply(LEAF)

    def test_import_of_the_submitted_file_when_the_ontology_iri_succeeds(self):
        self.check_reply(NEW)

    def test_encoding_name_with_markdown_emphasis(self):
        self.source.routes = {LEAF: (200, b'<?xml version="1.0" encoding="X._A_.Y"?><leaf/>')}
        self.on(1, self.submit, 1, LEAF)
        self.assertIn("encoding “`X._A_.Y`”", self.reply.read_text())
        page = self.site("preview") / "submissions/1/index.html"
        self.assertIn("encoding “X._A_.Y”", Markup(page.read_text()).text)
