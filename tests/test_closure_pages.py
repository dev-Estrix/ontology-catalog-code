"""A listed file can load an import whose version IRI differs from its own listing."""

from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import fetch, groups, pages, register
from ontology_catalog.disclosure import WITHHELD
from ontology_catalog.evidence import load
from tests.practice import LEAF, ROOT, turtle
from tests.test_as_entered import Forest, NAME, NEW, OLD
from tests.test_evidence import simulated_reader
from tests.test_group_links import ELM, OAK, entry, file
from tests.test_jobs import OTHER, Patient
from tests.test_pages import Markup


def listing(n, name, root, *imports, loaded=True):
    item = entry(f"oc-{n:08d}", root, *imports, loaded=loaded)
    item["name"] = name
    item["listed"].update(syntax="Turtle", checked_at="2026-01-01T00:00:00Z")
    return item


class ImportDisplay(TestCase):
    def test_titles_and_version_pairs_identify_the_files_that_were_read(self):
        a, b, c, d = (ROOT + f"/v/{n}" for n in (77, 12, 38, 51))
        grove = listing(1, "Grove", file(ROOT, imports=[ELM, OAK]),
                        file(ELM, 1, title="Elm 2019", version_iri=a),
                        file(OAK, 1, title=WITHHELD, version_iri=c))
        elm = listing(2, "Elm 2020", file(b, ontology_iri=ELM, version_iri=b))
        oak = listing(3, "Oak", file(d, ontology_iri=OAK, version_iri=d))
        groups.attach([grove, elm, oak])
        panel = pages._connections(grove).split('id="imported-by"')[0]
        rows = panel.split("<li>")[2:]
        for part, title, peer in zip(rows, ("Elm 2019", OAK), (elm, oak), strict=True):
            visible = Markup(part.split("<details>")[0])
            self.assertIn(title, visible.text)
            self.assertIn(peer["name"], visible.text)
            self.assertIn(f'../{peer["key"]}/index.html', visible.links)
            self.assertNotIn(WITHHELD, visible.text)
        notice = Markup(panel.split("</ul>")[-1]).text
        self.assertNotIn("One ontology IRI", notice)
        identifiers = [word for word in notice.split() if word in (ELM, OAK, a, b, c, d)]
        self.assertIn(identifiers, ([ELM, a, b, OAK, c, d], [OAK, c, d, ELM, a, b]))

    def test_loaded_name_alone_is_explained_but_not_counted(self):
        for source, target in ((None, None), (None, OLD), (NEW, None)):
            with self.subTest(source=source, target=target):
                grove = listing(1, "Grove", file(ROOT, imports=[ELM]), file(ELM, 1, version_iri=source))
                elm = listing(2, "Elm", file(ELM, version_iri=target, sha256="3" * 64))
                groups.attach([grove, elm])
                panel = Markup(pages._connections(elm).split('id="imported-by"')[1])
                self.assertIn("Grove", panel.text)
                self.assertIn("version IRI", panel.text)
                self.assertNotIn("No other listed reading here confirms loading", panel.text)
                self.assertIn("0 confirmed importers", Markup(pages._import_counts(elm, elm["key"])).text)

    def test_disagreement_in_the_linked_listing_is_attributed_to_it(self):
        grove = listing(1, "Grove", file(ROOT, imports=[OAK]), file(OAK, 1))
        oak = listing(2, "Oak", file(OAK, sha256="4" * 64))
        oak["listed"]["owl"]["documents"] = [dict(file(OAK), axioms=1, version_iri=NEW)]
        groups.attach([grove, oak])
        text = Markup(pages._connections(grove)).text
        self.assertIn("disagree", text)
        self.assertIn("linked listing", text)
        self.assertNotIn("The readers disagree on a header. See the evidence.", text)

    def test_self_import_is_visible_without_counting_the_main_file_again(self):
        grove = listing(1, "Grove", file(ROOT, imports=[ROOT]))
        groups.attach([grove])
        self.assertEqual(grove["connections"]["import_closure"], [])
        text = Markup(pages._connections(grove)).text
        self.assertNotIn("recorded no imports", text)
        self.assertIn("itself", text)
        self.assertNotIn("0 imports recorded", Markup(pages._import_counts(grove, grove["key"])).text)

    def test_incomplete_transfer_is_distinct_from_no_response(self):
        for code in ("too-large", "body-cut", "answer-not-read"):
            with self.subTest(code=code):
                part = file(OAK, 1, syntax=None, ontology_iri=None, sha256=None, stop={"code": code})
                grove = listing(1, "Grove", file(ROOT, imports=[OAK]), part, loaded=False)
                groups.attach([grove])
                text = Markup(pages._connections(grove)).text
                self.assertIn("No complete file confirmed", text)
                self.assertNotIn("No file received", text)

    def test_about_distinguishes_the_importer_count_from_version_evidence(self):
        about = Markup(pages.about()).text
        section = about.split("Which files go together?")[1].split("What is still missing")[0]
        self.assertIn("confirmed importers", section.lower())
        self.assertIn("Versions", section)
        self.assertNotIn("“Imported by” counts", section)


