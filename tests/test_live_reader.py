"""Exercise the pinned Java reader in isolation with invented documents only."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import SkipTest, TestCase

from ontology_catalog import axioms, evidence, header, reading
from ontology_catalog.fetch import shown
from tests.practice import LEAF, ORIGIN, ROOT, Practice, turtle
from tests.test_reader_versions import AXIOM_READER, FILES, written


# The test command sets this explicitly. Never search the host for a reader.
ROBOT: Path | None = None

_OWL = "http://www.w3.org/2002/07/owl#"
_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
_RDFS = "http://www.w3.org/2000/01/rdf-schema#"


def _declarations(address):
    return f"""@prefix owl: <{_OWL}> .
<{address}> a owl:Ontology .
<{address}#touches> a owl:ObjectProperty .
<{address}#note> a owl:AnnotationProperty .
""".encode()


def _uses(address, source):
    # Both property declarations are in the imported document alone.
    return f"""@prefix owl: <{_OWL}> .
<{address}> a owl:Ontology ; owl:imports <{source}> .
<{address}#x> a owl:NamedIndividual .
<{address}#y> a owl:NamedIndividual .
<{address}#x> <{source}#touches> <{address}#y> .
<{address}#x> <{source}#note> "At the edge" .
""".encode()


class Discreet(Practice):
    """Leave a query out of the record, as the real transport does, and hand on the full address for the readers."""

    def fetch(self, address, **options):
        response, clean = super().fetch(address, **options), shown(address)
        omitted = {"address": clean, "query_omitted": clean != address}
        return dict(response, asked=clean, answered=clean, base=address, query_omitted=clean != address,
                    hops=[dict(hop, **omitted) for hop in response["hops"]])


class LiveReader(TestCase):
    @classmethod
    def setUpClass(cls):
        if ROBOT is None:
            raise SkipTest("no Java reader at hand")
        cls.reader = cls.enterClassContext(axioms.StructuralReader(ROBOT))

    def inspect(self, files):
        """Require exact request order and pass the same files to both readers."""
        transport = Discreet()
        transport.routes = {url: (200, body) for url, body in files.items()}
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            headers = reading.collect(ROOT, folder, transport)
            self.assertEqual(transport.asked, list(files))
            self.assertIsNone(headers["stop"])
            docs = headers["documents"]
            self.assertEqual([doc["sha256"] for doc in docs],
                             [sha256(body).hexdigest() for body in files.values()])
            report = type(self).reader(folder, docs)
        result = evidence.combine(headers, report)
        result["checked_at"] = reading.utc_now()
        self.assertEqual(evidence.validate(result, ROOT), result)
        return result

    def test_the_axiom_reader_says_what_its_version_says(self):
        said = {}
        for name in FILES:
            transport = Discreet()
            transport.routes = {ROOT: (200, written(name))}
            with TemporaryDirectory() as temporary:
                docs = reading.collect(ROOT, Path(temporary), transport)["documents"]
                if docs[0]["syntax"]:
                    said[name] = evidence.digest(type(self).reader(Path(temporary), docs))[:16]
        self.assertEqual(said, AXIOM_READER[evidence.READER["reader_version"]],
                         "The axiom reader has changed. Give it the next version and a new line in test_reader_versions.py.")

    def complete(self, files, expected, total):
        result = self.inspect(files)
        report = result["owl"]
        self.assertEqual(result["outcome"], "complete", (result["stop"], report))
        self.assertIsNone(result["stop"])
        self.assertIsNone(report["code"])
        self.assertTrue(report["root_alone"])
        self.assertTrue(report["with_imports"])
        self.assertEqual(report["closure_axioms"], total)
        self.assertEqual([(r["axioms"], r["logical_axioms"]) for r in report["documents"]], expected)
        self.assertTrue(evidence.successful(result, result["ontology_iri"]))
        for first, second in zip(result["documents"], report["documents"], strict=True):
            self.assertEqual(second["file_names"], 0)
            for key in ("ontology_iri", "version_iri", "imports"):
                self.assertEqual(second[key], first[key])
            if first["syntax"] == "OWL/XML":
                for key in ("unparsed", "guessed", "guessed_annotations"):
                    self.assertIsNone(second[key])
            else:
                self.assertEqual(second["unparsed"], 0)
                self.assertEqual(second["guessed_annotations"], 0)
        return result

    def test_same_axioms_in_three_syntaxes(self):
        # Root declares two classes and one subclass axiom. The leaf adds
        # one distinct class. Neither imports nor headers count as axioms.
        root_turtle = turtle(ROOT, [LEAF]) + f"""
