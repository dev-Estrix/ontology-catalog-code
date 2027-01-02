"""What each version of the two readers says of a few invented files.

A reader that says something else of one of them has changed. It gets the next number, and its answers get a new
line below. A published line is never changed, since the readings recorded with that version follow it.
"""

from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import evidence, header, history, reading, register
from ontology_catalog.evidence import digest, load
from tests import test_jobs
from tests.practice import LEAF, ORIGIN, ROOT, turtle

_XSD, _SYNTAX = "http://www.w3.org/2001/XMLSchema#", "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
_TURTLE = f"""@prefix owl: <http://www.w3.org/2002/07/owl#> . @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix dcterms: <http://purl.org/dc/terms/> . @prefix skos: <http://www.w3.org/2004/02/skos/core#> . @prefix : <{ROOT}#> .
"""
_RDF = f"""<?xml version="1.0"?><!DOCTYPE rdf:RDF [<!ENTITY owl "http://www.w3.org/2002/07/owl#">]>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:owl="http://www.w3.org/2002/07/owl#"
  xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#" xml:base="{ROOT}">
<owl:Ontology rdf:about=""><owl:versionIRI rdf:resource="{ROOT}/1"/><rdfs:label>Trees</rdfs:label></owl:Ontology>
<rdf:Description rdf:about="#Oak"><rdf:type rdf:resource="&owl;Class"/><rdfs:subClassOf rdf:resource="#Tree"/></rdf:Description>
</rdf:RDF>"""
_XML = f"""<?xml version="1.0"?><Ontology xmlns="http://www.w3.org/2002/07/owl#" xml:base="{ROOT}" ontologyIRI="{ROOT}">
<Prefix name="" IRI="{ROOT}#"/><Declaration><Class abbreviatedIRI=":Oak"/></Declaration><Declaration><Class IRI="#Tree"/></Declaration>
<SubClassOf><Class abbreviatedIRI=":Oak"/><Class IRI="#Tree"/></SubClassOf>"""
FILES = {
    "names and a title": _TURTLE + """<> a owl:Ontology ; owl:versionIRI <grove/1> ; dcterms:title "Trees"@en , "Bäume"@de .
        :Oak a owl:Class ; rdfs:subClassOf :Tree , [a owl:Restriction ; owl:onProperty :bears ; owl:someValuesFrom :Acorn] .""",
    "two headers": _TURTLE + f"<{ORIGIN}/other> a owl:Ontology ; rdfs:label \"Other\" . <> a owl:Ontology . :Oak a owl:Class .",
    "no header": _TURTLE + ":Oak a owl:Class .",
    "a header without a name": _TURTLE + "[] a owl:Ontology . :Oak a owl:Class .",
    "a concept scheme": _TURTLE + "<> a skos:ConceptScheme . :oak a skos:Concept ; skos:inScheme <> ; skos:broader :tree .",
    "a property that nobody declares": _TURTLE + "<> a owl:Ontology . :Oak a owl:Class ; :note \"tall\" ; :bears :acorn .",
    "statements left over": _TURTLE + "<> a owl:Ontology . :Oak a owl:Class ; owl:disjointUnionOf :Tree ; owl:members :Plant .",
    "a version with a question mark": _TURTLE + "<> a owl:Ontology ; owl:versionIRI <?version=2> . :Oak a owl:Class .",
    "a mistake": _TURTLE + "<> a owl:Ontology ; . :Oak a",
    "RDF/XML": _RDF, "OWL/XML": _XML + "</Ontology>",
    "OWL/XML with a misspelt element": _XML + '<SubclassOf><Class IRI="#Tree"/><Class IRI="#Plant"/></SubclassOf></Ontology>',
    "functional syntax": f"Prefix(:=<{ROOT}#>)\nOntology(<{ROOT}> Declaration(Class(:Oak)))",
}


def _states(text, name):
    return text.replace('"1.0"', f'"1.0" encoding="{name}"', 1).replace("Oak", "Bär").replace("Tree", "Bör")


