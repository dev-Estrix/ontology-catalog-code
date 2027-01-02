"""A visitor compares the same facts in both catalog orders, the listing and the API."""

from unittest import TestCase

from ontology_catalog import exchange, pages, stops
from tests.test_host_display import entry
from tests.test_pages import Markup, matching_report, reading, row
from tests.test_visitor_followup import event, missing


def cards(items, run=None):
    for grouped in (True, False):
        yield Markup(pages.home(items, run, grouped=grouped)).text


class WalkWords(TestCase):
    def test_equal_run_and_collection_totals_count_different_entries(self):
        rows = [entry(n, f"https://example.org/{n}") for n in range(48)]
        for item in rows[:2]:
            item["practice"] = True
        keys = [item["key"] for item in rows]
        run = dict(checked_at="2026-01-01T12:00:00Z", checked=keys, read=keys[:46],
                   not_received=keys[46:47], other=keys[47:], not_checked=[])
        for text in cards(rows, run):
            self.assertIn("48 attempted (46 listings and 2 practice entries) · "
                          "46 read (44 listings and 2 practice entries) · "
                          "1 not received (1 listing) · 1 other attempt (1 listing)", text)
            self.assertIn("Listed ontologies 46 listings", text)

    def test_incomplete_success_both_before_and_after_a_failed_attempt(self):
        item = row()
        for code, field in (("axiom-guessed", "undeclared_annotations"), ("axiom-unparsed", "unparsed")):
            limited = reading(2, item["listed"]["version_iri"], "incomplete")
            limited.update(imports=[], stop=stops.explain(code))
            limited["owl"] = matching_report(limited)
            limited["owl"]["documents"][0][field] = 1
            item.update(latest=limited, last_successful=limited,
                        history=[event(item["listed"], 1), dict(event(limited, 2), read=True)])
            for failed in (False, True):
                if failed:
                    item["latest"] = missing(item["address"])
                    item["history"].append(event(item["latest"], 3))
                for text in (*cards([item]), Markup(pages.listing(item)).text, Markup(pages.submission(item)).text):
                    self.assertIn("Last successful check · Incomplete as read · 2026-01-02", text)
                page = Markup(pages.listing(item)).text
                self.assertIn("Last successful reading · Incomplete as read", page)
                self.assertIn("Limitation code " + code, page.split("Check 2 ·")[-1])
                self.assertNotIn("Stop code " + code, page)
                if failed:
                    self.assertIn("Stop code status-not-200", page.split("Check 3 ·")[-1])

    def test_guesses_and_missing_declarations_are_distinct(self):
        about = Markup(pages.about()).text
        self.assertIn("axiom-guessed", about)
        self.assertIn("no search box for ontologies yet", about)
        self.assertIn("do not yet offer term search", about)
        self.assertIn("even when the reader reported no guesses", about)
        guide = " ".join(exchange.about()["limits"])
        for phrase in ("guessed_annotations", "undeclared_annotations", "when guessed is zero",
                       "run totals include practice entries"):
            self.assertIn(phrase, guide)

    def test_iri_check_and_shared_place_dates_describe_their_own_scope(self):
        item = row()
        first, last = "2026-01-01T10:00:00Z", "2026-01-04T11:00:00Z"
        place = dict(address=item["address"], how="submission", by=[26, 68], first_seen=first, last_seen=last)
        item.update(versions=[], ontology_iri_check=dict(checked_at=last, address=item["address"],
                                                        received=True, ontology_iri=item["address"]))
        text = Markup(pages.listing(item)).text
        self.assertIn("Last check at the ontology IRI in the catalog’s records · 2026-01-04", text)
        self.assertIn("an import of another listing", text)
        self.assertIn("Submissions #26 , #68 · Across these checks · Last seen 2026-01-04",
                      Markup(pages._version_place(place)).text)
        place.update(how="import", by=[item["key"]])
        self.assertIn("First recorded here 2026-01-01 10:00:00 UTC · Last seen 2026-01-04",
                      Markup(pages._version_place(place)).text)
        guide = " ".join(exchange.about()["limits"])
        self.assertIn("across all the sources it names", guide)
        self.assertIn("a check of another listing", guide)

    def test_missing_version_is_unknown_only_without_a_header_reading_or_choice(self):
        item = entry(1, None)
        check = item["listed"]
        item.update(day_added="2026-01-01", compared_at=check["checked_at"], listed_address=item["address"])
        for syntax, others, reason, label in (
                ("RDF/XML", [], "not_stated", "No version IRI stated"),
                ("RDF/XML", ["urn:test:a", "urn:test:b"], "not_read", "Version IRI unknown"),
                (None, [], "not_read", "Version IRI unknown")):
            check.update(version_iri=None, other_headers=others, syntax=syntax)
            summary, = exchange.index([item], None, "")["ontologies"]
            self.assertEqual(summary["absent"]["version_iri"], reason)
            for text in cards([item]):
                self.assertIn(f"Listed reading · {label} · 2026-01-01", text)

    def test_an_import_can_stop_while_the_reading_has_a_limitation(self):
        item = row()
        checks = []
        for day in (1, 2):
            check = reading(day, None, "incomplete")
            check["owl"] = matching_report(check)
            check["owl"].update(with_imports=False, closure_axioms=None, code="axiom-scope")
            failed = missing(check["imports"][0], day)["documents"][0]
            failed.update(depth=1, status=200, stop=stops.explain("web-page", imported=True))
            check["documents"].append(failed)
            check.update(stop=failed["stop"], document_indices=[0], fingerprint=None)
            checks.append(check)
        item.update(listed=checks[0], latest=checks[1], last_successful=None,
                    history=[dict(event(check, n), imported=True) for n, check in enumerate(checks, 1)])
        for html in (pages.listing(item), pages.submission(item)):
            text = Markup(html).text
            self.assertIn("Stop code · web-page", text)
            self.assertGreaterEqual(text.count("Limitation code web-page"), 3)
            self.assertNotIn("Stop code web-page", text)
