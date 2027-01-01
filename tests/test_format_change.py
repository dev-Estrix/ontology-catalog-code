"""Changes of the main file's syntax in invented readings."""

from copy import deepcopy
from unittest import TestCase

from ontology_catalog import history, pages
from ontology_catalog.stops import explain
from tests.test_pages import Markup, matching_report, reading, row


def example():
    item = row()
    old = item["listed"]
    old.update(syntax="RDF/XML", imports=[])
    # Both HTTP responses have the same generic label. Only the readings tell the formats.
    old["documents"][0]["media_type"] = "application/octet-stream"
    old["owl"] = matching_report(old)
    later = deepcopy(old)
    later.update(checked_at=reading(2, None)["checked_at"], syntax="Turtle")
    later["documents"][0].update(syntax="Turtle", sha256="8" * 64)
    return dict(item, latest=later, last_successful=later, change="root", compared_at=later["checked_at"])


class FormatChange(TestCase):
    def test_different_bytes_and_syntax_with_one_stated_version(self):
        item = example()
        # Matching counts can include unread statements. The evidence for each file stays separate.
        for check in (item["listed"], item["latest"]):
            check.update(outcome="incomplete", stop=explain("axiom-unparsed"))
            check["owl"]["code"] = "axiom-unparsed"
            check["owl"]["documents"][0]["unparsed"] = 2
        for page in (pages.home([item]), pages.submission(item), pages.listing(item)):
            text = Markup(page).text
            self.assertIn("different bytes", text)
            self.assertIn("The file received at this check was in Turtle. The listed copy was in RDF/XML.", text)
            self.assertIn("Both files state the same version IRI, as read · " + item["listed"]["version_iri"], text)
            self.assertIn("The axiom reader reported the same counts for both.", text)
            self.assertIn("A curator needs to review the change.", text)

    def test_no_guess_from_equal_or_missing_fields(self):
        for changes in ({"version_iri": None}, {"version_iri": "https://example.org/trees/v2"},
                        {"syntax": "RDF/XML"}, {"syntax": None}):
            item = example()
            item["latest"].update(changes)
            self.assertNotIn("The listed copy was in", pages._change(item))
        item = example()
        item["listed"]["version_iri"] = item["latest"]["version_iri"] = None
        self.assertNotIn("The listed copy was in", pages._change(item))
        item = example()
        item["latest"]["documents"][0]["sha256"] = item["listed"]["documents"][0]["sha256"]
        self.assertNotIn("The listed copy was in", pages._change(item))

    def test_counts_need_all_values_for_every_file(self):
        item = example()
        for check in (item["listed"], item["latest"]):
            address = "https://example.org/leaf"
            doc = dict(check["documents"][0], asked=address, answered=address, syntax="Turtle",
                       ontology_iri=address, version_iri=None)
            check["imports"] = check["documents"][0]["imports"] = [address]
            check["owl"]["documents"][0]["imports"] = [address]
            check["documents"].append(doc)
            check["owl"]["documents"].append(dict(check["owl"]["documents"][0], ontology_iri=address,
                                                  version_iri=None, imports=[]))
            check["owl"]["closure_axioms"] = 2
        self.assertIn("same counts", pages._change(item))
        for field in ("axioms", "logical_axioms", "unparsed", "guessed", "guessed_annotations",
                      "undeclared_annotations", "file_names"):
            changed = deepcopy(item)
            changed["latest"]["owl"]["documents"][1][field] += 1
            self.assertNotIn("same counts", pages._change(changed), field)
        item["latest"]["owl"]["closure_axioms"] = 1
        self.assertNotIn("same counts", pages._change(item))
        for check in (item["listed"], item["latest"]):
            check["owl"]["closure_axioms"] = 2
            check["owl"]["documents"][0]["guessed"] = None
        self.assertNotIn("same counts", pages._change(item))
        self.assertIn("The listed copy was in RDF/XML", pages._change(item))

    def test_after_a_failed_request_match_the_reading_even_if_two_checks_share_a_time(self):
        item = example()
        earlier = item["last_successful"]
        item["history"] = [history._event(earlier, [], None)]
        item["latest"] = dict(reading(3, None, "refused"), documents=[])
        self.assertIn("The listed copy was in RDF/XML", pages._change(item))
        other = deepcopy(earlier)
        other["documents"][0]["sha256"] = "9" * 64
        item["history"].append(history._event(other, item["history"], None))
        self.assertNotIn("The listed copy was in", pages._change(item))