for _syntax, _text in (("RDF/XML", _RDF), ("OWL/XML", _XML + "</Ontology>")):
    FILES[f"{_syntax} in ISO-8859-1"] = _states(_text, "ISO-8859-1").encode("latin-1")
    FILES[f"{_syntax} in UTF-16"] = _states(_text, "UTF-16").encode("utf-16")
    FILES[f"{_syntax} that says utf8"] = _states(_text, "utf8").encode()
    FILES[f"{_syntax} with a mark that says another encoding"] = b"\xef\xbb\xbf" + _states(_text, "ISO-8859-1").encode()
    FILES[f"{_syntax} in UTF-16 that says nothing"] = _text.replace('<?xml version="1.0"?>', "").encode("utf-16-le")
    FILES[f"{_syntax} with half a sign"] = b"\xff\xfe" + _states(_text, "UTF-16").replace("ä", "\ud800").encode(
        "utf-16-le", "surrogatepass")
    FILES[f"{_syntax} in Shift_JIS"] = _states(_text, "Shift_JIS").replace("ä", "木").replace(
        "ö", "本").encode("shift_jis")
_LATIN = _states(_RDF, "ISO-8859-1")
_PAGE = "<!doctype html><title>Not found</title><p>a<br>b"
FILES |= {
    "RDF/XML behind a blank line": ("\n" + _LATIN).encode("latin-1"),
    "RDF/XML without a version of XML": _LATIN.replace(' version="1.0"', "", 1).encode("latin-1"),
    "RDF/XML with a mark and a declaration of GBK": b"\xef\xbb\xbf" + _states(_RDF, "GBK").encode(),
    "RDF/XML that misspells the name of its encoding": _states(_RDF, "ISO 8859-1").encode("latin-1"),
    "RDF/XML that quotes a tag in its first line": _RDF.replace(
        '<?xml version="1.0"?>', '<?xml-stylesheet href="trees.xsl" title="tree -> <html>"?>'),
    "OWL/XML with a long declaration": _states(_XML + "</Ontology>", "ISO-8859-1").replace(
        " encoding", " " * 70000 + "encoding", 1).encode("latin-1"),
    "OWL/XML in macintosh": _states(_XML + "</Ontology>", "macintosh").encode("mac-roman"),
    "Turtle with a zero in its first comment": "#\0\n" + _TURTLE + "<> a owl:Ontology . :Oak a owl:Class .",
    "Turtle in ISO-8859-1": (_TURTLE + '<> a owl:Ontology ; rdfs:label "Bäume" .').encode("latin-1"),
    "Turtle that begins with a name like a tag": "<main> a <http://www.w3.org/2002/07/owl#Ontology> ; <note> 'x",
    "Turtle that quotes a tag":
        f"# From the <html> version\n{_TURTLE}<> a owl:Ontology ; owl:imports <file:///c/leaf> .",
    "a web page in UTF-16": _PAGE.encode("utf-16"), "a web page in UTF-16 without a mark": _PAGE.encode("utf-16-le"),
    "a web page in XHTML": '<div xmlns="http://www.w3.org/1999/xhtml"><p>Not found</p></div>',
    "a heading of HTML": "<h1>Not found</h1>",
}

