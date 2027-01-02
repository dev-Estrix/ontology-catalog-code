"""Test the decision boundary separately from the transport and axiom parser."""

from copy import deepcopy
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import axioms, evidence
from ontology_catalog.checks import validate_documents
from ontology_catalog.reading import collect, inspect
from ontology_catalog.stops import explain
from tests.practice import Practice, ROOT, LEAF, ORIGIN, turtle


def answer(documents):
    return {
        "code": None, "owlapi_version": "4.5.29", "root_alone": True, "with_imports": True,
        "closure_axioms": len(documents),
        "documents": [
            {"ontology_iri": d["ontology_iri"], "version_iri": d["version_iri"], "imports": d["imports"],
             "axioms": 1, "unparsed": 0, "guessed": 0, "logical_axioms": 0, "guessed_annotations": 0,
             "undeclared_annotations": 0, "undeclared_examples": [], "guessed_examples": [], "unparsed_examples": [], "file_names": 0} for d in documents
        ],
    }


def simulated_reader(directory, documents):
    axioms.payload(directory, documents)
    documents = [d for d in documents if d["syntax"]]
    report = answer(documents)
    supplied = {d["asked"] for d in documents}
    if any(iri.partition("#")[0] not in supplied for d in documents for iri in d["imports"]):
        report.update(with_imports=False, closure_axioms=None, code="axiom-scope")
        for doc in report["documents"]:
            doc.update(undeclared_annotations=None)
    return report