<{ROOT}#Sapling> a owl:Class ; <{_RDFS}subClassOf> <{ROOT}#Tree> .
""".encode()
        root_rdf = f"""<rdf:RDF xmlns:rdf="{_RDF}" xmlns:owl="{_OWL}" xmlns:rdfs="{_RDFS}"
    xml:base="{ROOT}#">
  <owl:Ontology rdf:about="{ROOT}"><owl:imports rdf:resource="{LEAF}"/></owl:Ontology>
  <owl:Class rdf:about="#Tree"/>
  <owl:Class rdf:about="#Sapling"><rdfs:subClassOf rdf:resource="#Tree"/></owl:Class>
</rdf:RDF>""".encode()
        root_owl = f"""<Ontology xmlns="{_OWL}" ontologyIRI="{ROOT}">
  <Import>{LEAF}</Import>
  <Declaration><Class IRI="{ROOT}#Tree"/></Declaration>
  <Declaration><Class IRI="{ROOT}#Sapling"/></Declaration>
  <SubClassOf><Class IRI="{ROOT}#Sapling"/><Class IRI="{ROOT}#Tree"/></SubClassOf>
</Ontology>""".encode()
        leaf_owl = f"""<Ontology xmlns="{_OWL}" ontologyIRI="{LEAF}">
  <Declaration><Class IRI="{LEAF}#Tree"/></Declaration>
