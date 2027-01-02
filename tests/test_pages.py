"""Exercise pages with generated records. Never contact a publisher."""

from html.parser import HTMLParser
import os
import unittest
from unittest.mock import patch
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


def matching_report(check):
    from tests.test_evidence import answer
    check["documents"][0].update({k: check[k] for k in ("syntax", "ontology_iri", "version_iri", "imports")})
    return answer(check["documents"])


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
    def test_about_distinguishes_the_catalogs_records_from_quoted_words(self):
        page = Markup(pages.about())
        self.assertIn("The catalog’s own records are under CC0 1.0 Universal", page.text)
        self.assertIn("To the extent possible under law, all copyright and related or neighboring rights "
                      "to them are waived.", page.text)
        self.assertNotIn("has waived", page.text)
        self.assertIn("its title and its identifiers, remain its publisher’s", page.text)
        self.assertIn("https://creativecommons.org/publicdomain/zero/1.0/", page.links)

    def test_about_tells_when_two_identifiers_count_as_one(self):
        about = Markup(pages.about()).text
        for words in ("HTTP or HTTPS at the start is dropped", "host name is put in lowercase", "at the end is dropped"):
            self.assertIn(words, about)
        self.assertNotIn("cannot compare", about)

    def test_inclusion_does_not_require_a_readable_format(self):
        for html in (pages.home([]), pages.about()):
            self.assertIn("even if the catalog cannot read its format", Markup(html).text)

    def test_reader_change_is_distinct_from_a_file_change(self):
        item = row()
        first = item["listed"]
        first["readers"] = [{"name": "Header reader", "reader_version": 1}]
        newer = reading(2, first["version_iri"])
        newer["readers"] = [{"name": "Header reader", "reader_version": 2}]
        item.update(latest=newer, last_successful=newer)
        notice = "different results for the same bytes at the same final address"
        self.assertNotIn(notice, Markup(pages.listing(item)).text)
        newer["documents"][0]["title"] = "New reading"
        for html in (pages.listing(item), pages.submission(item), pages.home([item])):
            text = Markup(html).text
            self.assertIn(notice, text)
            self.assertIn("different reader settings or versions", text)
            self.assertNotIn("Nobody needs to act", text)
        self.assertIn("Version of the catalog’s reader 2", Markup(pages.listing(item)).text)
        del first["readers"][0]["reader_version"]
        self.assertIn("did not record every reader version", Markup(pages.listing(item)).text)
        newer["documents"][0]["sha256"] = "8" * 64
        item["change"] = "root"
        self.assertNotIn(notice, Markup(pages.listing(item)).text)

    @patch.dict(os.environ, GITHUB_REPOSITORY="")
    def test_links_resolve_under_a_subdirectory_and_no_external_code(self):
        item = row()
        files = {
            "index.html": pages.home([item]),
            "submission-order.html": pages.home([item], grouped=False),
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
                if path == "about/index.html" and target == "https://creativecommons.org/publicdomain/zero/1.0/":
                    self.assertIn(f'<a href="{target}">CC0 1.0 Universal</a>', html)
                    self.assertEqual(parsed.links.count(target), 1)
                    continue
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
                       "None declared", "https://example.org/plants"):
            self.assertIn(phrase, text)
        self.assertNotIn("cannot be listed", text)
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
        item["last_successful"] = item["latest"]
        for name, digest in (("listed", "a"), ("latest", "b")):
            item[name]["documents"].append({"asked": "https://example.org/plants", "sha256": digest * 64})
        item["latest"]["documents"][0]["hops"] = [
            {"scheme": "http", "address": "http://example.org/redirect", "status": 301}
        ]
        text = Markup(pages.listing(item)).text
        self.assertIn("One imported file changed since the listed reading", text)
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
            for phrase in (item["address"], item["listed_address"], "Earlier reading at the submitted address",
                           "Check at the ontology IRI", "declares the same ontology IRI",
                           "the earlier submission check",
                           "https://example.org/original", "https://example.org/new"):
                self.assertIn(phrase, text)

    def test_separate_identifier_check_can_stop_while_the_submitted_file_loads(self):
        item = row()
        item["address"] = item["listed_address"] = "https://example.org/first"
        item["submitted"] = item["latest"]
        item["alternate"] = reading(2, None, "refused")
        item["alternate"].update(stop=failure(), ontology_iri=None, documents=[])
        text = Markup(pages.listing(item)).text
        self.assertIn("Check at the ontology IRI No file received", text)
        item["latest"] = reading(3, None)
        text = Markup(pages.listing(item)).text
        self.assertIn("This panel shows the earlier submission check", text)
        self.assertNotIn("This comparison uses", text)
        self.assertIn("Latest attempt · Complete as read", text)
        self.assertIn("The ontology’s publisher can say whether", text)
        self.assertNotIn(failure()["remedy"], text)
        self.assertNotIn("checks this listing at the ontology IRI", text)
        self.assertNotIn("Earlier reading at the submitted address", text)

    def test_run_summary_uses_only_the_recorded_time_and_counts(self):
        self.assertIn("No catalog run recorded", Markup(pages.home([row()])).text)
        run = {"checked_at": "2026-01-04T12:02:00Z", "checked": 0, "not_checked": 8}
        text = Markup(pages.home([row()], run=run)).text
        self.assertIn("Latest catalog run · 2026-01-04 12:02:00 UTC · 0 attempted · 8 not attempted", text)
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
        for phrase in ("92 logical axioms, as read by the OWL API 4.5.29", "Name taken from the title",
                       "Logical axioms make assertions", "exclude built-in properties and guesses already counted",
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
        self.assertIn("could not confirm a complete document at the ontology IRI", text)
        self.assertNotIn("different bytes", text)

    def test_about_covers_what_remains_outside_the_checks(self):
        text = Markup(pages.about()).text
        self.assertNotIn("family", text)
        for phrase in ("classification", "reasoning", "Request a correction or removal",
                       "National Center for Ontological Research (NCOR)",
                       "one ontology header", "Guessed declarations", "term search", "comparisons",
                       "The catalog ties each claim to the files it read", "It never edits a file",
                       "“As read” means", "HTTP response code", "SHA-256 digest",
                       "Complete as read", "Incomplete as read", "No file received", "Catalog error", "Header only"):
            self.assertIn(phrase, text)
        self.assertNotIn("claim of conformance", text)

    def test_corrections_use_only_the_current_project(self):
        with patch.dict(os.environ, GITHUB_REPOSITORY="example-org/collection"):
            self.assertIn("https://github.com/example-org/collection/issues/new", Markup(pages.about()).links)
            self.assertIn("https://github.com/example-org/collection", Markup(pages.about()).links)
            self.assertIn("maintainers are the people who run the checks", Markup(pages.about()).text)
        for value in ("", "example-org/..", "example-org/collection#secret"):
            with patch.dict(os.environ, GITHUB_REPOSITORY=value):
                external = [url for url in Markup(pages.about()).links if urlsplit(url).scheme]
                self.assertEqual(external, ["https://creativecommons.org/publicdomain/zero/1.0/"])

    def test_withdrawn_listings_keep_evidence_and_are_counted_separately(self):
        item = dict(row(), status="withdrawn", withdrawn_reason="The publisher withdrew the file.",
                    listed_address="https://example.org/trees.ttl", change="root")
        practice = dict(item, key="oc-qw234568", number=13, practice=True)
        current = dict(row(), key="oc-qw234569", number=14)
        home = Markup(pages.home([current, item, practice]))
        self.assertIn("1 listing", home.text)
        self.assertIn("Withdrawn listings (1)", home.text)
        self.assertIn("Practice entries", home.text)
        self.assertEqual(home.text.count("Last recorded check"), 2)
        self.assertNotIn("A curator needs", home.text)
        self.assertIn("ontologies/oc-qw234567/index.html", home.links)
        for render in (pages.submission, pages.listing):
            page = Markup(render(item))
            self.assertLess(page.text.index("Withdrawn listing"), page.text.index("Reading history"))
            self.assertIn(item["withdrawn_reason"], page.text)
            self.assertIn("no longer checks this listing", page.text)
            self.assertIn("Address checked before withdrawal", page.text)
            self.assertIn("2026-01-01", page.text)
            self.assertIn("#evidence", page.links)
            for phrase in ("The catalog checks this listing", "reading stays in place", "A curator needs"):
                self.assertNotIn(phrase, page.text)
        item["withdrawn_reason"] = "<script>example</script>"
        self.assertNotIn("script", Markup(pages.listing(item)).tags)

    def test_compare_only_after_another_check_of_the_listed_reading(self):
        item = row()
        event = {"reading_sha256": pages.digest(item["listed"]), "outcome": "complete"}
        # A curator can choose a new reference after earlier checks.
        item["history"] = [dict(event, reading_sha256="a" * 64), event]
        for render in (pages.submission, pages.listing, lambda r: pages.home([r])):
            text = Markup(render(item)).text
            self.assertIn("This is the listed reading. No later check is recorded", text)
            self.assertNotIn("matched the listed reading", text)
        # Even the time and the digests can coincide if both checks run within a second.
        item["history"].append(event)
        text = Markup(pages.home([item])).text
        self.assertNotIn("No later check is recorded", text)
        self.assertIn("the files matched the listed reading", text)

    def test_title_label_and_address_are_distinguished(self):
        item = row()
        item["name"] = "Forest"
        for prop, source in (("http://purl.org/dc/terms/title", "title"),
                             ("http://purl.org/dc/elements/1.1/title", "title"),
                             ("http://www.w3.org/2000/01/rdf-schema#label", "label")):
            item["listed"].update(title="Forest", title_property=prop)
            page = Markup(pages.listing(item)).text
            self.assertIn(f"Name taken from the {source} in the ontology file.", page)
            self.assertIn(prop, page)
        item["name_source"] = "Address"
        item["listed"].update(title=None, title_property=None)
        self.assertIn("Name taken from the address", Markup(pages.listing(item)).text)
        self.assertIn("A version IRI identifies", Markup(pages.home([item])).text)

    def test_change_after_a_catalog_error_is_explicitly_historical(self):
        item = row()
        latest = reading(3, None, "error")
        latest.update(stop=dict(failure(), code="catalog-error"), documents=[], syntax=None)
        item.update(latest=latest)
        for html in (pages.home([item]), pages.listing(item)):
            page = Markup(html)
            self.assertIn("Latest attempt · Catalog error", page.text)
            self.assertIn("The latest attempt did not give a reliable comparison.", page.text)
            self.assertIn("The last successful check, on 2026-01-01", page.text)
            self.assertIn("produced the listed reading. No later check has succeeded", page.text)
            self.assertNotIn("the files matched the listed reading.", page.text)
            self.assertNotIn("The checked files match", page.text)
        detail = Markup(pages.listing(item))
        self.assertIn("no reliable result about the file", detail.text)
        for anchor in ("evidence-listed-reading", "evidence-last-successful-reading", "evidence-latest-attempt"):
            self.assertIn("#" + anchor, detail.links)
            self.assertIn(anchor, detail.ids)
        self.assertIn("ontologies/oc-qw234567/index.html#evidence", Markup(pages.home([item])).links)

    def test_a_complete_check_can_follow_a_recorded_limitation(self):
        item = row()
        for code in ("axiom-guessed", "axiom-unparsed"):
            second = reading(2, item["listed"]["version_iri"], "incomplete")
            second.update(owl=matching_report(second),
                          stop=dict(failure(), code=code, cause="There is a reading limit."))
            item.update(latest=second, last_successful=second)
            text = Markup(pages.listing(item)).text
            self.assertIn("Both readers finished, with a limitation.", text)
            self.assertIn("Limitation code " + code, text)
            self.assertNotIn("check stopped", text)
            last = reading(3, item["listed"]["version_iri"])
            item.update(latest=last, last_successful=last, history=[item["listed"], second, last])
            text = Markup(pages.listing(item)).text
            self.assertIn("Recorded listing checks, newest first (3)", text)
            self.assertIn("Previous attempt · Incomplete as read · 2026-01-02", text)
            self.assertNotIn("previous attempt stopped", text)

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
        item["change"] = "imports"
        text = Markup(pages.listing(item)).text
        self.assertIn("The imports changed", text)
        self.assertIn("the same bytes but came from a different final address", text)
        self.assertNotIn("Only the imports changed", text)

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
        for fact in dict(failure(), where="The catalog did not receive imported file 1.").values():
            self.assertIn(fact, first)
            self.assertNotIn(fact, rest)
        self.assertIn("Import stopped No response <yet>.", rest)
        self.assertNotIn("yet", page.tags)

    def test_each_query_omission_is_attached_to_its_response(self):
        item = row()
        item["latest"] = reading(2, None)
        item["latest"]["documents"][0].update(
            hops=[
                {"address": "https://example.org/a", "query_omitted": True, "status": 301,
                 "location": "https://example.org/b?secret"},
                {"address": "https://example.org/b?secret", "query_omitted": True, "status": 200},
            ],
            asked="https://example.org/a", answered="https://example.org/b?secret", query_omitted=False,
        )
        text = Markup(pages.listing(item)).text
        note = "A query was omitted from the recorded address."
        self.assertEqual(text.count(note), 1)
        self.assertIn("Response https://example.org/a · HTTP 301 Redirected to https://example.org/b", text)
        self.assertEqual(text.count("A query was left out of an address in this step."), 2)
        self.assertIn(f"Answered https://example.org/b · {note}", text)
        self.assertNotIn("secret", text)
        doc = item["latest"]["documents"][0]
        doc.update(query_omitted=True, asked="https://example.org/a?secret", answered="https://example.org/b")
        doc["hops"][-1].update(address=doc["answered"], query_omitted=False)
        text = Markup(pages.listing(item)).text
        self.assertEqual(text.count(note), 1)
        self.assertIn(f"Requested https://example.org/a · {note}", text)
        self.assertNotIn("secret", text)

    def test_redirect_target_remains_visible_when_the_host_cannot_be_reached(self):
        item = row()
        item["latest"] = reading(2, None, "refused")
        doc = item["latest"]["documents"][0]
        doc.update(asked="http://example.org/trees", answered=None, status=None)
        for stage in ("address", "lookup", "connect"):
            doc["stage"] = stage
            self.assertNotIn("A request used plain HTTP", Markup(pages.listing(item)).text)
        doc["hops"] = [{"address": doc["asked"], "scheme": "http", "status": 301,
                        "location": "https://example.org/remote"}]
        text = Markup(pages.listing(item)).text
        self.assertIn("A request used plain HTTP", text)
        self.assertIn("Redirected to https://example.org/remote", text)

    def test_import_query_warning_follows_the_declaring_file(self):
        item = row()
        item["latest"] = reading(2, None)
        check = item["latest"]
        doc = check["documents"][0]
        doc.update(imports=["https://example.org/soil?secret"], syntax="Turtle", imports_query_omitted=True)
        check.update(imports=doc["imports"], owl={"documents": [{"imports": doc["imports"], "axioms": 1}]})
        text = Markup(pages.listing(item)).text
        self.assertEqual(text.count("A query was omitted from one or more import addresses."), 3)
        self.assertNotIn("secret", text)

    def test_top_summary_names_first_of_two_import_stops(self):
        item = row()
        check = reading(2, None, "incomplete")
        check["documents"].extend([
            {"asked": "https://example.org/seeds", "depth": 1, "stop": failure()},
            {"asked": "https://example.org/rain", "depth": 1, "stop": failure()},
        ])
        check.update(stop=failure(), not_requested=["https://example.org/other"])
        item.update(latest=check)
        page = Markup(pages.listing(item)).text
        first = page.split("Evidence as read", 1)[0]
        self.assertIn("Imported file 1 · https://example.org/seeds", first)
        self.assertIn("Imported file 2 · https://example.org/rain", first)
        self.assertEqual(first.count("The server returned HTTP 404."), 2)
        self.assertIn("Imports not requested in this check https://example.org/other", page)

    def test_report_from_the_combined_readers_locates_the_import(self):
        from ontology_catalog import evidence, reading as reader
        from tests.practice import Practice, ROOT, LEAF
        from tests.test_evidence import answer
        headers = reader.inspect(ROOT, Practice())
        report = answer(headers["documents"])
        report["documents"][1]["unparsed"] = 2
        report["code"] = "axiom-unparsed"
        check = evidence.combine(headers, report)
        text = Markup(pages.submission(dict(row(), latest=check))).text
        self.assertIn("Imported file 1 · " + LEAF, text.split("Evidence as read", 1)[0])
        self.assertIn("counted 1 axiom in this file and left 2 RDF statements unread", text)
        self.assertIn("The publisher of imported file 1", text)
        self.assertNotIn("a missing declaration explains", text)
        self.assertIn("0 properties, as read", text)
        self.assertNotIn("propertys", text)
        for value in ("RDFLib version 7.6.0", "Distribution ROBOT", "Release 1.9.10",
                      "Request started " + check["documents"][0]["started"],
                      "Request finished " + check["documents"][0]["finished"]):
            self.assertIn(value, text)

    def test_unread_statement_and_property_are_counted_separately_before_the_evidence(self):
        from ontology_catalog import register
        from ontology_catalog.stops import explain
        check = reading(1, None, "incomplete")
        check.update(imports=[], stop=explain("axiom-unparsed"))
        check["owl"] = matching_report(check)
        check["owl"]["documents"][0].update(axioms=32, unparsed=1, undeclared_annotations=1,
                                           unparsed_examples=["urn:test:unread"],
                                           undeclared_examples=["<urn:test:property>"])
        item = register.pending(12, check["documents"][0]["asked"], check)
        page = Markup(pages.submission(item))
        anchor = "evidence-latest-attempt-file-0"
        self.assertIn("#" + anchor, page.links)
        self.assertEqual(page.ids.count(anchor), 1)
        for text in (page.text.split("Evidence as read")[0], pages.issue_stop(item)):
            self.assertIn("Main file", text)
            self.assertIn("32 axioms in this file and left 1 RDF statement unread", text)
            self.assertIn("1 annotation property", text)
            self.assertIn("several triples", text)
            self.assertIn("publisher of the main file", text)
            self.assertIn("catalog maintainers", text)
            self.assertIn("only for the listed reading", text)
            self.assertIn("A curator can now review", text)
            self.assertNotIn("urn:test:", text)
        self.assertNotIn("urn:test:", page.text)
        listed = dict(row(), listed=check, latest=check, last_successful=check)
        self.assertIn("urn:test:unread", pages.listing(listed))
        self.assertIn("ontologies/oc-qw234567/index.html#" + anchor, Markup(pages.home([listed])).links)
        self.assertNotIn("urn:test:", pages.issue_stop(listed))

    def test_missing_response_and_unknown_host_have_distinct_next_steps(self):
        from ontology_catalog import register
        from ontology_catalog.stops import explain
        for code, detail in (("answer-not-read", {"rule": "no-answer"}),
                             ("answer-not-read", {"rule": "cut-head"}),
                             ("host-not-found", {"reason": "no-address"})):
            address = "https://example.org/file"
            stop = explain(code, detail=detail)
            doc = dict(asked=address, answered=None, status=None, depth=0, hops=[], sha256=None,
                       detail=detail, stop=stop)
            check = dict(reading(1, None, "refused"), documents=[doc], syntax=None, stop=stop,
                         imports=[], ontology_iri=None, fingerprint=None)
            item = register.pending(12, address, check)
            page = Markup(pages.submission(item)).text
            outcome = "No complete file confirmed" if detail.get("rule") == "cut-head" else "No file received"
            self.assertIn("Latest attempt · " + outcome, page)
            for text in (pages.issue_stop(item), page):
                self.assertIn("To retry the same address, wait six hours", text)
                self.assertIn("close and reopen", text)
                if code == "host-not-found":
                    self.assertIn("If the address is wrong", text)
                    self.assertIn("new form", text)
                elif detail["rule"] == "no-answer":
                    self.assertIn("before the catalog received an HTTP response", text)
                    self.assertIn("maintainers can check the connection", text)
                    self.assertNotIn("new form", text)

    def test_recorded_disagreement_over_another_header_keeps_its_explanation(self):
        from ontology_catalog.stops import explain
        check = reading(1, None, "incomplete")
        check.update(other_headers=["urn:test:also"], stop=explain("reader-disagreement"))
        check["documents"][0]["other_headers"] = check["other_headers"]
        check["owl"] = matching_report(check)
        check["owl"]["documents"][0]["ontology_iri"] = "urn:test:also"
        item = dict(row(), latest=check, listed=None, last_successful=None, key=None)
        with patch.object(pages, "headers_disagree", return_value=False):
            for text in (pages.issue_stop(item), Markup(pages.submission(item)).text):
                self.assertIn("The main file has several ontology headers", text)
                self.assertNotIn("relative name", text)
                self.assertIn("A curator can now review", text)

    def test_multiple_headers_and_a_different_import_disagreement_keep_the_recorded_scope(self):
        from ontology_catalog import evidence, reading as reader, register
        from tests.practice import Practice, ROOT, LEAF, turtle
        from tests.test_evidence import answer
        source = Practice()
        source.routes[ROOT] = 200, turtle(ROOT, [LEAF]) + b"<urn:test:second> a owl:Ontology ."
        headers = reader.inspect(ROOT, source)
        report = answer(headers["documents"])
        report["documents"][0]["ontology_iri"] = "urn:test:second"
        report["documents"][1]["version_iri"] = LEAF + "/other"
        current = evidence.combine(headers, report)
        with patch.object(evidence, "headers_disagree", return_value=True):
            old = evidence.combine(headers, report)
        self.assertNotEqual(old["stop"]["where"], current["stop"]["where"])
        for check in (old, current):
            item = register.pending(12, ROOT, check)
            page = Markup(pages.submission(item)).text.split("Evidence as read")[0]
            self.assertIn("Main file · " + ROOT if check is old else "Imported file 1 · " + LEAF, page)
            for text in (pages.issue_stop(item), page):
                place = "the main file and imported file 1" if check is old else "imported file 1"
                self.assertIn("found this in " + place, text)
                self.assertIn(LEAF, text)
                self.assertEqual(ROOT in check["stop"]["where"], check is old)
                self.assertIn("resolved a relative name differently", text)
                self.assertEqual("may have used different headers" in text, check is old)
                self.assertIn("A curator can now review", text)

    def test_together_only_remedy_for_saved_readings_and_the_separate_check(self):
        from ontology_catalog import evidence, reading as reader, register
        from ontology_catalog.stops import explain
        from tests.practice import Practice, ROOT, LEAF, turtle
        from tests.test_evidence import answer
        source = Practice()
        source.routes[ROOT] = 200, turtle(ROOT + "/different", [LEAF])
        headers = reader.inspect(ROOT, source)
        report = answer(headers["documents"])
        report.update(with_imports=False, closure_axioms=None, code="axiom-parse")
        for doc in report["documents"]:
            doc["undeclared_annotations"] = None
        check = evidence.combine(headers, report)
        check["stop"]["remedy"] = original = explain("axiom-parse")["remedy"]
        waiting = register.pending(12, ROOT, check)
        entered = ROOT + "/submitted"
        source.routes[entered] = 200, turtle(ROOT)
        direct = reader.inspect(entered, source)
        submitted = evidence.combine(direct, answer(direct["documents"]))
        separate = register.pending(13, entered, submitted, check)
        for text in (pages.issue_stop(waiting), Markup(pages.submission(waiting)).text):
            self.assertNotIn("A curator can now review", text)
            self.assertIn("needs a new check", text)
        for text in (pages.issue_stop(waiting), Markup(pages.submission(waiting)).text,
                     pages.separate_result(separate)):
            self.assertIn("how the reader loads their imports together", text)
            self.assertNotIn("XML limits", text)
        self.assertEqual(check["stop"]["remedy"], original)

    def test_old_stop_locates_the_disagreement_instead_of_the_axiom_limit(self):
        from ontology_catalog import evidence, reading as reader
        from tests.practice import Practice, ROOT, LEAF
        from tests.test_evidence import answer
        headers = reader.inspect(ROOT, Practice())
        for index, code, field in ((1, "axiom-guessed", "undeclared_annotations"), (0, "axiom-unparsed", "unparsed")):
            report = answer(headers["documents"])
            report["code"] = code
            report["documents"][1 - index][field] = 1
            check = evidence.combine(headers, report)
            # Earlier records kept the limitation as the stop despite the other file's disagreement.
            check["owl"]["documents"][index]["version_iri"] = ROOT + "/different"
            item = dict(row(), key=None, listed=None, latest=check, address=ROOT, last_successful=None)
            opening = Markup(pages.submission(item).split('id="evidence"')[0]).text
            self.assertIn("Imported file 1 · " + LEAF if index else "Main file · " + ROOT, opening)
            self.assertNotIn("problem in 2 files", opening)
            for text in (opening, pages.issue_stop(item)):
                self.assertIn("found this in " + ("imported file 1." if index else "the main file."), text)
                self.assertNotIn(check["stop"]["where"], text)
                self.assertIn("catalog maintainers", text)
                self.assertIn("publisher of the main file" if index else "publisher of imported file 1", text)
                self.assertIn("declare the property" if index else "1 RDF statement unread", text)
            self.assertEqual(check["stop"]["code"], code)

    def test_annotation_counts_belong_to_each_file_and_distinguish_guesses(self):
        from ontology_catalog import evidence, reading as reader
        from tests.practice import Practice, ROOT, LEAF
        from tests.test_evidence import answer
        headers = reader.inspect(ROOT, Practice())
        headers["documents"][1].update(title="Leaf & Stem", answered=LEAF + "/LeafOntology.ttl")
        report = answer(headers["documents"])
        report["code"] = "axiom-guessed"
        main, leaf = report["documents"]
        main.update(guessed=2, guessed_annotations=1, guessed_examples=[
            "<urn:test:label> as OWLAnnotationProperty", "<urn:test:plant> as OWLClass"])
        leaf.update(undeclared_annotations=2, undeclared_examples=["<urn:test:label>", "<urn:test:source>"])
        check = evidence.combine(headers, report)
        item = dict(row(), address=ROOT, listed=check, latest=check, last_successful=check)
        reply = pages.issue_stop(dict(item, key=None, listed=None))
        self.assertIn(f"Requested `{LEAF}` · File name after redirect `LeafOntology.ttl`", reply)
        self.assertNotIn("Leaf & Stem", reply)
        self.assertNotIn("urn:test:", reply)
        opening = Markup(pages.listing(item)).text.split("Reading history")[0]
        for text in (opening, reply):
            self.assertIn("limitation in 2 files", text)
            self.assertIn("guessed that 1 property", text)
            self.assertIn("2 annotation properties", text)
            self.assertIn("publisher of each file with an annotation property in question", text)
            self.assertNotIn("3 annotation properties", text)
        self.assertIn("Leaf & Stem", opening)
        self.assertIn("urn:test:label", opening)
        self.assertIn("urn:test:source", opening)
        self.assertNotIn("urn:test:plant", opening)

    def test_annotation_opening_distinguishes_requested_address_and_final_name(self):
        from ontology_catalog.stops import explain
        item = row()
        check = item["latest"]
        check.update(outcome="incomplete", stop=explain("axiom-guessed"), owl=matching_report(check))
        check["owl"]["documents"][0].update(undeclared_annotations=1)
        doc = check["documents"][0]
        doc.update(asked="https://example.org/a.owl", query_omitted=True,
                   answered="https://example.org/b.ttl?private")
        reply = pages.issue_stop(item)
        opening = Markup(pages.listing(item).split('id="evidence"')[0]).text
        for text in (reply.replace("`", ""), opening):
            self.assertIn("Requested https://example.org/a.owl", text)
            self.assertIn("A query was omitted from the recorded address.", text)
            self.assertIn("File name after redirect b.ttl", text)
            self.assertNotIn("private", text)
        doc.update(asked="https://host.owl", answered="https://host.owl", query_omitted=False)
        self.assertNotIn("`host.owl`", pages.issue_stop(item))
        self.assertNotIn("after redirect", pages.issue_stop(item))

    def test_annotation_opening_skips_incomplete_names_and_keeps_the_notice(self):
        from ontology_catalog.stops import explain
        item = row()
        check = item["latest"]
        check.update(outcome="incomplete", stop=explain("axiom-guessed"), owl=matching_report(check))
        check["documents"][0].update(imports=[])
        report = check["owl"]["documents"][0]
        report.update(undeclared_annotations=1, imports=[])
        for name in ("[name omitted]", "[local name omitted]", "[Value withheld for privacy]",
                     "<urn:test:cut…", "<https://example.org/a?token>", "<urn:test:available>"):
            report["undeclared_examples"] = [name]
            page = Markup(pages.listing(item)).text.split("Reading history")[0]
            self.assertIn("read 1 file", page)
            self.assertIn("this file does not declare", page)
            self.assertEqual("Property IRI" in page, name == "<urn:test:available>")
        check["documents"][0]["local_names"] = True
        self.assertNotIn("urn:test:available", Markup(pages.home([item])).text)
        issue = pages.issue_stop(dict(item, key=None, listed=None), notice="Check the earlier entry.")
        self.assertIn("Check the earlier entry.", issue)
        self.assertNotIn("A curator can now review", issue)

    def test_waiting_issue_only_links_to_a_known_project(self):
        from ontology_catalog.stops import explain
        item = dict(row(), listed=None, last_successful=None, key=None)
        check = item["latest"]
        check.update(outcome="incomplete", owl=matching_report(check),
                     stop=dict(explain("axiom-guessed"), remedy="Previous advice."))
        check["owl"]["documents"][0].update(undeclared_annotations=1)
        self.assertIn("needs a new check", pages.issue_stop(item))
        self.assertNotIn("needs a new check", pages.issue_stop(item, notice="Check the earlier entry."))
        owned = Markup(pages.submission(item, other=dict(row(), number=1)))
        self.assertIn("The submitted address already has a listing", owned.text)
        self.assertIn("../../ontologies/oc-qw234567/index.html", owned.links)
        self.assertNotIn("close and reopen", owned.text)
        self.assertNotIn("A curator can now review", owned.text)
        for project in ("", "example-org/..", "example-org/catalog/other", "example-org/catalog"):
            with self.subTest(project=project), patch.dict(os.environ, GITHUB_REPOSITORY=project):
                page = Markup(pages.submission(item))
                links = [link for link in page.links if "/issues/" in link]
                self.assertEqual(links, ["https://github.com/example-org/catalog/issues/12"]
                                 if project == "example-org/catalog" else [])
                self.assertNotIn("/issues/12", pages.submission(dict(item, simulated=True)))

    def test_owl_xml_does_not_treat_a_missing_declaration_as_a_guess(self):
        item = row()
        item["latest"] = reading(2, None)
        check = item["latest"]
        check["documents"][0].update(syntax="OWL/XML")
        check.update(owl={"documents": [{"axioms": 1, "undeclared_annotations": 1, "unparsed": None}]})
        text = Markup(pages.listing(item)).text
        self.assertIn("1 property, as read", text)
        self.assertIn("OWL/XML names the type", text)
        self.assertIn("For OWL/XML the reader reports no count", text)

    def test_lost_identity_is_distinct_from_a_different_identifier(self):
        item = row()
        item.update(change="identity-missing", latest=dict(reading(2, None), ontology_iri=None))
        for html in (pages.home([item]), pages.listing(item)):
            text = Markup(html).text
            self.assertIn("now declares no ontology identifier, as read", text)
            self.assertNotIn("declares a different ontology identifier", text)
        self.assertIn("The listed reading stays in place.", Markup(pages.listing(item)).text)

    def test_invisible_iri_characters_are_made_visible(self):
        item = row()
        for invisible in "\u061c\u200b\u200c\u200d\u200e\u200f\u2060\ufeff":
            item["listed"]["ontology_iri"] = "https://example.org/tree" + invisible + "s"
            text = Markup(pages.home([item])).text
            self.assertNotIn(invisible, text)
            self.assertIn("tree\ufffds", text)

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
