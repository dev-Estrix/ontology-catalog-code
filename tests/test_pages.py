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
        "listed": first, "last_successful": first, "latest": first, "change": "unchanged",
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

    def test_header_only_with_no_version_is_not_a_listing(self):
        item = row()
        item.update(key=None, listed=None, last_successful=None, change=None,
                    latest=reading(1, None, "header-only"))
        text = Markup(pages.submission(item)).text
        for phrase in ("Submission #12", "Not listed", "Only the header", "check the axioms",
                       "cannot be listed", "None declared", "https://example.org/plants"):
            self.assertIn(phrase, text)
        self.assertNotIn("Open listing", text)
        self.assertNotIn(item["address"], pages.home([item]))

    def test_failure_preserves_the_listed_and_successful_readings(self):
        item = row()
        item.update(last_successful=reading(2, "https://example.org/trees/v2"),
                    latest=reading(3, None, "incomplete"), change="root")
        item["latest"]["stop"] = failure()
        for render in (pages.submission, pages.listing):
            text = Markup(render(item)).text
            for phrase in ("Listed reading", "Last successful reading", "Latest attempt",
                           "v1", "v2", "2026-01-01", "2026-01-02", "2026-01-03",
                           "The listed reading stays in place.", "Incomplete as read"):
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
        item.update(key=None, listed=None, last_successful=None, latest=latest, change=None)
        text = Markup(pages.submission(item)).text
        self.assertIn("Catalog error", text)
        self.assertNotIn("None declared", text)

    def test_practice_and_pending_are_outside_the_listing_count(self):
        practice = dict(row(), key="oc-qw234568", practice=True, number=13)
        pending = dict(row(), key=None, listed=None, number=14)
        self.assertIn("0 listings", Markup(pages.home([practice, pending])).text)
        text = Markup(pages.home([row(), practice, pending])).text
        self.assertIn("1 listing", text)
        self.assertIn("Practice entries", text)
        self.assertIn("Practice", Markup(pages.listing(practice)).text)

    def test_external_text_is_inert_and_only_selected_fields_appear(self):
        attack = '"><script>location=bad</script><img onerror="bad">\u202e'
        item = row()
        item.update(address=attack, internal="privileged marker")
        item["listed"].update(ontology_iri=attack, imports=[attack], version_iri=attack)
        item["listed"]["documents"][0].update(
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
        for item in (row(), dict(row(), key=None, listed=None)):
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
        item["alternate"] = item["listed"]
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

    def test_no_header_and_multiple_headers_are_qualified(self):
        item = row()
        item["listed"].update(ontology_iri=None, version_iri=None, other_headers=[])
        text = Markup(pages.listing(item)).text
        self.assertIn("no ontology header, as read", text)
        item["listed"].update(ontology_iri="https://example.org/main",
                              other_headers=["https://example.org/seed", "https://example.org/fruit"])
        text = Markup(pages.listing(item)).text
        for phrase in ("several ontology headers", "Other headers as read", "https://example.org/main",
                       "https://example.org/seed", "https://example.org/fruit"):
            self.assertIn(phrase, text)
        self.assertNotIn("no ontology header", text)

    def test_only_listed_titles_and_examples_appear(self):
        item = row()
        item["name"] = "Forest <spans>"
        doc = {
            "ontology_iri": "https://example.org/trees", "version_iri": None,
            "imports": [], "axioms": 120, "logical_axioms": 92, "guessed": 1, "unparsed": 21,
            "guessed_examples": ["https://example.org/acorn"],
            "unparsed_examples": [f"Statement {i} <span>" for i in range(1, 22)],
        }
        item["listed"].update(
            title=item["name"], title_property="dcterms:title",
            owl={"owlapi_version": "4.5.29", "root_alone": True, "with_imports": True,
                 "closure_axioms": 120, "documents": [doc]})
        text = Markup(pages.listing(item))
        self.assertNotIn("spans", text.tags)
        self.assertIn(item["name"], Markup(pages.home([item])).text)
        for phrase in ("92 logical axioms, as read by the OWL API 4.5.29", "Name source · dcterms:title",
                       "https://example.org/acorn", "Statement 20 <span>"):
            self.assertIn(phrase, text.text)
        self.assertNotIn("Statement 21", text.text)
        item.update(key=None, listed=None, last_successful=None, change=None)
        pending = Markup(pages.submission(item)).text
        self.assertIn("92 logical axioms, as read by the OWL API 4.5.29", pending)
        for phrase in (item["name"], "https://example.org/acorn", "Statement 20"):
            self.assertNotIn(phrase, pending)

    def test_duplicate_points_to_the_first_issue_instead_of_a_listing(self):
        item = dict(row(), key=None, listed=None, duplicate_of=7)
        page = Markup(pages.submission(item))
        self.assertIn("../../submissions/7/index.html", page.links)
        self.assertIn("../../api/v1/submissions/12.json", page.links)
        self.assertNotIn("Open listing", page.text)
        self.assertIn("reopen", page.text)
        self.assertEqual(page.robots, ["noindex"])
        with self.assertRaises(ValueError):
            pages.listing(item)
        with self.assertRaises(ValueError):
            pages.submission(dict(item, duplicate_of=-1))

    def test_address_comparison_distinguishes_bytes_and_versions(self):
        item = dict(row(), address="https://example.org/submitted")
        item["submitted"] = reading(1, "https://example.org/version")
        item["alternate"] = reading(2, "https://example.org/version")
        item["alternate"]["fingerprint"] = "a" * 64
        text = Markup(pages.listing(item)).text
        self.assertIn("same bytes", text)
        self.assertIn("same version IRI", text)
        item["alternate"]["documents"][0]["sha256"] = "b" * 64
        for left, right, phrase in (
            ("v1", "v1", "same version IRI"),
            ("v1", "v2", "different version IRIs"),
            (None, None, "Neither file states a version IRI"),
            (None, "v2", "Only the file at the ontology IRI states"),
            ("v1", None, "Only the file at the submitted address states"),
        ):
            item["submitted"]["version_iri"] = left
            item["alternate"]["version_iri"] = right
            text = Markup(pages.listing(item)).text
            self.assertIn("different bytes", text)
            self.assertIn(phrase, text)
        item["alternate"].update(documents=[], outcome="refused", ontology_iri=None, stop=failure())
        text = Markup(pages.listing(item)).text
        self.assertIn("2026-01-02", text)
        self.assertIn("no complete document at the ontology IRI", text)
        self.assertNotIn("different bytes", text)

    def test_about_covers_what_remains_outside_the_checks(self):
        text = Markup(pages.about()).text
        for phrase in ("family information", "classification", "reasoning", "no claim of conformance",
                       "one ontology header", "Guessed declarations", "term search", "comparisons",
                       "The catalog ties each claim to the files it read", "It never edits a file",
                       "“As read” means", "HTTP response code", "SHA-256 digest",
                       "Complete as read", "Incomplete as read", "Stopped", "Header only"):
            self.assertIn(phrase, text)

    def test_identical_bytes_at_a_new_final_address_keep_the_listed_reading(self):
        item = row()
        second = reading(2, item["listed"]["version_iri"])
        second["documents"][0]["answered"] = "https://example.org/new/trees.ttl"
        item.update(change="address", latest=second, last_successful=second)
        for html in (pages.home([item]), pages.submission(item), pages.listing(item)):
            text = Markup(html).text
            self.assertIn("same bytes came from a different final address", text)
            self.assertIn("Last successful check · 2026-01-02", text)
            self.assertNotIn("The main file has changed", text)
        text = Markup(pages.listing(item)).text
        self.assertIn("The listed reading stays in place.", text)
        self.assertIn("https://example.org/new/trees.ttl", text)
        self.assertIn("https://example.org/trees.ttl", text)

    def test_each_import_stop_stays_with_its_own_document(self):
        item = row()
        check = reading(2, None, "incomplete")
        item.update(latest=check)
        check["documents"].extend([
            {"asked": "https://example.org/seeds", "depth": 1, "stop": failure()},
            {"asked": "https://example.org/soil", "depth": 1, "stop": "No response <yet>."},
        ])
        page = Markup(pages.listing(item))
        first, rest = page.text.split("Imported file 1 Requested", 1)[1].split("Imported file 2 Requested", 1)
        for fact in failure().values():
            self.assertIn(fact, first)
            self.assertNotIn(fact, rest)
        self.assertIn("Import stopped No response <yet>.", rest)
        self.assertNotIn("yet", page.tags)

    def test_each_query_omission_is_attached_to_its_response(self):
        item = row()
        item["latest"] = reading(2, None)
        item["latest"]["documents"][0].update(
            hops=[
                {"address": "https://example.org/a?secret", "query_omitted": True, "status": 301},
                {"address": "https://example.org/b", "query_omitted": False, "status": 302},
            ],
            answered="https://example.org/c?secret", query_omitted=True,
        )
        text = Markup(pages.listing(item)).text
        note = "A query was omitted from the recorded address."
        self.assertEqual(text.count(note), 2)
        self.assertIn(f"Response https://example.org/a · {note} · HTTP 301", text)
        self.assertIn("Response https://example.org/b · HTTP 302", text)
        self.assertIn(f"Answered https://example.org/c · {note}", text)
        self.assertNotIn("secret", text)

    def test_import_notes_distinguish_absence_from_another_identifier(self):
        item = row()
        item["latest"] = reading(2, None)
        item["latest"]["documents"].extend([
            {"asked": "https://example.org/seeds", "depth": 1, "import_note": "no-header"},
            {"asked": "https://example.org/soil", "depth": 1, "import_note": "different-iri",
             "ontology_iri": "https://example.org/earth"},
        ])
        text = Markup(pages.submission(item)).text
        first, rest = text.split("Imported file 1 Requested", 1)[1].split("Imported file 2 Requested", 1)
        self.assertIn("no ontology header, as read", first)
        self.assertNotIn("no ontology header", rest)
        self.assertIn("different ontology IRI", rest)
        self.assertIn("Ontology IRI as read https://example.org/earth", rest)

    def test_owl_document_numbers_allow_a_gap_in_the_load(self):
        item = row()
        check = reading(2, None, "incomplete")
        item.update(latest=check)
        check["documents"].extend([
            {"asked": "https://example.org/seeds", "depth": 1, "stop": failure()},
            {"asked": "https://example.org/soil", "depth": 1},
        ])
        check.update(document_indices=[0, 2], owl={"documents": [
            {"ontology_iri": "https://example.org/trees", "axioms": 8},
            {"ontology_iri": "https://example.org/soil", "axioms": 3},
        ]})
        text = Markup(pages.listing(item)).text
        self.assertIn("OWL API · Imported file 2 Ontology IRI https://example.org/soil", text)
        self.assertNotIn("OWL API · Imported file 1", text)
        for indices in ([0], [0, 1, 2], [0, "2"], [0, -1]):
            check["document_indices"] = indices
            with self.assertRaises(ValueError):
                pages.listing(item)

    def test_local_references_are_hidden_without_losing_ordinary_titles(self):
        item = row()
        item.update(name="File: core terms")
        item["listed"]["imports"] = ["file:/local-mark", "FILE:///another-mark"]
        text = Markup(pages.listing(item)).text
        self.assertIn(item["name"], text)
        self.assertIn("Local reference withheld", text)
        self.assertNotIn("local-mark", text)
        self.assertNotIn("another-mark", text)

    def test_only_the_configured_github_submission_form_can_be_linked(self):
        url = "https://github.com/example-org/Example_Catalog.v1/issues/new?template=add-an-ontology.yml"
        page = Markup(pages.home([], submit_url=url))
        self.assertEqual([link for link in page.links if urlsplit(link).scheme], [url])
        self.assertIn("Open the submission form on GitHub", page.text)
        self.assertNotIn(url, pages.home([]))
        for bad in (
            url.replace("https:", "http:"), url.replace("github.com", "github.com.example.org"),
            url.replace("github.com", "name@github.com"), url.replace("example-org", ".."),
            url.replace("Example_Catalog.v1", "."), url.replace("Example_Catalog.v1", "%2e%2e"),
            url.replace("example-org", "org/a"), url.replace("issues/new", "other"),
            url.replace("add-an-ontology", "other"), url + "&extra=yes", url + "#top",
            url + '" onfocus="oops', url + "\n", "", True,
        ):
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    pages.home([], submit_url=bad)


if __name__ == "__main__":
    unittest.main()