# What a reader says of these has changed since version 2, or may not change again.
FILES |= {
    "OWL/XML with an import of another form": _XML + f'<Import source="x">{LEAF}</Import></Ontology>',
    "OWL/XML with a title under a prefix of its own": _XML + """<Prefix name="d" IRI="http://purl.org/dc/terms/"/>
<Annotation><AnnotationProperty abbreviatedIRI="d:title"/><Literal>Trees</Literal></Annotation></Ontology>""",
    "OWL/XML with statements that OWL API would misread": _XML + """
<DisjointClasses><Class IRI="#Tree"/></DisjointClasses>
<x:Declaration xmlns:x="urn:x"><Class IRI="#Root"/></x:Declaration>
<DataPropertyAssertion><DataProperty IRI="#age"/><NamedIndividual IRI="#a"/>
<Literal IRI="urn:year">7</Literal></DataPropertyAssertion>
<Declaration><Class IRI="#a b"/></Declaration>
<Declaration xml:base="urn:x"><Class IRI="#Tree"/></Declaration></Ontology>""",
    "OWL/XML with statements that OWL API would refuse": _XML + """
<Declaration><Class xml:id="a" IRI=" #Leaf "/></Declaration>
<Declaration><Class abbreviatedIRI="rdfs:Root"/></Declaration>
<SubClassOf><Class IRI="#Oak"/><ObjectMinCardinality cardinality=" 1 "><ObjectProperty IRI="#has"/>
</ObjectMinCardinality></SubClassOf></Ontology>""",
    "OWL/XML with bare names under a base that ends in '#'": _XML.replace(f'base="{ROOT}"', f'base="{ROOT}#"').replace(
        "#Tree", "Tree") + "</Ontology>",
    "OWL/XML with a base further in": _XML + f"""<Import xml:base="{ORIGIN}/far/">../leaf</Import>
        <SubClassOf xml:base=" {LEAF} "><Class IRI="#Tree"/><Class IRI=" x/../#Plant "/></SubClassOf></Ontology>""",
    "OWL/XML with its version first": _XML.replace(f'ontologyIRI="{ROOT}"',
                                                   f'versionIRI=" {ROOT}/1" ontologyIRI="{ROOT} "') + "</Ontology>",
    "OWL/XML with an instruction that Java would follow": _XML + """<AnnotationAssertion>
        <AnnotationProperty IRI="#note"/>
        <IRI>#Tree</IRI><Literal><?javax.xml.transform.disable-output-escaping?>&lt;/Literal&gt; &amp; so on</Literal>
        </AnnotationAssertion></Ontology>""",
    "OWL/XML with literals that say the same or nothing": _XML.replace("<Ontology", '<Ontology xml:lang="de"') + f"""
        <Annotation><AnnotationProperty IRI="#age"/><Literal datatypeIRI="{_XSD}double">2.5</Literal></Annotation>
        <Annotation><AnnotationProperty IRI="#age"/><Literal datatypeIRI="{_XSD}double">2,5</Literal></Annotation>
        <AnnotationAssertion><AnnotationProperty IRI="#note"/><IRI>#Tree</IRI><Literal>Gift</Literal>
        </AnnotationAssertion><AnnotationAssertion><AnnotationProperty IRI="#note"/><IRI>#Tree</IRI>
        <Literal datatypeIRI="{_SYNTAX}PlainLiteral">Gift@de</Literal></AnnotationAssertion></Ontology>""",
    "RDF/XML with a number that is none": f"""<r:RDF xmlns:r="{_SYNTAX}" xmlns:e="{ROOT}#"
xmlns:o="http://www.w3.org/2002/07/owl#"><o:Ontology r:about="{ROOT}"><e:age r:datatype="{_XSD}double">2.5</e:age>
<e:age r:datatype="{_XSD}double">2,5</e:age></o:Ontology><o:AnnotationProperty r:about="{ROOT}#age"/></r:RDF>""",
    "Turtle with what OWL API would change": f"""@prefix o: <http://www.w3.org/2002/07/owl#> . <{ROOT}> a o:Ontology .
<#h> a o:DatatypeProperty . o:Thing o:disjointWith o:Thing . <#a> a o:NamedIndividual ; <#h> "0"^^<{_XSD}double>,
"-0"^^<{_XSD}double>, "NaN"^^<{_XSD}double>, "yes"^^<{_XSD}boolean>, "false"^^<{_XSD}boolean> .""",
    "Turtle with a number that is none": f"""@prefix o: <http://www.w3.org/2002/07/owl#> . <{ROOT}> a o:Ontology ;
<{ROOT}#age> "2.5"^^<{_XSD}double>, "2,5"^^<{_XSD}double> . <{ROOT}#age> a o:AnnotationProperty .""",
    "OWL/XML with a title under a prefix that nobody declares": _XML + """
<Annotation><AnnotationProperty abbreviatedIRI="rdfs:label"/><Literal>Trees</Literal></Annotation></Ontology>""",
    "RDF/XML with a name that has a scheme and no host": _RDF.replace('rdf:about=""', 'rdf:about="http:/grove"'),
    "RDF/XML with a number for a title": _RDF.replace("<rdfs:label>", f'<rdfs:label rdf:datatype="{_XSD}int">007'),
    "Turtle with a title that holds its language": _TURTLE + f"""<> a owl:Ontology ;
rdfs:label "Trees@en"^^<{_SYNTAX}PlainLiteral> . <#a tree> a owl:Class .""",
    "a broken page behind a style sheet":
        '<?xml-stylesheet href="a.css"?><html xmlns="http://www.w3.org/1999/xhtml"><p>Not<br>found</p></html>',
}


