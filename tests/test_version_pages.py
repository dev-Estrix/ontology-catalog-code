"""Read the answer, the published pages and the API for the same invented submissions."""

from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import pages, register
from ontology_catalog.evidence import load
from tests.practice import LEAF, turtle
from tests.test_as_entered import CHOICE, NAME, NEW, OLD, UNREAD, Forest, version
from tests.test_pages import Markup


class VersionPages(Forest, TestCase):
    def messages(self, number, site):
        page = self.site(site) / f"submissions/{number}/index.html"
        return self.reply.read_text(), Markup(page.read_text()).text

    def published(self, key, label):
        site = self.site(label)
        api = site / "api/v1"
        raw = (api / f"ontologies/{key}.json").read_bytes()
        index = load(api / "index.json")
        self.assertEqual(index["unavailable_submissions"], [])
        entry, = [item for item in index["ontologies"] if item["id"] == key]
        self.assertEqual(entry["entry_sha256"], sha256(raw).hexdigest())
        self.assertEqual(entry["entry_size"], len(raw))
        html = (site / f"ontologies/{key}/index.html").read_text()
        page = Markup(html)
        self.assertIn("#versions", page.links)
        self.assertEqual(page.ids.count("versions"), 1)
        self.assertNotIn("ontology series", page.text.lower())
        self.assertIn("Ontology series", (site / "about/index.html").read_text())
        return json.loads(raw), html

    def test_the_two_files_and_the_choice_are_named_before_any_decision(self):
        self.both()
        with patch("ontology_catalog.keys.draw", side_effect=AssertionError("Only approval can draw a key")):
            self.submit(1, NEW)
            messages = self.messages(1, "waiting")
        for text in messages:
            self.assertIn("different version IRIs, as read", text)
            self.assertIn(NEW, text)
            self.assertIn(OLD, text)
            self.assertIn("‘listed’ selects the file at the ontology IRI", text)
            self.assertIn("‘listed as entered’ selects the file at the submitted address", text)
            self.assertNotIn("Forest 2020", text)
            self.assertNotIn("newer", text)
        key = self.approve(1, NEW, *CHOICE)
        data, html = self.published(key, "chosen")
        self.assertNotIn("moves", data)
        self.assertEqual(data["ontology_iri_check"]["version_iri"], OLD)
        self.assertEqual(data["version_iri"]["value"], NEW)
        self.assertIn("Last check at the ontology IRI", html)
        comparison = html.split('id="versions"')[1].split("</p>")[0]
        for text in ("different version IRIs, as read", NEW, OLD):
            self.assertIn(text, comparison)

    def test_partial_match_at_the_submitted_address_is_told_before_the_label(self):
        from tests.test_earlier_address import EarlierAddress

        key, = EarlierAddress.entries(self, ("trees", NAME, NAME, None))
        self.both()
        self.submit(1, NEW)
        row = register.at_entered(register.submissions(self.data)[1])
        notice = pages.november_notice(self.records, row)
        self.assertIn("ontology IRI matches", notice)
        for text in self.messages(1, "earlier"):
            self.assertIn(notice, text)
        comments = self.folder / "said"
        comments.write_text(self.reply.read_text())
        self.assertEqual(self.approve(1, NEW, *CHOICE, "--said", comments), key)
        self.assertEqual(self.row(key)["listed_address"], NEW)

    def test_move_preserves_history_and_names_each_address_at_its_check(self):
        key = self.listed()
        for text in self.messages(2, "offered"):
            self.assertIn(f"Listed reading for {key}", text)
            self.assertIn("The saved readings do not confirm an earlier sighting of this version IRI", text)
            self.assertIn(f"‘listed as entered’ moves the listing {key} to the address entered.", text)
            self.assertIn(OLD, text)
            self.assertIn(NEW, text)
        previous = self.row(key)["history"]
        self.assertEqual(self.on(2, self.approve, 2, NEW, *CHOICE), key)
        self.on(3, self.submit, None)
        data, html = self.published(key, "moved")
        self.assertEqual(data["moves"], self.record(key)["moves"])
        self.assertEqual(data["history"][:1], previous)
        for n, address in enumerate((NAME, NEW, NEW), 1):
            check = html.split(f'id="check-{n}"')[1].split("</details>")[0]
            self.assertIn("Address for this check", check)
            self.assertIn(address, check)
        self.assertIn("Changes of listing address", html)
        self.assertIn('href="../../submissions/2/index.html"', html)
        moved = Markup((self.folder / "moved/submissions/2/index.html").read_text())
        self.assertIn(f"moved listing {key}", moved.text)
        self.assertNotIn("duplicate", moved.text)
        self.assertIn(f"../../ontologies/{key}/index.html", moved.links)
        requests = list(self.source.asked)
        self.on(4, self.submit, 2, NEW)
        self.assertIn("used this submission to change the listing address", self.reply.read_text())
        self.assertEqual(self.source.asked, requests)
        self.assertEqual([f["version_iri"] for f in data["versions"]], [NEW, OLD])
        self.assertEqual(data["ontology_iri_check"]["checked_at"], "2099-01-01T05:17:00Z")
        self.assertEqual(data["ontology_iri_check"]["status"], 200)
        self.assertIn("HTTP 200", html.split('id="versions"')[1].split("</p>")[0])
        self.assertEqual(data["versions"][0]["last_seen"], "2099-01-03T05:17:00Z")
        self.assertIn("2099-01-01 05:17:00 UTC", html.split("Last check at the ontology IRI")[1].split("</p>")[0])

    def test_retry_and_page_use_the_same_retained_observations(self):
        self.listed()
        self.on(2, self.submit, 2, NEW)
        for text in self.messages(2, "checked-again"):
            self.assertNotIn("The earliest sighting on record of this version IRI", text)
            self.assertIn("The saved readings do not confirm an earlier sighting of this version IRI", text)

    def test_checks_at_the_same_instant_do_not_establish_an_order(self):
        self.both()
        self.source.routes[LEAF] = self.source.routes[NAME]
        self.on(1, self.submit, 1, NAME)
        self.on(1, self.approve, 1, NAME)
        self.on(1, self.submit, 2, LEAF)
        for text in self.messages(2, "same-time"):
            self.assertNotIn("The earliest sighting on record of this version IRI", text)
            self.assertIn("The saved readings do not confirm an earlier sighting of this version IRI", text)

    def test_a_failed_iri_retry_does_not_offer_an_old_pair(self):
        self.both()
        self.submit(1, NEW)
        del self.source.routes[NAME]
        self.on(1, self.submit, 1, NEW)
        for message in self.messages(1, "retry"):
            self.assertIn("‘listed as entered’", message)
            self.assertIn("HTTP 404", message)
            self.assertIn(NEW, message)
            self.assertNotIn("choose either", message)
        key = self.on(2, self.approve, 1, NEW, *CHOICE)
        data, html = self.published(key, "missing")
        self.assertFalse(data["ontology_iri_check"]["received"])
        summary = html.split('id="versions"')[1].split("</p>")[0]
        self.assertEqual(data["ontology_iri_check"]["code"], "status-not-200")
        self.assertEqual(data["ontology_iri_check"]["status"], 404)
        self.assertEqual(summary.count("HTTP 404"), 1)
        del data["ontology_iri_check"]["status"]
        self.assertIn("did not return HTTP 200", pages._last_iri_check(data))
        data["ontology_iri_check"].update(status=None, code="host-not-found")
        self.assertNotIn("HTTP 404", pages._last_iri_check(data))
        self.assertNotIn("could not confirm that a file arrived", pages._last_iri_check(data))

    def test_retry_names_the_same_submission_when_its_first_check_is_still_saved(self):
        self.listed()
        del self.source.routes[NAME]
        self.on(2, self.submit, 2, NEW)
        for text in self.messages(2, "retry-self"):
            self.assertIn("in an earlier check of this submission (#2)", text)
            self.assertIn("2099-01-01", text)
            self.assertNotIn("in a submission awaiting review", text)

    def test_listed_file_without_a_readable_header_has_no_version_marker(self):
        self.source.routes = {NAME: (200, UNREAD)}
        self.on(1, self.submit, 1, NAME)
        key = self.on(1, self.approve, 1, NAME)
        self.both()
        self.on(3, self.submit, None)
        data, html = self.published(key, "unreadable")
        self.assertEqual([f["listed"] for f in data["versions"]], [False])
        versions = html.split('id="versions"')[1].split("</section>")[0]
        self.assertIn("could not read an ontology IRI in the file the curator chose", versions)
        self.assertNotIn("“Listed reading” marks", versions)
        self.assertIn(OLD, versions)

    def test_failed_retry_at_entered_address_offers_no_choice(self):
        self.both()
        self.submit(1, NEW)
        del self.source.routes[NEW]
        self.on(1, self.submit, 1, NEW)
        for message in self.messages(1, "stopped"):
            self.assertNotIn("‘listed as entered’", message)
            self.assertNotIn("choose either", message)
        self.assertIsNone(self.on(2, self.approve, 1, NEW, *CHOICE))

    def test_a_stop_after_a_move_refers_to_the_new_address(self):
        key = self.listed()
        self.on(2, self.approve, 2, NEW, *CHOICE)
        self.source.routes.pop(NEW)
        self.on(3, self.submit, None)
        row = self.row(key)
        check = row["latest"]
        self.assertFalse(pages._at_ontology_iri(row, check))
        previous = pages._prior_file(row, check, check["documents"][0])
        self.assertEqual(previous["checked_at"], row["history"][1]["checked_at"])
        data, html = self.published(key, "stop-after-move")
        self.assertEqual(data["ontology_iri_check"]["version_iri"], OLD)
        self.assertNotIn("no ontology file at the ontology IRI", html)

    def test_a_web_page_is_no_version_at_the_ontology_iri(self):
        self.both()
        self.source.routes[NAME] = 200, b"<!doctype html><html><title>Forest</title></html>"
        self.submit(1, NEW)
        key = self.approve(1, NEW, *CHOICE)
        data, html = self.published(key, "website")
        self.assertEqual([file["version_iri"] for file in data["versions"]], [NEW])
        self.assertIn("The address returned a web page.", html.split('id="versions"')[1].split("</p>")[0])

    def test_a_later_check_and_a_withdrawal_each_remove_the_move_offer(self):
        key = self.listed()
        self.on(2, self.submit, None)
        stale = self.site("stale") / "submissions/2/index.html"
        self.assertNotIn("moves the listing", stale.read_text())
        register.withdraw(key, "retired", self.records, self.data)
        self.on(3, self.submit, 3, NEW)
        for text in self.messages(3, "withdrawn"):
            self.assertIn("withdrew the listing", text)
            self.assertNotIn("moves the listing", text)

    def test_imports_are_traced_to_the_source_that_read_them(self):
        self.both()
        self.source.routes[LEAF] = 200, turtle(LEAF, [NEW])
        self.submit(1, NAME)
        key = self.approve(1, NAME)
        self.on(1, self.submit, 2, LEAF)
        importer = self.on(2, self.approve, 2, LEAF)
        data, html = self.published(key, "versions")
        panel = html.split('id="versions"')[1].split("</section>")[0]
        for phrase in ("the file itself states this ontology’s IRI", "where the catalog found it",
                       "does not establish who made it", "“Listed reading” marks", NEW):
            self.assertIn(phrase, panel)
        help_text = Markup((self.folder / "versions/about/index.html").read_text()).text
        self.assertIn("only “listed as entered” changes", help_text)
        self.assertIn("Unreviewed submission", help_text)
        self.assertIn("unless the catalog found them at the ontology IRI", help_text)
        self.assertIn(f'href="../{importer}/index.html"', html)
        self.assertIn('href="../../submissions/2/index.html"', panel)
        places = [spot for file in data["versions"] for spot in file["places"]]
        expected = {"listing": ([], [key]), "import": ([], [importer]),
                    "submission": ([1], []), "submitted-import": ([2], [])}
        self.assertCountEqual([spot["how"] for spot in places], expected.keys())
        for spot in places:
            self.assertNotIn("by", spot)
            self.assertEqual((spot["submissions"], spot["listings"]), expected[spot["how"]])
            self.assertTrue(all(type(n) is int for n in spot["submissions"]))
            self.assertTrue(all(type(key) is str for key in spot["listings"]))
        api = self.folder / "versions/api/v1"
        words = load(api / "index.json")["scope"]["places"]
        for pair in ("submission means the main file", "submitted-import means an imported file",
                     "listing means the main file", "import means an imported file", "direct or indirect"):
            self.assertIn(pair, words)
        self.assertIn("submission numbers as integers", words)
        self.assertIn("listing keys as strings", words)
        self.assertIn(words, load(api / "about.json")["limits"])
        self.assertEqual(data["ontology_iri_check"]["version_iri"], OLD)
        other, imported = self.published(importer, "leaf")
        self.assertEqual([f["version_iri"] for f in other["versions"]], [None])
        self.assertIn("No version IRI recorded", imported)
        self.assertEqual(other["imports"][0]["catalog_id"], key)
        self.assertEqual(other["imports"][0]["received"]["declares"]["version_iri"], NEW)
        self.assertIn(f'../../ontologies/{key}/index.html#versions', Markup(imported).links)
        self.assertIn(NEW, imported.split("Imported file 1")[-1].split("</dl>")[0])
        self.on(3, self.submit, 3, NEW)
        for text in self.messages(3, "prior"):
            self.assertIn("The earliest sighting on record of this version IRI for this ontology", text)
            self.assertIn(NEW, text.split("The earliest sighting on record", 1)[1])
            self.assertIn("2099-01-01", text)
        register.withdraw(key, "retired", self.records, self.data)
        other, imported = self.published(importer, "inactive")
        self.assertNotIn("catalog_id", other["imports"][0])
        self.assertNotIn(f'../../ontologies/{key}/index.html#versions', Markup(imported).links)

    def test_import_record_reports_only_the_facts_kept_at_the_time(self):
        doc = dict(asked=NEW, version_iri=NEW, header_read=True, sha256="a" * 64)
        old = pages._import_facts({"imports": [doc]}, {})
        self.assertNotIn("Ontology IRI as read", old)
        self.assertNotIn("HTTP status", old)
        doc.update(ontology_iri=NAME, status=200, code=None)
        reply = pages._import_facts({"imports": [doc]}, {})
        self.assertIn(NAME, reply)
        self.assertIn("HTTP status · <bdi>200", reply)
        self.assertNotIn("Stop code", reply)
        doc.update(ontology_iri=None, version_iri=None, header_read=False,
                   sha256=None, status=404, code="status-not-200")
        missing = pages._import_facts({"imports": [doc]}, {})
        self.assertIn("HTTP status · <bdi>404", missing)
        self.assertIn("status-not-200", missing)
        self.assertNotIn("Ontology IRI as read", missing)

    def test_unreviewed_version_stays_off_the_listing_and_its_api_record(self):
        key = self.listed()
        data, html = self.published(key, "unreviewed")
        self.assertEqual(data["unreviewed_submissions"], 1)
        self.assertEqual([f["version_iri"] for f in data["versions"]], [OLD])
        self.assertIn("1 unreviewed submission", html)
        for text in (html, json.dumps(data)):
            self.assertNotIn(NEW, text)
            self.assertNotIn("Forest 2020", text)

    def test_previous_sighting_distinguishes_the_version_from_the_bytes(self):
        self.both()
        self.on(1, self.submit, 1, NAME)
        self.on(2, self.approve, 1, NAME)
        self.source.routes[LEAF] = 200, version(OLD, "Different")
        self.on(3, self.submit, 2, LEAF)
        for text in self.messages(2, "same-version"):
            self.assertIn("The earliest sighting on record of this version IRI", text)
            self.assertIn(NAME, text.split("The earliest sighting on record", 1)[1])
            self.assertIn("different SHA-256 digests", text)
            self.assertIn("Different files state this same version IRI", text)

    def test_without_a_version_iri_the_bytes_decide_whether_the_file_was_seen(self):
        self.source.routes = {NAME: (200, turtle(NAME)), LEAF: (200, turtle(NAME))}
        self.on(1, self.submit, 1, NAME)
        self.on(2, self.approve, 1, NAME)
        self.on(3, self.submit, 2, LEAF)
        for text in self.messages(2, "same-bytes"):
            self.assertIn("The earliest sighting on record of these bytes", text)
        self.source.routes[LEAF] = 200, turtle(NAME) + b"\n"
        self.on(4, self.submit, 2, LEAF)
        for text in self.messages(2, "other-bytes"):
            self.assertIn("The saved readings do not confirm an earlier sighting of these bytes", text)

    def test_a_move_does_not_free_the_old_address_for_an_unidentified_file(self):
        key = self.listed()
        self.on(2, self.approve, 2, NEW, *CHOICE)
        self.source.routes[NAME] = 200, UNREAD
        self.on(3, self.submit, 3, NAME)
        for text in self.messages(3, "no-name"):
            self.assertIn(f"The listing at #1 ({key}) stood at this address before it moved", text)
            self.assertNotIn("can now review this submission", text)
            self.assertNotIn("already has a listing", text)

    def test_the_answer_and_page_name_the_listing_that_would_move(self):
        self.both()
        self.source.routes[LEAF] = 200, UNREAD
        self.submit(1, LEAF)
        unnamed = self.approve(1, LEAF)
        self.submit(2, NAME)
        named = self.approve(2, NAME)
        self.source.routes[LEAF] = 200, version(OLD, "Elm")
        self.on(1, self.submit, None)
        self.on(2, self.submit, 3, NEW)
        for text in self.messages(3, "collision"):
            self.assertIn(f"already has a listing under submission #2 ({named})", text)
            self.assertIn(f"Listed reading for {named}", text)
            self.assertNotIn(unnamed, text)
        self.assertEqual(self.on(3, self.approve, 3, NEW, *CHOICE), named)
        data, _ = self.published(unnamed, "unnamed")
        self.assertEqual(data["versions"], [])

    def test_a_damaged_version_source_does_not_hide_an_unrelated_listing(self):
        self.both()
        self.submit(1, NAME)
        key = self.approve(1, NAME)
        self.submit(2, NEW)
        path = self.data / "submissions/2.json"
        pending = load(path)
        del pending["submitted"]["documents"][0]["asked"]
        path.write_text(json.dumps(pending))
        site = self.site("damaged")
        record = load(site / f"api/v1/ontologies/{key}.json")
        self.assertEqual(record["id"], key)
        self.assertIsNone(record["versions"])
        self.assertIn("could not compare the version records", (site / f"ontologies/{key}/index.html").read_text())

    def test_distinct_bytes_with_one_identifier_and_then_another_ontology(self):
        self.both()
        self.submit(1, NAME)
        key = self.approve(1, NAME)
        self.source.routes[NAME] = 200, version(OLD, "Elm")
        self.on(1, self.submit, None)
        self.source.routes[NAME] = 200, turtle(LEAF, version=LEAF + "/v1")
        self.on(2, self.submit, None)
        data, html = self.published(key, "different")
        self.assertEqual([f["version_iri"] for f in data["versions"]], [OLD, OLD])
        self.assertEqual(len({f["sha256"] for f in data["versions"]}), 2)
        self.assertIn("Different files state this same version IRI", html)
        self.assertIn("The file named a different ontology", html)
        for item in data["versions"]:
            self.assertEqual(item["ontology_iri"], NAME)
            self.assertIn(item["sha256"][:12] + "…", html)
            self.assertIn(item["sha256"], html)