</Ontology>""".encode()
        for syntax, root, leaf in (
            ("Turtle", root_turtle, turtle(LEAF)),
            ("RDF/XML", root_rdf, leaf_owl),
            ("OWL/XML", root_owl, turtle(LEAF)),
        ):
            with self.subTest(syntax=syntax):
                result = self.complete({ROOT: root, LEAF: leaf}, [(3, 1), (1, 0)], 4)
                self.assertEqual(result["syntax"], syntax)
                self.assertEqual(result["ontology_iri"], ROOT)
                self.assertEqual(result["imports"], [LEAF])
                self.assertEqual(result["owl"]["documents"][1]["ontology_iri"], LEAF)

    def test_turtle_is_read_in_every_spelling(self):
        """OWL API's own Turtle parser fails on all of these but the first. The header reader and ROBOT read them."""
        body = (f"@prefix owl: <{_OWL}> .\n@prefix rdfs: <{_RDFS}> .\n@prefix : <{ROOT}#> .\n"
                f'<{ROOT}> a owl:Ontology .\n:Tree a owl:Class ; rdfs:label "tree" .\n')
        for label, text in (
            ("as most files write it", body),
            ("PREFIX", body.replace("@prefix", "PREFIX").replace("> .\n", ">\n", 3)),
            ("BASE", f"BASE <{ORIGIN}/>\n" + body.replace(f"<{ORIGIN}/", "<")),
            ("two semicolons in a row", body.replace(" ; ", " ;; ")),
        ):
            with self.subTest(label=label):
                self.complete({ROOT: text.encode()}, [(2, 0)], 2)
        for name in ("a%20b", "a:b", "a\U0001F333"):
            with self.subTest(name=name):
                row = self.inspect({ROOT: (body + f':Tree :{name} "Green" .').encode()})["owl"]["documents"][0]
                self.assertEqual((row["axioms"], row["undeclared_examples"]), (3, [f"<{ROOT}#{name}>"]))

    def test_label_of_a_blank_node_holds_in_one_turtle_file_alone(self):
        oak = "_:b a <{0}#Tree> , <" + _OWL + "NamedIndividual> ; <{0}#note> \"Green\" ."
        files = {ROOT: turtle(ROOT, [LEAF]) + oak.format(ROOT).encode(), LEAF: turtle(LEAF) + oak.format(ROOT).encode()}
        result = self.inspect(files)
        rows = result["owl"]["documents"]
        self.assertEqual(rows[0]["axioms"], rows[1]["axioms"])
        self.assertEqual(result["owl"]["closure_axioms"], rows[0]["axioms"] + rows[1]["axioms"])

    def test_relative_names_in_turtle_rest_on_the_address_of_the_file(self):
        """OWL API's own parser would put each of them behind the last slash of the base.

        Then the two readers would disagree about a sound file that names itself by '<>', and it could not be listed.
        """
        body = '{0} a owl:Ontology .\n{1} a owl:AnnotationProperty .\n{2} a owl:Class ; {3} "Green" .\n'
        full = [f"<{ROOT}>", f"<{ROOT}#note>", f"<{ROOT}#Tree>", f"<{ROOT}#note>"]
        short = [name.replace(ROOT, "") for name in full]
        last = ROOT.rpartition("/")[2]
        for label, directives, names in (
            ("all names in full", "", full),
            ("only the file itself", "", [short[0], *full[1:]]),
            ("all names relative", "", short),
            ("a declared base", f"@base <{ROOT}#> .\n", short),
            ("a base that rests on another", f"@base <{ORIGIN}/a/b/> .\n@base <../../{last}> .\n", short),
            ("a name relative, others with a prefix", f"@prefix : <{ROOT}#> .\n", [full[0], short[1], ":Tree", ":note"]),
            ("a relative prefix", "@prefix : <#> .\n", [short[0], full[1], ":Tree", ":note"]),
        ):
            with self.subTest(label=label):
                text = f"@prefix owl: <{_OWL}> .\n" + directives + body.format(*names)
                result = self.complete({ROOT: text.encode()}, [(3, 0)], 3)
                self.assertEqual(result["ontology_iri"], ROOT)
                self.assertEqual(result["owl"]["documents"][0]["undeclared_annotations"], 0)

    def used(self, base, names):
        """Use some names as properties that nobody declares. Return them as the axiom reader completes them."""
        uses = "".join(f' ; <{name}> "Green"' for name in names)
        text = (f"@prefix owl: <{_OWL}> .\n<{ROOT}> a owl:Ontology .\n@base <{base}> .\n"
                f"<{ROOT}#Tree> a owl:Class{uses} .\n")
        return self.inspect({ROOT: text.encode()})["owl"]["documents"][0]["undeclared_examples"]

    def test_examples_of_the_standard_for_relative_names(self):
        """RFC 3986, section 5.4, but for the names with a query, which no report shows."""
        for examples in ({
            "g": "http://a/b/c/g", "./g": "http://a/b/c/g", "g/": "http://a/b/c/g/", "/g": "http://a/g",
            "//g": "http://g", "g#s": "http://a/b/c/g#s", ";x": "http://a/b/c/;x", "g;x": "http://a/b/c/g;x",
            ".": "http://a/b/c/",
            "..": "http://a/b/", "../g": "http://a/b/g", "../..": "http://a/", "../../g": "http://a/g",
        }, {
            "../../../../g": "http://a/g", "/./h": "http://a/h", "/../i": "http://a/i", "g.": "http://a/b/c/g.",
            ".g": "http://a/b/c/.g", "g..": "http://a/b/c/g..", "..g": "http://a/b/c/..g", "./../g": "http://a/b/g",
            "./g/.": "http://a/b/c/g/", "g/./h": "http://a/b/c/g/h", "g/../h": "http://a/b/c/h",
            "g;x=1/./y": "http://a/b/c/g;x=1/y", "g;x=1/../y": "http://a/b/c/y", "g#s/../x": "http://a/b/c/g#s/../x",
        }):
            expected = sorted({f"<{iri}>" for iri in examples.values()})
            self.assertEqual(self.used("http://a/b/c/d;p?q", examples), expected)

    def test_both_readers_complete_a_relative_name_alike(self):
        names = ["#a", "part", "./part/x", "../part", "../../up", "/root", "//files.example.org/part", "part/../other",
                 "a/b#c", "part/.", "..", "p%41rt", "a//b"]
        for base in (ROOT, ORIGIN + "/a/b/onto", ORIGIN + "/c/", "https://base.example.org", ORIGIN + "/d#e"):
            with self.subTest(base=base):
                expected = {f"<{header._resolve(base, name)}>" for name in names}
                self.assertEqual(self.used(base, names), sorted(expected))

    def test_base_that_is_no_web_address(self):
        text = (f"@prefix owl: <{_OWL}> .\n@base <urn:example:onto#old> .\n"
                "<> a owl:Ontology ; owl:versionIRI <#v1> .\n<#Tree> a owl:Class .\n")
        result = self.complete({ROOT: text.encode()}, [(1, 0)], 1)
        self.assertEqual(result["ontology_iri"], "urn:example:onto")
        self.assertEqual(result["version_iri"], "urn:example:onto#v1")

    def test_escapes_in_a_name_are_written_out(self):
        for name, iri in ((r"<#a\U0001F333>", ROOT + "#a\U0001F333"), (r"<#b\u00e4r>", ROOT + "#b\u00e4r"),
                          (r"<#a\U00000024b>", ROOT + "#a$b"), (r":v1\.2\-a", ROOT + "#v1.2-a"),
                          (r":a\'b\,c", ROOT + "#a'b,c")):
            with self.subTest(name=name):
                text = f"@prefix owl: <{_OWL}> .\n@prefix : <#> .\n{name} a owl:Ontology .\n:Tree a owl:Class .\n"
                self.assertEqual(self.complete({ROOT: text.encode()}, [(1, 0)], 1)["ontology_iri"], iri)

    def test_ill_formed_name_in_the_body_is_no_fault_of_the_catalog(self):
        head = f"@prefix owl: <{_OWL}> .\n<> a owl:Ontology .\n"
        # The first escape brings in a backslash. With it, the rest looks like an escape for a sign that does not exist.
        self.complete({ROOT: (head + f"<{ROOT}#a\\u005CU00110000> a owl:Class .").encode()}, [(1, 0)], 1)
        half = head + f'<#Tree> a owl:Class ; <{ROOT}#a\\uD83C> "Green" .'
        row = self.inspect({ROOT: half.encode()})["owl"]["documents"][0]
        self.assertEqual((row["undeclared_annotations"], row["undeclared_examples"]), (1, ["[name omitted]"]))

    def test_relative_import_keeps_its_query(self):
        """Without it the second pass would not find the file that the catalog supplied for this import."""
        name = LEAF.rpartition("/")[2] + "?part=1"
        text = f"@prefix owl: <{_OWL}> .\n<> a owl:Ontology ; owl:imports <{name}> .\n<#Tree> a owl:Class .\n"
        leaf = f"<{LEAF}> a <{_OWL}Ontology> .\n<#Leaf> a <{_OWL}Class> .\n"
        result = self.complete({ROOT: text.encode(), f"{LEAF}?part=1": leaf.encode()}, [(1, 0), (1, 0)], 2)
        self.assertEqual(result["imports"], [LEAF])

    def test_crash_of_a_parser_is_a_stop_of_the_file(self):
        """OWL API answers some mistakes with an exception of its own code. They are no fault of the catalog."""
        misspelt = f'<subClassOf><Class IRI="{ROOT}#Sapling"/><Class IRI="{ROOT}#Tree"/></subClassOf>'
        broken = f'<Ontology xmlns="{_OWL}" ontologyIRI="{{}}">{misspelt}{misspelt}</Ontology>'
        for label, body in (
            ("misspelt elements", broken.format(ROOT)),
            ("an annotated axiom without a target", f"""@prefix owl: <{_OWL}> . @prefix rdfs: <{_RDFS}> .
<{ROOT}> a owl:Ontology . <{ROOT}#Tree> a owl:Class .
[] a owl:Axiom ; owl:annotatedSource <{ROOT}#Tree> ; owl:annotatedProperty rdfs:subClassOf ; rdfs:comment "A" ."""),
        ):
            with self.subTest(label=label):
                result = self.inspect({ROOT: body.encode()})
                self.assertEqual((result["outcome"], result["stop"]["code"]), ("refused", "axiom-parse"))
        # A main file that stops the parser does not hide what its import holds.
        main = broken.format(ROOT).replace("<subClassOf>", f"<Import>{LEAF}</Import><subClassOf>", 1)
        result = self.inspect({ROOT: main.encode(), LEAF: turtle(LEAF)})
        self.assertEqual(result["stop"]["code"], "axiom-parse")
        self.assertEqual([row["axioms"] for row in result["owl"]["documents"]], [None, 1])
        # Here the main file is sound, and its own axioms stay on record.
        alone = turtle(ROOT, [LEAF]), broken.format(LEAF).encode()
        # Each of these two can be read by itself. Together they make OWL API trip over a label of two blank nodes.
        begin = f'<r:RDF xmlns:r="{_RDF}" xmlns:o="{_OWL}"><o:Ontology r:about="{{}}">'
        together = (begin.format(ROOT) + f"""<o:imports r:resource="{LEAF}"/></o:Ontology>
<o:Class r:about="{ROOT}#Leaf"/><o:Class r:about="{ROOT}#Tree"><o:complementOf r:nodeID="b"/></o:Class>
<r:Description r:nodeID="b"><o:someValuesFrom r:resource="{ROOT}#Leaf"/></r:Description></r:RDF>""").encode(), (
            begin.format(LEAF) + '</o:Ontology><o:TransitiveProperty r:nodeID="b"/></r:RDF>').encode()
        for label, files in (("the imported file", alone), ("both files together", together)):
            with self.subTest(label=label):
                result = self.inspect(dict(zip((ROOT, LEAF), files)))
                self.assertEqual((result["outcome"], result["stop"]["code"]), ("incomplete", "axiom-parse"))
                self.assertEqual("each file by itself" in result["stop"]["cause"], files is together)
                self.assertTrue(result["owl"]["root_alone"])
                self.assertFalse(result["owl"]["with_imports"])
                self.assertGreater(result["owl"]["documents"][0]["axioms"], 0)

    def test_file_that_declares_two_ontologies(self):
        """OWL API takes the first here, and the header reader the one at the address. Each reads the whole file."""
        text = (f"@prefix owl: <{_OWL}> .\n<{LEAF}> a owl:Ontology .\n"
                f"<{ROOT}> a owl:Ontology ; owl:versionIRI <{ROOT}/1> .\n<{ROOT}#Tree> a owl:Class .\n")
        result = self.inspect({ROOT: text.encode()})
        self.assertEqual((result["outcome"], result["stop"]), ("complete", None))
        self.assertEqual((result["ontology_iri"], result["version_iri"]), (ROOT, ROOT + "/1"))
        self.assertEqual(result["documents"][0]["other_headers"], [LEAF])
        self.assertEqual(result["owl"]["documents"][0]["ontology_iri"], LEAF)
        self.assertTrue(evidence.successful(result, ROOT))

    def test_xml_is_read_in_the_encoding_that_it_states(self):
        """Every letter of every encoding that the catalog reads is a class, and the last one names the ontology."""
        for encoding in reading.ENCODINGS:
            wide = encoding.startswith("UTF-16")
            letters = [chr(n) for n in (0xE4, 0xF6, 0x416, 0x6728, 0x1F333)] if wide else [
                sign for n in range(0xA1, 0x100) for sign in bytes([n]).decode(encoding, "ignore") if sign.isalpha()]
            if encoding == "GB2312":
                letters = [bytes([n, n]).decode(encoding) for n in range(0xB0, 0xD7)]
            # Other tables have other signs in the two places of GB2312 that hold these.
            name = ORIGIN + "/" + ("・―" if encoding == "GB2312" else "") + letters[-1]
            for body in (
                f'<r:RDF xmlns:r="{_RDF}" xmlns:o="{_OWL}"><o:Ontology r:about="{name}"/>' + "".join(
                    f'<o:Class r:about="{ROOT}#{sign}"/>' for sign in letters) + "</r:RDF>",
                f'<Ontology xmlns="{_OWL}" ontologyIRI="{name}">' + "".join(
                    f'<Declaration><Class IRI="{ROOT}#{sign}"/></Declaration>' for sign in letters) + "</Ontology>",
            ):
                with self.subTest(encoding=encoding, body=body[:6]):
                    raw = f'<?xml version="1.0" encoding="{encoding}"?>{body}'.encode(encoding)
                    result = self.complete({ROOT: raw}, [(len(letters), 0)], len(letters))
                    self.assertEqual((result["ontology_iri"], result["documents"][0]["encoding"]), (name, encoding))

    def test_utf8_ontology_and_version(self):
        name, version = ORIGIN + "/Bäume", ORIGIN + "/été"
        result = self.complete({ROOT: turtle(name, version=version)}, [(1, 0)], 1)
        row = result["owl"]["documents"][0]
        self.assertEqual((row["ontology_iri"], row["version_iri"]), (name, version))

    def assert_imported_types(self, row):
        # Two individuals, one object property assertion (logical), one annotation.
        self.assertEqual((row["axioms"], row["logical_axioms"]), (4, 1))
        for key in ("unparsed", "guessed", "guessed_annotations", "undeclared_annotations"):
            self.assertEqual(row[key], 0, (key, row))

    def test_direct_import_supplies_both_property_types(self):
        result = self.complete({ROOT: _uses(ROOT, LEAF), LEAF: _declarations(LEAF)},
                               [(4, 1), (2, 0)], 6)
        self.assert_imported_types(result["owl"]["documents"][0])

    def test_shared_import_before_and_after_its_user(self):
        a, b = ORIGIN + "/a", ORIGIN + "/b"
        for source, user in ((a, b), (b, a)):
            with self.subTest(declarations=source):
                # The root imports both. Only the user imports the declarations.
                bodies = {source: _declarations(source), user: _uses(user, source)}
                files = {ROOT: turtle(ROOT, [a, b]), a: bodies[a], b: bodies[b]}
                counts = {source: (2, 0), user: (4, 1)}
                result = self.complete(files, [(1, 0), counts[a], counts[b]], 7)
                rows = result["owl"]["documents"]
                self.assertEqual(rows[0]["imports"], [a, b])
                row = rows[list(files).index(user)]
                self.assertEqual(row["imports"], [source])
                self.assert_imported_types(row)

    def test_owl_xml_explicit_annotation_type_without_declaration(self):
        body = f"""<Ontology xmlns="{_OWL}" ontologyIRI="{ROOT}">
  <Declaration><Class IRI="{ROOT}#Tree"/></Declaration>
  <AnnotationAssertion>
    <AnnotationProperty IRI="{ROOT}#note"/><IRI>{ROOT}#Tree</IRI><Literal>Green</Literal>
  </AnnotationAssertion>
</Ontology>""".encode()
        result = self.complete({ROOT: body}, [(2, 0)], 2)
        self.assertEqual(result["owl"]["documents"][0]["undeclared_annotations"], 1)

    def test_implicit_annotation_in_an_import(self):
        body = turtle(LEAF) + f'<{LEAF}#Tree> <{LEAF}#note> "Green" .\n'.encode()
        result = self.inspect({ROOT: turtle(ROOT, [LEAF]), LEAF: body})
        self.assertEqual(result["outcome"], "incomplete")
        self.assertEqual(result["stop"]["code"], "axiom-guessed")
        self.assertIn("imported file", result["stop"]["where"])
        root, imported = result["owl"]["documents"]
        self.assertEqual(root["guessed_annotations"] + root["undeclared_annotations"], 0)
        self.assertEqual(imported["guessed_annotations"] + imported["undeclared_annotations"], 1)

    def test_import_fragments_do_not_require_another_download(self):
        for imports, declared in (([LEAF], LEAF + "#"), ([LEAF + "#", LEAF + "#Tree"], LEAF)):
            with self.subTest(imports=imports):
                leaf = f"<{declared}> a <{_OWL}Ontology> .\n<{LEAF}#Tree> a <{_OWL}Class> .\n".encode()
                files = {ROOT: turtle(ROOT, imports), LEAF: leaf}
                result = self.complete(files, [(1, 0), (1, 0)], 2)
                self.assertEqual(result["owl"]["documents"][0]["imports"], imports)
                self.assertEqual(result["owl"]["documents"][1]["ontology_iri"], declared)

    def test_import_without_a_header(self):
        body = f"<{LEAF}#Tree> a <{_OWL}Class> .\n".encode()
        result = self.complete({ROOT: turtle(ROOT, [LEAF]), LEAF: body}, [(1, 0), (1, 0)], 2)
        self.assertEqual(result["documents"][1]["import_note"], "no-header")
        self.assertIsNone(result["owl"]["documents"][1]["ontology_iri"])

    def test_cycle_does_not_consume_incomplete_property_information(self):
        root = _declarations(ROOT) + f"<{ROOT}> owl:imports <{LEAF}> .".encode()
        result = self.inspect({ROOT: root, LEAF: _uses(LEAF, ROOT)})
        self.assertEqual(result["outcome"], "incomplete")
        self.assertEqual(result["stop"]["code"], "axiom-cycle")
        self.assertFalse(result["owl"]["with_imports"])
        self.assertIsNone(result["owl"]["closure_axioms"])

    def test_anonymous_dependency_supplies_declarations(self):
        without_header = _declarations(LEAF).replace(f"<{LEAF}> a owl:Ontology .".encode(), b"")
        result = self.complete({ROOT: _uses(ROOT, LEAF), LEAF: without_header}, [(4, 1), (2, 0)], 6)
        self.assert_imported_types(result["owl"]["documents"][0])

    def test_owl_xml_ontology_annotation_is_explicit(self):
        file = f"""<Ontology xmlns="{_OWL}" ontologyIRI="{ROOT}">
  <Annotation><AnnotationProperty IRI="{ROOT}#note"/><Literal>Forest</Literal></Annotation>
  <Declaration><Class IRI="{ROOT}#Tree"/></Declaration>
</Ontology>""".encode()
        result = self.complete({ROOT: file}, [(1, 0)], 1)
        self.assertEqual(result["owl"]["documents"][0]["undeclared_annotations"], 1)

    def test_java_independently_refuses_external_declarations(self):
        # Collection would stop this XML at the first reader. Give the Java
        # guard its own direct check with an unused, non-retrievable identifier.
        body = f"""<!DOCTYPE rdf:RDF [<!ENTITY unused SYSTEM "urn:example:unused">]>
<rdf:RDF xmlns:rdf="{_RDF}" xmlns:owl="{_OWL}">
  <owl:Ontology rdf:about="{ROOT}"/>
</rdf:RDF>""".encode()
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "0").mkdir()
            (folder / "0" / "document").write_bytes(body)
            doc = {"asked": ROOT, "answered": ROOT, "syntax": "RDF/XML",
                   "sha256": sha256(body).hexdigest()}
            report = type(self).reader(folder, [doc])
        self.assertEqual(report["code"], "axiom-external-xml")
        self.assertEqual(report["xml_stop_index"], 0)
        self.assertFalse(report["root_alone"])
        self.assertFalse(report["with_imports"])
        self.assertIsNone(report["documents"][0]["axioms"])

    def test_xml_guard_identifies_the_file_after_an_earlier_parse_failure(self):
        # The malformed first file fails the SAX parse. The second trips the guard.
        # A third file remains unread, so neither the first nor last missing count locates the stop.
        for code, declaration in (
            ("axiom-external-xml", '<!ENTITY unused SYSTEM "urn:example:unused">'),
            ("axiom-xml-limit", '<!ENTITY % unused "unused">'),
        ):
            body = f'<!DOCTYPE rdf:RDF [{declaration}]><rdf:RDF xmlns:rdf="{_RDF}"/>'.encode()
            with self.subTest(code=code), TemporaryDirectory() as temporary:
                folder = Path(temporary)
                docs = []
                for i, data in enumerate((b"<unfinished>", body, b"<unread/>")):
                    (folder / str(i)).mkdir()
                    (folder / str(i) / "document").write_bytes(data)
                    address = f"{ORIGIN}/{i}"
                    docs.append({"asked": address, "answered": address, "syntax": "RDF/XML",
                                 "sha256": sha256(data).hexdigest()})
                report = type(self).reader(folder, docs)
                self.assertEqual(report["code"], code)
                self.assertEqual(report["xml_stop_index"], 1)
                self.assertTrue(all(row["axioms"] is None for row in report["documents"]))