def written(name):
    """The bytes of a file. Where its encoding is not the point, they are in UTF-8."""
    return FILES[name] if isinstance(FILES[name], bytes) else FILES[name].encode()


def answers(name, folder):
    path = Path(folder) / "document"
    path.write_bytes(written(name))
    try:
        return header.read_header(path, ROOT, ROOT)
    except header.HeaderError as error:
        return {"stop": error.code} | error.facts


HEADER_READER = {
    1: {"names and a title": "e5166caacfe744a3", "two headers": "5c1f7916df3b0d6e", "no header": "40f9c01d68f28072",
        "a header without a name": "15484a6f43f939a0", "a concept scheme": "40f9c01d68f28072",
        "a property that nobody declares": "e2ce47f69872e43f", "statements left over": "e2ce47f69872e43f",
        "a version with a question mark": "e538fad822c4f9e5", "a mistake": "3889dc3020487072",
        "RDF/XML": "939a2684d5dea965", "OWL/XML": "28129b25f4747d73",
        "OWL/XML with a misspelt element": "28129b25f4747d73", "functional syntax": "a1959b3a24984980"},
}
# Version 2 reads XML in the encoding that the file states. Beside some stops it gives facts. It says 'web page' only
# where that is certain.
HEADER_READER[2] = HEADER_READER[1] | {
    "RDF/XML in ISO-8859-1": "1e8d45d80f1503fb", "OWL/XML in ISO-8859-1": "844c2455cd2a296d",
    "RDF/XML in UTF-16": "f9da0c5785c659b6", "OWL/XML in UTF-16": "815564657bd4e13b",
    "RDF/XML that says utf8": "7d04e5288f2f11de", "OWL/XML that says utf8": "28129b25f4747d73",
    "RDF/XML with a mark that says another encoding": "f564308914101341",
    "OWL/XML with a mark that says another encoding": "f564308914101341",
    "RDF/XML with a mark and a declaration of GBK": "a38a21a25a897d0a",
    "RDF/XML in UTF-16 that says nothing": "8458a985e8b6a7b4",
    "OWL/XML in UTF-16 that says nothing": "8458a985e8b6a7b4",
    "RDF/XML with half a sign": "d56823930cf022b9", "OWL/XML with half a sign": "d56823930cf022b9",
    "RDF/XML in Shift_JIS": "35a19e9695a7f582", "OWL/XML in Shift_JIS": "35a19e9695a7f582",
    "RDF/XML behind a blank line": "953a53547ea80a52", "RDF/XML without a version of XML": "3d17df74e0843f1e",
    "Turtle in ISO-8859-1": "14ecf8f236142b1d", "Turtle that begins with a name like a tag": "3889dc3020487072",
    "Turtle that quotes a tag": "36dc8a8b1fab7e0a", "a web page in UTF-16": "6903c607e8d5cd31",
    "a web page in UTF-16 without a mark": "e87be69891e0318b", "a web page in XHTML": "6903c607e8d5cd31",
    "a heading of HTML": "e87be69891e0318b",
    "RDF/XML that misspells the name of its encoding": "7308828980eebabc",
    "RDF/XML that quotes a tag in its first line": "939a2684d5dea965",
    "OWL/XML with a long declaration": "844c2455cd2a296d",
    "OWL/XML in macintosh": "9237a856fe7d9df2",
    "Turtle with a zero in its first comment": "e2ce47f69872e43f",
}
# Version 3 takes only XML's own blanks for blanks, and does not refuse an OWL/XML file for a mistake in a statement. In
# every syntax it completes a relative name by RFC 3986 alone, and shows a title as the file writes it.
HEADER_READER[3] = HEADER_READER[2] | {
    "OWL/XML with an import of another form": "28129b25f4747d73",
    "OWL/XML with a title under a prefix of its own": "f4d594ea31180de8",
    "OWL/XML with statements that OWL API would misread": "28129b25f4747d73",
    "OWL/XML with statements that OWL API would refuse": "28129b25f4747d73",
    "OWL/XML with bare names under a base that ends in '#'": "28129b25f4747d73",
    "OWL/XML with a base further in": "36587b3903dabb25",
    "OWL/XML with its version first": "f57d8f9a50dc2e06",
    "OWL/XML with an instruction that Java would follow": "28129b25f4747d73",
    "OWL/XML with literals that say the same or nothing": "28129b25f4747d73",
    "RDF/XML with a number that is none": "909d5f69e05687ef",
    "Turtle with what OWL API would change": "e2ce47f69872e43f",
    "Turtle with a number that is none": "e2ce47f69872e43f",
    "a broken page behind a style sheet": "e87be69891e0318b",
    "OWL/XML with a title under a prefix that nobody declares": "28129b25f4747d73",
    "RDF/XML with a name that has a scheme and no host": "76b30f54c7569dfd",
    "RDF/XML with a number for a title": "8ba54ef385d0d7ee",
    "Turtle with a title that holds its language": "6c71fc4a3d77cab5",
}
# The live reader's tests hold these, for the files whose header could be read.
AXIOM_READER = {
    1: {"names and a title": "e2458f9a63929638", "two headers": "20ab7038a06cbe4d", "no header": "880437eb4947ae6f",
        "a concept scheme": "416bd2f5229da4aa", "a property that nobody declares": "b76679359a1344ec",
        "statements left over": "ebf0f88440902ef1", "RDF/XML": "a1daf0da4187e05f", "OWL/XML": "3b702dbb09f76796",
        "OWL/XML with a misspelt element": "3b702dbb09f76796"},
}
# Version 2 reads XML in the encoding that the file states.
AXIOM_READER[2] = AXIOM_READER[1] | {
    "RDF/XML in ISO-8859-1": "a1daf0da4187e05f", "OWL/XML in ISO-8859-1": "3b702dbb09f76796",
    "RDF/XML in UTF-16": "a1daf0da4187e05f", "OWL/XML in UTF-16": "3b702dbb09f76796",
    "RDF/XML that says utf8": "a1daf0da4187e05f", "OWL/XML that says utf8": "3b702dbb09f76796",
    "RDF/XML that quotes a tag in its first line": "a1daf0da4187e05f",
    "OWL/XML with a long declaration": "3b702dbb09f76796",
    "Turtle with a zero in its first comment": "6fbc299678c02640",
}
# Version 3 holds each statement of OWL/XML against the standard, and counts those that it leaves unread. It completes a
# relative name by RFC 3986 and XML Base, and counts those that OWL API would read otherwise. It says what the count
# covers. In every syntax it keeps a literal by its text and its datatype, and a class that is disjoint with itself.
AXIOM_READER[3] = AXIOM_READER[2] | {
    "OWL/XML": "f4881e1d23f2dcb5",
    "OWL/XML with a misspelt element": "73f788a8559c27d4",
    "OWL/XML in ISO-8859-1": "f4881e1d23f2dcb5",
    "OWL/XML in UTF-16": "f4881e1d23f2dcb5",
    "OWL/XML that says utf8": "f4881e1d23f2dcb5",
    "OWL/XML with a long declaration": "f4881e1d23f2dcb5",
    "OWL/XML with an import of another form": "b97743711b1f7924",
    "OWL/XML with a title under a prefix of its own": "2596888160d4753a",
    "OWL/XML with statements that OWL API would misread": "92c54547b7eecf97",
    "OWL/XML with statements that OWL API would refuse": "45a004c7ca6ee9a9",
    "OWL/XML with bare names under a base that ends in '#'": "f471ce556ac32702",
    "OWL/XML with a base further in": "f85a12f03ba7b00a",
    "OWL/XML with its version first": "d287aa7ad3b60940",
    "OWL/XML with an instruction that Java would follow": "461ea335e33b5e43",
    "OWL/XML with literals that say the same or nothing": "71847d03497cdbfa",
    "RDF/XML with a number that is none": "6fbc299678c02640",
    "Turtle with what OWL API would change": "6ccf857f00054752",
    "Turtle with a number that is none": "6fbc299678c02640",
    "OWL/XML with a title under a prefix that nobody declares": "92e7b7877b562108",
    "RDF/XML with a number for a title": "a1daf0da4187e05f",
    "Turtle with a title that holds its language": "6fbc299678c02640",
}


