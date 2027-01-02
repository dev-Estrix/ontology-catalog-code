"""The file's syntax determines the unit of unread statements."""

from unittest import TestCase

from ontology_catalog import pages, register
from ontology_catalog.stops import explain
from tests.test_pages import Markup, matching_report, reading, row


def limited():
    check = reading(1, None, "incomplete")
    check.update(syntax="OWL/XML", imports=[], stop=explain("axiom-unparsed"))
    report = matching_report(check)
    report["code"] = "axiom-unparsed"
    report["documents"][0].update(unparsed=1, guessed=None, guessed_annotations=None,
                                  undeclared_annotations=1, unparsed_examples=["<SubclassOf>"],
                                  name_uses_resolved_otherwise=2, unparsed_covers_file=True,
                                  unparsed_includes_opening_tag=False)
    check["owl"] = report
    return check


class OwlXmlDisplay(TestCase):
    def test_issue_card_and_listing_count_statements_in_owl_xml(self):
        check = limited()
        pending = register.pending(12, check["documents"][0]["asked"], check)
        listed = dict(row(), listed=check, latest=check, last_successful=check)
        for text in (pages.issue_stop(pending), Markup(pages.home([listed])).text,
                     Markup(pages.submission(pending)).text, Markup(pages.listing(listed)).text):
            self.assertIn("left 1 OWL/XML statement unread", text)
            self.assertNotIn("triple", text)
            self.assertNotIn("1 annotation property", text)
        self.assertNotIn("<SubclassOf>", Markup(pages.submission(pending)).text)
        html = pages.listing(listed)
        self.assertIn("&lt;SubclassOf&gt;", html)
        self.assertIn("XML Base and RFC 3986", html)
        self.assertIn("In 2 places", html)

    def test_an_import_in_a_different_syntax_keeps_its_own_unit(self):
        check = limited()
        other = reading(1, None)
        other.update(ontology_iri="https://example.org/leaf", imports=[])
        extra = matching_report(other)["documents"][0]
        extra.update(unparsed=3)
        check["imports"] = [other["ontology_iri"]]
        check["documents"][0]["imports"] = check["owl"]["documents"][0]["imports"] = check["imports"]
        check["documents"].append(dict(other["documents"][0], asked=other["ontology_iri"],
                                       answered=other["ontology_iri"], depth=1))
        check["owl"]["documents"].append(extra)
        text = pages.issue_stop(register.pending(12, check["documents"][0]["asked"], check))
        self.assertIn("1 OWL/XML statement unread", text)
        self.assertIn("3 RDF statements unread", text)
        self.assertIn("triple", text)
        self.assertNotIn("missing declaration", text)

    def test_names_and_counts_even_when_loading_failed(self):
        report = limited()["owl"]
        doc = report["documents"][0]
        doc.update(axioms=None, unparsed=0, name_uses_resolved_otherwise=1)
        text = Markup(pages._owl_evidence(report, False, originals=[{"syntax": "OWL/XML"}])).text
        self.assertIn("0 statements", text)
        self.assertIn("In one place ", text)
        self.assertNotIn("triple", text)

    def test_partial_and_mixed_limits_on_the_page_and_in_the_api(self):
        check = limited()
        report = check["owl"]
        report.update(code="axiom-parse", with_imports=False, closure_axioms=None)
        check["stop"] = explain("axiom-parse")
        check["documents"][0]["imports"] = ["https://example.org/leaf"]
        report["documents"][0].update(axioms=None, logical_axioms=None, file_names=None,
                                      name_uses_resolved_otherwise=None)
        note, = [n for n in pages.limitations(check) if n["code"] == "axiom-unparsed"]
        self.assertIn("covers the whole file", note["cause"])
        self.assertIn("1 OWL/XML statement", note["cause"])
        self.assertIn("OWL/XML spelling", note["remedy"])
        self.assertNotIn("counted this file alone", note["cause"])
        self.assertNotIn("None axioms", note["cause"])
        evidence = Markup(pages._owl_evidence(report, True, originals=check["documents"])).text
        self.assertIn("covers the whole file", evidence)
        self.assertNotIn("triple", evidence)

    def test_earlier_missing_count_is_not_zero(self):
        check = limited()
        report = check["owl"]
        doc = report["documents"][0]
        doc.update(unparsed=None, unparsed_examples=[])
        doc.pop("unparsed_covers_file")
        doc.pop("unparsed_includes_opening_tag")
        text = Markup(pages._owl_evidence(report, True, originals=check["documents"])).text
        self.assertIn("That question remains open", text)
        self.assertNotIn("0 statements", text)
        self.assertFalse(any(n["code"] == "axiom-guessed" for n in pages.limitations(check)))

    def test_about_explains_the_two_spellings_and_the_limit_on_literals(self):
        text = Markup(pages.about()).text
        for phrase in ("lexical space", 'nodeID="a"', 'nodeID="_:a"', "same anonymous individual", "x:"):
            self.assertIn(phrase, text)
