"""Check how the catalog reports an invented submission before and after listing."""

from hashlib import sha256
from unittest import TestCase

from ontology_catalog import register
from ontology_catalog.evidence import load
from tests import test_earlier_address, test_jobs
from tests.practice import LEAF, ROOT, turtle
from tests.test_earlier_address import MIRROR, NAME
from tests.test_evidence import simulated_reader
from tests.test_pages import Markup


class Inclusion(TestCase):
    setUp, command, prepare, submit, approve, site = (getattr(test_jobs.Jobs, name) for name in (
        "setUp", "command", "prepare", "submit", "approve", "site"))

    def list_after_stop(self, reason):
        self.submit()
        waiting = self.site("waiting")
        self.assertEqual(load(waiting / "api/v1/index.json")["ontologies"], [])
        page = Markup((waiting / "submissions/1/index.html").read_text()).text
        for text in (self.reply.read_text(), page):
            self.assertIn(reason, text)
            self.assertIn("A curator can now review", text)
        key = self.approve()
        self.assertTrue(key)
        self.assertNotIn("does not support listing", self.reply.read_text())
        return key

    def edition(self, key, label, finding):
        site = self.site(label)
        entry = load(site / f"api/v1/ontologies/{key}.json")
        index = load(site / "api/v1/index.json")
        self.assertEqual(index["unavailable_submissions"], [])
        summary, = index["ontologies"]
        self.assertEqual((summary["id"], summary["status"]), (key, "listed"))
        submission = load(site / "api/v1/submissions/1.json")
        for field in ("change", "compared_at"):
            self.assertEqual(submission[field], entry[field])
            self.assertEqual(summary[field], entry[field])
        for field in ("listed", "last_successful", "latest"):
            self.assertEqual(submission[field], entry[field])
        for which in ("listed", "latest"):
            self.assertEqual(summary[which + "_outcome"], entry[which]["outcome"])
            self.assertEqual(summary[which + "_stop_code"], (entry[which]["stop"] or {}).get("code"))
        for path in ("index.html", "submissions/1/index.html", f"ontologies/{key}/index.html"):
            with self.subTest(edition=label, page=path):
                text = Markup((site / path).read_text()).text
                self.assertIn(finding, text)
                # No earlier import copy was received, so no change to its bytes is known.
                self.assertNotIn("One imported file changed", text)
                if path.startswith("ontologies/"):
                    self.assertEqual("No successful reading yet" in text, entry["last_successful"] is None)
                if entry["latest"]["stop"]:
                    self.assertIn("Next step", text)
                    self.assertIn("publisher", text)
        return entry

    def test_missing_import_then_first_complete_check_then_missing_root(self):
        leaf = self.source.routes.pop(LEAF)
        key = self.list_after_stop("HTTP 404")
        first = self.edition(key, "missing-import", "HTTP 404")
        self.assertEqual(first["listed"], first["latest"])
        self.assertEqual(first["listed"]["outcome"], "incomplete")
        self.assertEqual(first["ontology_iri"]["value"], ROOT)
        self.assertEqual(first["imports"][0]["status"], 404)
        self.assertIsNone(first["last_successful"])
        self.assertEqual(first["change"], "main-unchanged")

        self.source.routes[LEAF] = leaf
        self.submit(None)
        recovered = self.edition(key, "recovered", "Latest attempt · Complete as read")
        self.assertEqual(recovered["listed"], first["listed"])
        self.assertEqual(recovered["latest"]["outcome"], "complete")
        self.assertEqual(recovered["last_successful"], recovered["latest"])
        self.assertEqual(recovered["change"], "read-since-listing")

        del self.source.routes[ROOT]
        self.submit(None)
        outage = self.edition(key, "outage", "Latest attempt · No file received")
        self.assertEqual(outage["listed"], first["listed"])
        self.assertEqual(outage["last_successful"], recovered["latest"])
        self.assertEqual(outage["latest"]["documents"][0]["status"], 404)
        self.assertEqual(len(outage["history"]), 3)

    def test_missing_main_file_after_listing_is_not_a_match(self):
        del self.source.routes[LEAF]
        key = self.list_after_stop("HTTP 404")
        root = self.source.routes.pop(ROOT)
        self.submit(None)
        self.edition(key, "no-new-file", "No later check has received the main file.")
        self.source.routes[ROOT] = root
        self.submit(None)
        del self.source.routes[ROOT]
        self.submit(None)
        self.edition(key, "received-again", "The bytes matched the listed copy.")

    def test_damaged_listing_does_not_prevent_a_new_submission(self):
        former, = test_earlier_address.EarlierAddress.entries(self, ("leaf", None, LEAF, None))
        self.submit()
        key = self.approve()
        path = self.data / "readings" / key / "latest.json"
        original = path.read_bytes()
        path.write_text("{}")
        self.submit(2, LEAF)
        self.assertEqual(load(self.data / "submissions/2.json")["address"], LEAF)
        self.assertIn("Open submission #2", self.reply.read_text())
        self.assertNotIn(former, self.reply.read_text())
        with self.assertRaises((ValueError, KeyError)):
            register.active(self.records, self.data)
        path.write_bytes(original)
        page = self.site("restored") / "submissions/2/index.html"
        self.assertIn(former, page.read_text())

    def test_changed_main_file_is_reported_even_if_the_same_import_is_missing(self):
        del self.source.routes[LEAF]
        key = self.list_after_stop("HTTP 404")
        self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF], version=ROOT + "/v2")
        self.submit(None)
        changed = self.edition(key, "changed", "different bytes")
        self.assertEqual(changed["change"], "root")
        self.assertIsNone(changed["last_successful"])
        self.assertEqual(changed["compared_at"], changed["latest"]["checked_at"])
        self.assertNotEqual(changed["listed"]["version_iri"], changed["latest"]["version_iri"])

    def test_parse_failure_keeps_the_file_evidence_without_guessing_the_header(self):
        broken = turtle(ROOT) + b"<http://example.org/unclosed"
        self.source.routes[ROOT] = 200, broken
        key = self.list_after_stop("could not parse")
        entry = self.edition(key, "broken", "could not parse")
        self.assertEqual(entry["listed"]["stop"]["code"], "parse-failed")
        source = entry["distributions"][0]["source"]
        self.assertEqual((source["outcome"], source["sha256"]), ("yes", sha256(broken).hexdigest()))
        self.assertIsNone(entry["last_successful"])
        self.assertIsNone(entry["ontology_iri"])
        self.assertIn("ontology_iri", entry["not_read"])
        self.assertIsNone(entry["statistics"]["file"])

    def test_reopening_a_duplicate_does_not_claim_its_address_is_listed(self):
        self.source.routes.update({ROOT: (200, turtle(ROOT)), LEAF: (200, turtle(ROOT))})
        self.submit()
        self.assertTrue(self.approve())
        self.submit(2, LEAF)
        self.assertIsNone(self.approve(2, LEAF))
        self.source.routes[LEAF] = 200, turtle(LEAF)
        before = list(self.source.asked)
        self.submit(2, LEAF)
        self.assertEqual(self.source.asked, before)
        html = (self.site("duplicate") / "submissions/2/index.html").read_text()
        for text in (self.reply.read_text(), Markup(html).text):
            self.assertIn("duplicate of", text)
            self.assertIn("submission #1", text)
            self.assertIn("new form", text)
            self.assertNotIn("address is already listed", text)
        self.submit(3, LEAF)
        self.assertTrue(self.approve(3, LEAF))

    def test_earlier_file_counts_even_without_a_readable_header(self):
        from tests.test_any_outcome import BROKEN, Courses, PAGE
        self.source.routes[ROOT] = 200, BROKEN
        Courses.on(self, 1, self.submit)
        key = Courses.on(self, 1, self.approve)
        for day, response in ((2, (404, b"")), (3, (200, PAGE))):
            self.source.routes[ROOT] = response
            Courses.on(self, day, self.submit, None)
            site = self.site(f"failed-{day}")
            for path in ("index.html", "submissions/1/index.html", f"ontologies/{key}/index.html"):
                text = Markup((site / path).read_text()).text
                self.assertIn("This address returned a file on 2099-01-01", text)
                self.assertIn("maintainers can check the response with the publisher", text)
                self.assertNotIn("Submit the direct address", text)
                self.assertNotIn("Nobody needs to act yet", text)

    def test_history_distinguishes_responses_from_files(self):
        from tests.test_any_outcome import PAGE
        self.submit()
        key = self.approve()
        self.source.routes[LEAF] = 200, PAGE
        self.submit(None)
        for response in ((200, PAGE), (200, b""), (404, b"")):
            self.source.routes[ROOT] = response
            self.submit(None)
        item = load(self.site("responses") / f"api/v1/ontologies/{key}.json")
        self.assertEqual([(e["received"], e["imported"], e["code"]) for e in item["history"][1:]], [
            (True, True, "web-page"), (True, False, "web-page"), (True, False, "empty-body"),
            (False, False, "status-not-200")])

    def test_no_file_at_the_submitted_address(self):
        del self.source.routes[ROOT]
        self.submit()
        self.assertIn("HTTP 404", self.reply.read_text())
        self.assertNotIn("A curator can now review", self.reply.read_text())
        self.assertIsNone(self.approve())
        self.assertEqual(load(self.site("missing") / "api/v1/index.json")["ontologies"], [])

    def test_disagreement_and_no_axioms_do_not_imply_part_of_the_file_went_unread(self):
        def disagreement(folder, documents):
            report = simulated_reader(folder, documents)
            report["documents"][0]["version_iri"] = ROOT + "/unexpected"
            return report

        def empty(folder, documents):
            report = simulated_reader(folder, documents)
            report["documents"][0]["axioms"] = 0
            return dict(report, closure_axioms=0)

        for number, address, reader in ((1, ROOT, disagreement), (2, LEAF, empty)):
            self.source.routes[address] = 200, turtle(address, version=address + "/v1")
            self.submit(number, address, reader=reader)
            self.assertTrue(self.approve(number, address))
            answer = self.reply.read_text()
            self.assertNotIn("did not read all of it", answer)
            self.assertIn("The listing shows what the readers found and explains the result of the check.", answer)

    def check_collision(self, number, key, iri, owner, *, read_header=False):
        def saved():
            return {path: sha256(path.read_bytes()).digest() for folder in (self.data, self.records)
                    for path in folder.rglob("*") if path.is_file()}

        self.source.routes[ROOT] = 200, turtle(iri)
        self.submit(None, only=key)
        original = saved()
        before = self.site("before-label")
        entry = load(before / f"api/v1/ontologies/{key}.json")
        self.assertEqual(entry["latest"]["ontology_iri"], iri)
        self.assertIsNone(entry["listed"]["ontology_iri"])
        if read_header:
            self.assertEqual(entry["listed"]["outcome"], "complete")
        else:
            self.assertEqual(entry["listed"]["stop"]["code"], "parse-failed")
        notice = entry["identity_notice"]
        self.assertIn(owner, notice)
        for word in ("curator", "withdraw", "publisher"):
            self.assertIn(word, notice)
        self.assertIsNone(self.approve(number, ROOT))
        self.assertEqual(self.reply.read_text().strip(), notice + " No listing changed.")
        after = self.site("after-label")
        self.assertEqual(original, saved())
        index = load(after / "api/v1/index.json")
        self.assertEqual(index["unavailable_submissions"], [])
        summary, = [item for item in index["ontologies"] if item["id"] == key]
        self.assertEqual(summary["identity_notice"], notice)
        self.assertIsNone(summary["ontology_iri"])
        self.assertEqual(load(after / f"api/v1/submissions/{number}.json")["identity_notice"], notice)
        for path in ("index.html", f"submissions/{number}/index.html", f"ontologies/{key}/index.html"):
            with self.subTest(page=path):
                page = Markup((after / path).read_text()).text
                self.assertIn("The latest check found the ontology IRI " + iri, page)
                self.assertIn("The listed reading stays in place.", page)
                if read_header:
                    self.assertIn("The listed reading recorded no ontology IRI.", page)
                    self.assertNotIn("a different ontology identifier", page)
                self.assertIn("with the result “" + ("Complete as read" if read_header else "No axioms read") + "”", page)
                self.assertIn(notice, page)
                self.assertNotIn("whether this identifier belongs to another entry", page)
        for path in before.rglob("*"):
            if path.is_file():
                self.assertEqual(path.read_bytes(), (after / path.relative_to(before)).read_bytes())
        return {item["id"] for item in index["ontologies"]}

    def test_first_header_after_listing_cannot_take_another_listings_identity(self):
        self.submit(1, LEAF)
        first = self.approve(1, LEAF)
        self.source.routes[ROOT] = 200, turtle(ROOT) + b"<http://example.org/unclosed"
        self.submit(2, ROOT)
        second = self.approve(2, ROOT)
        self.assertTrue(first and second and first != second)
        iri = LEAF.replace("http://", "https://")
        self.assertEqual(self.check_collision(2, second, iri, first), {first, second})

        # A later outage does not turn the previously seen name into a new observation.
        del self.source.routes[ROOT]
        self.submit(None, only=second)
        site = self.site("outage")
        entry = load(site / f"api/v1/ontologies/{second}.json")
        self.assertNotIn("identity_notice", entry)
        page = Markup((site / f"ontologies/{second}/index.html").read_text()).text
        self.assertNotIn("The latest check found the ontology IRI", page)
        self.assertIn("Latest attempt · No file received", page)
        self.assertIn("Main file ontology IRI as read " + iri, page)

    def test_first_header_cannot_take_the_identity_of_an_earlier_entry(self):
        former, = test_earlier_address.EarlierAddress.entries(self, ("trees", NAME, MIRROR, None))
        self.source.routes[ROOT] = 200, turtle(ROOT) + b"<http://example.org/unclosed"
        key = self.list_after_stop("could not parse")
        self.assertNotEqual(key, former)
        self.assertEqual(self.check_collision(1, key, NAME, "November entry"), {key})

    def test_readable_file_without_a_name_later_declares_a_listed_name(self):
        self.submit(1, LEAF)
        first = self.approve(1, LEAF)
        self.source.routes[ROOT] = 200, turtle(ROOT).replace(f"<{ROOT}> a owl:Ontology .".encode(), b"")
        self.submit(2, ROOT)
        second = self.approve(2, ROOT)
        self.assertEqual(self.check_collision(2, second, LEAF, first, read_header=True), {first, second})

    def test_different_name_after_a_later_check_read_the_first_name(self):
        self.source.routes[ROOT] = 200, turtle(ROOT) + b"<http://example.org/unclosed"
        key = self.list_after_stop("could not parse")
        self.source.routes[ROOT] = 200, turtle(ROOT)
        self.submit(None, only=key)
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit(None, only=key)
        page = self.site("renamed") / f"ontologies/{key}/index.html"
        text = Markup(page.read_text()).text
        self.assertIn("a different ontology identifier", text)
        self.assertNotIn("A curator can review the new identifier", text)

    def test_readable_header_with_an_available_name_can_be_chosen(self):
        self.source.routes[ROOT] = 200, turtle(ROOT) + b"<http://example.org/unclosed"
        key = self.list_after_stop("could not parse")
        self.source.routes[ROOT] = 200, turtle(ROOT)
        self.submit(None, only=key)
        self.assertEqual(self.approve(), key)
        site = self.site("chosen")
        entry = load(site / f"api/v1/ontologies/{key}.json")
        self.assertEqual(entry["listed"]["ontology_iri"], ROOT)
        self.assertNotIn("identity_notice", entry)

    def test_withdrawal_for_identity_can_free_an_address_but_keeps_the_original_name(self):
        self.source.routes[ROOT] = 200, turtle(ROOT)
        self.submit()
        key = self.approve()
        register.withdraw(key, "identity", self.records, self.data)
        self.submit(2)
        site = self.site("reserved")
        for text in (self.reply.read_text(), Markup((site / "submissions/2/index.html").read_text()).text):
            self.assertIn(key, text)
            self.assertIn("Its key stays reserved", text)
            self.assertNotIn("A curator can now review", text)
        self.assertIsNone(self.approve(2))
