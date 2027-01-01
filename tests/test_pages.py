"""Exercise pages with generated records. Never contact a publisher."""

from html.parser import HTMLParser
import unittest
from urllib.parse import urljoin, urlsplit

from ontology_catalog import pages


class Markup(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.parts = []
        self.ids = []
        self.links = []
        self.tags = []
        self.robots = []
        self.feed(html)
        self.close()
        self.text = " ".join(" ".join(self.parts).split())

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == "meta" and dict(attrs).get("name") == "robots":
            self.robots.append(dict(attrs).get("content"))
        for name, value in attrs:
            if name.startswith("on"):
                raise AssertionError(name)
            if name == "id":
                self.ids.append(value)
            if name in ("href", "src"):
                self.links.append(value)

    def handle_data(self, data):
        self.parts.append(data)


def reading(day, version, outcome="complete"):
    return {
        "checked_at": f"2026-01-0{day}T10:00:00Z",
        "outcome": outcome,
        "ontology_iri": "https://example.org/trees",
        "version_iri": version,
        "syntax": "Turtle",
        "imports": ["https://example.org/plants"],
        "documents": [{
            "asked": "https://example.org/trees",
            "answered": "https://example.org/trees.ttl",
            "status": 200,
            "media_type": "text/turtle",
            "bytes": 270,
            "sha256": "7" * 64,
            "hops": [],
        }],
        "stop": None,
        "fingerprint": "5" * 64,
    }


def row():
    first = reading(1, "https://example.org/trees/v1")
    return {
        "number": 12, "address": "https://example.org/trees",
        "key": "oc-qw234567", "practice": False,
        "approved": first, "last_successful": first, "latest": first, "change": "unchanged",
    }


def failure():
    return {
        "code": "status-not-200",
        "where": "The check stopped at an import.",
        "cause": "The server returned HTTP 404.",
        "remedy": "Restore the imported file.",
        "actor": "The publisher can do this.",
    }


class PageTests(unittest.TestCase):
    def test_links_resolve_under_a_subdirectory_and_no_external_code(self):
        item = row()
        files = {
            "index.html": pages.home([item]),
            "about/index.html": pages.about(),
            "submissions/12/index.html": pages.submission(item),
            "ontologies/oc-qw234567/index.html": pages.listing(item),
        }
        expected = set(files) | {
            "api/v1/index.json",
            "api/v1/about.json",
            "api/v1/submissions/12.json",
            "api/v1/ontologies/oc-qw234567.json",
            "static/catalog.css",
        }
        prefix = "https://example.org/docs/collection/"
        links = set()
        for path, html in files.items():
            parsed = Markup(html)
            self.assertEqual(parsed.tags.count("h1"), 1)
            self.assertNotIn("script", parsed.tags)
            self.assertEqual(len(set(parsed.ids)), len(parsed.ids))
            self.assertIn("does not imply NCOR endorsement", parsed.text)
            self.assertIn("main", parsed.ids)
            for target in parsed.links:
                self.assertFalse(urlsplit(target).scheme or target.startswith("/"))
                linked = urljoin(prefix + path, target)
                self.assertTrue(linked.startswith(prefix))
                rel, _, fragment = linked[len(prefix):].partition("#")
                self.assertIn(rel, expected)
                if fragment:
                    self.assertIn(fragment, Markup(files[rel]).ids)
                links.add(rel)
        self.assertEqual(links, expected)

    def test_header_only_with_no_version_is_not_an_approval(self):
        item = row()
        item.update(key=None, approved=None, last_successful=None, change=None,
                    latest=reading(1, None, "header-only"))
        text = Markup(pages.submission(item)).text
        for phrase in ("Submission #12", "Not listed", "Only the header", "check the axioms",
                       "cannot be approved", "None declared", "https://example.org/plants"):
            self.assertIn(phrase, text)
        self.assertNotIn("Open listing", text)
        self.assertNotIn(item["address"], pages.home([item]))

    def test_failure_preserves_the_approved_and_successful_readings(self):
        item = row()
        item.update(last_successful=reading(2, "https://example.org/trees/v2"),
                    latest=reading(3, None, "incomplete"), change="root")
        item["latest"]["stop"] = failure()
        for render in (pages.submission, pages.listing):
            text = Markup(render(item)).text
            for phrase in ("Approved reading", "Last successful reading", "Latest attempt",
                           "v1", "v2", "2026-01-01", "2026-01-02", "2026-01-03",
                           "The approved reading remains listed.", "Incomplete as read"):
                self.assertIn(phrase, text)
            for field in ("where", "cause", "remedy", "actor"):
                self.assertLess(text.index(failure()[field]), text.index("Evidence as read"))

    def test_plain_http_and_import_only_change(self):
        item = row()
        item.update(change="imports", latest=reading(2, "https://example.org/trees/v1"))
        item["latest"]["documents"][0]["hops"] = [
            {"scheme": "http", "address": "http://example.org/redirect", "status": 301}
        ]
        text = Markup(pages.listing(item)).text
        self.assertIn("Only the imports changed", text)
        self.assertIn("plain HTTP", text)
        self.assertIn("http://example.org/redirect", text)
        self.assertIn("HTTP 301", text)

    def test_missing_document_gets_no_invented_header(self):
        item = row()
        latest = reading(3, None, "error")
        latest.update(ontology_iri=None, documents=[], stop=failure(), fingerprint=None)
        item.update(key=None, approved=None, last_successful=None, latest=latest, change=None)
        text = Markup(pages.submission(item)).text
        self.assertIn("Catalog error", text)
        self.assertNotIn("None declared", text)

    def test_practice_and_pending_are_outside_the_listing_count(self):
        practice = dict(row(), key="oc-qw234568", practice=True, number=13)
        pending = dict(row(), key=None, approved=None, number=14)
        self.assertIn("0 listings", Markup(pages.home([practice, pending])).text)
        text = Markup(pages.home([row(), practice, pending])).text
        self.assertIn("1 listing", text)
        self.assertIn("Practice entries", text)
        self.assertIn("Practice", Markup(pages.listing(practice)).text)

    def test_external_text_is_inert_and_only_selected_fields_appear(self):
        attack = '"><script>location=bad</script><img onerror="bad">\u202e'
        item = row()
        item.update(address=attack, internal="privileged marker")
        item["approved"].update(ontology_iri=attack, imports=[attack], version_iri=attack)
        item["approved"]["documents"][0].update(
            media_type=attack, body_path="privileged marker", etag="privileged marker")
        for html in (pages.listing(item), pages.submission(item), pages.home([item])):
            parsed = Markup(html)
            self.assertNotIn("script", parsed.tags)
            self.assertNotIn("img", parsed.tags)
            self.assertNotIn("privileged marker", html)
            self.assertNotIn("\u202e", html)
            self.assertIn("&lt;script&gt;", html)

    def test_invalid_internal_reference_is_rejected(self):
        with self.assertRaises(ValueError):
            pages.submission(dict(row(), number=True))
        with self.assertRaises(ValueError):
            pages.listing(dict(row(), key="../other"))

    def test_only_submission_pages_request_no_indexing(self):
        for item in (row(), dict(row(), key=None, approved=None)):
            self.assertEqual(Markup(pages.submission(item)).robots, ["noindex"])
        for page in (pages.home([row()]), pages.listing(row()), pages.about()):
            self.assertEqual(Markup(page).robots, [])

    def test_owl_counts_are_reported_separately_from_loading_and_consistency(self):
        item = row()
        item["latest"]["owl"] = {
            "owlapi_version": "5.5.1", "root_alone": True,
            "with_imports": True, "closure_axioms": 17, "documents": [
                {"ontology_iri": "https://example.org/trees", "version_iri": None,
                 "imports": ["https://example.org/read-import"], "axioms": 10, "guessed": 0, "unparsed": 0},
                {"ontology_iri": "https://example.org/read-import", "version_iri": "https://example.org/plant-v",
                 "imports": [], "axioms": 7, "guessed": None, "unparsed": None},
            ],
        }
        text = Markup(pages.listing(item)).text
        for phrase in ("OWL API 5.5.1", "Main file alone Loaded", "With imports Loaded",
                       "Axioms with imports 17", "Axioms 10", "Axioms 7", "Guessed declarations 0",
                       "Unparsed triples Not recorded", "does not establish consistency",
                       "https://example.org/read-import", "https://example.org/plant-v"):
            self.assertIn(phrase, text)

    def test_unread_owl_document_has_no_spurious_claim_of_absence(self):
        item = row()
        item["latest"] = reading(2, None, "incomplete")
        item["latest"]["owl"] = {
            "owlapi_version": "5.5.1", "root_alone": False,
            "with_imports": False, "closure_axioms": None, "documents": [
                {"ontology_iri": None, "version_iri": None, "imports": [],
                 "axioms": None, "guessed": None, "unparsed": None},
            ],
        }
        text = Markup(pages.listing(item)).text
        for phrase in ("With imports No successful load recorded", "Axioms with imports Not recorded",
                       "Version IRI Not recorded", "Direct imports Not recorded"):
            self.assertIn(phrase, text)

    def test_first_and_later_readings_can_use_different_addresses(self):
        item = row()
        item["listed_address"] = item["address"]
        item["address"] = "https://example.org/submitted"
        item["submitted"] = reading(1, "https://example.org/original")
        item["submitted"]["documents"][0]["asked"] = item["address"]
        item["alternate"] = item["approved"]
        item["latest"] = reading(3, "https://example.org/new")
        for render in (pages.submission, pages.listing):
            text = Markup(render(item)).text
            self.assertLess(text.index("checks this listing at the ontology IRI"), text.index("Latest attempt"))
            for phrase in (item["address"], item["listed_address"], "First reading at the submitted address",
                           "Check at the ontology IRI", "declares the same ontology IRI",
                           "https://example.org/original", "https://example.org/new"):
                self.assertIn(phrase, text)

    def test_separate_identifier_check_can_stop_while_the_submitted_file_loads(self):
        item = row()
        item["address"] = item["listed_address"] = "https://example.org/first"
        item["submitted"] = item["latest"]
        item["alternate"] = reading(2, None, "refused")
        item["alternate"].update(stop=failure(), ontology_iri=None, documents=[])
        text = Markup(pages.listing(item)).text
        self.assertIn("Check at the ontology IRI Reading refused", text)
        self.assertIn("Latest attempt · Complete as read", text)
        self.assertIn(failure()["remedy"], text)
        self.assertNotIn("checks this listing at the ontology IRI", text)
        self.assertNotIn("First reading at the submitted address", text)

    def test_run_summary_uses_only_the_recorded_time_and_counts(self):
        self.assertIn("No catalog run recorded", Markup(pages.home([row()])).text)
        run = {"checked_at": "2026-01-04T12:02:00Z", "checked": 0, "not_checked": 8}
        text = Markup(pages.home([row()], run=run)).text
        self.assertIn("Latest catalog run · 2026-01-04 12:02:00 UTC · 0 checked · 8 not checked", text)
        self.assertIn("Latest attempt · Complete as read · 2026-01-01 10:00:00 UTC", text)


if __name__ == "__main__":
    unittest.main()
