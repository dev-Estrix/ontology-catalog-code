"""History and change summaries stay within what each check recorded."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ontology_catalog import pages, stops
from ontology_catalog.header import read_header
from tests.test_pages import Markup, reading, row


class HistoryLanguage(TestCase):
    def test_version_on_an_unselected_header_is_not_ruled_out(self):
        address = "https://example.org/plants"
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "two.ttl"
            file.write_text("""@prefix o: <http://www.w3.org/2002/07/owl#> .
<plants> a o:Ontology . <plants> o:imports <trees> . <plants> o:versionIRI <plants/v1> .
<trees> a o:Ontology . <trees> o:imports <plants> . <trees> o:versionIRI <trees/v1> .
""")
            doc = read_header(file, address)
        self.assertIsNone(doc["ontology_iri"])
        self.assertEqual(len(doc["other_headers"]), 2)
        doc.update(asked=address, sha256="a" * 64, import_note="no-header", depth=1)
        item = row()
        item["listed"]["documents"].append(doc)
        event = dict(checked_at=item["listed"]["checked_at"], outcome="complete", reading_sha256="c" * 64,
                     imports=[dict(asked=address, header_read=True, sha256=doc["sha256"], version_iri=None)])
        item["history"] = [event, item["listed"]]
        page = Markup(pages.listing(item)).text
        self.assertEqual(page.count("Version IRI as read · None recorded"), 2)
        self.assertNotIn("Version IRI as read · None declared", page)
        self.assertIn("The reader did not select one.", page)
        self.assertNotIn("has no ontology header", page)

    def test_import_with_no_confirmed_end_keeps_the_original_evidence(self):
        item = row()
        check = reading(2, None, "incomplete")
        address = check["imports"][0]
        detail = {"reason": "end-not-shown"}
        old = stops.explain("body-cut", imported=True, detail=detail)
        old["where"] = "The catalog did not receive the complete imported file."
        check["stop"] = old
        check["documents"].append(dict(asked=address, depth=1, stop=old, detail=detail, sha256=None))
        item.update(latest=check, history=[item["listed"], check])
        saved = deepcopy(item)
        for html in (pages.listing(item), pages.submission(item)):
            page = Markup(html).text
            self.assertIn("SHA-256 · No complete file confirmed.", page)
            self.assertIn("Unknown. No header reading.", page)
            self.assertIn("could not tell whether the file arrived in full", page)
            self.assertNotIn(old["where"], page)
        self.assertNotIn(old["where"], pages.issue_stop(item))
        self.assertEqual(saved, item)

    def test_old_size_stop_keeps_the_distinction_between_limits(self):
        item = row()
        check = reading(2, None, "refused")
        old = stops.explain("too-large", total_limit=True)
        old["where"] = "The catalog did not receive a complete file."
        check["stop"] = old
        check["documents"][0].update(stop=old, sha256=None)
        item.update(latest=check)
        page = Markup(pages.listing(item)).text
        self.assertNotIn(old["where"], page)
        self.assertIn("all its files together", page)

    def test_neither_check_recorded_a_version(self):
        item = row()
        current = reading(2, None)
        for check, digest in ((item["listed"], "a"), (current, "b")):
            check["documents"].append(dict(asked=check["imports"][0], depth=1, sha256=digest * 64,
                                           syntax="Turtle", version_iri=None))
        item.update(change="imports", latest=current, last_successful=current)
        for html in (pages.home([item]), pages.submission(item), pages.listing(item)):
            page = Markup(html).text
            self.assertIn("Neither check recorded a version IRI", page)
            self.assertNotIn("no version IRI recorded then", page)