class EvidenceTests(TestCase):
    def setUp(self):
        self.headers = inspect(ROOT, Practice())
        self.report = answer(self.headers["documents"])

    def test_scope_stop_keeps_the_observed_identity_disagreement(self):
        self.report.update(with_imports=False, closure_axioms=None, code="axiom-scope")
        for doc in self.report["documents"]:
            doc.update(undeclared_annotations=None, ontology_iri="https://files.example/")
        result = evidence.combine(self.headers, self.report)
        self.assertEqual(result["outcome"], "incomplete")
        self.assertEqual(result["stop"]["code"], "reader-disagreement")
        self.assertFalse(evidence.successful(result, result["ontology_iri"]))
        self.assertEqual(evidence.validate(result, ROOT), result)

    def test_files_that_stop_the_axiom_reader_only_together_are_told_so(self):
        self.report.update(with_imports=False, closure_axioms=None, code="axiom-parse")
        for doc in self.report["documents"]:
            doc.update(undeclared_annotations=None)
        result = evidence.combine(self.headers, self.report)
        self.assertIn("read each file by itself", result["stop"]["cause"])
        self.assertIn("how the reader loads their imports together", result["stop"]["remedy"])
        self.assertNotIn("XML limits", result["stop"]["remedy"])
        self.assertIn(f"the main file ({ROOT}) and imported file 1 ({LEAF})", result["stop"]["where"])
        self.assertEqual(evidence.validate(result, ROOT), result)
        # Here the import failed by itself, and then the main file too. The sentence would be false.
        for i, where in ((1, f"imported file 1 ({LEAF})"), (0, f"the main file ({ROOT}) and imported file 1 ({LEAF})")):
            self.report["documents"][i].update(axioms=None, logical_axioms=None, file_names=None, unparsed=None,
                                               guessed=None, guessed_annotations=None)
            self.report["root_alone"] = bool(i)
            result = evidence.combine(self.headers, self.report)
            self.assertNotIn("each file by itself", result["stop"]["cause"])
            self.assertIn("XML limits", result["stop"]["remedy"])
            self.assertIn(where, result["stop"]["where"])
            self.assertEqual(evidence.validate(result, ROOT), result)

    def test_rdf_reading_requires_the_statement_diagnostics(self):
        for key in ("unparsed", "guessed", "guessed_annotations"):
            self.report["documents"][1][key] = None
        with self.assertRaises(ValueError):
            evidence.combine(self.headers, self.report)

    def test_differences_in_an_import_do_not_implicate_the_main_file(self):
        self.report["documents"][1]["version_iri"] = ROOT + "/different"
        result = evidence.combine(self.headers, self.report)
        self.assertEqual(result["stop"]["code"], "reader-disagreement")
        self.assertIn("imported file", result["stop"]["where"])
        self.assertEqual(evidence.validate(result, ROOT), result)

    def test_xml_stop_after_a_parse_failure_names_the_import(self):
        self.headers["documents"][1]["syntax"] = "RDF/XML"
        self.report.update(root_alone=False, with_imports=False, closure_axioms=None, xml_stop_index=1)
        for row in self.report["documents"]:
            row.update(ontology_iri=None, version_iri=None, imports=[], axioms=None, logical_axioms=None,
                       unparsed=None, guessed=None, guessed_annotations=None, undeclared_annotations=None,
                       file_names=None)
        for code in ("axiom-external-xml", "axiom-xml-limit"):
            report = dict(self.report, code=code)
            result = evidence.combine(self.headers, report)
            self.assertEqual(result["stop"]["code"], code)
            self.assertIn("imported file", result["stop"]["where"])
            self.assertEqual(evidence.validate(result, ROOT), result)
            for invalid in (None, True, "1", -1, 0, 2):
                with self.assertRaises(ValueError):
                    evidence.combine(self.headers, dict(report, xml_stop_index=invalid))
            del report["xml_stop_index"]
            with self.assertRaises(ValueError):
                evidence.combine(self.headers, report)

    def test_xml_stop_requires_a_matching_code_and_an_unread_xml_file(self):
        self.headers["documents"][0]["syntax"] = "OWL/XML"
        self.report.update(xml_stop_index=0)
        with self.assertRaises(ValueError):
            evidence.combine(self.headers, self.report)
        self.report.update(code="axiom-xml-limit", with_imports=False, closure_axioms=None)
        with self.assertRaises(ValueError):
            evidence.combine(self.headers, self.report)

    def test_unread_statements_of_an_owl_xml_file(self):
        """Earlier readings have no count for this syntax. In the others every count is there."""
        row = self.report["documents"][0]
        for syntax, unread, guessed, notes, code in (
            ("OWL/XML", None, None, None, None), ("OWL/XML", 0, None, None, None),
            ("OWL/XML", 2, None, None, "axiom-unparsed"),
            ("Turtle", 0, 0, 0, None), ("Turtle", 2, 0, 0, "axiom-unparsed"),
            ("Turtle", None, None, None, ValueError), ("Turtle", 0, None, None, ValueError),
            ("OWL/XML", None, 0, 0, ValueError), ("OWL/XML", 0, 0, None, ValueError),
            ("OWL/XML", 0, None, 0, ValueError),
        ):
            with self.subTest(syntax=syntax, unread=unread, guessed=guessed, notes=notes):
                self.headers["documents"][0]["syntax"] = syntax
                row.update(unparsed=unread, guessed=guessed, guessed_annotations=notes)
                self.report["code"] = "axiom-unparsed" if unread else None
                if code is ValueError:
                    with self.assertRaises(ValueError):
                        evidence.combine(self.headers, self.report)
                else:
                    result = evidence.combine(self.headers, self.report)
                    self.assertEqual((result["stop"] or {}).get("code"), code)

    def test_what_the_count_of_unread_statements_covers(self):
        """Two values beside the count of an OWL/XML file. The readings of earlier versions lack them."""
        row = self.report["documents"][0]
        covers, tag = "unparsed_covers_file", "unparsed_includes_opening_tag"
        for syntax, unread, more, valid in (
            ("OWL/XML", 0, {covers: True, tag: False}, True), ("OWL/XML", 2, {covers: True, tag: True}, True),
            ("OWL/XML", 2, {}, True), ("OWL/XML", 0, {covers: True, tag: True}, False),
            ("OWL/XML", 2, {covers: False, tag: False}, False), ("OWL/XML", 2, {covers: True}, False),
            ("OWL/XML", 2, {tag: True}, False), ("OWL/XML", 2, {covers: 1, tag: False}, False),
            ("OWL/XML", 2, {covers: True, tag: None}, False), ("OWL/XML", None, {covers: True, tag: False}, False),
            ("Turtle", 0, {covers: True, tag: False}, False),
        ):
            with self.subTest(syntax=syntax, unread=unread, more=more):
                report = deepcopy(self.report)
                self.headers["documents"][0]["syntax"] = syntax
                known = {"guessed": None, "guessed_annotations": None} if syntax == "OWL/XML" else {}
                report["documents"][0] = {**row, **known, "unparsed": unread, **more}
                report["code"] = "axiom-unparsed" if unread else None
                if valid:
                    result = evidence.combine(self.headers, report)
                    self.assertEqual(result["owl"]["documents"][0] | more, result["owl"]["documents"][0])
                else:
                    with self.assertRaises(ValueError):
                        evidence.combine(self.headers, report)
        # Where the axiom reader stopped, the count can be that of a part. At the file of an XML stop it always is.
        self.headers["documents"][0]["syntax"] = "OWL/XML"
        for code, stop, part in (("axiom-parse", {}, True), ("axiom-parse", {}, False),
                                 ("axiom-xml-limit", {"xml_stop_index": 0}, True),
                                 ("axiom-xml-limit", {"xml_stop_index": 0}, False),
                                 ("axiom-xml-limit", {"xml_stop_index": 1}, False)):
            with self.subTest(code=code, stop=stop, part=part):
                report = deepcopy(self.report)
                self.headers["documents"][1]["syntax"] = "OWL/XML"
                report.update(code=code, root_alone=False, with_imports=False, closure_axioms=None, **stop)
                for each in report["documents"]:
                    each.update(ontology_iri=None, version_iri=None, imports=[], undeclared_annotations=None,
                                **{key: None for key in ("axioms", "logical_axioms", "unparsed", "guessed",
                                                         "guessed_annotations", "file_names")})
                report["documents"][0].update({"unparsed": 1, covers: not part, tag: False})
                if stop.get("xml_stop_index") == 0 and not part:
                    with self.assertRaises(ValueError):
                        evidence.combine(self.headers, report)
                else:
                    result = evidence.combine(self.headers, report)
                    self.assertEqual(result["owl"]["documents"][0][covers], not part)

    def test_name_that_no_record_can_hold_makes_the_readers_disagree(self):
        """The axiom reader can make one out of a faulty reference. It is no fault of the catalog."""
        reader = axioms.StructuralReader(Path("reader.jar"))
        for name in ("//a.example:x/b", "1a:b", "http:/leaf", "", "http://example.org/a?b", "../o", "http://[", "a b"):
            for key in ("ontology_iri", "version_iri", "imports"):
                with self.subTest(name=name, key=key):
                    report = deepcopy(self.report)
                    headers = deepcopy(self.headers)
                    row, doc = report["documents"][0], headers["documents"][0]
                    headers["version_iri"] = doc["version_iri"] = row["version_iri"] = f"{ROOT}/v1"
                    row[key] = [name] if key == "imports" else name
                    self.assertIs(reader._checked(report), report)
                    self.assertEqual(row[key], [] if key == "imports" and "?" not in name else
                                     ["http://example.org/a"] if key == "imports" else None)
                    report.update(code="axiom-scope", with_imports=False, closure_axioms=None)
                    result = evidence.combine(headers, report)
                    self.assertEqual(result["stop"]["code"], "reader-disagreement")

    def test_names_that_owl_api_would_complete_otherwise_are_counted(self):
        row = self.report["documents"][0]
        for syntax, value, valid in (("OWL/XML", 3, True), ("OWL/XML", 0, False), ("OWL/XML", -1, False),
                                     ("OWL/XML", True, False), ("OWL/XML", None, False), ("Turtle", 3, False)):
            with self.subTest(syntax=syntax, value=value):
                self.headers["documents"][0]["syntax"] = syntax
                row["name_uses_resolved_otherwise"] = value
                if valid:
                    result = evidence.combine(self.headers, self.report)
                    self.assertEqual(result["owl"]["documents"][0]["name_uses_resolved_otherwise"], value)
                else:
                    with self.assertRaises(ValueError):
                        evidence.combine(self.headers, self.report)

    def test_what_was_found_stays_told_when_the_axiom_reader_then_stops(self):
        row = self.report["documents"][0]
        self.report.update(code="axiom-parse", root_alone=False, with_imports=False, closure_axioms=None)
        row.update({key: None for key in ("ontology_iri", "version_iri", "axioms", "logical_axioms", "guessed",
                                          "guessed_annotations", "file_names", "undeclared_annotations")}, imports=[])
        self.report["documents"][1]["undeclared_annotations"] = None
        for syntax, valid in (("OWL/XML", True), ("Turtle", False)):
            with self.subTest(syntax=syntax):
                self.headers["documents"][0]["syntax"] = syntax
                row.update(unparsed=1, unparsed_examples=["<SubclassOf>"])
                if valid:
                    result = evidence.combine(self.headers, self.report)
                    self.assertEqual(result["stop"]["code"], "axiom-parse")
                    self.assertEqual(result["owl"]["documents"][0]["unparsed_examples"], ["<SubclassOf>"])
                else:
                    with self.assertRaises(ValueError):
                        evidence.combine(self.headers, self.report)

    def test_unexplained_header_stop_on_main_file_and_import(self):
        for address in (ROOT, LEAF):
            with self.subTest(address=address):
                source = Practice()
                source.routes[address] = (200, b'<broken></broken>')
                result = inspect(ROOT, source)
                stop = result["stop"]
                self.assertEqual(stop["code"], "header-reader-stop")
                self.assertEqual("imported file" in stop["where"], address == LEAF)
                self.assertIn("unknown", stop["cause"])
                self.assertIn("maintainers", stop["actor"])
                self.assertIn("publisher can check the file", stop["actor"])
                self.assertIn("the file or the reader", stop["cause"])
                self.assertIn("syntax", stop["remedy"])
                self.assertEqual(evidence.validate(result, ROOT), result)
                result["documents"][-1]["stop"]["actor"] = "The publisher can make this change."
                with self.assertRaises(ValueError):
                    evidence.validate(result, ROOT)

    def test_no_name_in_the_axiom_report_holds_a_query(self):
        self.report.update(with_imports=False, closure_axioms=None, code="axiom-scope")
        for doc in self.report["documents"]:
            doc.update(undeclared_annotations=None)
        for field, value in (("ontology_iri", ROOT + "?a"), ("version_iri", ROOT + "?a#v"), ("imports", [LEAF + "?a"])):
            with self.subTest(field=field):
                report = evidence.decode(evidence.packed(self.report))
                evidence.combine(self.headers, report)
                report["documents"][0][field] = value
                with self.assertRaises(ValueError):
                    evidence.combine(self.headers, report)

    def test_same_files_and_readings(self):
        result = evidence.combine(self.headers, self.report)
        self.assertEqual(evidence.validate(result, ROOT)["outcome"], "complete")
        with self.assertRaises(ValueError):
            evidence.validate(self.headers, ROOT)

    def test_axiom_reader_may_take_another_header_of_the_same_file(self):
        """The header reader takes one by a rule, and the record names the others."""
        another, stranger = "https://files.example/another", "https://files.example/stranger"
        main, row = self.headers["documents"][0], self.report["documents"][0]
        for label, chosen, name, version, imports, code in (
            ("another header of the file", main["ontology_iri"], another, None, main["imports"], None),
            ("the version of that header", main["ontology_iri"], another, another + "/1", main["imports"], None),
            ("a name that the file does not declare", main["ontology_iri"], stranger, None, main["imports"],
             "reader-disagreement"),
            ("the same header in another version", main["ontology_iri"], main["ontology_iri"], another + "/1",
             main["imports"], "reader-disagreement"),
            ("an import of the other header alone", main["ontology_iri"], another, None, [*main["imports"], ROOT],
             "reader-disagreement"),
            ("no header was chosen", None, another, None, main["imports"], "reader-disagreement"),
        ):
            with self.subTest(label=label):
                headers, report = deepcopy(self.headers), deepcopy(self.report)
                for doc in (headers, headers["documents"][0]):
                    doc["ontology_iri"] = chosen
                headers["documents"][0]["other_headers"] = [another]
                report["documents"][0].update(ontology_iri=name, version_iri=version, imports=sorted(imports))
                result = evidence.combine(headers, report)
                self.assertEqual((result["stop"] or {}).get("code"), code)
                self.assertEqual(result["outcome"], "incomplete" if code else "complete")
                self.assertEqual(result["ontology_iri"], chosen)
                self.assertEqual(evidence.successful(result, chosen), not code)
        # A record whose stop names only a limit can still hold a disagreement. It supports no listing either.
        report = deepcopy(self.report)
        report["code"], report["documents"][0]["undeclared_annotations"] = "axiom-guessed", 1
        hidden = evidence.combine(self.headers, report)
        self.assertTrue(evidence.successful(hidden, main["ontology_iri"]))
        hidden["owl"]["documents"][0]["ontology_iri"] = stranger
        self.assertFalse(evidence.successful(hidden, main["ontology_iri"]))
        # Another header of the same file hides nothing.
        hidden["documents"][0]["other_headers"] = [another]
        hidden["owl"]["documents"][0]["ontology_iri"] = another
        self.assertTrue(evidence.successful(hidden, main["ontology_iri"]))

    def test_header_and_import_disagreements(self):
        for field, value in [("ontology_iri", LEAF), ("version_iri", None), ("imports", [])]:
            report = deepcopy(self.report)
            report["documents"][0][field] = value
            result = evidence.combine(self.headers, report)
            self.assertEqual(result["stop"]["code"], "reader-disagreement")
            self.assertEqual(evidence.validate(result, ROOT)["outcome"], "incomplete")

    def test_incomplete_and_refused(self):
        for field, value, reason in [("unparsed", 1, "axiom-unparsed"), ("guessed", 1, "axiom-guessed"),
                                     ("axioms", 0, "empty-ontology")]:
            report = deepcopy(self.report)
            report["documents"][0][field] = value
            if field == "guessed":
                report["documents"][0]["guessed_annotations"] = 1
            if field == "axioms":
                report["documents"][1]["axioms"] = 0
                report["closure_axioms"] = 0
            result = evidence.combine(self.headers, report)
            self.assertEqual(result["stop"]["code"], reason)
            self.assertNotEqual(result["outcome"], "complete")

    def test_only_the_file_with_local_names_loses_its_examples(self):
        source = Practice()
        path = "/" + "Users/sample/leaf.owl#note"
        source.routes[LEAF] = 200, turtle(LEAF) + f'<> <{path}> "Note" .'.encode()
        headers = inspect(ROOT, source)
        report = answer(headers["documents"])
        root, leaf = report["documents"]
        root.update(guessed=1, guessed_examples=["<urn:test:tree>"])
        name = f"<{ORIGIN}{path}>"
        leaf.update(guessed=3, guessed_examples=[name], unparsed=2, unparsed_examples=[name],
                    undeclared_annotations=1, undeclared_examples=[name])
        result = evidence.combine(headers, report)
        main, imported = result["owl"]["documents"]
        self.assertEqual(main, root)
        self.assertEqual(imported, dict(leaf, guessed_examples=[], unparsed_examples=[], undeclared_examples=[]))
        self.assertNotIn(b"sample", evidence.packed(result))
        self.assertEqual(evidence.validate(result, ROOT), result)
        imported["guessed_examples"] = [name]
        with self.assertRaises(ValueError):
            evidence.validate(result, ROOT)

    def test_encoding_of_a_file_is_recorded_with_what_it_explains(self):
        def check(raw):
            source = Practice()
            source.routes[ROOT] = 200, raw
            return inspect(ROOT, source)

        says = '<?xml version="1.0" encoding="{}"?>'.format
        body = f'<Ontology xmlns="http://www.w3.org/2002/07/owl#" ontologyIRI="{ROOT}"/>'
        self.assertNotIn("encoding", check((says("windows-1252") + body).encode())["documents"][0])
        headers = check((says("UTF-16") + body).encode("utf-16"))
        result = evidence.combine(headers, answer(headers["documents"]))
        self.assertEqual(result["documents"][0]["encoding"], "UTF-16LE")
        self.assertEqual(evidence.validate(result, ROOT), result)
        row = result["documents"][0]
        validate_documents([row], ROOT)
        for changes in ({"encoding": "UTF-8"}, {"encoding": "Shift_JIS"}, {"encoding": None}, {"syntax": "Turtle"},
                        {"html_tags": True}, {"xml_declaration": "not-first"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_documents([dict(row, **changes)], ROOT)

        turtle = f"<{ROOT}> a <http://www.w3.org/2002/07/owl#Ontology> . # für"
        conflict = "The file is not in the encoding that it states, or in UTF-8 where it states none."
        none = "A line of the file looks like an XML declaration and is none by the rules of XML."
        for raw, facts, code, cause, remedy in (
            ((says("Shift_JIS") + "<木/>").encode("shift_jis"), {"encoding": "Shift_JIS"}, "encoding-not-read",
             "The file states the encoding “Shift_JIS”. The catalog’s readers do not read it.", "Review support"),
            ((says("x" * 41) + body).encode(), {}, "encoding-not-read",
             "The catalog’s readers do not read the encoding that this file states.",
             "save the file in UTF-8 and let its XML declaration name UTF-8"),
            ((says("GBK") + body).encode("utf-8-sig"), {"encoding": "GBK"}, "encoding-conflict",
             conflict, "let the declaration name UTF-8"),
            ((body + "<!-- für -->").encode("utf-16-le"), {}, "encoding-conflict", conflict,
             "let the declaration name UTF-8"),
            (turtle.encode("latin-1"), {}, "encoding-conflict", conflict, "Save the file in UTF-8."),
            (("\n" + says("ISO-8859-1") + body).encode(), {"xml_declaration": "not-first"}, "xml-declaration", none,
             "the very first thing in the file"),
            (('<?xml encoding="UTF-8"?>' + body).encode(), {"xml_declaration": "no-version"}, "xml-declaration", none,
             'in the form <?xml version="1.0" encoding="NAME"?>, where NAME is the name of the file’s encoding. It '
             'begins with a letter and holds only letters, digits, and the signs . _ - . Or remove the declaration if'),
            (b"<h1>Not found</h1>", {"html_tags": True}, "parse-failed", "The reader could not parse the document.",
             "Check the file’s syntax"),
        ):
            with self.subTest(code=code, facts=facts):
                stopped = check(raw)
                row = stopped["documents"][0]
                self.assertEqual((stopped["stop"]["code"], stopped["stop"]["cause"]), (code, cause))
                self.assertIn(remedy, stopped["stop"]["remedy"])
                found = {key: row[key] for key in ("encoding", "xml_declaration", "html_tags") if key in row}
                self.assertEqual(found, facts)
                self.assertTrue(evidence.has_file(stopped))
                self.assertEqual(evidence.validate(stopped, ROOT), stopped)
                # The row holds only what belongs to its stop, and where the stop repeats a fact both say the same.
                for other in ({"html_tags": False}, {"encoding": "<b>"}, {"encoding": "x-other"} if code not in (
                        "encoding-conflict",) else {"xml_declaration": "other-form"}, {"xml_declaration": "none"}):
                    with self.assertRaises(ValueError):
                        evidence.validate(dict(stopped, documents=[dict(row, **other)]), ROOT)
        stop = explain("encoding-not-read", detail={"encoding": "<b>"})
        with self.assertRaises(ValueError):
            evidence.validate(dict(stopped, stop=stop, documents=[dict(row, encoding="<b>", stop=stop)]), ROOT)

    def test_when_two_files_name_one_ontology(self):
        secure = ROOT.replace("http:", "https:")
        for name in (ROOT, secure, secure + "/", ROOT + "#", ROOT.replace("example", "EXAMPLE")):
            self.assertTrue(evidence.same_ontology(ROOT, name), name)
        for name in (None, LEAF, ROOT.replace("grove", "Grove"), ROOT + "/more", "urn:example:grove"):
            self.assertFalse(evidence.same_ontology(ROOT, name), name)
        self.assertTrue(evidence.same_ontology(None, None))
        result = evidence.combine(self.headers, self.report)
        self.assertTrue(evidence.successful(result, secure))

    def test_undeclared_annotation_separate_from_metadata(self):
        self.report["documents"][0].update(undeclared_annotations=1, undeclared_examples=["<urn:test:label>"])
        result = evidence.combine(self.headers, self.report)
        self.assertEqual(result["outcome"], "incomplete")
        self.assertTrue(evidence.successful(result, ROOT))
        self.assertFalse(evidence.successful(result, LEAF))
        self.assertEqual(evidence.validate(result, ROOT)["stop"]["code"], "axiom-guessed")
        result["owl"]["documents"][0]["undeclared_examples"] = ["file:///tmp/data"]
        with self.assertRaises(ValueError):
            evidence.validate(result, ROOT)

    def test_usable_axioms_in_a_partial_download(self):
        fixture = Practice()
        fixture.routes.pop(LEAF)
        headers = inspect(ROOT, fixture)
        report = answer(headers["documents"][:1])
        report.update(with_imports=False, closure_axioms=None, code="axiom-scope")
        report["documents"][0]["undeclared_annotations"] = None
        result = evidence.combine(headers, report)
        self.assertEqual(result["stop"]["code"], "status-not-200")
        self.assertFalse(evidence.successful(result, ROOT))
        self.assertEqual(evidence.validate(result, ROOT)["outcome"], "incomplete")

    def test_invalid_records(self):
        base = evidence.combine(self.headers, self.report)
        for field, value in [("approved", True), ("ontology_iri", LEAF), ("fingerprint", "0" * 64),
                             ("extra", "hidden"), ("checked_at", "invalid"), ("readers", [])]:
            with self.assertRaises(ValueError):
                evidence.validate(dict(base, **{field:value}), ROOT)
        for field, value in [("root_alone", False), ("with_imports", False),
                             ("closure_axioms", True), ("owlapi_version", "0.1")]:
            with self.assertRaises(ValueError):
                evidence.validate(dict(base, owl=dict(self.report, **{field:value})), ROOT)
        with self.assertRaises(ValueError):
            evidence.validate(base, LEAF)

    def test_unread_transfer(self):
        fixture = Practice()
        fixture.routes.pop(LEAF)
        result = inspect(ROOT, fixture)
        self.assertEqual(evidence.validate(result, ROOT)["outcome"], "refused")
        result["stop"]["cause"] = "other"
        with self.assertRaises(ValueError):
            evidence.validate(result, ROOT)

    def test_transfer_bytes_cannot_change_before_the_second_read(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            docs = collect(ROOT, root, Practice())["documents"]
            self.assertEqual(len(axioms.payload(root, docs).splitlines()), 2)
            (root / "1" / "document").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                axioms.payload(root, docs)

    def test_reader_requires_isolation_and_a_pinned_distribution(self):
        with TemporaryDirectory() as temp:
            jar = Path(temp) / "test.jar"
            jar.write_bytes(b"invalid distribution")
            with patch("ontology_catalog.axioms.subprocess.run") as runner:
                with patch("ontology_catalog.axioms.sys.platform", "linux"), patch(
                    "ontology_catalog.axioms.socket.if_nameindex", return_value=[(1, "eth0")]
                ), patch.object(axioms, "_check_jar") as pin:
                    with self.assertRaises(ValueError):
                        with axioms.StructuralReader(jar):
                            self.fail()
                pin.assert_not_called()
                with patch("ontology_catalog.axioms.check_isolation"):
                    with self.assertRaises(ValueError):
                        with axioms.StructuralReader(jar):
                            self.fail()
                runner.assert_not_called()

    def test_isolation_checked_again_at_each_read(self):
        with TemporaryDirectory() as temp, patch.object(axioms.subprocess, "run") as call:
            reader = axioms.StructuralReader(Path(temp) / "example.jar")
            with patch.object(axioms, "check_isolation", side_effect=PermissionError) as guard:
                with self.assertRaises(axioms.StepFault) as stop:
                    reader(Path(temp), [])
                self.assertEqual(stop.exception.args, ("not-isolated",))
                guard.assert_called_once()
            call.assert_not_called()

    def test_java_source_encoding_is_independent_of_the_runner_locale(self):
        with patch.object(axioms, "check_isolation"), patch.object(axioms, "_check_jar"), patch.object(
            axioms.subprocess, "run"
        ) as run:
            with axioms.StructuralReader(Path("example.jar")):
                command = run.call_args.args[0]
                self.assertEqual(command[0], "javac")
                self.assertEqual(command[command.index("-encoding") + 1], "UTF-8")

    def test_imports_that_differ_only_in_a_query_are_reported_once(self):
        """The axiom reader reports the imports of every header in a file, and the header reader those of one."""
        row = {"ontology_iri": ROOT, "version_iri": None, "imports": [LEAF + "?b", ROOT + "/x", LEAF + "?a"]}
        done = CompletedProcess([], 0, stdout=evidence.packed({"documents": [row]}))
        with TemporaryDirectory() as folder, patch.object(axioms, "check_isolation"), patch.object(
            axioms, "_check_jar"
        ), patch.object(axioms.subprocess, "run", return_value=done):
            with axioms.StructuralReader(Path("example.jar")) as reader:
                self.assertEqual(reader(Path(folder), [])["documents"][0]["imports"], [ROOT + "/x", LEAF])

    def test_loopback_alone_does_not_prove_the_runner_has_no_route(self):
        with patch.object(axioms.sys, "platform", "linux"), patch.object(
            axioms.socket, "if_nameindex", return_value=[(1, "lo")]
        ), patch.object(axioms.socket, "socket") as sock:
            probe = sock.return_value.__enter__.return_value
            probe.connect_ex.return_value = 0
            with self.assertRaises(ValueError):
                axioms.check_isolation()
            probe.connect_ex.assert_called_once()

    def test_duplicate_keys_and_numeric_forms(self):
        for raw in [b'{"a":1,"a":2}', b'{"a":1.0}', b'{"a":NaN}', b'{"a":Infinity}']:
            with self.assertRaises(ValueError):
                evidence.decode(raw)
