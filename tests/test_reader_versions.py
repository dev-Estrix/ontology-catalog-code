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


def answers(name, folder):
    path = Path(folder) / "document"
    path.write_text(FILES[name], encoding="utf-8")
    try:
        return header.read_header(path, ROOT, ROOT)
    except header.HeaderError as error:
        return {"stop": error.code}


HEADER_READER = {
    1: {"names and a title": "e5166caacfe744a3", "two headers": "5c1f7916df3b0d6e", "no header": "40f9c01d68f28072",
        "a header without a name": "15484a6f43f939a0", "a concept scheme": "40f9c01d68f28072",
        "a property that nobody declares": "e2ce47f69872e43f", "statements left over": "e2ce47f69872e43f",
        "a version with a question mark": "e538fad822c4f9e5", "a mistake": "3889dc3020487072",
        "RDF/XML": "939a2684d5dea965", "OWL/XML": "28129b25f4747d73",
        "OWL/XML with a misspelt element": "28129b25f4747d73", "functional syntax": "a1959b3a24984980"},
}
# The live reader's tests hold these, for the files whose header could be read.
AXIOM_READER = {
    1: {"names and a title": "e2458f9a63929638", "two headers": "20ab7038a06cbe4d", "no header": "880437eb4947ae6f",
        "a concept scheme": "416bd2f5229da4aa", "a property that nobody declares": "b76679359a1344ec",
        "statements left over": "ebf0f88440902ef1", "RDF/XML": "a1daf0da4187e05f", "OWL/XML": "3b702dbb09f76796",
        "OWL/XML with a misspelt element": "3b702dbb09f76796"},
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
        self.assertEqual(load(self.site("later") / "api/v1/index.json")["unavailable_submissions"], [])
        self.assertEqual(self.approve(), key)
        # A new listing still needs a reading by the present readers.
        self.assertIsNone(self.approve(2, LEAF))
        self.assertIn("Start a new check", self.reply.read_text())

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