class Versions(TestCase):
    maxDiff = None

    def test_the_header_reader_says_what_its_version_says(self):
        with TemporaryDirectory() as folder:
            said = {name: digest(answers(name, folder))[:16] for name in FILES}
        self.assertEqual(said, HEADER_READER[reading.HEADER_READER],
                         "The header reader has changed. Give it the next version and a new line here.")

    def test_each_version_says_something_new(self):
        for lines, newest in ((HEADER_READER, evidence.HEADER["reader_version"]),
                              (AXIOM_READER, evidence.READER["reader_version"])):
            self.assertEqual(list(lines), list(range(1, newest + 1)))
            self.assertEqual(len({digest(line) for line in lines.values()}), newest)


class ChangedReaders(TestCase):
    setUp, command, prepare, submit, approve, site = (getattr(test_jobs.Jobs, name) for name in (
        "setUp", "command", "prepare", "submit", "approve", "site"))

    def without_versions(self):
        """What the program recorded before its readers had versions."""
        plain = [{key: value for key, value in reader.items() if key != "reader_version"}
                 for reader in (evidence.HEADER, evidence.READER)]
        settings = patch("ontology_catalog.reading.header_settings", return_value=plain[0])
        return settings, patch.object(evidence, "HEADER", plain[0]), patch.object(evidence, "READER", plain[1])

    def test_every_reading_names_both_versions(self):
        self.submit()
        readers = load(self.data / "submissions/1.json")["latest"]["readers"]
        self.assertEqual([reader["reader_version"] for reader in readers],
                         [reading.HEADER_READER, evidence.READER["reader_version"]])

    def test_what_was_recorded_before_versions_stays_valid(self):
        with ExitStack() as stack:
            for change in self.without_versions():
                stack.enter_context(change)
            self.submit()
            key = self.approve()
            self.submit(2, LEAF)
        self.assertNotIn("reader_version", str(register.active(self.records, self.data)[key]["listed"]["readers"]))
        self.submit(None)
        row = register.active(self.records, self.data)[key]
        self.assertEqual((row["change"], row["last_successful"]), ("unchanged", row["latest"]))
        self.assertEqual(history.read_otherwise(row), "")
        newer = deepcopy(row["latest"])
        newer["owl"]["documents"][0]["axioms"] += 1
        self.assertEqual(history.read_otherwise(dict(row, latest=newer)), "unnamed")
        site = self.site("later")
        self.assertEqual(load(site / "api/v1/index.json")["unavailable_submissions"], [])
        page = (site / "submissions/2/index.html").read_text()
        self.assertNotIn("A curator can now review", page)
        self.assertIn("A curator needs a new check", page)
        self.assertEqual(self.approve(), key)
        # A new listing still needs a reading by the present readers.
        self.assertIsNone(self.approve(2, LEAF))
        self.assertIn("Start a new check", self.reply.read_text())

    def test_a_waiting_submission_needs_the_readers_in_use_for_new_listings(self):
        self.submit()
        for name in ("HEADER", "READER"):
            with self.subTest(name=name), patch.dict(getattr(evidence, name), reader_version=100):
                page = (self.site(name) / "submissions/1/index.html").read_text()
                self.assertNotIn("A curator can now review", page)
                self.assertIn("A curator needs a new check", page)
                self.assertIn("close and reopen", page)
                self.assertIsNone(self.approve())
                self.assertIn("Start a new check", self.reply.read_text())
        self.assertIn("A curator can now review", (self.site("current") / "submissions/1/index.html").read_text())
        self.assertIsNotNone(self.approve())

    def test_a_changed_reader_is_not_told_as_a_changed_file(self):
        self.submit()
        key = self.approve()
        row = register.active(self.records, self.data)[key]
        newer = deepcopy(row["latest"])
        newer["ontology_iri"] = newer["documents"][0]["ontology_iri"] = ORIGIN + "/hedge"
        newer["owl"]["documents"][0]["ontology_iri"] = ORIGIN + "/hedge"
        # The same answer by the same reader would be a contradiction. Only another version can find another name.
        self.assertEqual(history.read_otherwise(dict(row, latest=newer)), "")
        settings = dict(evidence.HEADER, reader_version=reading.HEADER_READER + 1)
        newer["readers"][0] = settings
        self.assertEqual(history.read_otherwise(dict(row, latest=newer)), "changed")
        self.assertEqual(history.project(row["listed"], row["last_successful"], newer), "unchanged")
        moved = deepcopy(newer)
        moved["documents"][0]["sha256"] = "0" * 64
        self.assertEqual(history.read_otherwise(dict(row, latest=moved)), "")
        self.assertEqual(history.project(row["listed"], row["last_successful"], moved), "identity")
        with patch.object(evidence, "HEADER", settings):
            register.recheck(self.data, row, newer)
            self.assertEqual(self.approve(), key)
        row = register.active(self.records, self.data)[key]
        self.assertEqual((row["listed"]["ontology_iri"], row["last_successful"]), (ORIGIN + "/hedge", row["listed"]))

    def test_a_reader_that_finds_no_name_any_more_takes_none_away(self):
        """The address may also be that of a listing without a name, and then two listings would be known by it."""
        self.source.routes[ROOT] = 200, b"@prefix owl: <http://www.w3.org/2002/07/owl#> . <#Oak> a owl:Class ."
        self.submit()
        register.withdraw(self.approve(), "identity", self.records, self.data)
        self.source.routes[ROOT] = 200, turtle(ROOT)
        self.submit(2)
        key = self.approve(2)
        row = register.active(self.records, self.data)[key]
        newer = deepcopy(row["latest"])
        for found in (newer, newer["documents"][0], newer["owl"]["documents"][0]):
            found["ontology_iri"] = None
        newer["readers"][0] = settings = dict(evidence.HEADER, reader_version=reading.HEADER_READER + 1)
        with patch.object(evidence, "HEADER", settings):
            register.recheck(self.data, row, newer)
            self.assertIsNone(self.approve(2))
        self.assertIn("The listing keeps its reading and its name.", self.reply.read_text())
        self.assertEqual(register.active(self.records, self.data)[key]["listed"]["ontology_iri"], ROOT)

    def test_a_changed_reader_cannot_take_the_name_of_another_listing(self):
        self.submit()
        self.submit(2, LEAF)
        key, other = self.approve(), self.approve(2, LEAF)
        row = register.active(self.records, self.data)[key]
        newer = deepcopy(row["latest"])
        for found in (newer, newer["documents"][0], newer["owl"]["documents"][0]):
            found["ontology_iri"] = LEAF + "#"
        newer["readers"][0] = settings = dict(evidence.HEADER, reader_version=reading.HEADER_READER + 1)
        with patch.object(evidence, "HEADER", settings):
            register.recheck(self.data, row, newer)
            self.assertIsNone(self.approve())
        self.assertIn(f"now states the ontology IRI of the listing at #2 ({other})", self.reply.read_text())
