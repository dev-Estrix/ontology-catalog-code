"""An import problem cannot change how to address unread OWL/XML."""

from unittest import TestCase

from ontology_catalog import pages, register, stops
from tests.test_owlxml_display import limited
from tests.test_pages import Markup, matching_report, reading, row


def pair(*, cycle=False):
    main = limited()
    other = reading(1, None)
    other.update(ontology_iri="https://example.org/leaf",
                 imports=[main["ontology_iri"]] if cycle else [])
    imported = matching_report(other)["documents"][0]
    main["imports"] = [other["ontology_iri"]]
    main["documents"][0]["imports"] = main["owl"]["documents"][0]["imports"] = main["imports"]
    main["documents"].append(dict(other["documents"][0], asked=other["ontology_iri"],
                                  answered=other["ontology_iri"], depth=1))
    main["owl"]["documents"].append(imported)
    if cycle:
        main["stop"] = stops.explain("axiom-cycle")
        main["owl"].update(code="axiom-cycle", with_imports=False, closure_axioms=None)
    return main


def views(check):
    pending = register.pending(12, check["documents"][0]["asked"], check)
    listed = dict(row(), listed=check, latest=check, last_successful=check)
    yield "answer", pages.issue_stop(pending)
    yield "list", Markup(pages.home([listed])).text
    yield "submission", Markup(pages.submission(pending)).text
    yield "listing", Markup(pages.listing(listed)).text



class GuardSteps(TestCase):
    def test_a_cycle_affects_the_axiom_count_but_not_the_xml_advice(self):
        check = pair(cycle=True)
        note, = (item for item in pages.limitations(check) if item["code"] == "axiom-unparsed")
        for view, text in [("limitation", note["remedy"]), *views(check)]:
            with self.subTest(view=view):
                self.assertIn("OWL/XML spelling", text)
                self.assertIn("publisher", text.lower())
                self.assertIn("maintainers", text.lower())
        self.assertNotIn("cyclic imports", note["remedy"])
        self.assertNotIn("repeat the check", note["remedy"])

    def test_no_declaration_advice_for_an_unread_xml_element(self):
        check = limited()
        # Without a fingerprint the opening falls back to the saved stop.
        for fingerprint in (check["fingerprint"], None):
            check["fingerprint"] = fingerprint
            for view, text in views(check):
                with self.subTest(view=view, fingerprint=bool(fingerprint)):
                    self.assertIn("OWL/XML spelling", text)
                    self.assertNotIn("declarations they depend on", text)

    def test_a_declaration_might_explain_unread_rdf_only(self):
        check = pair()
        other = check["owl"]["documents"][1]
        other.update(undeclared_annotations=2)
        for count in (0, 1):
            other["unparsed"] = count
            for view, text in views(check):
                if view == "evidence":
                    continue
                with self.subTest(view=view, rdf_unread=count):
                    self.assertIn("2 annotation properties", text)
                    self.assertIn("OWL/XML spelling", text)
                    self.assertEqual("missing declaration explains" in text, bool(count))

    def test_the_axiom_only_qualification_depends_on_which_file_was_counted_alone(self):
        for syntax in ("RDF/XML", "Turtle"):
            for cycle in (True, False):
                check = pair(cycle=True)
                check["documents"][1]["syntax"] = syntax
                check["owl"]["documents"][1].update(unparsed=1)
                if not cycle:
                    check["documents"][0]["imports"] = []
                    check["owl"]["documents"][0]["imports"] = []
                    check["owl"]["code"] = "axiom-scope"
                    check["stop"] = stops.explain("axiom-scope")
                for view, text in views(check):
                    with self.subTest(view=view, syntax=syntax, cycle=cycle):
                        self.assertIn("For files counted without their imports", text)
                        self.assertNotIn("the next step concerns the axiom count", text)
                        self.assertIn("1 RDF statement", text)
                        self.assertIn("OWL/XML spelling", text)

    def test_historical_evidence_does_not_supply_a_second_instruction(self):
        check = pair(cycle=True)
        evidence = Markup(pages._owl_evidence(check["owl"], True, originals=check["documents"])).text
        self.assertIn("could not read as written", evidence)
        self.assertNotIn("Next step", evidence)
        self.assertNotIn("check the OWL/XML spelling", evidence)
