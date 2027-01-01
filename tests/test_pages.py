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
        self.feed(html)
        self.close()
        self.text = " ".join(" ".join(self.parts).split())

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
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


if __name__ == "__main__":
    unittest.main()
