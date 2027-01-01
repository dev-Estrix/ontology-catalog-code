"""Check the two practice files without making any requests."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF

from ontology_catalog import catalog, register


BASE = "https://catalog.example/collection"
PRACTICE = Path(__file__).resolve().parents[1] / "practice"


class PracticeSiteTests(unittest.TestCase):
    def test_build_serves_the_original_files_with_their_own_identifiers(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            records = Path(tmp) / "catalog"
            out = Path(tmp) / "site"
            catalog.build(data, out, records=records, base_url=BASE)
            leaf = URIRef(BASE + "/practice/leaf.ttl")
            for filename, title, terms, imports in (
                ("grove.ttl", "Grove", {"Tree"}, {leaf}),
                ("leaf.ttl", "Leaf", {"Leaf", "Vein"}, set()),
            ):
                with self.subTest(filename=filename):
                    content = (out / "practice" / filename).read_bytes()
                    self.assertEqual(content, (PRACTICE / filename).read_bytes())
                    address = BASE + "/practice/" + filename
                    graph = Graph().parse(data=content, publicID=address, format="turtle")
                    header = URIRef(address)
                    self.assertEqual(set(graph.subjects(RDF.type, OWL.Ontology)), {header})
                    self.assertEqual(set(graph.objects(header, DCTERMS.title)), {Literal(title, lang="en")})
                    self.assertEqual(set(graph.objects(header, OWL.imports)), imports)
                    self.assertEqual(set(graph.subjects(RDF.type, OWL.Class)), {URIRef(address + "#" + term) for term in terms})
                    self.assertIn((DCTERMS.title, RDF.type, OWL.AnnotationProperty), graph)

    def test_site_links_follow_the_repository_or_custom_base(self):
        for settings, site in [
            ({"GITHUB_REPOSITORY": "Example/example.github.io"}, "https://example.github.io"),
            ({"GITHUB_REPOSITORY": "Example/library"}, "https://example.github.io/library"),
            ({"GITHUB_REPOSITORY": "Example/library", "CATALOG_BASE_URL": BASE + ".v2/"}, BASE + ".v2"),
        ]:
            with self.subTest(site=site), patch.dict(os.environ, settings, clear=True), TemporaryDirectory() as d:
                site_dir = Path(d) / "site"
                data = Path(d) / "data"
                data.mkdir()
                catalog.build(data, site_dir)
                api = json.loads((site_dir / "api/v1/index.json").read_text())
                self.assertEqual(api["catalog"]["base_url"], site + "/")
                self.assertTrue(register.practice(site + "/practice/grove.ttl"))
                issues = "https://github.com/" + settings["GITHUB_REPOSITORY"] + "/issues"
                self.assertIn(issues + "/new?template=add-an-ontology.yml", (site_dir / "index.html").read_text())
                from ontology_catalog.reading import user_agent
                self.assertIn(issues, user_agent())

    def test_practice_is_scoped_to_the_deployed_directory(self):
        pages = "https://example.github.io/collection"
        repository = "example/collection"
        for config, base, other in (
            ({"CATALOG_BASE_URL": BASE}, BASE, pages),
            ({"GITHUB_REPOSITORY": repository}, pages, BASE),
            ({"GITHUB_REPOSITORY": repository, "CATALOG_BASE_URL": BASE}, BASE, pages),
        ):
            with self.subTest(config=config), patch.dict(os.environ, config, clear=True):
                for name in ("grove.ttl", "leaf.ttl"):
                    path = "/practice/" + name
                    self.assertTrue(register.practice(base + path))
                    self.assertFalse(register.practice(other + path))
                    self.assertFalse(register.practice(base + "/other" + path))
                    self.assertFalse(register.practice(base + path + "?copy=1"))
                self.assertTrue(register.practice(base + "/practice/tree.ttl"))
                self.assertTrue(register.practice(base + "/practice/plants/tree.ttl"))
                self.assertFalse(register.practice(base + "/practice/%2e%2e/tree.ttl"))
