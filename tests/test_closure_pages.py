"""A listed file can load an import whose version IRI differs from its own listing."""

from hashlib import sha256
from unittest import TestCase

from ontology_catalog import groups, pages, register
from ontology_catalog.disclosure import WITHHELD
from ontology_catalog.evidence import load
from tests.practice import LEAF, ROOT, turtle
from tests.test_as_entered import Forest, NAME, NEW, OLD
from tests.test_group_links import ELM, OAK, entry, file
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
