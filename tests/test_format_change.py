"""Changes of the main file's syntax in invented readings."""

from copy import deepcopy
from unittest import TestCase

from ontology_catalog import history, pages, register
from ontology_catalog.stops import explain
from tests import test_jobs
from tests.practice import LEAF, ROOT, turtle
from tests.test_evidence import simulated_reader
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

    def test_no_axiom_reading_of_the_main_file(self):
        item = example()
        item["latest"].pop("owl")
        self.assertIn("Both files state the same version IRI", pages._change(item))
        self.assertNotIn("same counts", pages._change(item))

    def test_an_import_dispute_between_different_headers_is_not_a_version_dispute(self):
        item = example()
        later = item["latest"]
        later["documents"][0]["other_headers"] = ["urn:test:second"]
        later["owl"]["documents"][0].update(ontology_iri="urn:test:second", version_iri=None,
                                              imports=["urn:test:extra"])
        self.assertIn("Both files state the same version IRI", pages._change(item))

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


class VersionComparison(TestCase):
    setUp, command, prepare, submit, approve, site = (getattr(test_jobs.Jobs, name) for name in (
        "setUp", "command", "prepare", "submit", "approve", "site"))

    def changed_format(self, disputed):
        version = ROOT + "/v1"
        xml = f"""<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
                            xmlns:owl="http://www.w3.org/2002/07/owl#">
          <owl:Ontology rdf:about="{ROOT}"><owl:versionIRI rdf:resource="{version}"/></owl:Ontology>
        </rdf:RDF>"""

        def reader(folder, documents):
            report = simulated_reader(folder, documents)
            if disputed == "other":
                report["documents"][0].update(ontology_iri="urn:test:second", version_iri=None)
            else:
                report["documents"][0]["version_iri"] = ROOT + "/v2"
            return report

        self.source.routes[ROOT] = 200, xml.encode()
        self.submit(reader=reader if disputed == "listed" else simulated_reader)
        key = self.approve()
        extra = b"<urn:test:second> a owl:Ontology .\n" if disputed == "other" else b""
        self.source.routes[ROOT] = 200, turtle(ROOT, version=version) + extra
        self.submit(None, reader=simulated_reader if disputed == "listed" else reader)
        item = register.active(self.records, self.data)[key]
        if disputed == "other":
            self.assertEqual(item["latest"]["documents"][0]["other_headers"], ["urn:test:second"])
            self.assertIsNone(item["latest"]["stop"])
        else:
            self.assertEqual(item[disputed]["stop"]["code"], "reader-disagreement")
        site = self.site("changed")
        for path in ("index.html", "submissions/1/index.html", f"ontologies/{key}/index.html"):
            text = Markup((site / path).read_text()).text
            self.assertIn("different bytes", text, path)
            self.assertIn("A curator needs to review the change.", text, path)
            for words in ("The file received at this check was in Turtle.", "The listed copy was in RDF/XML.",
                          "Both files state the same version IRI, as read"):
                self.assertEqual(words in text, disputed == "other", (path, words))
            if disputed == "other":
                self.assertIn("Both files state the same version IRI, as read · " + version, text)
            self.assertNotIn("The axiom reader reported the same counts", text)

    def test_disputed_version_at_listing(self):
        self.changed_format("listed")

    def test_disputed_version_at_recheck(self):
        self.changed_format("latest")

    def test_readers_chose_different_headers_in_the_same_file(self):
        self.changed_format("other")

    def test_disputed_version_at_either_address(self):
        for n, side in enumerate(("submitted", "alternate"), 1):
            address, iri = ROOT + str(n), LEAF + str(n)
            body = turtle(iri, version=iri + "/v1")
            self.source.routes[address] = 200, body
            self.source.routes[iri] = 200, body + b"\n"

            def reader(folder, documents):
                report = simulated_reader(folder, documents)
                if documents[0]["asked"] == (address if side == "submitted" else iri):
                    report["documents"][0]["version_iri"] = iri + "/v2"
                return report

            self.submit(n, address, reader=reader)
            key = self.approve(n, address)
            item = register.active(self.records, self.data)[key]
            self.assertEqual(item[side]["stop"]["code"], "reader-disagreement")
            site = self.site(side)
            for path in (f"submissions/{n}/index.html", f"ontologies/{key}/index.html"):
                text = Markup((site / path).read_text()).text
                self.assertIn("The two addresses returned different bytes.", text)
                self.assertIn("The catalog could not compare their stated versions.", text)
                self.assertNotIn("Both files state the same version IRI", text)