class ClosurePages(Forest, TestCase):
    def assert_import_line(self, site, key, expected, *, both_cards=False):
        page = f"ontologies/{key}/index.html"
        cards = ["index.html", "submission-order.html"] if both_cards else ["index.html"]
        for path in [*cards, page]:
            prefix = "" if path == page else page
            html = (site / path).read_text(encoding="utf-8")
            link = html.split(f'href="{prefix}#imports"', 1)[1].split("</a>", 1)[0]
            self.assertEqual(link.split(">", 1)[1], expected, path)
        return Markup(html.split('id="imports"')[1].split('id="imported-by"')[0]).text

    def test_a_disputed_import_list_in_any_file_keeps_the_count_open(self):
        # Only the axiom reader reports the second header's import. The
        # other target may already be present, even with a confirmed load.
        first, last = ROOT + "/a", LEAF + "/z"
        for target in (first, last):
            two = turtle(target) + f"<{target}/other> a owl:Ontology ; owl:imports <{LEAF}> .".encode()
            self.source.routes[target] = 200, two

        warning = "The readers disagree on the main file’s header"
        cases = (
            (first, [], "axiom-scope", warning),
            (ROOT, [first], "axiom-scope", "1 import recorded"),
            (ROOT + "/both", [LEAF, last], None, "2 imports recorded"),
            (ROOT + "/mainver", [first], "axiom-scope", warning),
            (ROOT + "/selfish", [ROOT + "/selfish", first], "axiom-cycle", "Imports itself · 1 other import"),
            (ROOT + "/loaded", [first, LEAF], None, "2 imports recorded"),
        )

        codes = {address: code for address, _, code, _ in cases}

        def second_header(folder, docs):
            report = simulated_reader(folder, docs)
            for doc, row in zip(docs, report["documents"], strict=True):
                if doc["asked"] in (first, last):
                    row["imports"] = [LEAF]
            if docs[0]["asked"] == ROOT + "/mainver":
                report["documents"][0]["version_iri"] = OLD
            if code := codes[docs[0]["asked"]]:
                report.update(with_imports=False, closure_axioms=None, code=code)
                for row in report["documents"]:
                    row["undeclared_annotations"] = None
            return report

        # Exercise both public card views with invented inputs.
        self.enterContext(patch.object(register, "practice", return_value=False))
        keys = []
        for n, (address, imports, _, _) in enumerate(cases, 1):
            if imports:
                self.source.routes[address] = 200, turtle(address, imports)
            self.submit(n, address, reader=second_header)
            keys.append(self.approve(n, address))
        site = self.site("two-headers")
        for key, (address, imports, code, line) in zip(keys, cases, strict=True):
            with self.subTest(address=address):
                reading = self.row(key)["listed"]
                self.assertIs(reading["owl"]["with_imports"], code is None)
                index, = [i for i, doc in enumerate(reading["documents"]) if doc["asked"] in (first, last)]
                self.assertEqual(reading["documents"][index]["imports"], [])
                self.assertEqual(reading["owl"]["documents"][index]["imports"], [LEAF])
                section = self.assert_import_line(site, key, line + " · Further imports unknown", both_cards=True)
                self.assertIn("There may be more", section)
                if not imports:
                    self.assertIn("different imports for the main file", section)
                else:
                    rows = section.split("Direct")[1:]
                    self.assertEqual([i for i, row in enumerate(rows, 1)
                                      if "The readers disagree on this file’s imports" in row], [index])

    def test_a_query_collision_can_stop_the_check_after_the_header_was_read(self):
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF, LEAF + "?version=2"])
        self.submit()
        key = self.approve()
        self.assertEqual(self.row(key)["listed"]["stop"]["code"], "import-query")
        section = self.assert_import_line(self.site("collision"), key, "Imports unknown")
        self.assertIn("The catalog recorded no header for the main file. Its imports are unknown.", section)

    def test_refused_and_postponed_addresses_have_records_without_requests(self):
        refused, wait, later = "urn:example:leaf", OTHER + "/a", OTHER + "/b"

        class Offline(Patient):
            def fetch(self, address, **options):
                if address == refused:
                    return fetch._fetch(address, net=object(), **options)
                return super().fetch(address, **options)

        self.source = Offline()
        self.source.routes = {ROOT: (200, turtle(ROOT, [refused, wait, later])), wait: (429, 600)}
        self.submit()
        key = self.approve()
        self.assertEqual(self.source.asked, [ROOT, wait])
        site = self.site("refused")
        record = load(site / f"api/v1/ontologies/{key}.json")
        docs = {d["asked"]: d for d in record["listed"]["documents"]}
        received = {r["iri"]: r["received"] for r in record["import_closure"]}
        for address, code in ((refused, "address-not-accepted"), (later, "retry-later")):
            self.assertEqual(docs[address]["stop"]["code"], code)
            self.assertEqual(docs[address]["hops"], [])
            self.assertIsNone(received[address]["status"])
            self.assertIsNone(received[address]["sha256"])
            self.assertIs(received[address]["loaded"], False)

    def test_only_import_lists_affect_the_count_for_an_imported_file(self):
        def different_version(folder, docs):
            report = simulated_reader(folder, docs)
            report["documents"][1]["version_iri"] = OLD
            return report

        self.submit(reader=different_version)
        key = self.approve()
        section = self.assert_import_line(self.site("version"), key, "1 import recorded")
        self.assertIn("The readers disagree on the header of this import", section)
        self.assertNotIn("There may be more", section)

    def test_missing_axiom_report_leaves_imports_open(self):
        def lost(folder, docs):
            raise MemoryError

        self.submit(reader=lost)
        key = self.approve()
        section = self.assert_import_line(self.site("lost"), key, "1 import recorded · Further imports unknown")
        self.assertIn("There may be more", section)

    def test_file_without_an_ontology_iri_read_as_main_file_and_as_import(self):
        self.source.routes[LEAF] = (200, b"<http://example.org/leaf#Bud> a <http://www.w3.org/2002/07/owl#Class> .")
        self.submit(1, LEAF)
        leaf = self.approve(1, LEAF)
        self.submit(2, ROOT)
        tree = self.approve(2, ROOT)
        site = self.site("no-header")
        for key, line in ((leaf, "0 imports recorded"), (tree, "1 import recorded")):
            section = self.assert_import_line(site, key, line)
            self.assertNotIn("There may be more", section)
            self.assertNotIn("cannot rule out imports", section)
        self.assertIn("Importers unknown", (site / f"ontologies/{leaf}/index.html").read_text())

    def test_forward_link_dates_the_listed_reading_even_after_an_update(self):
        self.on(2, self.submit, 1, LEAF)
        leaf = self.on(2, self.approve, 1, LEAF)
        self.on(3, self.submit, 2, ROOT)
        tree = self.on(3, self.approve, 2, ROOT)
        self.source.routes[LEAF] = (200, turtle(LEAF, version=NEW))
        self.on(8, self.submit, None)
        self.assertEqual(self.row(leaf)["latest"]["version_iri"], NEW)
        section = self.assert_import_line(self.site("later"), tree, "1 import recorded")
        self.assertIn("Listed reading · 2099-01-02 05:17:00 UTC", section)
        self.assertNotIn("2099-01-08", section)

    def test_forward_and_reverse_links_follow_the_listed_readings(self):
        self.both()
        self.source.routes.update({ROOT: (200, turtle(ROOT, [LEAF])), LEAF: (200, turtle(LEAF, [NEW]))})
        keys = []
        for number, address in enumerate((NAME, LEAF, ROOT), 1):
            self.on(number, self.submit, number, address)
            keys.append(self.on(number, self.approve, number, address))
        forest, leaf, grove = keys
        site = self.site("first")
        api = site / "api/v1"
        index = load(api / "index.json")

        def page(key):
            return (site / f"ontologies/{key}/index.html").read_text(encoding="utf-8")

        def entry(key):
            path = api / f"ontologies/{key}.json"
            item, = [r for r in index["ontologies"] if r["id"] == key]
            self.assertEqual(item["entry_sha256"], sha256(path.read_bytes()).hexdigest())
            return load(path)

        self.assertEqual(index["unavailable_submissions"], [])
        self.assertEqual(index["counts"]["by_ontology_iri_host"], {})  # All three are practice entries.
        fields = ("import_closure", "imported_by", "imported_by_closure")
        for item, expected in zip(index["ontologies"], [(0, 1, 1), (1, 1, 0), (2, 0, 0)], strict=True):
            self.assertNotIn("import_count", item)
            record = entry(item["id"])
            for field, length in zip(fields, expected, strict=True):
                count = item[field + "_count"]
                self.assertIs(type(count), int)
                self.assertEqual(count, length)
                self.assertEqual(count, len(record[field]))
        self.assertEqual(entry(grove)["ontology_iri_host"], "example.org")
        a, b = entry(grove)["import_closure"]
        self.assertEqual((a["catalog_id"], a["link"]["level"], a["imported_by"]), (leaf, "same-bytes", None))
        level = "same-ontology-other-version"
        self.assertEqual((b["catalog_id"], b["link"]["level"], b["imported_by"]), (forest, level, LEAF))
        self.assertEqual(b["received"]["declares"], {"ontology_iri": NAME, "version_iri": NEW})
        for field, key in (("imported_by", leaf), ("imported_by_closure", grove)):
            self.assertEqual(entry(forest)[field], [{"id": key, "name": entry(key)["name"]["value"],
                                                     "iri": NEW, "level": level}])
        for key in keys:
            html = page(key)
            self.assertLess(html.index('href="#imports"'), html.index('id="imports"'))
            panel = html.split('id="imports"')[1].split('id="versions"')[0]
            for expected in (NEW, OLD, "Different version IRIs", "Listed reading", "UTC"):
                self.assertIn(expected, panel)
            self.assertNotIn("newer", panel)
            self.assertNotIn("connections", entry(key))
        self.assertIn(f"../{forest}/index.html", Markup(page(grove)).links)
        self.assertIn(f"../{grove}/index.html", Markup(page(forest)).links)
        self.assertNotIn("connections", load(api / "submissions/2.json"))
        for key in keys:
            self.assertNotIn("import_closure", self.row(key)["listed"])

        register.withdraw(leaf, "retired", self.records, self.data)
        later = self.site("retired") / "api/v1/ontologies"
        retired, = [r for r in load(later.parent / "index.json")["ontologies"] if r["id"] == leaf]
        for field in fields:
            self.assertNotIn(field + "_count", retired)
        self.assertEqual(load(later / f"{forest}.json")["imported_by"], [])
        self.assertEqual(load(later / f"{forest}.json")["imported_by_closure"][0]["id"], grove)
        self.assertIsNone(load(later / f"{grove}.json")["import_closure"][0]["catalog_id"])
