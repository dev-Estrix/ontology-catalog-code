"""Exercise the pinned Java reader in isolation with invented documents only.

Most tests here ask what the reader says of a file. One process of Java answers them all, one file after the other (see
Kept), since a start for each would take most of the time. A test of what a process does is marked with @own_process.
It gets a process for each reading, started as the program starts it, with the program's limits of time and memory. Such
are the limits of size and depth, declarations that are refused, files that stop a parser, and what one reading must
not learn from the one before.
"""

from contextlib import contextmanager, nullcontext, suppress
from functools import wraps
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Timer
from time import monotonic
from unittest import SkipTest, TestCase
from unittest.mock import patch

from ontology_catalog import axioms, evidence, header, reading
from ontology_catalog.fetch import shown
from tests.practice import LEAF, ORIGIN, ROOT, Practice, turtle
from tests.test_reader_versions import AXIOM_READER, FILES, written


# The test command sets this explicitly. Never search the host for a reader.
ROBOT: Path | None = None

_OWL = "http://www.w3.org/2002/07/owl#"
_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
_RDFS = "http://www.w3.org/2000/01/rdf-schema#"
_XSD = "http://www.w3.org/2001/XMLSchema#"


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


class Kept:
    """Takes the place of each start of the axiom reader, and asks one process for all of them. See Kept.java."""

    def __init__(self):
        self.start, self.process = subprocess.run, None

    def __call__(self, command, *, input=None, **options):
        if command[-1] != "ReadAxioms":
            return self.start(command, input=input, **options)
        if self.process is None:
            self.process = subprocess.Popen(
                [*command[:-1], str(Path(__file__).with_name("Kept.java").resolve())], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=options["cwd"], env=options["env"])
        began, size, answer = monotonic(), b"", b""
        with self.within(options["timeout"]):
            with suppress(BrokenPipeError):
                self.process.stdin.write(len(input).to_bytes(4) + input)
                self.process.stdin.flush()
                size = self.process.stdout.read(4)
                answer = self.process.stdout.read(int.from_bytes(size))
            if len(size) == 4 and len(answer) == int.from_bytes(size):
                return subprocess.CompletedProcess(command, 0, answer)
            code = self.end()
        if monotonic() - began >= options["timeout"]:
            raise subprocess.TimeoutExpired(command, options["timeout"])
        if not code:
            raise EOFError("The reply of the shared process was cut short")
        # As the reader itself ends where its memory is full.
        return subprocess.CompletedProcess(command, code, answer)

    @contextmanager
    def within(self, seconds):
        """Kill the process if this takes longer. Then no read of its output goes on, and no wait for its end."""
        watch = Timer(seconds, self.process.kill)
        watch.start()
        try:
            yield
        finally:
            watch.cancel()

    def end(self):
        if self.process:
            process, self.process = self.process, None
            with process, suppress(BrokenPipeError):
                process.stdin.close()
            return process.returncode
        return 0

    def finish(self, seconds=60):
        """After the last test. A process that ends in another way than it should has not answered as it should."""
        if self.process:
            with self.within(seconds):
                code = self.end()
            if code:
                raise ChildProcessError(f"The shared process ended with {code}")


def own_process(test):
    """Give each reading of this test a process of its own, as the program does."""
    @wraps(test)
    def alone(self):
        with self.alone():
            test(self)
    return alone


class SharedProcess(TestCase):
    """A stand-in for Java shows what the tests below rely on. It does what the request says."""
    SCRIPT = """import os, sys, time
while size := int.from_bytes(sys.stdin.buffer.read(4)):
    said = sys.stdin.buffer.read(size)
    if said == b"slow": time.sleep(60)
    if said == b"full": sys.exit(3)
    sys.stdout.buffer.write(len(said).to_bytes(4) + (said[:2] if said in (b"short", b"stays") else said))
    sys.stdout.flush()
    if said == b"short": sys.exit()
    if said == b"stays": os.close(1)
    if said in (b"stays", b"later"): sys.stdin.buffer.read(), time.sleep(60)
"""

    def setUp(self):
        self.kept = Kept()
        self.addCleanup(self.kept.end)

    def ask(self, request, timeout=30):
        return self.kept([sys.executable, "-c", self.SCRIPT, "ReadAxioms"], input=request, cwd=None, env=None,
                         timeout=timeout)

    def test_reply_that_is_whole_is_taken_and_no_other(self):
        for request in (b"one", b"two"):
            self.assertEqual((self.ask(request).returncode, self.ask(request).stdout), (0, request))
        first = self.kept.process
        self.assertEqual(self.ask(b"full").returncode, 3)
        # The next request gets a new process.
        self.assertEqual(self.ask(b"one").stdout, b"one")
        self.assertIsNot(self.kept.process, first)
        with self.assertRaises(EOFError):
            self.ask(b"short")

    def test_reply_that_comes_too_late_is_none(self):
        """The same holds for a process that has cut its reply short and does not end."""
        for request in (b"slow", b"stays"):
            self.ask(b"one")
            process = self.kept.process
            with self.subTest(request=request), self.assertRaises(subprocess.TimeoutExpired):
                self.ask(request, timeout=.5)
            self.assertIsNotNone(process.returncode)

    def test_end_of_the_process_is_looked_at(self):
        self.ask(b"one")
        self.kept.finish()
        self.ask(b"one")
        self.kept.process.kill()
        self.kept.process.wait()
        with self.assertRaises(ChildProcessError):
            self.kept.finish()
        # One that does not end is stopped.
        self.ask(b"later")
        process = self.kept.process
        with self.assertRaises(ChildProcessError):
            self.kept.finish(.5)
        self.assertIsNotNone(process.returncode)


