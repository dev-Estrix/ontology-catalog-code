"""An OWL/XML statement count and an axiom count can have different scopes."""

from unittest import TestCase

from ontology_catalog import catalog, pages, register
from ontology_catalog.stops import explain
from tests.test_owlxml_display import limited
from tests.test_pages import Markup, row


def stopped(code):
    check = limited()
    check["stop"] = explain(code)
    report = check["owl"]
    report.update(code=code, root_alone=False, with_imports=False, closure_axioms=None)
    if code == "axiom-xml-limit":
        report["xml_stop_index"] = 0
    doc = report["documents"][0]
    doc.update(axioms=None, logical_axioms=None, file_names=None, undeclared_annotations=None)
    doc["unparsed_covers_file"] = code == "axiom-depth"
    doc.pop("name_uses_resolved_otherwise")
    return check


def descriptions(check):
    issue = register.pending(12, check["documents"][0]["asked"], check)
    listed = dict(row(), listed=check, latest=check, last_successful=check)
    yield "answer", pages.issue_stop(issue)
    yield "card", Markup(pages.home([listed])).text
    waiting = catalog._visible(issue)
    yield "submission", Markup(pages.submission(waiting)).text
    note, = (n for n in pages.limitations(waiting["latest"]) if n["code"] == "axiom-unparsed")
    yield "waiting list", note["cause"]
    yield "listing", Markup(pages.listing(listed)).text
    note, = (n for n in pages.limitations(check) if n["code"] == "axiom-unparsed")
    yield "limitations", note["cause"]
    yield "evidence", Markup(pages._owl_evidence(check["owl"], True, originals=check["documents"])).text


class GuardScope(TestCase):
    def test_same_missing_axiom_count_on_either_side_of_the_end_of_the_file(self):
        for code in ("axiom-xml-limit", "axiom-parse", "axiom-depth"):
            for view, text in descriptions(stopped(code)):
                with self.subTest(stop=code, view=view):
                    text = text.lower()
                    self.assertIn("unread", text)
                    if code != "axiom-depth":
                        self.assertRegex(text, "only (?:that part|the part|what .*reached)")
                        self.assertNotIn("whole file", text)
                    else:
                        self.assertRegex(text, "(?:whole|entire) file")
                        self.assertIn("axiom", text)
                        self.assertIn("stopped", text)
                        self.assertNotIn("only that part", text)
                        self.assertNotIn("only what the catalog reached", text)

    def test_report_index_can_differ_from_the_position_in_the_imports(self):
        check = stopped("axiom-xml-limit")
        check["documents"].insert(0, dict(check["documents"][0], syntax="Turtle"))
        check["document_indices"] = [1]
        evidence = pages._owl_evidence(check["owl"], True, [1], check["documents"])
        self.assertIn("only what the catalog reached", Markup(evidence).text)
        self.assertNotIn("whole file", Markup(evidence).text)
        note, = (n for n in pages.limitations(check) if n["code"] == "axiom-unparsed")
        self.assertEqual(note["document_index"], 1)
        self.assertIn("only that part", note["cause"])

    def test_only_the_recorded_flag_identifies_the_opening_tag(self):
        for examples, counted in ((['<Ontology extra="…">'], True), (['<x:Ontology extra="…">'], False),
                                  (['<Declaration>'] * 20, True), ([], True), ([], False)):
            check = limited()
            block = check["owl"]["documents"][0]
            block.update(unparsed_examples=examples, unparsed_includes_opening_tag=counted)
            if len(examples) == 20:
                block["unparsed"] = 21
            for view, text in descriptions(check):
                with self.subTest(examples=examples, view=view, counted=counted):
                    self.assertIn("could not read as written", text)
                    self.assertEqual("opening tag" in text.lower(), counted)

    def test_an_old_report_records_neither_scope_nor_tag_even_with_an_example_and_stop_index(self):
        for code in ("axiom-xml-limit", "axiom-depth", "axiom-parse"):
            check = stopped(code)
            doc = check["owl"]["documents"][0]
            doc.pop("unparsed_covers_file")
            doc.pop("unparsed_includes_opening_tag")
            doc.update(unparsed_examples=['<Ontology extra="…">'])
            for view, text in descriptions(check):
                with self.subTest(view=view, code=code):
                    self.assertIn("could not read as written", text)
                    for claim in ("whole file", "that part", "before it stopped", "what the catalog reached",
                                  "opening tag"):
                        self.assertNotIn(claim, text.lower())

    def test_a_different_name_need_not_have_been_relative(self):
        # Surrounding blanks on an absolute name can also change the reading.
        check = limited()
        check["owl"]["documents"][0]["name_uses_resolved_otherwise"] = 1
        html = pages._owl_evidence(check["owl"], True, originals=check["documents"])
        text = Markup(html).text
        self.assertIn("OWL API alone", text)
        self.assertNotIn("complete relative names", text)
        self.assertNotIn("Relative names", text)
