"""Import claims from invented listed readings. No lookup, even of a newer check."""

from copy import deepcopy
from hashlib import sha256
from unittest import TestCase

from ontology_catalog import exchange
from ontology_catalog.groups import attach, host

ROOT, OAK, ELM, FIR = (f"https://trees.example.org/{tree}" for tree in ("wood", "oak", "elm", "fir"))


def file(address, depth=0, imports=(), **changes):
    return dict(asked=address, answered=address, depth=depth, imports=list(imports), status=200,
                syntax="Turtle", sha256=sha256(address.encode()).hexdigest(),
                ontology_iri=address, version_iri=None) | changes


def entry(key, root, *imports, loaded=True):
    listed = {k: root[k] for k in ("ontology_iri", "version_iri", "imports")}
    listed.update(documents=[root, *imports], owl={"with_imports": loaded})
    return dict(key=key, name=key.title(), listed=listed, practice=False)


class ImportLinks(TestCase):
    def test_host_keeps_subdomains(self):
        self.assertEqual(host("https://www.Trees.Example.org:8181/oak"), "www.trees.example.org")
        self.assertEqual(host(OAK), "trees.example.org")
        self.assertIsNone(host("urn:tree:oak"))
        self.assertIsNone(host(None))

    def test_reverse_counts_the_importer_once_and_prefers_a_direct_path(self):
        root = entry("wood", file(ROOT, imports=[ELM + "#leaf", OAK]),
                     file(ELM, 1, answered=ELM + ".ttl"), file(OAK, 1, [ELM, FIR]), file(FIR, 2))
        oak = entry("oak", file(OAK, imports=[ELM, FIR]), file(ELM, 1), file(FIR, 1))
        elm, fir = entry("elm", file(ELM)), entry("fir", file(FIR))
        root["latest"] = entry("later", file(ROOT))["listed"]
        saved = deepcopy(root["listed"])
        attach([root, oak, elm, fir])
        self.assertEqual(root["listed"], saved)
        closure = root["connections"]["import_closure"]
        self.assertEqual([(m["iri"], m["depth"], m["imported_by"]) for m in closure],
                         [(ELM + "#leaf", 1, None), (OAK, 1, None), (FIR, 2, OAK)])
        self.assertEqual(closure[0]["received"]["final_url"], ELM + ".ttl")
        self.assertCountEqual([(m["id"], m["iri"]) for m in elm["connections"]["imported_by"]],
                              [("wood", ELM + "#leaf"), ("oak", ELM)])
        self.assertEqual(elm["connections"]["imported_by_closure"], [])
        self.assertEqual(fir["connections"]["imported_by_closure"],
                         [dict(id="wood", name="Wood", iri=FIR, level="same-bytes")])

    def test_compare_the_two_declarations_without_ordering_versions(self):
        version = OAK + ".owl"
        for declared, level in ((OAK + ".ttl", "same-ontology-other-version"),
                                (version, "same-declared-version"), (None, None)):
            with self.subTest(declared=declared):
                imported = file(OAK + ".ttl", 1, ontology_iri=OAK, version_iri=declared)
                root = entry("wood", file(ROOT, imports=[imported["asked"]]), imported)
                oak = entry("oak", file(version, ontology_iri=OAK, version_iri=version))
                attach([root, oak])
                member, = root["connections"]["import_closure"]
                self.assertEqual(member["link"]["level"], level)
                self.assertEqual(member["link"]["entry"], "oak")
                self.assertEqual(member["catalog_id"], "oak" if level else None)
                self.assertEqual(member["received"]["declares"]["version_iri"], declared)
                self.assertEqual(bool(oak["connections"]["imported_by"]), bool(level))

    def test_a_changed_spelling_practice_or_withdrawal_cannot_supply_a_match(self):
        root = entry("wood", file(ROOT, imports=[OAK]), file(OAK, 1))
        other = entry("other", file(OAK.replace("https:", "http:")))
        practice = dict(entry("practice", file(OAK)), practice=True)
        retired = dict(entry("former", file(OAK)), status="withdrawn")
        attach([root, other, practice, retired])
        member, = root["connections"]["import_closure"]
        self.assertIsNone(member["catalog_id"])
        self.assertEqual(other["connections"]["imported_by"], [])
        self.assertEqual(practice["connections"]["imported_by"], [])

    def test_a_cycle_and_two_files_for_one_ontology_without_a_confirmed_load(self):
        first, second = OAK + "/1", OAK + "/2"
        root = entry("wood", file(ROOT, imports=[first, second]),
                     file(first, 1, [ROOT], ontology_iri=OAK, version_iri=first),
                     file(second, 1, ontology_iri=OAK, version_iri=second), loaded=False)
        oak = entry("oak", file(second, ontology_iri=OAK, version_iri=second))
        attach([root, oak])
        self.assertEqual([m["iri"] for m in root["connections"]["import_closure"]], [first, second])
        self.assertEqual(oak["connections"]["imported_by"], [])
        self.assertEqual(root["connections"]["imported_by_closure"], [])

    def test_two_files_with_different_version_iris_count_one_importer(self):
        first, second = OAK + "/1", OAK + "/2"
        root = entry("wood", file(ROOT, imports=[first, second]),
                     file(first, 1, ontology_iri=OAK, version_iri=first),
                     file(second, 1, ontology_iri=OAK, version_iri=second))
        oak = entry("oak", file(first, ontology_iri=OAK, version_iri=first))
        attach([root, oak])
        self.assertEqual([m["link"]["level"] for m in root["connections"]["import_closure"]],
                         ["same-bytes", "same-ontology-other-version"])
        self.assertEqual([m["id"] for m in oak["connections"]["imported_by"]], ["wood"])

    def test_a_declared_import_beyond_depth_five_is_still_told(self):
        chain = [ROOT + str(i) for i in range(7)]
        root = entry("wood", *(file(chain[i], i, [chain[i + 1]]) for i in range(6)), loaded=False)
        leaf = entry("leaf", file(chain[-1]))
        attach([root, leaf])
        last = root["connections"]["import_closure"][-1]
        self.assertEqual((last["iri"], last["depth"], last["imported_by"]), (chain[6], 6, chain[5]))
        self.assertIs(last["loaded"], False)
        self.assertIsNone(last["received"])
        self.assertEqual(leaf["connections"]["imported_by_closure"], [])

    def test_a_failed_request_can_only_name_a_candidate(self):
        missing = file(FIR, 1, status=404, syntax=None, sha256=None, ontology_iri=None)
        oak = entry("oak", file(OAK, version_iri=FIR))
        elm = entry("elm", file(ELM, version_iri=FIR))
        for masked, entries, level in ((False, [oak], "named-not-retrieved"),
                                       (False, [oak, elm], "ambiguous"), (True, [oak], None)):
            with self.subTest(level=level):
                main = file(ROOT, imports=[FIR], imports_query_omitted=masked)
                root = entry("wood", main, missing, loaded=False)
                attach([root, *entries])
                member, = root["connections"]["import_closure"]
                self.assertEqual((member["status"], member["link"]["level"]), (404, level))
                self.assertEqual(oak["connections"]["imported_by"], [])
                self.assertIsNone(member["catalog_id"])
                self.assertNotIn("catalog_name", member)
                self.assertEqual(member["link"]["entry"], "oak" if level == "named-not-retrieved" else None)

    def test_a_web_page_with_a_digest_is_still_no_ontology_file(self):
        page = file(OAK, 1, syntax=None, ontology_iri=None, stop={"code": "web-page"})
        root = entry("wood", file(ROOT, imports=[OAK]), page, loaded=False)
        oak = entry("oak", file(OAK))
        attach([root, oak])
        member, = root["connections"]["import_closure"]
        self.assertIs(member["loaded"], False)
        self.assertEqual(member["link"]["level"], "named-not-retrieved")
        self.assertEqual(oak["connections"]["imported_by"], [])

    def test_reader_disagreement_breaks_the_chain_even_if_the_bytes_match(self):
        root = entry("wood", file(ROOT, imports=[OAK]), file(OAK, 1, [FIR]), file(FIR, 2))
        fir = entry("fir", file(FIR))
        reports = [dict(doc, axioms=1) for doc in root["listed"]["documents"]]
        reports[1]["version_iri"] = OAK + "/other"
        root["listed"]["owl"]["documents"] = reports
        attach([root, fir])
        self.assertEqual(fir["connections"]["imported_by_closure"], [])

    def test_strongest_direct_evidence_wins_even_when_the_address_sorts_last(self):
        first, last = OAK + "/a", OAK + "/z"
        for declared, level in ((first, "same-declared-version"), (last, "same-ontology-other-version")):
            with self.subTest(level=level):
                root = entry("wood", file(ROOT, imports=[first, last]),
                             file(first, 1, ontology_iri=OAK, version_iri=first),
                             file(last, 1, ontology_iri=OAK, version_iri=last))
                oak = entry("oak", file(OAK, version_iri=declared))
                attach([root, oak])
                rows = root["connections"]["import_closure"]
                self.assertEqual(rows[0]["link"]["level"], level)
                match, = oak["connections"]["imported_by"]
                self.assertEqual((match["iri"], match["level"]), (declared, "same-declared-version"))
                # Listing the actual bytes gives a stronger match.
                oak = entry("oak", file(last, ontology_iri=OAK, version_iri=last))
                attach([root, oak])
                match, = oak["connections"]["imported_by"]
                self.assertEqual((match["iri"], match["level"]), (last, "same-bytes"))

    def test_recorded_load_and_reverse_link_survive_a_withheld_query_or_a_disputed_parent(self):
        for problem in ("query", "disputed first", "disputed second"):
            with self.subTest(problem=problem):
                main = file(ROOT, imports=[ELM, OAK], imports_query_omitted=problem == "query")
                root = entry("wood", main, file(ELM, 1, [FIR], query_omitted=problem == "query"),
                             file(OAK, 1, [FIR], query_omitted=False), file(FIR, 2))
                docs = root["listed"]["documents"]
                reports = [dict(doc, axioms=1) for doc in docs]
                if problem != "query":
                    reports[1 if problem == "disputed first" else 2]["version_iri"] = ROOT + "/other"
                root["listed"]["owl"]["documents"] = reports
                elm, oak, fir = (entry(key, file(iri)) for key, iri in (("elm", ELM), ("oak", OAK), ("fir", FIR)))
                attach([root, elm, oak, fir])
                closure = root["connections"]["import_closure"]
                self.assertEqual([m["iri"] for m in closure], [ELM, OAK, FIR])
                self.assertTrue(all(m["loaded"] and m["received"]["loaded"] for m in closure))
                for old, new in zip(exchange._imports(root["listed"]), closure[:2], strict=True):
                    self.assertEqual(old["loaded"], new["loaded"])
                    self.assertEqual(old["received"]["loaded"], new["received"]["loaded"])
                reverse, = fir["connections"]["imported_by_closure"]
                self.assertEqual(reverse["id"], "wood")
                self.assertEqual(bool(elm["connections"]["imported_by"]), problem != "disputed first")
                self.assertEqual(bool(oak["connections"]["imported_by"]), problem != "disputed second")

    def test_an_import_over_the_document_limit_keeps_its_name_without_an_invented_request(self):
        targets = [ROOT + str(i) for i in range(100)]
        root = entry("wood", file(ROOT, imports=targets), loaded=False)
        last = entry("last", file(targets[-1]))
        attach([root, last])
        closure = root["connections"]["import_closure"]
        self.assertEqual(len(closure), 100)
        self.assertEqual(closure[-1]["iri"], targets[-1])
        self.assertTrue(all(not m["loaded"] and m["received"] is None for m in closure))
        self.assertIsNone(closure[-1]["catalog_id"])
        self.assertEqual(last["connections"]["imported_by"], [])