class LiveReader(TestCase):
    @classmethod
    def setUpClass(cls):
        if ROBOT is None:
            raise SkipTest("no Java reader at hand")
        cls.reader = cls.enterClassContext(axioms.StructuralReader(ROBOT))
        cls.kept = Kept()
        cls.addClassCleanup(cls.kept.finish)
        cls.enterClassContext(patch("subprocess.run", cls.kept))

    def alone(self):
        return patch("subprocess.run", self.kept.start)

    def test_process_of_its_own_says_the_same(self):
        """The program starts one for each reading. That one process answers these tests changes nothing."""
        for name in ("names and a title", "RDF/XML in UTF-16", "OWL/XML with statements that OWL API would misread",
                     "OWL/XML with literals that say the same or nothing", "Turtle with what OWL API would change"):
            transport = Discreet()
            transport.routes = {ROOT: (200, written(name))}
            with self.subTest(name=name), TemporaryDirectory() as temporary:
                docs = reading.collect(ROOT, Path(temporary), transport)["documents"]
                here = type(self).reader(Path(temporary), docs)
                with self.alone():
                    self.assertEqual(type(self).reader(Path(temporary), docs), here)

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
            self.assertEqual(second["unparsed"], 0)
            if first["syntax"] == "OWL/XML":
                self.assertIsNone(second["guessed"])
                self.assertIsNone(second["guessed_annotations"])
            else:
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
                expected = {f"<{header._complete(base, name)}>" for name in names}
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

    @own_process
    def test_crash_of_a_parser_is_a_stop_of_the_file(self):
        """OWL API answers some mistakes with an exception of its own code. They are no fault of the catalog."""
        # An annotated axiom without a target.
        broken = f"""@prefix owl: <{_OWL}> . @prefix rdfs: <{_RDFS}> . <#Tree> a owl:Class .
[] a owl:Axiom ; owl:annotatedSource <#Tree> ; owl:annotatedProperty rdfs:subClassOf ; rdfs:comment "A" .
<{{}}> a owl:Ontology"""
        result = self.inspect({ROOT: f"{broken.format(ROOT)} .".encode()})
        self.assertEqual((result["outcome"], result["stop"]["code"]), ("refused", "axiom-parse"))
        # A main file that stops the parser does not hide what its import holds.
        main = f"{broken.format(ROOT)} ; owl:imports <{LEAF}> ."
        result = self.inspect({ROOT: main.encode(), LEAF: turtle(LEAF)})
        self.assertEqual(result["stop"]["code"], "axiom-parse")
        self.assertEqual([row["axioms"] for row in result["owl"]["documents"]], [None, 1])
        # Here the main file is sound, and its own axioms stay on record.
        alone = turtle(ROOT, [LEAF]), f"{broken.format(LEAF)} .".encode()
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
                # Beside UTF-16 this is the only one with two bytes for a sign.
                own = self.alone() if encoding == "GB2312" else nullcontext()
                with self.subTest(encoding=encoding, body=body[:6]), own:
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

    @own_process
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

    def owl_xml(self, *statements):
        head = f'<Ontology xmlns="{_OWL}" xml:base="{ROOT}" ontologyIRI="{ROOT}">'
        return f'{head}{"".join(statements)}</Ontology>'.encode()

    def test_every_element_of_owl_xml_is_read_and_held_to_its_form(self):
        """A sound statement or more for each of them. Each is then tried with a foreign element in every place."""
        tree, oak, has, age, note, year, me, one = (
            f"<{name}></{name.partition(' ')[0]}>" for name in (
                'Class IRI="#Tree"', 'Class abbreviatedIRI="x:Oak"', 'ObjectProperty IRI="#has"',
                'DataProperty IRI="#age"', 'AnnotationProperty IRI="#note"', 'Datatype IRI="#year"',
                'NamedIndividual IRI="#me"', f'Literal datatypeIRI="{_XSD}integer"'))
        some = '<AnonymousIndividual nodeID="a"></AnonymousIndividual>'
        part = f"<ObjectInverseOf>{has}</ObjectInverseOf>"
        v, text = '<Variable IRI="urn:example:v"></Variable>', "<Literal>Green</Literal>"
        to = lambda names, *parts, more="": [f"<{name}{more}>{''.join(parts)}</{name}>" for name in names.split()]
        least = ' cardinality="1"'
        classes = [
            *to("ObjectIntersectionOf ObjectUnionOf", tree, oak), *to("ObjectComplementOf", oak),
            *to("ObjectOneOf", me),
            *to("ObjectSomeValuesFrom ObjectAllValuesFrom", has, oak), *to("ObjectHasValue", part, me),
            *to("ObjectHasValue", has, some), *to("ObjectHasSelf", has), *to("DataHasValue", age, one),
            *to("ObjectMinCardinality ObjectMaxCardinality ObjectExactCardinality", has, more=least),
            *to("ObjectMinCardinality ObjectMaxCardinality ObjectExactCardinality", part, oak, more=least),
            *to("DataSomeValuesFrom DataAllValuesFrom", age, year),
            *to("DataMinCardinality DataMaxCardinality DataExactCardinality", age, more=least),
            *to("DataMinCardinality DataMaxCardinality DataExactCardinality", age, year, more=' cardinality="+2"')]
        facets = [to("FacetRestriction", one, more=f' facet="{_XSD}{name}"')[0] for name in (
            "minInclusive", "maxInclusive", "minExclusive", "maxExclusive", "length", "minLength", "maxLength",
            "pattern", "totalDigits", "fractionDigits")]
        facets += to("FacetRestriction", text, more=f' facet="{_RDF}langRange"')
        ranges = [*to("DataIntersectionOf DataUnionOf", year, *to("DataComplementOf", year)),
                  *to("DataOneOf", one, text), *(to("DatatypeRestriction", year, facet)[0] for facet in facets)]
        atoms = [*to("ClassAtom", tree, v), *to("DataRangeAtom", year, v), *to("ObjectPropertyAtom", has, v, me),
                 *to("DataPropertyAtom", age, v, one), *to("BuiltInAtom", v, one, more=' IRI="urn:example:more"'),
                 *to("SameIndividualAtom DifferentIndividualsAtom", v, me)]
        logical = [
            *(to("SubClassOf", tree, name)[0] for name in classes),
            *(to("DataPropertyRange", age, name)[0] for name in ranges),
            *to("EquivalentClasses DisjointClasses", tree, oak), *to("DisjointUnion", tree, oak, classes[0]),
            *to("SubObjectPropertyOf", *to("ObjectPropertyChain", has, part), has),
            *to("SubObjectPropertyOf", part, has),
            *to("EquivalentObjectProperties DisjointObjectProperties InverseObjectProperties", has, part),
            *to("ObjectPropertyDomain ObjectPropertyRange", has, tree), *to("DataPropertyDomain", age, tree),
            *to("FunctionalObjectProperty InverseFunctionalObjectProperty ReflexiveObjectProperty "
                "IrreflexiveObjectProperty SymmetricObjectProperty AsymmetricObjectProperty "
                "TransitiveObjectProperty", has),
            *to("SubDataPropertyOf EquivalentDataProperties DisjointDataProperties", age, age.replace("age", "girth")),
            *to("FunctionalDataProperty", age), *to("DatatypeDefinition", year, ranges[0]),
            *to("HasKey", tree, has, age),
            *to("SameIndividual DifferentIndividuals", me, some), *to("ClassAssertion", tree, some),
            *to("ObjectPropertyAssertion NegativeObjectPropertyAssertion", has, me, some),
            *to("DataPropertyAssertion NegativeDataPropertyAssertion", age, me, one),
            *(f"<DLSafeRule><Body>{atom}</Body><Head>{atoms[0]}</Head></DLSafeRule>" for atom in atoms)]
        others = [
            *(to("Declaration", to("Annotation", note, text)[0], name)[0] for name in (tree, year, has, age, note, me)),
            *to("AnnotationAssertion", note, "<IRI>#me</IRI>", "<AbbreviatedIRI>x:Oak</AbbreviatedIRI>"),
            *to("AnnotationAssertion", note, some, text),
            *to("SubAnnotationPropertyOf", note, note.replace("note", "say")),
            *to("AnnotationPropertyDomain AnnotationPropertyRange", note, "<IRI>#Tree</IRI>")]
        prefix, statements = f'<Prefix name="x" IRI="{LEAF}#"/>', logical + others
        count = len(statements)
        self.complete({ROOT: self.owl_xml(prefix, *statements)}, [(count, len(logical))], count)
        # The guard's own table has no element that is not tried here.
        table = Path(axioms.__file__).with_name("ReadAxioms.java").read_text(encoding="utf-8")
        names = {name for line in re.findall(r"form\('.*", table) for name in re.findall('"([A-Z][A-Za-z]{2,})"', line)}
        names |= set(re.findall(r'^ +"([A-Z][A-Za-z]+ObjectProperty)"', table, re.M))
        self.assertGreater(len(names), 80)
        self.assertEqual({n for n in names if f"<{n}" not in "".join(statements)}, {"Ontology", "Prefix", "Import"})
        wrong = [text[:at] + "<Head/>" + text[at:] for text in statements for at in
                 (found.start() for found in re.finditer("</", text))]
        row = self.inspect({ROOT: self.owl_xml(prefix, *wrong, others[0])})["owl"]["documents"][0]
        self.assertEqual((row["axioms"], row["unparsed"]), (1, len(wrong)))

    def test_statement_that_owl_api_would_drop_or_misread(self):
        """It is told, and the rest is read. For the values at the end OWL API would refuse the whole file."""
        tree, plant, leaf = (f'<Class IRI="#{name}"/>' for name in ("Tree", "Plant", "Leaf"))
        sound = f"<SubClassOf>{tree}{plant}</SubClassOf>"
        some = f'<ObjectSomeValuesFrom><ObjectProperty IRI="#has"/>{leaf}</ObjectSomeValuesFrom>'
        number = some.replace("SomeValuesFrom", "MinCardinality").replace("<ObjectM", '<ObjectM{}', 1)
        number = number.replace("{}inCardinality", 'inCardinality cardinality="{}"', 1)
        age = '<DataProperty IRI="#age"/>'
        literal = f'<DataPropertyAssertion>{age}<NamedIndividual IRI="#oak"/>{{}}</DataPropertyAssertion>'
        several = f'<DataSomeValuesFrom>{age}{age}<Datatype IRI="{_XSD}integer"/></DataSomeValuesFrom>'
        one_of = '<ObjectOneOf><NamedIndividual IRI="#oak"/><AnonymousIndividual nodeID="a"/></ObjectOneOf>'
        facet = ('<DatatypeDefinition><Datatype IRI="#year"/><DatatypeRestriction>'
                 f'<Datatype IRI="{_XSD}integer"/><FacetRestriction facet="urn:example:x"><Literal>1</Literal>'
                 '</FacetRestriction></DatatypeRestriction></DatatypeDefinition>')
        xsi = 'xmlns:x="http://www.w3.org/2001/XMLSchema-instance"'
        note = '<AnnotationAssertion><AnnotationProperty IRI="#note"/>{}<Literal>Green</Literal></AnnotationAssertion>'
        for body, *examples in (
            (sound.replace("SubClassOf", "SubclassOf"), "<SubclassOf>"),
            (f"<SubClassOf>{tree}{some.replace('Some', 'some')}</SubClassOf>",
             "<SubClassOf> with <ObjectsomeValuesFrom>"),
            (f"<SubClassOf>{tree}{plant}{leaf}</SubClassOf>", "<SubClassOf>"),
            (f"<SubClassOf>{tree}{some.replace(leaf, leaf + plant)}</SubClassOf>",
             "<SubClassOf> with <ObjectSomeValuesFrom>"),
            (f"<SubClassOf>{sound}{plant}</SubClassOf>", "<SubClassOf>"), (tree, "<Class>"),
            # Of two mistakes the first is shown.
            (f'<SubClassOf note="x">Green{tree}{plant}</SubClassOf>', '<SubClassOf note="…">'),
            (f"<Annotation>{tree}<Literal>Green</Literal></Annotation>", "<Annotation>"),
            # Another vocabulary can use the same words.
            (sound.replace("<SubClassOf>", '<SubClassOf xmlns="urn:example:x">'), '<SubClassOf xmlns="…">'),
            (f'<SubClassOf>{tree}<x:Class xmlns:x="urn:example:x" IRI="#Plant"/></SubClassOf>',
             '<SubClassOf> with <x:Class xmlns:x="…">'),
            # An attribute that the element does not have, or that it lacks.
            (literal.format('<Literal datatypeiri="urn:example:year">7</Literal>'),
             '<DataPropertyAssertion> with <Literal datatypeiri="…">'),
            (literal.format('<Literal IRI="urn:example:year">7</Literal>'),
             '<DataPropertyAssertion> with <Literal IRI="…">'),
            (literal.format('<Literal xml:Lang="de">Gift</Literal>'),
             '<DataPropertyAssertion> with <Literal xml:Lang="…">'),
            (literal.format(f'<Literal {xsi} x:type="x:integer">7</Literal>'),
             '<DataPropertyAssertion> with <Literal x:type="…">'),
            (sound.replace("Of>", 'Of xmlns:y="urn:example:y" y:type="SubClassOf">', 1), '<SubClassOf y:type="…">'),
            (note.format('<IRI IRI="#Tree"/>'), '<AnnotationAssertion> with <IRI IRI="…">'),
            ("<Declaration><Class/></Declaration>", "<Declaration> with <Class>"),
            ('<Declaration><Class IRI="#Tree" abbreviatedIRI="owl:Thing"/></Declaration>',
             '<Declaration> with <Class IRI="…" abbreviatedIRI="…">'),
            # Text where there is none.
            (literal.format("<Literal/>Green"), "<DataPropertyAssertion> with text"),
            (f"<SubClassOf>{tree}{some.replace(leaf, 'x' + leaf)}</SubClassOf>",
             "<SubClassOf> with text in <ObjectSomeValuesFrom>"),
            # Forms that OWL 2 or OWL API does not have.
            (f"<HasKey>{tree}</HasKey>", "<HasKey>"),
            (f"<Declaration>{plant}<Annotation><AnnotationProperty IRI='#note'/><Literal/></Annotation></Declaration>",
             "<Declaration>"),
            (f"<SubClassOf>{tree}{several}</SubClassOf>", "<SubClassOf> with <DataSomeValuesFrom>"),
            (f"<SubClassOf>{tree}{one_of}</SubClassOf>", "<SubClassOf> with <ObjectOneOf>"),
            (f"<DLSafeRule><Body/><Head><ClassAtom>{tree}<AnonymousIndividual nodeID='a'/></ClassAtom></Head>"
             "</DLSafeRule>", "<DLSafeRule> with <ClassAtom>"),
            # One prefix for two names, and a name that uses it.
            ('<Prefix name="x" IRI="urn:example:x#"/><Prefix name="x" IRI="urn:example:y#"/>'
             f'<SubClassOf>{tree}<Class abbreviatedIRI="x:Plant"/></SubClassOf>',
             '<Prefix name="…">', '<SubClassOf> with <Class abbreviatedIRI="…">'),
            ("<prefix name='x' IRI='urn:example:x#'/>", "<prefix>"),
            ("<Prefix IRI='urn:example:x#'/>", '<Prefix IRI="…">'),
            # Such a prefix is none for the names that use it either.
            (f'<Prefix name="x" IRI="urn:example:x#">{tree}</Prefix><Declaration><Class abbreviatedIRI="x:Leaf"/>'
             '</Declaration>', '<Prefix>', '<Declaration> with <Class abbreviatedIRI="…">'),
            # A prefix inside a statement is none. One with a mistake is not known, also if OWL 2 declares it.
            (f'<SubClassOf>{tree}{plant}<Prefix name="x" IRI="urn:example:x#"/></SubClassOf>'
             '<Declaration><Class abbreviatedIRI="x:Leaf"/></Declaration>',
             '<SubClassOf>', '<Declaration> with <Class abbreviatedIRI="…">'),
            *((f'<Prefix name="{prefix}" IRI="{iri}" {more}/><Declaration><Class abbreviatedIRI="{prefix}:Leaf"/>'
               '</Declaration>', example, '<Declaration> with <Class abbreviatedIRI="…">')
              for prefix, iri, more, example in (
                  ("rdfs", "urn:example:x#", 'note="x"', '<Prefix IRI="…" name="…" note="…">'),
                  ("x", "a b", "", '<Prefix IRI="…">'), ("owl", "http://example.org/%zz#", "", '<Prefix IRI="…">'))),
            # An undeclared prefix, where the rest would look like a name by itself, and a name without one.
            ('<Declaration><Class abbreviatedIRI="x:a:b"/></Declaration>',
             '<Declaration> with <Class abbreviatedIRI="…">'),
            ('<Prefix name="" IRI="urn:example:x#"/><Declaration><Class abbreviatedIRI="Tree"/></Declaration>',
             '<Declaration> with <Class abbreviatedIRI="…">'),
            ('<Declaration><Class abbreviatedIRI="Tree"/></Declaration>',
             '<Declaration> with <Class abbreviatedIRI="…">'),
            *((f'<Prefix name="{prefix}" IRI="urn:example:x#"/>'
               f'<Declaration><Class abbreviatedIRI="{name}"/></Declaration>',
               '<Declaration> with <Class abbreviatedIRI="…">')
              for prefix, name in (("y", "x:Tree"), ("x", "x:a b"), ("x", " x:Tree"), ("x", "x:a/b"), ("x", "x:?b"),
                                   ("x", "x:a."), ("x", "x:a:b"))),
            *((f'<Prefix name="{prefix}" IRI="urn:example:x#"/><Declaration><Class abbreviatedIRI="{prefix}:Tree"/>'
               '</Declaration>', '<Prefix name="…">', '<Declaration> with <Class abbreviatedIRI="…">')
              for prefix in (" x", "a b", "1x", "x.", "_")),
            *((note.format(f"<AbbreviatedIRI>{text}</AbbreviatedIRI>"), "<AnnotationAssertion> with <AbbreviatedIRI>")
              for text in ("Tree", " owl:Tree", "owl:a&amp;b")),
            *((note.format(f'<AnonymousIndividual nodeID="{name}"/>'),
               '<AnnotationAssertion> with <AnonymousIndividual nodeID="…">')
              for name in ("", "1", "a b", "_:1", "_:", "a:b", "a/b")),
            # Of a long name the beginning is enough to find it.
            (f'<{"x" * 65}/>', f'<{"x" * 48}…>'), (f'<Class {"木" * 2000}="x"/>', f'<Class {"木" * 48}…="…">'),
            (f'<SubClassOf xmlns:{"x" * 65}="{_OWL}">{tree}<{"x" * 65}:ObjectComplementOf>Green{tree}</{"x" * 65}:'
             'ObjectComplementOf></SubClassOf>', f'<SubClassOf> with text in <{"x" * 48}…>'),
            (note.format("<IRI>#a b</IRI>"), "<AnnotationAssertion> with <IRI>"),
            ('<Declaration><Class IRI="#a b"/></Declaration>', '<Declaration> with <Class IRI="…">'),
            # Perhaps a short name was meant, but the file does not say so.
            ('<Declaration><Class IRI=":Tree"/></Declaration>', '<Declaration> with <Class IRI="…">'),
            ('<Declaration xml:base=":a/"><Class IRI="Tree"/></Declaration>', '<Declaration> with <Class IRI="…">'),
            ('<Declaration xml:base=":a"><Class IRI="./a:b"/></Declaration>', '<Declaration> with <Class IRI="…">'),
            ('<Declaration xml:base="urn:example:a"><Class IRI=".."/></Declaration>',
             '<Declaration> with <Class IRI="…">'),
            (f'<Declaration xml:base="http://a/{"x" * 8000}"><Class IRI="/Tree"/></Declaration>',
             '<Declaration> with <Class IRI="…">'),
            (f'<Declaration xml:base="a b">{tree}</Declaration>', '<Declaration> with <Class IRI="…">'),
            # No longer name is read, so that a long prefix cannot fill the memory.
            (f'<Prefix name="x" IRI="urn:example:{"x" * 7985}"/>'
             '<Declaration><Class abbreviatedIRI="x:Tree"/></Declaration>',
             '<Declaration> with <Class abbreviatedIRI="…">'),
            *((f"<SubClassOf>{tree}{number.format(value)}</SubClassOf>",
               '<SubClassOf> with <ObjectMinCardinality cardinality="…">') for value in ("many", "-1", "٢", "9" * 20)),
            (facet, '<DatatypeDefinition> with <FacetRestriction facet="…">'),
            ('<file:x xmlns:file="urn:example:x"/>', "[name omitted]"),
        ):
            with self.subTest(body=body):
                result = self.inspect({ROOT: self.owl_xml(body, sound, f"<Declaration>{tree}</Declaration>")})
                row = result["owl"]["documents"][0]
                self.assertEqual((result["outcome"], result["stop"]["code"]), ("incomplete", "axiom-unparsed"))
                self.assertEqual((row["axioms"], row["unparsed"], row["unparsed_examples"]),
                                 (2, len(examples), sorted(examples)))
                self.assertTrue(evidence.successful(result, ROOT))

    def test_sound_statements_that_owl_api_would_refuse_or_misread(self):
        """It gets them as it needs them. Each statement here differs in one word at most from one that it reads."""
        gift = ('<DataPropertyAssertion><DataProperty IRI="#word"/><NamedIndividual IRI="#a"/>'
                f'<Literal xml:lang="{{}}" datatypeIRI="{_RDF}langString">Gift</Literal></DataPropertyAssertion>')
        number = gift.replace(f"{_RDF}langString", f"{_XSD}integer").replace("Gift", "7")
        word = gift.replace(f' datatypeIRI="{_RDF}langString"', "")
        for statements, axioms, logical in (
            # A literal keeps its language, so there are two. A number has none, and neither has an empty one.
            ((gift.format("de"), gift.format("en")), 2, 2),
            ((number.format("en"), number.replace(' xml:lang="{}"', "")), 1, 1),
            ((word.format(""), word.replace(' xml:lang="{}"', "")), 1, 1),
            # White space around an IRI or a number, and what may stand on every element.
            (('<Declaration><Class IRI=" #Tree "/></Declaration>', '<Declaration><Class IRI="#Tree"/></Declaration>'),
             1, 0),
            (('<SubClassOf><Class IRI="#Tree"/><ObjectMinCardinality cardinality=" 2 "><ObjectProperty IRI="#has"/>'
              '</ObjectMinCardinality></SubClassOf>',), 1, 1),
            (('<Declaration><Class IRI="#Tree" xml:id="a" xml:lang="en" xml:space="default"/></Declaration>',), 1, 0),
            (('<Declaration><Class IRI="#Oak"/></Declaration>',
              f'<Declaration xml:base="{LEAF}"><Class IRI="{ROOT}#Tree" xml:base="x"/></Declaration>'), 2, 0),
            # OWL API would keep the base of a prefix for all that follows, and the names of another base.
            ((f'<Prefix name="x" IRI="urn:example:x#" xml:base="{LEAF}"/>',
              '<Declaration><Class IRI="#Tree"/></Declaration>',
              f'<Declaration><Class IRI="{ROOT}#Tree"/></Declaration>'), 1, 0),
            (('<Declaration><Class IRI="#Tree"/></Declaration>',
              f'<Declaration xml:base="{LEAF}"><Class IRI="#Tree"/></Declaration>',
              f'<Declaration><Class xml:base="leaf" IRI="#Tree"/></Declaration>',
              f'<Declaration><Class IRI="{LEAF}#Tree"/></Declaration>'), 2, 0),
            # A prefix takes the base where it is declared, and not where it is used.
            (('<Prefix name="x" IRI="#"/>', f'<Prefix xml:base="{LEAF}" name="y" IRI="#"/>',
              f'<Declaration xml:base="{LEAF}"><Class abbreviatedIRI="x:Tree"/></Declaration>',
              '<Declaration><Class IRI="#Tree"/></Declaration>',
              '<Declaration><Class abbreviatedIRI="y:Oak"/></Declaration>',
              f'<Declaration><Class IRI="{LEAF}#Oak"/></Declaration>'), 2, 0),
            # Only what a prefix makes of a name must be one.
            (('<Prefix name="x" IRI="urn:"/>', '<Declaration><Class abbreviatedIRI="x:example"/></Declaration>',
              '<Declaration><Class IRI="urn:example"/></Declaration>'), 1, 0),
            ((f'<Declaration xml:base="a b"><Class IRI="{ROOT}#Tree"/></Declaration>',), 1, 0),
            # An instruction means nothing in OWL/XML, whatever Java would do with it.
            (('<AnnotationAssertion><AnnotationProperty IRI="#note"/><IRI>#Tree</IRI><Literal>'
              '<?javax.xml.transform.disable-output-escaping?>&lt;/Literal&gt; &amp; so on</Literal>'
              '</AnnotationAssertion>', '<Declaration><AnnotationProperty IRI="#note"/></Declaration>'), 2, 0),
            (('<Declaration xmlns:x="http://www.w3.org/2001/XMLSchema-instance" x:schemaLocation="a b">'
              f'<o:Class xmlns:o="{_OWL}" IRI="#Tree" x:type=" o:Class "/></Declaration>',), 1, 0),
            # A file can give a prefix of the standard another name.
            ((f'<Prefix name="rdfs" IRI="{ROOT}#"/>', '<Declaration><Class abbreviatedIRI="rdfs:Tree"/></Declaration>',
              '<Declaration><Class IRI="#Tree"/></Declaration>'), 1, 0),
            (('<Prefix name="x" IRI="urn:example:x#"/>', '<Prefix name="x:" IRI="urn:example:x#"/>',
              '<Declaration><Class abbreviatedIRI="x:Tree"/></Declaration>'), 1, 0),
            (('<Prefix name="x:" IRI=" urn:example:x# "/>',
              '<Declaration><Class abbreviatedIRI="x:Tree"/></Declaration>'), 1, 0),
            # White space does not count around an IRI that is text either, and one can hold the sign '&'.
            (('<Prefix name="x" IRI="urn:example:x#"/>', '<AnnotationAssertion><AnnotationProperty IRI="#note"/>'
              '<AbbreviatedIRI>x:a</AbbreviatedIRI><IRI> urn:example:x#a&amp;b\n</IRI></AnnotationAssertion>',
              '<AnnotationAssertion><AnnotationProperty IRI="#note"/><IRI>\n urn:example:x#a</IRI>'
              '<IRI>urn:example:x#a&#38;b</IRI></AnnotationAssertion>'), 1, 0),
            # Nor around the name of an individual. A short name can be a prefix alone, and hold letters of any script.
            ((*(f'<ClassAssertion><Class IRI="#Tree"/><AnonymousIndividual nodeID="{name}"/></ClassAssertion>'
                for name in ("a.1-b", " a.1-b ", "_:a.1-b", "_木·")), '<Prefix name="ä.b" IRI="urn:example:x#"/>',
              '<Declaration><Class abbreviatedIRI="ä.b:"/></Declaration>',
              '<Declaration><Class abbreviatedIRI="ä.b:_1.木"/></Declaration>',
              '<Declaration><Class IRI="urn:example:x#"/></Declaration>'), 4, 2),
            # Two kinds of line end are two literals.
            (tuple(f'<AnnotationAssertion><AnnotationProperty IRI="#note"/><IRI>#Tree</IRI><Literal>a{end}b</Literal>'
                   '</AnnotationAssertion>' for end in ("&#13;", "&#10;", "&#13;&#10;", "\n")), 3, 0),
            # An annotation can have one itself.
            (('<Declaration><Annotation><Annotation><AnnotationProperty IRI="#note"/><Literal>Green</Literal>'
              '</Annotation><AnnotationProperty IRI="#note"/><Literal>Tall</Literal></Annotation><Class IRI="#Tree"/>'
              '</Declaration>',
              '<Declaration><AnnotationProperty IRI="#note"/></Declaration>'), 2, 0),
            # Text between two statements belongs to neither.
            (("Trees", '<Declaration><Class IRI="#Tree"/></Declaration>'), 1, 0),
        ):
            with self.subTest(statements=statements):
                self.complete({ROOT: self.owl_xml(*statements)}, [(axioms, logical)], axioms)

    def test_anonymous_individual_is_one_under_both_ways_to_write_it(self):
        """The Structural Specification writes '_:a' (section 5.6.2), and the schema for OWL/XML 'a'. OWL API writes the
        first itself, but takes the two for two individuals."""
        fact = '<ClassAssertion><Class IRI="#Tree"/><AnonymousIndividual nodeID="{}"/></ClassAssertion>'
        for names, count in ((("a", "_:a"), 1), (("_:a", "a"), 1), (("_:a", "_:b"), 2), (("a", "b"), 2)):
            with self.subTest(names=names):
                body = self.owl_xml(*(fact.format(name) for name in names))
                result = self.complete({ROOT: body}, [(count, count)], count)
                # The header reader reads the file as well, and finds the same name for it.
                self.assertEqual(result["documents"][0]["ontology_iri"], ROOT)

    def test_relative_names_in_owl_xml_follow_the_standard(self):
        """By XML Base and RFC 3986. It is counted how often OWL API would complete one otherwise."""
        for base, names in (
            # COLORE writes its names so. OWL API would put them behind the sign '#'.
            (f"{ROOT}#", {"Tree": f"{ORIGIN}/Tree", "#Tree": f"{ROOT}#Tree"}),
            (f"{ORIGIN}/a/b/", {"Tree": f"{ORIGIN}/a/b/Tree", "../Tree": f"{ORIGIN}/a/Tree", "": f"{ORIGIN}/a/b/",
                                "./a:b": f"{ORIGIN}/a/b/a:b", "//g/a/../b": "http://g/b"}),
            (ORIGIN, {"g": f"{ORIGIN}/g", "?x": f"{ORIGIN}?x"}), ("urn:", {"g": "urn:g"}),
            ("urn:example:a/b", {"c": "urn:example:a/c", "../c": "urn:/c", "./c/.": "urn:example:a/c/"}),
            ("urn:example:a", {"./g": "urn:g", "../h": "urn:h"}),
            ("../a/", {"Tree": f"{ORIGIN}/a/Tree"}), ("urn:example:a#", {"#Tree": "urn:example:a#Tree"}),
            # The examples of RFC 3986 itself, section 5.4.
            ("http://a/b/c/d;p?q", {
                "g:h": "g:h", "g": "http://a/b/c/g", "./g": "http://a/b/c/g", "g/": "http://a/b/c/g/",
                "/g": "http://a/g", "//g": "http://g", "?y": "http://a/b/c/d;p?y", "g?y": "http://a/b/c/g?y",
                "#s": "http://a/b/c/d;p?q#s", "g#s": "http://a/b/c/g#s", "g?y#s": "http://a/b/c/g?y#s",
                ";x": "http://a/b/c/;x", "g;x": "http://a/b/c/g;x", "g;x?y#s": "http://a/b/c/g;x?y#s",
                "": "http://a/b/c/d;p?q", ".": "http://a/b/c/", "./": "http://a/b/c/", "..": "http://a/b/",
                "../": "http://a/b/", "../g": "http://a/b/g", "../..": "http://a/", "../../": "http://a/",
                "../../g": "http://a/g", "../../../g": "http://a/g", "../../../../g": "http://a/g",
                "/./g": "http://a/g", "/../g": "http://a/g", "g.": "http://a/b/c/g.", ".g": "http://a/b/c/.g",
                "g..": "http://a/b/c/g..", "..g": "http://a/b/c/..g", "./../g": "http://a/b/g",
                "./g/.": "http://a/b/c/g/", "g/./h": "http://a/b/c/g/h", "g/../h": "http://a/b/c/h",
                "g;x=1/./y": "http://a/b/c/g;x=1/y", "g;x=1/../y": "http://a/b/c/y",
                "g?y/./x": "http://a/b/c/g?y/./x", "g#s/../x": "http://a/b/c/g#s/../x"}),
        ):
            with self.subTest(base=base):
                # The two names of a pair share a number. So a wrong one makes one statement more.
                statements = "".join(
                    f'<AnnotationAssertion><AnnotationProperty IRI="urn:x:p"/><IRI>{name}</IRI>'
                    f'<Literal>{number}</Literal></AnnotationAssertion>'
                    for number, pair in enumerate(names.items()) for name in pair)
                body = f'<Ontology xmlns="{_OWL}" xml:base="{base}" ontologyIRI="{ROOT}">{statements}</Ontology>'
                count = len(names)
                row = self.complete({ROOT: body.encode()}, [(count, 0)], count)["owl"]["documents"][0]
                others = sum(full not in (name, base + name) for name, full in names.items())
                self.assertEqual(row.get("name_uses_resolved_otherwise", 0), others)

    def test_names_are_counted_that_owl_api_would_read_as_others(self):
        """It keeps its own stack of bases, and it remembers a relative name by its letters. Each count here was held
        against what it reads of the same file by itself."""
        def note(name, more=""):
            return (f'<AnnotationAssertion{more}><AnnotationProperty IRI="urn:x:p"/>{name}<Literal/>'
                    '</AnnotationAssertion>')

        tree, oak = "<IRI>#Tree</IRI>", "<IRI>#Oak</IRI>"
        short, far = "<AbbreviatedIRI>x:{}</AbbreviatedIRI>", f' xml:base="{LEAF}"'
        known = '<Prefix name="x" IRI="urn:example:x#"/>'
        for statements, count in (
            # A prefix has no name yet. Each use of it makes one.
            (('<Prefix name="x" IRI="v/"/>', *(note(short.format(name)) for name in "abc")), 3),
            (('<Prefix name="x:" IRI="v/"/>', note(short.format("a"))), 1),
            (('<Prefix name="x" IRI="v/"/>', note("<IRI>urn:x:a</IRI>")), 0),
            (('<Prefix name="x" IRI="#"/>', note(short.format("Tree"))), 0),
            # OWL API completes it where it is used.
            (('<Prefix name="x" IRI="#"/>', note(short.format("Tree"), far)), 1),
            ((note(tree), note(tree, far)), 1), ((note(tree), note(oak, far)), 0), ((note(tree, far), note(tree)), 1),
            ((note(tree, far), note(oak)), 0), ((note(oak), note(tree, far), note(tree), note(oak)), 1),
            # It forgets to take the base of a prefix off its stack again.
            ((f'<Prefix name="x" IRI="urn:x:y#"{far}/>', note(tree), note(oak)), 2),
            ((note(tree), f'<Prefix name="x" IRI="urn:x:y#"{far}/>', note(tree), note(oak)), 1),
            (('<Prefix name="x" IRI="urn:x:y#"/>', note(tree), note(short.format("Tree"))), 0),
            # Blanks around a name do not count for it either.
            ((note("<IRI>\n #Tree </IRI>"), note(tree)), 0),
        ):
            with self.subTest(statements=statements):
                row = self.inspect({ROOT: self.owl_xml(*statements)})["owl"]["documents"][0]
                self.assertEqual((row["unparsed"], row.get("name_uses_resolved_otherwise", 0)), (0, count))
        # It takes a prefix from every element of that name that has both attributes, and remembers each name it meets.
        for faulty, name, count in (
            ('<Prefix name="x" iri="urn:example:y#"/>', short.format("Tree"), 0), ('<Prefix name="x"/>', tree, 0),
            ('<y:Prefix xmlns:y="urn:example:y" name="x" IRI="urn:example:y#"/>', short.format("Tree"), 1),
            (note('<Prefix name="x" IRI="urn:example:y#"/>' + oak), short.format("Tree"), 1),
            (note("Green" + tree, far), tree, 1),
        ):
            with self.subTest(faulty=faulty):
                row = self.inspect({ROOT: self.owl_xml(known, faulty, note(name))})["owl"]["documents"][0]
                self.assertEqual((row["unparsed"], row["axioms"], row.get("name_uses_resolved_otherwise", 0)),
                                 (1, 1, count))
        # Also one that the catalog gives up: of a prefix with two meanings, with a slash, or behind a long base.
        loose, used = '<Prefix name="z" IRI="#"/>', "<AbbreviatedIRI>z:{}</AbbreviatedIRI>"
        for faulty, name, unread, count in (
            ('<Prefix name="z" IRI="urn:example:v#"/>' + loose + note(used.format("Tree"), far), tree, 2, 1),
            (loose + note(used.format("a/b"), far), "<IRI>#a/b</IRI>", 1, 1),
            (note(f'<IRI xml:base="{ORIGIN}/{"a" * 8000}">#Tree</IRI>'), tree, 1, 1),
            # It knows an attribute from before OWL 2, and looks at no namespace. On other elements it reads no name.
            (f'<Declaration{far}><Class URI="#Tree"/></Declaration>', tree, 1, 1),
            (f'<Declaration{far}><Class xmlns:y="urn:y" y:IRI="#Tree" IRI="#Oak"/></Declaration>', tree, 1, 1),
            (f'<Declaration{far} IRI="#Tree"><Class IRI="#Oak"/></Declaration>', tree, 1, 0),
            (f'<Prefix name="" IRI="#"/><Declaration{far}><Class abbreviatedIRI="Tree"/></Declaration>', tree, 1, 1),
            # The names of a datatype, of a facet, and one more from before OWL 2.
            (note(oak).replace("<Literal/>", f'<Literal datatypeIRI="#Tree" note=""{far}/>'), tree, 1, 1),
            (f'<DatatypeDefinition><Datatype IRI="#year"/><DatatypeRestriction><Datatype IRI="{_XSD}int"/>'
             f'<FacetRestriction facet="#Tree"{far}><Literal/></FacetRestriction></DatatypeRestriction>'
             '</DatatypeDefinition>', tree, 1, 1),
            (f'<Annotation annotationURI="#Tree"{far}><AnnotationProperty IRI="urn:x:p"/><Literal/></Annotation>',
             tree, 1, 1),
            # A name with a scheme rests on no base, whichever of two prefixes OWL API goes by.
            (f'<Prefix name="z" IRI="{ORIGIN}/x:"/><y:Prefix xmlns:y="urn:y" name="z" IRI="x:"/>',
             f'<AbbreviatedIRI xml:base="{ORIGIN}/">z:Tree</AbbreviatedIRI>', 1, 1),
        ):
            with self.subTest(faulty=faulty[:120]):
                row = self.inspect({ROOT: self.owl_xml(faulty, note(name))})["owl"]["documents"][0]
                self.assertEqual((row["unparsed"], row["axioms"], row.get("name_uses_resolved_otherwise", 0)),
                                 (unread, 1, count))

    def test_names_of_the_root_reach_owl_api_whatever_stands_there(self):
        tree = f'<Declaration><Class IRI="{ROOT}#Tree"/></Declaration>'
        for attributes, told, others in (
            # OWL API itself completes neither of the two, and blanks around them would be a part of the name.
            (f'versionIRI="{ROOT}/1" ontologyIRI="{ROOT}"', [], 0),
            (f'ontologyIRI=" {ROOT} " versionIRI="{ROOT}/1 "', [], 2),
            (f'xml:base=" {ROOT} " ontologyIRI="" versionIRI="grove/1"', [], 2),
            (f'xml:base="{ROOT}/x" ontologyIRI="{ROOT}" versionIRI="1"', [], 1),
            (f'xmlns:o="{_OWL}" ontologyIRI="{ROOT}" versionIRI="{ROOT}/1" o:versionIRI="{ROOT}/2"',
             ['<Ontology o:versionIRI="…">'], 0),
            (f'note="x" ontologyIRI="{ROOT}" versionIRI="{ROOT}/1"',
             ['<Ontology note="…" ontologyIRI="…" versionIRI="…">'], 0),
            (f'IRI="a b" ontologyIRI="{ROOT}" versionIRI="{ROOT}/1"',
             ['<Ontology IRI="…" ontologyIRI="…" versionIRI="…">'], 0),
        ):
            with self.subTest(attributes=attributes):
                row = self.inspect({ROOT: f'<Ontology xmlns="{_OWL}" {attributes}>{tree}</Ontology>'.encode()})["owl"][
                    "documents"][0]
                self.assertEqual((row["ontology_iri"], row["version_iri"], row["axioms"], row["unparsed_examples"]),
                                 (ROOT, f"{ROOT}/1", 1, told))
                self.assertEqual(row.get("name_uses_resolved_otherwise", 0), others)

    def test_name_of_an_ontology_that_java_would_not_take_for_an_address(self):
        """OWL API asks more of a name in a statement, and of an import."""
        name = f"{ROOT}[1]"
        body = (f'<Ontology xmlns="{_OWL}" ontologyIRI="{name}"><Declaration><Class IRI="{name}"/></Declaration>'
                '</Ontology>')
        row = self.inspect({ROOT: body.encode()})["owl"]["documents"][0]
        self.assertEqual((row["ontology_iri"], row["axioms"], row["unparsed"]), (name, 0, 1))

    def test_prefix_holds_from_its_declaration_on(self):
        """Also one of the standard. By the XML Serialization (3.1) a file declares every prefix that it uses."""
        declared = '<Declaration><Class {}/></Declaration>'
        for prefix, iri in (("owl", _OWL), ("rdf", _RDF), ("rdfs", _RDFS), ("xsd", _XSD), ("x", "urn:example:x#")):
            tree, oak = (declared.format(f'abbreviatedIRI="{prefix}:{name}"') for name in ("Tree", "Oak"))
            same = declared.format(f'IRI="{iri}Oak"')
            for body, axioms in (((tree, f'<Prefix name="{prefix}" IRI="{iri}"/>', oak, same), 1), ((tree,), 0)):
                with self.subTest(prefix=prefix, axioms=axioms):
                    row = self.inspect({ROOT: self.owl_xml(*body)})["owl"]["documents"][0]
                    self.assertEqual((row["axioms"], row["unparsed"], row["unparsed_examples"]),
                                     (axioms, 1, ['<Declaration> with <Class abbreviatedIRI="…">']))

    def test_mistake_in_a_prefix_costs_no_sound_one(self):
        """Neither one before it nor one behind it, and an element of another vocabulary has no say at all."""
        sound = ('<Prefix name="{0}" IRI="urn:example:x#"/>',
                 '<Declaration><Class abbreviatedIRI="{0}:Tree"/></Declaration>')
        for faulty in ('<Prefix name="{0}" iri="urn:example:y#"/>', '<Prefix name="{0}" IRI="a b"/>',
                       '<y:Prefix xmlns:y="urn:example:y" name="{0}" IRI="urn:example:y#"/>'):
            for statements in ((faulty, *sound), (sound[0], faulty, sound[1])):
                for name in ("x", "rdfs"):
                    with self.subTest(statements=statements, name=name):
                        body = self.owl_xml(*(text.format(name) for text in statements),
                                            '<Declaration><Class IRI="urn:example:x#Tree"/></Declaration>')
                        row = self.inspect({ROOT: body})["owl"]["documents"][0]
                        self.assertEqual((row["axioms"], row["unparsed"]), (1, 1))
        body = self.owl_xml(faulty.format("rdfs"), '<Declaration><Class abbreviatedIRI="rdfs:Tree"/></Declaration>',
                            f'<Declaration><Class IRI="{_RDFS}Tree"/></Declaration>')
        row = self.inspect({ROOT: body})["owl"]["documents"][0]
        self.assertEqual((row["axioms"], row["unparsed"]), (1, 2))

    @own_process
    def test_names_rest_on_the_address_that_answered(self):
        """That is the base of a file without one of its own, and of a base that is relative itself."""
        far = f"{ORIGIN}/far/leaf"
        really = Discreet.fetch

        def moved(transport, address, **limits):
            reply = really(transport, address, **limits)
            hop = dict(reply["hops"][0], status=302, location=far)
            return dict(reply, answered=far, base=far, hops=[hop, dict(reply["hops"][0], address=far)])

        statements = [f'<Declaration><Class IRI="{name}"/></Declaration>' for name in ("Tree", f"{ORIGIN}/far/Tree")]
        for base in ("", 'xml:base="leaf"'):
            body = f'<Ontology xmlns="{_OWL}" {base} ontologyIRI="{ROOT}">{"".join(statements)}</Ontology>'
            with self.subTest(base=base), patch.object(Discreet, "fetch", moved):
                row = self.inspect({ROOT: body.encode()})["owl"]["documents"][0]
                # OWL API would join the two as text, without a slash between them.
                self.assertEqual((row["axioms"], row["name_uses_resolved_otherwise"]), (1, 1))

    def test_blanks_in_a_literal_count_whatever_the_file_says_of_its_own_types(self):
        body = '<!DOCTYPE Ontology [<!ELEMENT Literal (Class)>]>'.encode() + self.owl_xml(*(
            f'<AnnotationAssertion><AnnotationProperty IRI="#note"/><IRI>#Tree</IRI><Literal>{text}</Literal>'
            '</AnnotationAssertion>' for text in ("", " ", "  ")))
        self.assertEqual(self.inspect({ROOT: body})["owl"]["documents"][0]["axioms"], 3)

    def test_sound_statements_that_the_schema_does_not_foresee(self):
        """A note may stand last in most of them, one operand does for two, and a rule is no part of the schema."""
        tree, plant = '<Class IRI="&t;"/>', '<Class abbreviatedIRI="x:Plant"/>'
        note = ('<Annotation><AnnotationProperty IRI="#note"/><Literal xml:lang="en">Green &amp; &lt;tall&gt;</Literal>'
                '</Annotation>')
        atom = '<ClassAtom>{}<Variable IRI="urn:example:v"/></ClassAtom>'
        body = f'<!DOCTYPE Ontology [<!ENTITY t "{ROOT}#Tree">]>'.encode() + self.owl_xml(
            f'<Prefix name="x" IRI="{LEAF}#"/>', note, f"<SubClassOf>{tree}{plant}{note}</SubClassOf>",
            f"<EquivalentClasses>{tree}</EquivalentClasses>",
            f"<DisjointClasses>{tree}</DisjointClasses>",
            f"<DLSafeRule><Body>{atom.format(tree)}</Body><Head>{atom.format(plant)}</Head></DLSafeRule>")
        self.complete({ROOT: body}, [(4, 4)], 4)
        # One more statement is left out, and the rest says the same.
        more = self.inspect({ROOT: body.replace(b"</Ontology>", b"<DataOneOf/></Ontology>")})["owl"]["documents"][0]
        self.assertEqual((more["axioms"], more["logical_axioms"], more["unparsed"]), (4, 4, 1))
        self.assertEqual(more["undeclared_annotations"], 1)

    def test_each_example_is_listed_once(self):
        row = self.inspect({ROOT: self.owl_xml("<SubclassOf/>", "<Class/>", "<SubclassOf/>")})["owl"]["documents"][0]
        self.assertEqual((row["unparsed"], row["unparsed_examples"]), (3, ["<Class>", "<SubclassOf>"]))
        # An example never holds what could be the address of a file.
        row = self.inspect({ROOT: self.owl_xml('<File:x xmlns:File="urn:x"/>')})["owl"]["documents"][0]
        self.assertEqual((row["unparsed"], row["unparsed_examples"]), (1, ["[name omitted]"]))

    def test_attribute_of_the_root_that_it_does_not_have(self):
        body = self.owl_xml('<Declaration><Class IRI="#Tree"/></Declaration>').replace(
            b" ontologyIRI", f' versionIri="{ROOT}/1" ontologyIRI'.encode())
        row = self.inspect({ROOT: body})["owl"]["documents"][0]
        self.assertEqual((row["axioms"], row["unparsed"], row["unparsed_examples"]),
                         (1, 1, ['<Ontology ontologyIRI="…" versionIri="…">']))

    @own_process
    def test_length_of_one_name_costs_no_other_statement(self):
        sound, slashes = '<Declaration><Class IRI="#Tree"/></Declaration>', "/" * 4_000_000
        for statement, shown in (
            (f'<Declaration><Class IRI="x{slashes}"/></Declaration>', '<Declaration> with <Class IRI="…">'),
            (f'<Declaration xml:base="x{slashes}"><Class IRI="/Oak"/></Declaration>',
             '<Declaration> with <Class IRI="…">'),
            (f'<Prefix name="x" IRI="x{slashes}"/>', '<Prefix IRI="…">'), (f"<{'x' * 1001}/>", None),
        ):
            with self.subTest(statement=statement[:30]):
                row = self.inspect({ROOT: self.owl_xml(statement, sound)})["owl"]["documents"][0]
                self.assertEqual((row["axioms"], row["unparsed"]), (1, 1))
                if shown:
                    self.assertEqual(row["unparsed_examples"], [shown])
        # OWL API would keep the base of this prefix for all that follows, and the one that is too long for its names.
        trees = [f'<Declaration><Class IRI="#T{n}"/></Declaration>' for n in range(400)]
        short = [f'<Declaration><Class abbreviatedIRI="x:T{n}"/></Declaration>' for n in range(400)]
        known = f'<Prefix name="x" IRI="{ROOT}#"/>'
        for before, count in (([known.replace("/>", f' xml:base="x{slashes}"/>')], 0),
                              ([known, f'<Prefix name="x" IRI="x{slashes}"/>'], 1)):
            row = self.inspect({ROOT: self.owl_xml(*before, *trees, *short)})["owl"]["documents"][0]
            self.assertEqual((row["axioms"], row["unparsed"], row["name_uses_resolved_otherwise"]), (400, count, 400))
        # A language may have any number of parts.
        language = "a" + "-b" * 100_000
        for literal in (f'<Literal xml:lang="{language}">Green</Literal>',
                        f'<Literal datatypeIRI="{_RDF}PlainLiteral">Green@{language}</Literal>'):
            note = ('<AnnotationAssertion><AnnotationProperty IRI="#note"/><IRI>#Tree</IRI>'
                    f'{literal}</AnnotationAssertion>')
            self.complete({ROOT: self.owl_xml(note, sound)}, [(2, 0)], 2)

    def test_literal_is_its_text_and_its_datatype(self):
        """So OWL 2 has it (section 5.7), whatever the two denote, and whether or not the text fits the datatype."""
        for name, texts in (
            ("boolean", ("true", "1", "false", "0", "TRUE", "yes", "", " true")),
            ("integer", ("0", "-0", "+0", "00", "7", "+7", "7.0", "tall", "٧", "", "9" * 30, "0" + "9" * 30)),
            ("double", ("0", "-0", "0.0", "INF", "+INF", "1e999", "NaN", "1", "1d", "8", "0x1p3", "2,5", "")),
            ("float", ("0", "-0", "0.0", "INF", "+INF", "1e39", "NaN", "1", "1f", "8", "0x1p3", "2,5", "")),
            ("int", ("7", "+7", "tall")), ("decimal", ("1", "1.0")), ("nonNegativeInteger", ("1", "-1")),
        ):
            values = [(text, _XSD + name) for text in texts]
            with self.subTest(name=name):
                # Each stands there twice, and is one fact.
                self.in_each_syntax(values + values, len(texts))
            for pair in ((texts[0], texts[1]), (texts[1], texts[0])):
                with self.subTest(name=name, pair=pair):
                    self.in_each_syntax([(text, _XSD + name) for text in pair], 2)
        for text, name in (("0.0", _XSD + "double"), ("NaN", _XSD + "float"), ("7", _XSD + "integer"),
                           ("true", _XSD + "boolean"), ("7", _XSD + "int")):
            values = [(text, name), (text, _XSD + "string"), (text, "urn:example:type")]
            for order in (values, values[::-1], [values[1], values[2], values[0]]):
                with self.subTest(order=order):
                    self.in_each_syntax(order, 3)

    def test_language_of_a_literal_itself_leaves_its_text_whole(self):
        """Also beside rdf:PlainLiteral, whose own texts can end with '@' and a language."""
        label = ('<AnnotationAssertion><AnnotationProperty IRI="#n"/><IRI>#Tree</IRI><Literal {}>{}</Literal>'
                 '</AnnotationAssertion>')
        plain, lang = (f'datatypeIRI="{_RDF}{name}"' for name in ("PlainLiteral", "langString"))
        for text in ("mail bo@home", "Follow @ontology", "Handle @", "Gift@en", "Gift"):
            for one, other, count in (
                (f'xml:lang="de" {plain}', f'xml:lang="en" {plain}', 2), (f'xml:lang="de" {plain}', 'xml:lang="de"', 1),
                (f'xml:lang="de" {plain}', f'xml:lang="de" {lang}', 1), (f'xml:lang="de" {plain}', plain, 2),
                # An empty one says as much as none.
                (f'xml:lang="" {plain}', plain, 1),
            ):
                with self.subTest(text=text, one=one, other=other):
                    body = self.owl_xml(label.format(one, text), label.format(other, text))
                    body = body.replace(b"<Ontology", b'<Ontology xml:lang="de"')
                    self.complete({ROOT: body}, [(count, 0)], count)

    def test_plain_literal_says_the_same_in_each_syntax(self):
        """A text of rdf:PlainLiteral ends with '@' and a language, or with '@' (section 3). Any other is none, and
        counts apart from every text. The language that holds for a whole file changes nothing in this."""
        for text, other, language, count in (
            ("tree@en", "tree", "en", 1), ("tree@", "tree", "", 1), ("a@b@de-AT", "a@b", "de-at", 1),
            ("tree@en", "tree@en", "", 2), ("tree", "tree", "", 2), ("tree", "tree", "en", 2),
            ("tree@a b", "tree@a b", "", 2), ("tree@a b", "tree@a b", "en", 2), ("tree@12", "tree@12", "", 2),
            ("tree@localhost", "tree@localhost", "en", 2), ("@en", "", "en", 1), ("", "", "", 2),
        ):
            with self.subTest(text=text, other=other, language=language):
                body = (f"<{ROOT}> a <{_OWL}Ontology> . <#h> a <{_OWL}DatatypeProperty> . <#oak> a "
                        f'<{_OWL}NamedIndividual> ; <#h> "{text}"^^<{_RDF}PlainLiteral>, "{other}"'
                        f'{language and "@" + language} .')
                self.complete({ROOT: body.encode()}, [(2 + count, count)], 2 + count)
                body = f"""<rdf:RDF xmlns:rdf="{_RDF}" xmlns:owl="{_OWL}" xmlns:e="{ROOT}#" xml:lang="en">
<owl:Ontology rdf:about="{ROOT}"/><owl:DatatypeProperty rdf:about="{ROOT}#h"/>
<owl:NamedIndividual rdf:about="{ROOT}#oak"><e:h rdf:datatype="{_RDF}PlainLiteral">{text}</e:h>
<e:h xml:lang="{language}">{other}</e:h></owl:NamedIndividual>
</rdf:RDF>"""
                self.complete({ROOT: body.encode()}, [(2 + count, count)], 2 + count)
                fact = ('<DataPropertyAssertion><DataProperty IRI="#h"/><NamedIndividual IRI="#oak"/>'
                        "<Literal {}>{}</Literal></DataPropertyAssertion>")
                body = self.owl_xml(fact.format(f'datatypeIRI="{_RDF}PlainLiteral"', text),
                                    fact.format(f'xml:lang="{language}"', other))
                body = body.replace(b"<Ontology", b'<Ontology xml:lang="en"')
                self.complete({ROOT: body}, [(count, count)], count)

    def test_blank_language_in_rdf_xml_says_nothing(self):
        """The axiom reader gets this file alone, since the header reader does not take such a language."""
        body = f"""<rdf:RDF xmlns:rdf="{_RDF}" xmlns:owl="{_OWL}" xmlns:e="{ROOT}#"><owl:Ontology rdf:about="{ROOT}"/>
<owl:DatatypeProperty rdf:about="{ROOT}#h"/><owl:NamedIndividual rdf:about="{ROOT}#oak"><e:h xml:lang=" ">g</e:h>
<e:h>g</e:h></owl:NamedIndividual></rdf:RDF>""".encode()
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "0").mkdir()
            (folder / "0/document").write_bytes(body)
            report = type(self).reader(folder, [
                {"syntax": "RDF/XML", "asked": ROOT, "answered": ROOT, "sha256": sha256(body).hexdigest()}])
        self.assertEqual([row["axioms"] for row in report["documents"]], [3])

    def test_number_that_is_none_costs_no_file_in_any_syntax(self):
        """OWL API asks it for its value where it compares two literals, and would stop there."""
        for pair, name in ((("2.5", "2,5"), "double"), (("2.5", ""), "float"), (("-5", ""), "integer"),
                           (("-5", "tall"), "integer"), (("1", "INF"), "double"), (("INF", "1e0"), "float"),
                           (("7", "9" * 30), "integer"), (("true", "yes"), "boolean")):
            with self.subTest(pair=pair, name=name):
                one, two = (f'"{text}"^^<{_XSD}{name}>' for text in pair)
                body = f"""@prefix owl: <{_OWL}> . <{ROOT}> a owl:Ontology ; <{ROOT}#girth> {one}, {two} .
<{ROOT}#girth> a owl:AnnotationProperty . <{ROOT}#h> a owl:DatatypeProperty . <{ROOT}#oak> a owl:NamedIndividual .
<{ROOT}#oak> <{ROOT}#h> {one}, {two} . <{ROOT}#kind> a <{_RDFS}Datatype> ; owl:equivalentClass
[ a <{_RDFS}Datatype> ; owl:oneOf ( {one} {two} ) ] .""".encode()
                self.complete({ROOT: body}, [(7, 3)], 7)
                typed = [f'rdf:datatype="{_XSD}{name}">{text}</' for text in pair]
                body = f"""<rdf:RDF xmlns:rdf="{_RDF}" xmlns:owl="{_OWL}" xmlns:e="{ROOT}#"><owl:Ontology
rdf:about="{ROOT}">{"".join(f"<e:girth {text}e:girth>" for text in typed)}</owl:Ontology>
<owl:AnnotationProperty rdf:about="{ROOT}#girth"/></rdf:RDF>""".encode()
                self.complete({ROOT: body}, [(1, 0)], 1)
                notes = "".join(f'<Annotation><AnnotationProperty IRI="#girth"/><Literal datatypeIRI="{_XSD}{name}">'
                                f'{text}</Literal></Annotation>' for text in pair)
                list_of = "".join(f'<Literal datatypeIRI="{_XSD}{name}">{text}</Literal>' for text in pair)
                body = self.owl_xml(notes, f'<Declaration>{notes}<Class IRI="#Oak"/></Declaration>',
                                    f'<DataPropertyRange><DataProperty IRI="#h"/><DataOneOf>{list_of}</DataOneOf>'
                                    '</DataPropertyRange>')
                self.complete({ROOT: body}, [(2, 1)], 2)

    def test_cardinality_is_read_from_its_text(self):
        """Where OWL API finds no number, it puts a class of its own in that place, and that is told."""
        for value, number in (('"2"^^x:nonNegativeInteger', True), ("2", True), ('"+2"^^x:int', True),
                              ('"2"^^x:double', True), ('"2"', True), ('"two"^^x:integer', False),
                              ('"2.0"^^x:double', False), ('""^^x:double', False)):
            with self.subTest(value=value):
                report = self.inspect({ROOT: f"""@prefix x: <{_XSD}> . @prefix o: <{_OWL}> . <{ROOT}> a o:Ontology .
<#has> a o:ObjectProperty . <#Tree> a o:Class ; <{_RDFS}subClassOf>
[ a o:Restriction ; o:onProperty <#has> ; o:minCardinality {value} ] .""".encode()})["owl"]
                self.assertEqual(report["code"], None if number else "axiom-guessed")

    def test_class_that_is_deprecated_in_two_ways(self):
        """OWL API makes an annotation of the older one. It is the same as the one that the file states."""
        for value, count in (("true", 2), ('"1"^^x:boolean', 3)):
            body = (f"@prefix x: <{_XSD}> . @prefix o: <{_OWL}> . <{ROOT}> a o:Ontology . "
                    f"<#Tree> a o:Class, o:DeprecatedClass ; o:deprecated {value} .")
            self.complete({ROOT: body.encode()}, [(count, 0)], count)

    def test_class_that_is_disjoint_with_itself(self):
        """OWL API would make another axiom of it, and would stop at the file for owl:Thing and owl:Nothing."""
        for name in (f"{ROOT}#Tree", f"{_OWL}Thing", f"{_OWL}Nothing"):
            with self.subTest(name=name):
                same = f'<Class IRI="{name}"/>'
                body = f"<{ROOT}> a <{_OWL}Ontology> . <{name}> a <{_OWL}Class> ; <{_OWL}disjointWith> <{name}> ."
                self.complete({ROOT: body.encode()}, [(2, 1)], 2)
                both = self.owl_xml(f"<DisjointClasses>{same}{same}</DisjointClasses>",
                                    f"<DisjointClasses>{same}</DisjointClasses>")
                # A set holds a class once, however often it is written.
                self.complete({ROOT: both}, [(1, 1)], 1)

    def in_each_syntax(self, values, count):
        """State each value, a text and a datatype, of one individual. So many facts must be counted."""
        listed = ", ".join(f'"{text}"^^<{name}>' for text, name in values)
        turtle = (f"<{ROOT}> a <{_OWL}Ontology> . <#h> a <{_OWL}DatatypeProperty> . <#oak> a <{_OWL}NamedIndividual> ;"
                  f" <#h> {listed} .")
        self.complete({ROOT: turtle.encode()}, [(2 + count, count)], 2 + count)
        rdf = "".join(f'<e:h rdf:datatype="{name}">{text}</e:h>' for text, name in values)
        body = f"""<rdf:RDF xmlns:rdf="{_RDF}" xmlns:owl="{_OWL}" xmlns:e="{ROOT}#"><owl:Ontology rdf:about="{ROOT}"/>
<owl:DatatypeProperty rdf:about="{ROOT}#h"/><owl:NamedIndividual rdf:about="{ROOT}#oak">{rdf}</owl:NamedIndividual>
</rdf:RDF>"""
        self.complete({ROOT: body.encode()}, [(2 + count, count)], 2 + count)
        facts = (f'<DataPropertyAssertion><DataProperty IRI="#h"/><NamedIndividual IRI="#oak"/><Literal '
                 f'datatypeIRI="{name}">{text}</Literal></DataPropertyAssertion>' for text, name in values)
        self.complete({ROOT: self.owl_xml(*facts)}, [(count, count)], count)
        # As one list, they are as many, whatever their order is.
        listed = [f'<Literal datatypeIRI="{name}">{text}</Literal>' for text, name in values]
        lists = listed, listed[::-1], listed + listed, *([one] for one in dict.fromkeys(listed))
        ranges = ('<DataPropertyRange><DataProperty IRI="#h"/><DataOneOf>{}</DataOneOf></DataPropertyRange>'.format(
            "".join(each)) for each in lists)
        self.complete({ROOT: self.owl_xml(*ranges)}, [(1 + count, 1 + count)], 1 + count)

    def test_literal_says_the_same_however_it_is_written(self):
        """Two statements that say the same are one axiom. So the count shows what each literal was taken for."""
        fact = ('<DataPropertyAssertion{}><DataProperty IRI="#h"/><NamedIndividual IRI="#oak"/>{}'
                '</DataPropertyAssertion>')
        plain = f'<Literal datatypeIRI="{_RDF}PlainLiteral">{{}}</Literal>'
        string = f'<Literal datatypeIRI="{_XSD}string">{{}}</Literal>'
        language = f'<Literal datatypeIRI="{_RDF}langString">{{}}</Literal>'
        english = '<Literal xml:lang="en">{}</Literal>'
        de, en = ' xml:lang="de"', ' xml:lang="en"'
        for root, first, second, axioms in (
            ("", ("", plain.format("g@en")), ("", english.format("g")), 1),
            ("", ("", plain.format("g@")), ("", "<Literal>g</Literal>"), 1),
            ("", ("", plain.format("g@en")), ("", "<Literal>g@en</Literal>"), 2),
            ("", ("", plain.format("g@en")), ("", string.format("g@en")), 2),
            ("", ("", plain.format("a@b@en")), ("", english.format("a@b")), 1),
            # A text of another form is no literal of that datatype. It stays what the file states, in no language.
            ("", ("", plain.format("g")), ("", "<Literal>g</Literal>"), 2),
            ("", ("", plain.format("g@a b")), ("", "<Literal>g@a b</Literal>"), 2),
            ("", ("", plain.format("g")), ("", plain.format("g@")), 2),
            (en, ("", plain.format("g")), ("", plain.format("g")), 1),
            (en, ("", plain.format("g")), ("", "<Literal>g</Literal>"), 2),
            (en, ("", plain.format("g")), ("", '<Literal xml:lang="">g</Literal>'), 2),
            (en, ("", plain.format("g@")), ("", '<Literal xml:lang="">g</Literal>'), 1),
            (en, ("", plain.format("g@example.org")), ("", "<Literal>g@example.org</Literal>"), 2),
            ("", ("", f'<Literal datatypeIRI="{_RDF}langString">g</Literal>'), ("", "<Literal>g</Literal>"), 2),
            # A language that the literal itself states belongs to it. One that only holds around it does not.
            *(("", ("", typed.replace("<Literal", "<Literal" + en).format("g")), ("", english.format("g")), 1)
              for typed in (plain, language)),
            *((root, ("", typed.replace("<Literal", "<Literal" + en).format("g")),
               ("", typed.replace("<Literal", "<Literal" + de).format("g")), 2)
              for typed in (plain, language) for root in ("", en)),
            (en, ("", language.replace("<Literal", '<Literal xml:lang=""').format("g")), ("", language.format("g")), 1),
            # By XML a language holds for all that stands in the element, until another one is stated.
            ("", (de, "<Literal>Gift</Literal>"), (en, "<Literal>Gift</Literal>"), 2),
            ("", (en, "<Literal>g</Literal>"), ("", english.format("g")), 1),
            ("", (' xml:lang=" en "', "<Literal>g</Literal>"), ("", english.format("g")), 1),
            (en, ("", "<Literal>g</Literal>"), ("", english.format("g")), 1),
            (en, ("", '<Literal xml:lang="">g</Literal>'), ("", "<Literal>g</Literal>"), 2),
            (en, (' xml:lang=""', "<Literal>g</Literal>"), ("", string.format("g")), 1),
            (en, (de, english.format("g")), ("", "<Literal>g</Literal>"), 1),
            (en, ("", f'<Literal datatypeIRI="{_RDF}langString">g</Literal>'), ("", english.format("g")), 2),
            (en, ("", '<Literal datatypeIRI="urn:x:t">g</Literal>'),
             (de, '<Literal datatypeIRI="urn:x:t">g</Literal>'), 1),
        ):
            with self.subTest(root=root, first=first, second=second):
                body = self.owl_xml(fact.format(*first), fact.format(*second))
                body = body.replace(b"<Ontology", f"<Ontology{root}".encode())
                self.complete({ROOT: body}, [(axioms, axioms)], axioms)
        # OWL API would take the first two of these for one.
        odd, text = f'<Literal datatypeIRI="{_RDF}langString">g</Literal>', "<Literal>g</Literal>"
        one_of = '<DataPropertyRange><DataProperty IRI="#h"/><DataOneOf>{}</DataOneOf></DataPropertyRange>'
        self.complete({ROOT: self.owl_xml(*(one_of.format(each) for each in (odd + text, text + odd, odd, text)))},
                      [(3, 3)], 3)
        in_english = english.format("g")
        self.complete({ROOT: self.owl_xml(*(one_of.format(each) for each in (
            odd + in_english, in_english + odd, odd, in_english)))}, [(3, 3)], 3)
        # It sorts the two ways to write a text apart. So the order of two classes would change with them.
        either = ('<EquivalentClasses><DataHasValue><DataProperty IRI="#h"/>{}</DataHasValue><DataHasValue>'
                  '<DataProperty IRI="#h"/>{}</DataHasValue></EquivalentClasses>')
        self.complete({ROOT: self.owl_xml(either.format(string.format("a"), "<Literal>b</Literal>"),
                                          either.format("<Literal>a</Literal>", string.format("b")))}, [(1, 1)], 1)
        # A language that is none costs the statement in which it stands. On the root it costs no other.
        text, none = "<Literal>g</Literal>", '<Literal xml:lang="">g</Literal>'
        for bad in (' xml:lang="a b"', ' xml:lang=" "'):
            for body, example in (
                (self.owl_xml(fact.format(bad, text), fact.format("", text)), '<DataPropertyAssertion xml:lang="…">'),
                (self.owl_xml(fact.format("", text), fact.format("", none)).replace(
                    b"<Ontology", f"<Ontology{bad}".encode()), '<Ontology xml:lang="…">'),
            ):
                row = self.inspect({ROOT: body})["owl"]["documents"][0]
                self.assertEqual((row["axioms"], row["unparsed_examples"]), (1, [example]))

    @own_process
    def test_length_of_a_base_is_measured_alike_by_both_readers(self):
        """In whole signs. Java counts each of these letters twice."""
        for length, known in ((3900, True), (7900, True), (8100, False)):
            base = f"{ORIGIN}/" + "\U0001F333" * length
            body = (f'<Ontology xmlns="{_OWL}" xml:base="{base}" ontologyIRI="{ROOT}"><Declaration><Class IRI="/Tree"/>'
                    '</Declaration></Ontology>').encode()
            row = self.inspect({ROOT: body})["owl"]["documents"][0]
            self.assertEqual((row["axioms"], row["unparsed"]), (1, 0) if known else (0, 1))
            name = body.replace(ROOT.encode(), b"/grove")
            if known:
                self.assertEqual(self.inspect({ROOT: name})["ontology_iri"], ROOT)

    @own_process
    def test_what_was_left_out_stays_told_if_the_xml_goes_beyond_a_limit(self):
        """A count of 0 would say that every statement was read."""
        many = " ".join(f'q{i}="y"' for i in range(10001))
        relative = '<Declaration xml:base="tree/"><Class IRI="../Oak"/></Declaration>'
        for more, count in (("", None), ("<Class/>", 1)):
            result = self.inspect({ROOT: self.owl_xml(relative, more, f"<Declaration><Class {many}/></Declaration>")})
            row = result["owl"]["documents"][0]
            self.assertEqual((result["stop"]["code"], row["axioms"], row["unparsed"]), ("axiom-xml-limit", None, count))
            # That one speaks of statements that were read.
            self.assertNotIn("name_uses_resolved_otherwise", row)

    @own_process
    def test_report_says_what_the_count_of_unread_statements_covers(self):
        """A check that stops inside the file counts nothing behind that place, whatever stopped it."""
        tree, odd = '<Declaration><Class IRI="#Tree"/></Declaration>', "<SubclassOf/>"
        # XML 1.1 forbids this sign, and Expat does not know that version. So only the axiom reader stops there.
        curly = (f'<AnnotationAssertion><AnnotationProperty IRI="{_RDFS}comment"/><IRI>#Tree</IRI>'
                 '<Literal>The tree\x92s bark</Literal></AnnotationAssertion>')
        many = f"<Declaration><Class {' '.join(f'q{i}=""' for i in range(10001))}/></Declaration>"
        for version, statements, opening, code, axioms, said in (
            ("1.0", (tree,), "", None, 1, (0, True, False)),
            ("1.0", (tree, odd, curly, odd), "", "axiom-unparsed", 2, (2, True, False)),
            ("1.1", (tree, odd, curly, odd), "", "axiom-parse", None, (1, False, False)),
            ("1.1", (tree, odd, curly, odd), 'note="x"', "axiom-parse", None, (2, False, True)),
            ("1.1", (tree, curly, odd), "", "axiom-parse", None, None),
            ("1.0", (tree, odd, many, odd), "", "axiom-xml-limit", None, (1, False, False)),
            ("1.0", (tree,), 'note="x"', "axiom-unparsed", 1, (1, True, True)),
            # Another element of that name is a statement that is none, and not the opening tag.
            ("1.0", (tree, '<x:Ontology xmlns:x="http://example.org/meta#" title="x"/>'), "", "axiom-unparsed", 1,
             (1, True, False)),
            ("1.0", (tree, *([odd] * 25)), 'note="x"', "axiom-unparsed", 1, (26, True, True)),
        ):
            with self.subTest(version=version, statements=statements[:3], opening=opening):
                body = (f'<?xml version="{version}" encoding="UTF-8"?>'.encode()
                        + self.owl_xml(*statements).replace(b"<Ontology", f"<Ontology {opening}".encode()))
                result = self.inspect({ROOT: body})
                row = result["owl"]["documents"][0]
                self.assertEqual(((result["stop"] or {}).get("code"), row["axioms"]), (code, axioms))
                keys = "unparsed", "unparsed_covers_file", "unparsed_includes_opening_tag"
                self.assertEqual(tuple(row.get(key) for key in keys), said or (None, None, None))
                self.assertEqual(keys[1] in row, said is not None)

    @own_process
    def test_count_covers_the_file_where_only_owl_api_stops(self):
        """Newer versions of Java stop at such a depth themselves. Then the count covers a part of the file."""
        deep = "<ObjectComplementOf>" * 30000 + '<Class IRI="#Tree"/>' + "</ObjectComplementOf>" * 30000
        fact = f'<SubClassOf><Class IRI="#Tree"/>{deep}</SubClassOf>'
        result = self.inspect({ROOT: self.owl_xml("<SubclassOf/>", fact)})
        code, row = result["stop"]["code"], result["owl"]["documents"][0]
        self.assertIn(code, ("axiom-depth", "axiom-xml-limit"))
        self.assertEqual((row["axioms"], row["unparsed"], row["unparsed_covers_file"]),
                         (None, 1, code == "axiom-depth"))

    def test_name_that_is_none_costs_no_count_of_the_main_file(self):
        """A scheme without a host is no name. An import with such a name stops at that import alone."""
        for name in ("http:leaf", "http:/leaf", "HTTP:/" + "Users/sample/leaf.owl"):
            for leaf in (f"<{name}> a <{_OWL}Ontology> .",
                         f'<rdf:RDF xmlns:rdf="{_RDF}" xmlns:owl="{_OWL}"><owl:Ontology rdf:about="{name}"/></rdf:RDF>',
                         f'<Ontology xmlns="{_OWL}" ontologyIRI="{name}"/>'):
                with self.subTest(name=name, leaf=leaf[:9]):
                    result = self.stopped({ROOT: turtle(ROOT, [LEAF]), LEAF: leaf.encode()})
                    self.assertEqual((result["outcome"], result["stop"]["code"]), ("incomplete", "invalid-iri"))
                    self.assertEqual([row["axioms"] for row in result["owl"]["documents"]], [1])
                    self.assertNotIn("sample", evidence.packed(result).decode())
        # Of a class such a name harms nothing.
        body = f"<{ROOT}> a <{_OWL}Ontology> . <http:/leaf> a <{_OWL}Class> ."
        self.complete({ROOT: body.encode()}, [(1, 0)], 1)

    def test_name_that_only_one_reader_makes_out_is_no_fault_of_the_catalog(self):
        """OWL API leaves such a name as it stands, or makes one of its own. No record can hold some of these."""
        rdf = f'<rdf:RDF xmlns:rdf="{_RDF}" xmlns:owl="{_OWL}"{{}}><owl:Ontology rdf:about="{{}}"/>{{}}</rdf:RDF>'
        tree = f"<{ROOT}#Tree> a <{_OWL}Class> ."
        for body in (f"<//a.example:x/b> a <{_OWL}Ontology> . {tree}",
                     f"<{ROOT}> a <{_OWL}Ontology> ; <{_OWL}versionIRI> <//a.example:x/b> . {tree}",
                     rdf.format("", "../../x", f'<owl:Class rdf:about="{ROOT}#Tree"/>'),
                     rdf.format(' xml:base="urn:example:a"', "b", f'<owl:Class rdf:about="{ROOT}#Tree"/>')):
            with self.subTest(body=body):
                result = self.inspect({ROOT: body.encode()})
                self.assertEqual((result["outcome"], result["stop"]["code"]), ("incomplete", "reader-disagreement"))
                self.assertEqual(result["owl"]["documents"][0]["axioms"], 1)

    def stopped(self, files):
        """A reading that the header reader stops at one of the files. The axiom reader gets the others."""
        transport = Discreet()
        transport.routes = {url: (200, body) for url, body in files.items()}
        with TemporaryDirectory() as temporary:
            headers = reading.collect(ROOT, Path(temporary), transport)
            result = evidence.combine(headers, type(self).reader(Path(temporary), headers["documents"]))
        result["checked_at"] = reading.utc_now()
        self.assertEqual(evidence.validate(result, ROOT), result)
        return result

    def test_blank_does_not_hide_a_path_on_one_computer(self):
        """XML lets a name begin with one. Joined to the address of the file, such a path looks like a public name."""
        path = "/" + "Users/sample/leaf.owl"
        for statements in (
            (f'<AnnotationAssertion><AnnotationProperty IRI=" {path}#note"/>',),
            (f'<AnnotationAssertion xml:base="&#10;{path}"><AnnotationProperty IRI="#note"/>',),
            (f'<AnnotationAssertion><AnnotationProperty xml:base=" {path}" IRI="#note"/>',),
            (f'<Prefix name="x" IRI="&#9;{path}#"/>',
             '<AnnotationAssertion><AnnotationProperty abbreviatedIRI="x:note"/>'),
        ):
            with self.subTest(statements=statements):
                end = "<IRI>#Tree</IRI><Literal>Green</Literal></AnnotationAssertion>"
                result = self.inspect({ROOT: self.owl_xml(*statements, end)})
                self.assertEqual(result["owl"]["documents"][0]["undeclared_annotations"], 1)
                self.assertNotIn("sample", evidence.packed(result).decode())
        # Nor does a blank at the end of the base of the whole file, which a name beside it does not take over.
        for base, name in ((f"{path[:-4]} 2.owl", "note"), (f" {path[:-4]} 2.owl", "note"), (f"{path}#a b", "#note")):
            with self.subTest(base=base):
                body = (f'<Ontology xmlns="{_OWL}" xml:base="{base}" ontologyIRI="{ROOT}"><AnnotationAssertion>'
                        f'<AnnotationProperty IRI="{name}"/><IRI>{ROOT}</IRI><Literal>Green</Literal>'
                        '</AnnotationAssertion></Ontology>')
                result = self.inspect({ROOT: body.encode()})
                self.assertEqual(result["owl"]["documents"][0]["undeclared_annotations"], 1)
                self.assertNotIn("sample", evidence.packed(result).decode())

    def test_both_readers_agree_on_what_an_import_is(self):
        tree = f'<Declaration><Class IRI="#Tree"/></Declaration>'
        xsi = 'xmlns:x="http://www.w3.org/2001/XMLSchema-instance" '
        for attributes in ("", 'xml:id="a" xml:lang="en"', 'xml:lang="a b"', 'xml:base="http://example.org/other/"',
                           xsi + 'x:type="Import"', xsi + 'x:schemaLocation="a b"',
                           xsi + 'x:noNamespaceSchemaLocation="a"'):
            with self.subTest(attributes=attributes):
                result = self.complete({ROOT: self.owl_xml(f"<Import {attributes}>{LEAF}</Import>", tree),
                                        LEAF: turtle(LEAF)}, [(1, 0), (1, 0)], 2)
                self.assertEqual(result["imports"], [LEAF])
        # Its base counts for it alone, and OWL API would remember what it made of 'leaf'.
        far = f"{ORIGIN}/far/leaf"
        for attributes, text in ((f'xml:base=" {ORIGIN}/far/ "', "\n leaf "), ('xml:base="far/"', "leaf"),
                                 ('xml:base="a b"', far), ("", "x/../far/./leaf"), ("", "a b/../far/leaf"),
                                 ('xml:base="a b/c"', "/far/leaf"), (f'xml:base="{ORIGIN}/a b/c"', "/far/leaf")):
            with self.subTest(attributes=attributes, text=text):
                body = self.owl_xml(
                    f"<Import {attributes}>{text}</Import>", '<Declaration><Class IRI="leaf"/></Declaration>',
                    f'<Declaration><Class IRI="{LEAF}"/></Declaration>')
                result = self.complete({ROOT: body, far: turtle(far)}, [(1, 0), (1, 0)], 2)
                self.assertEqual(result["imports"], [far])
        # An empty one is the base itself.
        for element in (f'<Import xml:base="{LEAF}#a"/>', f'<Import xml:base="{LEAF}"> \n</Import>'):
            with self.subTest(element=element):
                result = self.complete({ROOT: self.owl_xml(element, tree), LEAF: turtle(LEAF)}, [(1, 0), (1, 0)], 2)
                self.assertEqual(result["imports"], [LEAF])
        for attributes, shown in (('source="x"', 'source="…"'), ('xml:Lang="en"', 'xml:Lang="…"'),
                                  (xsi + 'x:type="Class"', 'x:type="…"'), ('xmlns:y="urn:y" y:id="a"', 'y:id="…"')):
            with self.subTest(attributes=attributes):
                result = self.inspect({ROOT: self.owl_xml(f"<Import {attributes}>{LEAF}</Import>", tree)})
                self.assertEqual((result["stop"]["code"], result["imports"]), ("axiom-unparsed", []))
                self.assertEqual(result["owl"]["documents"][0]["unparsed_examples"], [f"<Import {shown}>"])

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

    @own_process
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

    @own_process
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
