"""Offline exercises of the job boundaries. No issued keys leave the temporary catalog."""

from contextlib import redirect_stdout
from datetime import datetime, timedelta
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit

from ontology_catalog.__main__ import main, parse, run
from ontology_catalog import accept, catalog, history, jobs, process, reading, register, waits
from ontology_catalog.evidence import HEADER, digest, load
from ontology_catalog.files import save
from ontology_catalog.reading import utc_now
from ontology_catalog.stops import at_document, explain
from tests.practice import Practice, ROOT, LEAF, ORIGIN, turtle
from tests.test_evidence import simulated_reader
from tests.test_pages import Markup

# What the log of a run may say of a fault: its kind, and lines of this program.
LINES = r"^ValueError( [a-z_]+[.]py:[0-9]+)+$"


OTHER = "http://other.example.net/file"


class Patient(Practice):
    """Invented servers that can name a pause or redirect, and a transport that keeps to every pause."""

    @staticmethod
    def check_address(address, *, submitted=True):
        return None if address.startswith(OTHER) else Practice.check_address(address, submitted=submitted)

    def fetch(self, address, *, blocked_hosts=(), **options):
        hops, first = [], address
        while True:
            held = urlsplit(address).hostname in blocked_hosts
            row = {} if held else super().fetch(address, **options)
            status, answer = (None, None) if held else self.routes[address] if address in self.routes else (404, b"")
            if status != 302:
                break
            hops.append({"address": address, "scheme": "http", "status": 302, "location": answer})
            address = answer
        if held:
            row = dict.fromkeys(("answered", "status", "media_type", "etag", "last_modified",
                                 "bytes", "sha256", "body_path"))
            row.update(started=utc_now(), finished=utc_now(), hops=[], outcome="stopped",
                       stop={"code": "retry-later", "stage": "lookup", "detail": {}})
        elif status in (429, 503):
            code = "too-many-requests" if status == 429 else "status-not-200"
            detail = {"retry_after_seconds": answer} if answer else {}
            row["stop"] = {"code": code, "stage": "status", "detail": detail}
        return dict(row, asked=first, hops=hops + row["hops"])


class Jobs(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.data = self.folder / "data"
        self.records = self.folder / "catalog"
        self.records.mkdir()
        copyfile(catalog.ROOT / "catalog/november-keys.json", self.records / "november-keys.json")
        self.common = ["--records", self.records, "--data", self.data]
        self.source = Practice()
        self.i = 0
        self.counter = 0
        env = patch.dict(os.environ, {"GITHUB_RUN_ID": "", "GITHUB_RUN_ATTEMPT": ""})
        env.start()
        self.addCleanup(env.stop)

    def command(self, *args):
        status, result = run(parse(list(map(str, args))), self.source)
        self.assertEqual(status, 0)
        return result

    def prepare(self, n=1, address=ROOT, *, count=1, only="", reader=simulated_reader):
        self.i += 1
        folder = self.folder / str(self.i)
        folder.mkdir()
        self.body = folder / "issue"
        self.reply = folder / "reply"
        if n:
            self.body.write_text("### Address\n\n" + address + "\n" if address else "Other issue")
            command = ["intake", "--number", n, "--body-file", self.body, *self.common]
            options = ["--open-by-account", count]
        else:
            command = ["check", "--only", only, *self.common]
            options = []
        job, work = folder / "job.json", folder / "work"
        self.command("plan", *command, *options, "--out", job)
        self.command("fetch", "--job", job, "--work", work)
        process.read(work, None, fixture_reader=reader)
        self.assertFalse(any(work.rglob("document")))
        self.out = work / "out"
        self.accept = ["accept", *command, *options, "--from", self.out]
        if n:
            self.accept.extend(["--comment", self.reply])

    def submit(self, n=1, address=ROOT, **kwargs):
        self.prepare(n, address, **kwargs)
        return self.command(*self.accept)

    def approve(self, n=1, address=ROOT, *options, once=False):
        """Set a label. Where the catalog only says first what the label would do, set it again, unless `once` is true."""
        said = Path(options[options.index("--said") + 1]).read_text() if "--said" in options else ""
        while True:
            self.counter += 1
            self.marker = self.folder / f"listed-{self.counter}"
            self.body.write_text("### Address\n\n" + address)
            result = self.command("approve", *self.common, "--number", n, "--body-file", self.body,
                                  "--comment", self.reply, "--listed", self.marker, *options)
            key = result["listed"]
            self.assertEqual(self.marker.exists(), bool(key))
            if key or once or register._FIRST not in self.reply.read_text():
                return key
            # The next label comes after this answer.
            comments, once = self.folder / f"comments-{self.counter}", True
            comments.write_text(said + "\n" + self.reply.read_text())
            options = (*options, "--said", comments)

    def site(self, label):
        site = self.folder / label
        self.command("build", *self.common, "--out", site, "--base-url", "https://catalog.example.org")
        return site

    def test_retry_link_tracks_a_later_listing_for_an_earlier_failed_submission(self):
        original = self.source.routes.pop(ROOT)
        self.submit(1)
        self.assertIn("close and reopen", (self.site("before") / "submissions/1/index.html").read_text())
        before = (self.data / "submissions/1.json").read_bytes()
        self.source.routes[ROOT] = original
        self.submit(2)
        key = self.approve(2)
        self.assertTrue(key)
        for label in ("current", "withdrawn"):
            if label == "withdrawn":
                register.withdraw(key, "retired", self.records, self.data)
            site = self.site(label)
            page = (site / "submissions/1/index.html").read_text()
            self.assertNotIn("close and reopen", page)
            self.assertIn(f'../../ontologies/{key}/index.html', page)
            self.assertTrue((site / f"ontologies/{key}/index.html").is_file())
            if label == "withdrawn":
                self.assertIn("withdrawn listing", page)
            self.assertEqual((self.data / "submissions/1.json").read_bytes(), before)

    def test_form_to_listing_to_import_change_then_outage(self):
        self.submit()
        self.assertIn("submission #1", self.reply.read_text())
        self.assertFalse((self.records / "ontologies").exists())
        self.assertIsNone(self.approve(address=LEAF))
        key = self.approve()
        once = self.site("one")
        route = f"api/v1/ontologies/{key}.json"
        first = (once / route).read_bytes()
        index = load(once / "api/v1/index.json")
        self.assertEqual(index["count"], 0)
        self.assertEqual(index["practice_count"], 1)
        self.assertEqual(index["ontologies"][0]["entry_sha256"], sha256(first).hexdigest())
        self.assertEqual(self.approve(), key)
        self.assertEqual(len(history.load_history(self.data / "history" / f"{key}.jsonl")), 1)
        self.source.routes[LEAF] = 200, turtle(LEAF, version=LEAF + "/v2")
        self.submit(None, only=key)
        del self.source.routes[LEAF]
        self.submit(None)
        self.assertIsNone(self.approve())
        two = self.site("two")
        latest = load(two / route)
        self.assertEqual(latest["change"], "imports")
        self.assertEqual(latest["listed"], json.loads(first)["listed"])
        self.assertNotEqual(latest["last_successful"], latest["listed"])
        self.assertEqual(latest["latest"]["outcome"], "incomplete")
        self.assertEqual(latest["latest"]["stop"]["code"], "status-not-200")
        self.assertEqual(len(latest["history"]), 3)
        self.assertIn("One imported file changed since the listed reading", (two / "submissions/1/index.html").read_text())
        self.assertEqual((once / route).read_bytes(), first)

    def test_updated_root_preserves_key_and_history(self):
        self.submit()
        key = self.approve()
        self.source.routes[ROOT] = 200, turtle(ROOT, version=ROOT + "/v2")
        self.submit(None)
        self.assertEqual(register.active(self.records, self.data)[key]["change"], "root")
        self.assertEqual(self.approve(), key)
        row = register.active(self.records, self.data)[key]
        self.assertEqual(row["listed"]["version_iri"], ROOT + "/v2")
        self.assertEqual(row["submitted"]["version_iri"], ROOT + "/v1")
        self.assertEqual(len(row["history"]), 2)
        self.assertEqual(row["change"], "unchanged")
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit(None)
        self.assertIsNone(self.approve())
        self.assertEqual(register.active(self.records, self.data)[key]["change"], "identity")

    def test_a_publisher_moves_its_name_to_https(self):
        self.submit()
        key = self.approve()
        secure = ROOT.replace("http:", "https:")
        self.source.routes[ROOT] = 200, turtle(secure)
        self.submit(None)
        row = register.active(self.records, self.data)[key]
        self.assertEqual((row["change"], row["listed"]["ontology_iri"]), ("root", ROOT))
        self.assertEqual(row["last_successful"], row["latest"])
        self.assertEqual(self.approve(), key)
        row = register.active(self.records, self.data)[key]
        self.assertEqual((row["change"], row["listed"]["ontology_iri"]), ("unchanged", secure))
        self.assertEqual(load(self.records / "ontologies" / f"{key}.json")["ontology_iri"], secure)

    def test_a_record_of_the_stricter_comparison_stays_valid(self):
        self.submit()
        key = self.approve()
        self.source.routes[ROOT] = 200, turtle(ROOT + "#")
        # An earlier program took this for another ontology and left the last successful reading as it was.
        with patch.object(register, "successful", return_value=False):
            self.submit(None)
        row = register.active(self.records, self.data)[key]
        self.assertEqual((row["last_successful"], row["change"]), (row["listed"], "root"))
        self.submit(None)
        row = register.active(self.records, self.data)[key]
        self.assertEqual(row["last_successful"], row["latest"])

    def test_choose_ontology_address_only_on_its_own_reading(self):
        self.source.routes[ROOT] = 200, turtle(LEAF, version=LEAF + "/first")
        self.source.routes[LEAF] = 200, turtle(LEAF, version=LEAF + "/current")
        self.submit()
        self.assertEqual(self.source.asked, [ROOT, LEAF])
        key = self.approve()
        row = register.active(self.records, self.data)[key]
        self.assertEqual(row["listed_address"], LEAF)
        self.assertEqual(row["listed"]["version_iri"], LEAF + "/current")
        self.source.asked.clear()
        self.submit(None)
        self.assertEqual(self.source.asked, [LEAF])
        page = (self.site("site") / f"ontologies/{key}/index.html").read_text()
        self.assertIn("different bytes", page)
        self.assertIn("different version", page)

    def test_each_reading_of_a_submission_has_its_own_limits(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        given, fetch = [], self.source.fetch

        def noted(address, **options):
            given.append((address, options["max_bytes"]))
            return fetch(address, **options)

        blocked = {}
        with (patch.object(self.source, "fetch", noted), patch.object(reading, "MAX_TOTAL", 4096),
              patch.object(process, "_collect", wraps=process._collect) as collect):
            process._transfer(self.folder / "0", {"address": ROOT, "stop": None}, True, self.source, blocked)
        self.assertEqual(given, [(ROOT, 4096), (LEAF, 4096)])
        first, second = (call.args[-1] for call in collect.call_args_list)
        self.assertIsNot(first, second)
        self.assertIs(first.blocked, blocked)
        self.assertIs(second.blocked, blocked)

    def test_missing_alternate_and_duplicate_identity(self):
        iri = ORIGIN + "/same"
        self.source.routes[ROOT] = 200, turtle(iri)
        self.source.routes[LEAF] = 200, turtle(iri + "#")
        self.submit()
        key = self.approve()
        self.assertEqual(register.active(self.records, self.data)[key]["listed_address"], ROOT)
        self.submit(2, LEAF)
        page = (self.site("already") / "submissions/2/index.html").read_text()
        for text in (self.reply.read_text(), page):
            self.assertIn(f"already has a listing under submission #1 ({key})", text)
            self.assertNotIn("A curator can now review", text)
        self.assertIsNone(self.approve(2, LEAF))
        self.assertEqual(catalog.submissions(self.data)[2]["duplicate_of"], 1)
        self.assertEqual(len(register.active(self.records, self.data)), 1)

    def test_normalized_listing_address_with_another_identity_blocks_review(self):
        second = ROOT + "/"
        self.source.routes[second] = 200, turtle(ORIGIN + "/different")
        self.submit()
        key = self.approve()
        self.submit(2, second)
        page = (self.site("conflict") / "submissions/2/index.html").read_text()
        for text in (self.reply.read_text(), page):
            self.assertIn(f"address matches the listing for submission #1 ({key})", text)
            self.assertIn("ontology identifiers differ", text)
            self.assertNotIn("A curator can now review", text)
        self.assertIsNone(self.approve(2, second))
        self.assertIn("do not declare the same ontology identifier", self.reply.read_text())

    def test_matching_address_when_only_one_file_declares_an_identifier(self):
        second = ROOT + "/"
        self.source.routes[second] = 200, b'<urn:test:Tree> a <http://www.w3.org/2002/07/owl#Class> .'
        self.submit()
        key = self.approve()
        self.submit(2, second)
        page = (self.site("missing-name") / "submissions/2/index.html").read_text()
        for text in (self.reply.read_text(), page):
            self.assertIn(f"address matches the listing for submission #1 ({key})", text)
            self.assertIn("only one of the two files declares an ontology identifier", text)
            self.assertNotIn("ontology identifiers differ", text)
        self.assertIsNone(self.approve(2, second))
        self.assertIn("do not declare the same ontology identifier", self.reply.read_text())

    def test_other_spelling_is_not_offered_for_a_listed_or_withdrawn_ontology(self):
        self.source.routes[ROOT] = 200, turtle(ROOT)
        self.submit()
        key = self.approve()
        self.source.routes[ROOT] = 200, turtle(ROOT + "/")
        for n, expected in ((2, "already has a listing"), (3, "withdrew the listing")):
            mirror = LEAF + str(n)
            self.source.routes[mirror] = 200, turtle(ROOT)
            self.submit(n, mirror)
            page = (self.site(f"spelling-{n}") / f"submissions/{n}/index.html").read_text()
            for text in (self.reply.read_text(), page):
                self.assertIn(expected, text)
                self.assertIn("another way than the submitted file", text)
                self.assertNotIn("can be submitted instead", text)
            if n == 2:
                register.withdraw(key, "retired", self.records, self.data)

    def test_duplicate_can_be_checked_again_after_withdrawal(self):
        self.source.routes.update({ROOT: (200, turtle(ROOT)), LEAF: (200, turtle(ROOT))})
        self.submit()
        key = self.approve()
        self.submit(2, LEAF)
        self.assertIsNone(self.approve(2, LEAF))
        original = self.data / "submissions/2.json"
        before = original.read_bytes()
        self.assertEqual(jobs.intake_plan(self.data, 2, LEAF)["skip"], 1)
        self.assertIn("Open the first submission", (self.site("duplicate") / "submissions/2/index.html").read_text())
        register.withdraw(key, "retired", self.records, self.data)
        site = self.site("withdrawn")
        page = (site / "submissions/2/index.html").read_text()
        self.assertNotIn("Open the first submission", page)
        self.assertNotIn("A curator can now review", page)
        self.assertIn(f"withdrew the listing for submission #1 ({key})", page)
        self.assertIsNone(load(site / "api/v1/submissions/2.json")["duplicate_of"])
        self.assertEqual(original.read_bytes(), before)
        self.assertEqual(jobs.intake_plan(self.data, 2, LEAF)["skip"], "cooldown")
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.submit(2, LEAF)
            self.assertIn("cannot list this ontology again", self.reply.read_text())
            self.assertIsNone(self.approve(2, LEAF))
            self.source.routes[LEAF] = 200, turtle(LEAF)
            self.submit(2, LEAF)
        self.assertIn("A curator can now review", self.reply.read_text())
        new_key = self.approve(2, LEAF)
        self.assertTrue(new_key)
        self.assertNotEqual(new_key, key)
        self.assertEqual(register.active(self.records, self.data)[key]["status"], "withdrawn")

    def test_a_web_page_at_the_identifier_is_visible_on_all_three_surfaces(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.source.routes[LEAF] = 200, b"<!doctype html><html><title>Leaf</title></html>"
        self.submit()
        reply = self.reply.read_text()
        self.assertIn("read the file at the submitted address", reply)
        self.assertIn("identifier returned a web page", reply)
        self.assertIn("publisher", reply)
        self.assertEqual(self.source.asked, [ROOT, LEAF])
        key = self.approve()
        self.assertTrue(key)
        initial = self.site("initial-web")
        for path in ("index.html", "submissions/1/index.html", f"ontologies/{key}/index.html"):
            page = (initial / path).read_text()
            self.assertIn("This is the listed reading. No later check is recorded", page)
            self.assertNotIn("matched the listed reading", page)
            self.assertIn("identifier returned a web page", page)
        self.source.asked.clear()
        self.submit(None)
        self.assertEqual(self.source.asked, [ROOT])
        site = self.site("web")
        for path in ("index.html", "submissions/1/index.html", f"ontologies/{key}/index.html"):
            page = (site / path).read_text()
            self.assertIn("read the file at the submitted address and any imports", page)
            self.assertIn("file at the submitted address matched the listed reading", page)
            self.assertIn("identifier returned a web page", page)
            self.assertNotIn("Nobody needs to act", page)
            if path != "index.html":
                self.assertIn("there was no second copy to compare", page)
                self.assertIn("not by itself an error in the ontology", page)
                self.assertIn("Optional for the publisher", page)
                self.assertIn("If the publisher wants", page)
                self.assertIn("reader recognized HTML", page)
                self.assertIn("server used the general file label application/octet-stream", page)
                self.assertNotIn("different bytes", page)
                self.assertNotIn("Earlier reading at the submitted address", page)
        api = load(site / "api/v1/submissions/1.json")
        self.assertEqual(api["alternate"]["stop"]["code"], "web-page")
        self.assertEqual(api["listed_address"], ROOT)
        self.assertEqual(api["latest"]["outcome"], "complete")

    def test_stop_at_the_iri_distinguishes_the_submitted_reading(self):
        self.source.routes[ROOT] = 200, turtle(LEAF, version=LEAF + "/first")
        self.source.routes[LEAF] = 200, turtle(LEAF, [ORIGIN + "/gone"], version=LEAF + "/next")

        def limited(folder, documents):
            report = simulated_reader(folder, documents)
            if documents[0]["asked"] == ROOT:
                report["documents"][0].update(unparsed=1, unparsed_examples=["urn:test:note"])
                report["code"] = "axiom-unparsed"
            return report

        for number, reader, finding in ((1, simulated_reader, "completely"), (2, limited, "with a limitation")):
            self.submit(number, reader=reader)
            page = (self.site(f"iri-{number}") / f"submissions/{number}/index.html").read_text()
            for text in (page, self.reply.read_text()):
                self.assertIn("read the submitted file " + finding, text)
                self.assertIn("file at the ontology IRI", text)
                self.assertIn("if a curator listed this submission", text)
                self.assertLess(text.index("read the submitted file"), text.index("HTTP 404"))
            self.assertIn("A curator can now review", self.reply.read_text())

        self.source.routes[ROOT] = 200, turtle(LEAF, [ORIGIN + "/absent"])
        self.submit(3)
        self.assertNotIn("read the submitted file", self.reply.read_text())
        self.assertNotIn("read the submitted file", (self.site("both") / "submissions/3/index.html").read_text())
        self.assertTrue(self.approve(3))

    def test_a_paused_import_cannot_hide_a_new_reading_at_the_iri(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit()
        self.source.routes[ROOT] = 200, turtle(LEAF, [ORIGIN + "/dependency"])
        self.source.routes[LEAF] = 200, turtle(LEAF, version=LEAF + "/new")
        fetch = self.source.fetch

        def paused(address, **kwargs):
            if not address.endswith("/dependency"):
                return fetch(address, **kwargs)
            now = reading.utc_now()
            return dict(asked=address, started=now, finished=now, hops=[], answered=None,
                        status=None, media_type=None, etag=None, last_modified=None,
                        bytes=None, sha256=None, outcome="stopped",
                        stop={"stage": "lookup", "code": "retry-later", "detail": {}})

        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"), \
                patch.object(self.source, "fetch", side_effect=paused):
            self.assertNotIn("refused", self.submit())
        current = catalog.submissions(self.data)[1]
        self.assertEqual(current["submitted"]["stop"]["code"], "retry-later")
        self.assertEqual(current["latest"], current["alternate"])
        self.assertEqual(current["latest"]["version_iri"], LEAF + "/new")
        self.assertTrue(self.approve())

    def test_a_failure_at_the_iri_does_not_switch_an_existing_choice(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit()
        before = catalog.submissions(self.data)[1]
        self.source.routes[ROOT] = 200, (turtle(LEAF, version=LEAF + "/second") +
                                       f'<{LEAF}> <http://purl.org/dc/terms/title> "Newly proposed title" .'.encode())
        response = self.source.routes[LEAF]
        self.source.routes[LEAF] = 503, b""
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.assertNotIn("refused", self.submit())
        saved = catalog.submissions(self.data)[1]
        self.assertEqual(saved["listed_address"], LEAF)
        for field in ("submitted", "alternate"):
            self.assertEqual(saved[field], before[field])
        self.assertEqual(saved["latest"]["documents"][0]["status"], 503)
        self.assertEqual(saved["retry_submitted"]["version_iri"], LEAF + "/second")
        self.assertEqual(saved["retry_submitted"]["title"], "Newly proposed title")
        self.assertIn("previously chosen ontology IRI", self.reply.read_text())
        self.assertIsNone(self.approve())
        site = self.site("retained")
        for path in ("api/v1/submissions/1.json", "submissions/1/index.html"):
            content = (site / path).read_text()
            self.assertIn(LEAF + "/second", content)
            self.assertNotIn("Newly proposed title", content)
        self.source.routes[LEAF] = response
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.submit()
        self.assertNotIn("retry_submitted", catalog.submissions(self.data)[1])
        self.assertTrue(self.approve())

    def test_second_failure_at_the_chosen_iri_offers_only_the_fresh_submitted_reading(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit()
        self.source.routes[LEAF] = 404, b""
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.submit()
            first = catalog.submissions(self.data)[1]
            self.assertEqual(first["listed_address"], LEAF)
            for text in (self.reply.read_text(), (self.site("first-stop") / "submissions/1/index.html").read_text()):
                self.assertIn("No file received at the ontology IRI", text)
                self.assertIn("If the next check also fails there", text)
            self.assertIsNone(self.approve())
            self.source.routes[ROOT] = 200, turtle(LEAF, version=LEAF + "/latest")
            self.source.routes[LEAF] = 200, b'{"message":"maintenance"}'
            self.submit()
        latest = catalog.submissions(self.data)[1]
        self.assertEqual(latest["previous_iri_stop_at"], first["latest"]["checked_at"])
        self.assertNotIn("retry_submitted", latest)
        self.assertEqual(latest["latest"], latest["submitted"])
        self.assertEqual(latest["listed_address"], ROOT)
        for text in (self.reply.read_text(), (self.site("second-stop") / "submissions/1/index.html").read_text()):
            self.assertIn("changed to the submitted address", text)
            self.assertIn("two checks at the ontology IRI gave no usable header", text)
            self.assertNotIn("two checks failed", text)
        key = self.approve()
        listed = register.active(self.records, self.data)[key]
        self.assertEqual(listed["listed_address"], ROOT)
        self.assertEqual(listed["listed"]["version_iri"], LEAF + "/latest")
        self.source.asked.clear()
        self.submit(None)
        self.assertEqual(self.source.asked, [ROOT])
        site = self.site("after-switch")
        for path in ("submissions/1", f"ontologies/{key}"):
            self.assertNotIn("candidate address for listing changed", (site / path / "index.html").read_text())

    def test_a_malformed_file_at_the_submitted_address_cannot_inherit_the_old_iri(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit()
        self.assertEqual(catalog.submissions(self.data)[1]["listed_address"], LEAF)
        self.source.routes[ROOT] = 200, b'{"message":"maintenance"}'
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.submit()
        changed = catalog.submissions(self.data)[1]
        self.assertIsNone(changed["alternate"])
        self.assertEqual(changed["listed_address"], ROOT)
        self.assertEqual(changed["latest"], changed["submitted"])
        self.assertEqual(changed["latest"]["outcome"], "refused")
        self.assertIn("A curator can now review", self.reply.read_text())
        self.assertNotIn(LEAF, (self.site("fresh") / "submissions/1/index.html").read_text())

    def test_web_page_preserves_the_pair_and_two_failures_explain_both_stops(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit()
        before = catalog.submissions(self.data)[1]
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.source.routes[ROOT] = 200, b"<html>Under maintenance</html>"
            self.submit()
            kept = catalog.submissions(self.data)[1]
            self.assertEqual(kept["submitted"], before["submitted"])
            self.assertEqual(kept["alternate"], before["alternate"])
            self.assertIsNone(self.approve())
            self.source.routes[ROOT] = 200, turtle(LEAF, [ORIGIN + "/gone"])
            self.source.routes[LEAF] = 200, b"Unavailable for maintenance"
            self.submit()
            failed = catalog.submissions(self.data)[1]
            self.assertEqual(failed["listed_address"], LEAF)
            self.assertEqual(failed["alternate"], before["alternate"])
            for text in (self.reply.read_text(), (self.site("retry-both") / "submissions/1/index.html").read_text()):
                self.assertIn("check also stopped", text)
                self.assertIn("HTTP 404", text)
                self.assertIn("No axioms read at the ontology IRI", text)
                self.assertNotIn("The catalog read the file at the submitted address", text)
            self.assertIsNone(self.approve())
            self.submit()
            self.assertTrue(self.approve())

    def test_empty_main_keeps_previous_pair_and_changed_iri_does_not_reuse_it(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit()
        before = catalog.submissions(self.data)[1]
        self.source.routes[ROOT] = 200, b""
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.submit()
            after = catalog.submissions(self.data)[1]
            self.assertEqual(after["latest"]["stop"]["code"], "empty-body")
            self.assertEqual(after["alternate"], before["alternate"])
            self.assertIsNone(self.approve())
            self.source.routes[ROOT] = 200, turtle(ORIGIN + "/new")
            self.submit()
        new = catalog.submissions(self.data)[1]
        self.assertEqual(new["listed_address"], ROOT)
        self.assertNotIn("retry_submitted", new)
        self.assertEqual(new["latest"]["ontology_iri"], ORIGIN + "/new")

    def test_first_check_and_new_form_instructions(self):
        self.source.routes[ROOT] = 200, b"<html><title>Directory</title></html>"
        self.submit()
        page = (self.site("first-form") / "submissions/1/index.html").read_text()
        self.assertIn("first check of this submission", page)
        self.assertNotIn("Intake · Not listed", page)
        for content in (page, self.reply.read_text()):
            self.assertIn("new form", content)
            self.assertIn("same address", content)
            self.assertIn("close and reopen", content)

    def test_skip_other_issue_and_cap_then_retry(self):
        self.submit(address=None)
        self.assertIn("nothing was checked", self.reply.read_text())
        self.assertIn("new form", self.reply.read_text())
        self.submit(address=ROOT + "\nExtra text")
        self.assertIn("nothing was checked", self.reply.read_text())
        self.assertNotIn("Extra text", self.reply.read_text())
        self.assertFalse(self.source.asked)
        self.assertEqual(catalog.submissions(self.data), {})
        self.submit(count=26)
        self.assertFalse(self.source.asked)
        self.assertIn("25 issues in the last 24 hours", self.reply.read_text())
        self.assertIsNone(catalog.submissions(self.data)[1]["address"])
        original = catalog.submissions(self.data)
        with patch.object(accept, "save", side_effect=AssertionError("repeated stop wrote a record")):
            self.submit(count=26)
        self.assertEqual(catalog.submissions(self.data), original)
        self.assertIn("25 issues in the last 24 hours", self.reply.read_text())
        self.submit()
        self.submit(2, ROOT + "#more")
        self.assertIn("#1", self.reply.read_text())
        self.assertEqual(self.source.asked, [ROOT, LEAF, ROOT, LEAF])
        self.assertEqual(len(catalog.submissions(self.data)), 2)

    def test_reopening_the_same_issue_preserves_the_last_reading_for_six_hours(self):
        self.submit()
        previous = catalog.submissions(self.data)[1]
        checked = datetime.fromisoformat(previous["latest"]["checked_at"])
        retry = checked + timedelta(hours=6)
        self.source.asked.clear()
        with patch("ontology_catalog.jobs.utc_now") as now:
            now.return_value = (retry - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            for _ in range(5):
                self.assertEqual(self.submit()["checked"], 0)
                self.assertIn(retry.strftime("%Y-%m-%dT%H:%M:%SZ"), self.reply.read_text())
            self.assertFalse(self.source.asked)
            self.assertEqual(catalog.submissions(self.data)[1], previous)
            now.return_value = retry.strftime("%Y-%m-%dT%H:%M:%SZ")
            self.assertEqual(self.submit()["checked"], 1)
            self.assertEqual(self.source.asked, [ROOT, LEAF])

    def test_submission_held_back_by_a_pause_waits_for_its_end_alone(self):
        self.source, moved = Patient(), ORIGIN + "/moved"
        self.source.routes.update({OTHER: (503, 600), moved: (302, OTHER)})
        self.submit(1, OTHER)
        answered = catalog.submissions(self.data)[1]["latest"]["documents"][0]["finished"]
        over = datetime.fromisoformat(answered) + timedelta(minutes=10)
        self.source.routes[OTHER] = 200, turtle(OTHER)
        self.source.asked.clear()
        # The second address leads to the waiting server, so its own server was asked. The third is on the waiting one.
        end = over.strftime("%Y-%m-%dT%H:%M:%SZ")
        for n, address, held in ((2, moved, False), (3, OTHER, True)):
            self.submit(n, address)
            row = catalog.submissions(self.data)[n]
            self.assertEqual(row["latest"]["stop"]["code"], "retry-later")
            self.assertEqual(jobs.held_back(row), held)
            self.assertEqual(jobs.next_check(row, self.data) == end, held)
        self.assertEqual(self.source.asked, [moved])
        for seconds, checked in ((-1, 0), (0, 1)):
            moment = (over + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
            with self.subTest(moment=moment), patch("ontology_catalog.jobs.utc_now", return_value=moment), \
                    patch("ontology_catalog.reading.Budget.waiting", lambda budget: set()):
                self.assertEqual(self.submit(3, OTHER)["checked"], checked)
                if not checked:
                    self.assertIn(end, self.reply.read_text())
                    self.assertIn("asked the catalog to wait", self.reply.read_text())
                    self.assertNotIn("six hours", self.reply.read_text())
                # A server was asked for each of the others, and it answered. Their six hours stay.
                for n, address in ((1, OTHER), (2, moved)):
                    self.assertEqual(self.submit(n, address)["checked"], 0)
                    self.assertIn("six hours", self.reply.read_text())

    def test_pause_at_the_ontology_iri_alone_keeps_the_six_hours(self):
        self.source = Patient()
        self.source.routes.update({ROOT: (200, turtle(OTHER)), OTHER: (200, turtle(OTHER))})
        self.submit()
        waiting = {"other.example.net": "2099-01-01T00:00:00Z"}
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"), \
                patch("ontology_catalog.waits.current", return_value=waiting):
            self.submit()
        row = catalog.submissions(self.data)[1]
        # The submitted address was asked and read. Only the separate request was held back.
        self.assertEqual(row["latest"]["stop"]["code"], "retry-later")
        self.assertEqual(row["retry_submitted"]["outcome"], "complete")
        checked = datetime.fromisoformat(row["latest"]["checked_at"])
        self.assertEqual(datetime.fromisoformat(jobs.next_check(row, self.data)), checked + timedelta(hours=6))

    def test_claim_of_a_pause_that_is_not_on_record_keeps_the_six_hours(self):
        """A file that took over the reading job could claim one, to be checked again and again."""
        self.source = Patient()
        for n, finished in ((1, None), (2, "2026-01-01T00:00:00Z")):
            with self.subTest(finished=finished):
                if finished:
                    # This one was over long before the claim.
                    waits.record(self.data, [{"documents": [{"status": 429, "answered": ROOT, "finished": finished,
                                                             "retry_after_seconds": 60}]}])
                with patch("ontology_catalog.waits.current", return_value={"example.org": "2099-01-01T00:00:00Z"}):
                    self.submit(n)
                row = catalog.submissions(self.data)[n]
                self.assertTrue(jobs.held_back(row))
                checked = datetime.fromisoformat(row["latest"]["checked_at"])
                self.assertEqual(datetime.fromisoformat(jobs.next_check(row, self.data)), checked + timedelta(hours=6))
                self.assertEqual(self.submit(n)["checked"], 0)

    def test_reading_job_that_was_taken_over_cannot_hold_back_a_listing(self):
        """The result fits every check of the writer, but its pauses are made up."""
        self.source, mine, hosts = Patient(), OTHER + "s", ("example.org", "third.example.net")
        self.submit(1, ROOT)
        self.approve()
        imports = [f"http://{host}/made-up" for host in hosts]
        self.source.routes[mine] = 200, turtle(mine, imports)
        with patch.object(Patient, "check_address", staticmethod(lambda address, submitted=True: None)):
            self.prepare(2, mine)
        path = self.out / "result-0.json"
        result = load(path)
        docs = result["submitted"]["documents"]
        for i, doc in enumerate(docs[1:], 1):
            doc.update(status=429, stage="status", retry_after_seconds=604800, answered=doc["asked"], media_type=None,
                       hops=[{"address": doc["asked"], "scheme": "http", "status": 429, "location": None}],
                       plain_http=True, sha256=None, bytes=None)
            doc.pop("detail", None)
            why = explain("too-many-requests", imported=True, status=429,
                          detail={"retry_after_seconds": 604800})
            doc["stop"] = at_document(why, doc, i)
        made_up = reading.reading(docs, stop=docs[1]["stop"], reader=HEADER)
        result["submitted"] = dict(made_up, checked_at=result["submitted"]["checked_at"])
        save(path, result)
        self.command(*self.accept)
        self.assertEqual(catalog.submissions(self.data)[2]["latest"]["stop"]["code"], "too-many-requests")
        self.assertEqual(waits.current(self.data, submissions=True), {})
        self.source.asked.clear()
        self.submit(None)
        self.assertEqual(self.source.asked, [ROOT, LEAF])

    def test_pause_told_by_a_submission_binds_no_listing(self):
        self.source = Patient()
        self.submit(1, ROOT)
        self.approve()
        waits.record(self.data, [{"documents": [{
            "status": 429, "answered": ROOT, "finished": utc_now(), "retry_after_seconds": 604800}]}], submitted=ROOT)
        self.assertEqual(jobs.check_plan(self.records, self.data)["wait"], {})
        self.assertEqual(list(jobs.intake_plan(self.data, 2, LEAF)["wait"]), ["example.org"])
        self.source.asked.clear()
        self.submit(2, LEAF)
        self.assertEqual(catalog.submissions(self.data)[2]["latest"]["stop"]["code"], "retry-later")
        self.submit(None)
        self.assertEqual(self.source.asked, [ROOT, LEAF])

    def test_own_iri_that_no_server_was_asked_for_did_not_fail(self):
        self.source = Patient()
        waits.record(self.data, [{"documents": [{
            "status": 429, "answered": OTHER, "finished": utc_now(), "retry_after_seconds": 600}]}])
        self.source.routes[ROOT] = 200, turtle(OTHER)
        self.submit(1, ROOT)
        row = catalog.submissions(self.data)[1]
        self.assertEqual(row["alternate"]["stop"]["code"], "retry-later")
        self.assertTrue(jobs.unasked(row["alternate"]))
        self.assertFalse(jobs.unasked(row["submitted"]))
        # The server of the submitted address was asked. Its six hours stay.
        self.assertFalse(jobs.held_back(dict(row, latest=row["alternate"])))
        # A connection that broke was a request, although no answer came.
        for docs in ([], [{"hops": [], "stop": {"code": "connect-failed"}}]):
            self.assertFalse(jobs.unasked({"documents": docs}))

    def test_pause_that_an_import_of_a_listing_met_binds_listings_and_submissions(self):
        self.source = Patient()
        self.source.routes.update({ROOT: (200, turtle(ROOT, [OTHER])), OTHER: (200, turtle(OTHER))})
        self.submit(1, ROOT)
        self.approve()
        self.source.routes[OTHER] = 429, 600
        self.submit(None)
        for submissions in (False, True):
            self.assertEqual(list(waits.current(self.data, submissions=submissions)), ["other.example.net"])

    def test_each_record_job_drops_the_pauses_that_ended_long_ago(self):
        self.source = Patient()
        for finished in ("2020-01-01T00:00:00Z", utc_now()):
            for submitted in (None, LEAF):
                answer = {"status": 429, "answered": LEAF, "finished": finished, "retry_after_seconds": 1}
                waits.record(self.data, [{"documents": [answer]}], submitted=submitted)
        self.assertEqual(len(list((self.data / "runs").rglob("*.json"))), 4)
        self.source.routes = {OTHER: (200, turtle(OTHER))}
        with patch("ontology_catalog.waits.current", return_value={}):
            self.submit(1, OTHER)
        self.assertEqual(len(list((self.data / "runs").rglob("*.json"))), 2)

    def test_pause_at_the_files_own_iri_counts_if_it_is_on_the_submitted_host(self):
        self.source = Patient()
        for n, iri, hosts in ((1, OTHER, []), (2, LEAF, ["example.org"])):
            with self.subTest(iri=iri):
                address = ORIGIN + f"/{n}"
                self.source.routes.update({address: (200, turtle(iri)), iri: (429, 600)})
                self.submit(n, address)
                row = catalog.submissions(self.data)[n]
                self.assertEqual(row["alternate"]["stop"]["code"], "too-many-requests")
                self.assertEqual(list(waits.current(self.data, submissions=True)), hosts)
                self.assertEqual(waits.current(self.data), {})

    def test_pause_named_with_503_holds_back_the_next_file_of_the_same_server(self):
        self.source, second = Patient(), OTHER + "2"
        self.source.routes.update({ROOT: (200, turtle(ROOT, [OTHER, second])), OTHER: (503, 600),
                                   second: (200, turtle(second))})
        self.submit()
        self.assertEqual(self.source.asked, [ROOT, OTHER])
        docs = catalog.submissions(self.data)[1]["latest"]["documents"]
        self.assertEqual([doc.get("stop", {}).get("code") for doc in docs], [None, "status-not-200", "retry-later"])
        self.assertEqual(docs[1]["retry_after_seconds"], 600)
        # It held back the next file of this run alone. The plan does not name the import's host.
        self.assertEqual(waits.current(self.data, submissions=True), {})
        self.source.routes[OTHER] = 503, None
        self.source.asked.clear()
        with patch("ontology_catalog.waits.current", return_value={}):
            self.submit(2)
        self.assertEqual(self.source.asked, [ROOT, OTHER, second])

    def test_new_pause_does_not_take_back_a_check_that_has_begun(self):
        self.source = Patient()
        self.source.routes[ROOT] = 429, 1
        self.submit()
        self.submit(2)
        late = {"status": 429, "answered": ROOT, "retry_after_seconds": 900}
        with patch("ontology_catalog.jobs.utc_now", return_value="2099-01-01T00:00:00Z"):
            self.source.routes[ROOT] = 200, turtle(ROOT)
            with patch("ontology_catalog.reading.Budget.waiting", lambda budget: set()):
                self.prepare(2)
            waits.record(self.data, [{"documents": [dict(late, finished="2098-12-31T23:59:59Z")]}])
            self.assertEqual(self.command(*self.accept)["checked"], 1)
        self.assertEqual(catalog.submissions(self.data)[2]["latest"]["outcome"], "complete")

    def test_import_held_back_by_a_pause_keeps_the_six_hours(self):
        self.source = Patient()
        self.source.routes[ROOT] = 200, turtle(ROOT, [OTHER])
        waits.record(self.data, [{"documents": [{
            "status": 429, "answered": OTHER, "finished": utc_now(), "retry_after_seconds": 60}]}])
        self.submit()
        latest = catalog.submissions(self.data)[1]["latest"]
        self.assertEqual(latest["stop"]["code"], "retry-later")
        later = (datetime.fromisoformat(latest["checked_at"]) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with patch("ontology_catalog.jobs.utc_now", return_value=later):
            self.assertEqual(self.submit()["checked"], 0)

    def test_listings_on_the_way_through_a_waiting_host_come_last(self):
        self.source = Patient()
        self.source.routes[ORIGIN + "/moved"] = 302, OTHER
        self.source.routes[OTHER] = 200, turtle(ORIGIN + "/moved")
        for n, address in enumerate((ORIGIN + "/moved", ROOT, LEAF), 1):
            self.submit(n, address)
            self.assertTrue(self.approve(n, address))

        def last(host):
            rows, waiting = register.active(self.records, self.data), {host: "2099-01-01T00:00:00Z"}
            # By the time of its last request alone, the first listing would come first.
            moved, = (row for row in rows.values() if row["number"] == 1)
            moved["history"] = [dict(event, checked_at="2000-01-01T00:00:00Z") for event in moved["history"]]
            with patch("ontology_catalog.waits.current", return_value=waiting), \
                    patch("ontology_catalog.jobs.active", return_value=rows):
                plan = jobs.check_plan(self.records, self.data)
            self.assertEqual(plan["wait"], waiting)
            return rows[plan["items"][-1]["ref"]]["number"]

        self.assertNotEqual(last("unrelated.example.net"), 1)
        self.assertEqual(last("other.example.net"), 1)
        # Its address now leads to a third server. The last successful reading still shows the second.
        self.source.routes[ORIGIN + "/moved"] = 302, "http://third.example.net/file"
        with patch.object(Patient, "check_address", staticmethod(lambda address, submitted=True: None)):
            self.submit(None)
        self.assertEqual(last("other.example.net"), 1)
        self.assertEqual(last("third.example.net"), 1)

    def test_cooldown_expires_while_the_reply_is_pending(self):
        self.submit()
        previous = catalog.submissions(self.data)[1]
        self.source.asked.clear()
        self.prepare()
        checked = datetime.fromisoformat(previous["latest"]["checked_at"])
        boundary = (checked + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with patch("ontology_catalog.jobs.utc_now", return_value=boundary):
            self.assertEqual(self.command(*self.accept)["checked"], 0)
        self.assertIn("reopen this issue now", self.reply.read_text())
        self.assertFalse(self.source.asked)
        self.assertEqual(catalog.submissions(self.data)[1], previous)

    def test_reply_that_is_missing_or_cannot_be_accepted_also_starts_the_wait(self):
        self.prepare()
        save(self.out / "result-0.json", {"ref": 1})
        self.command(*self.accept)
        self.prepare(2, LEAF)
        (self.out / "result-0.json").unlink()
        report = self.command(*self.accept)
        self.assertEqual(report, {"checked": 1, "not_checked": 0, "missing": 1})
        self.source.asked.clear()
        for n, address in ((1, ROOT), (2, LEAF)):
            with self.subTest(n=n):
                latest = catalog.submissions(self.data)[n]["latest"]
                self.assertEqual(latest["stop"]["code"], "catalog-error")
                self.assertEqual(self.submit(n, address)["checked"], 0)
                self.assertIn("six hours", self.reply.read_text())
        self.assertFalse(self.source.asked)

    def test_run_started_by_hand_repeats_a_check_at_once(self):
        self.source.routes[ROOT] = 404, b""
        self.submit()
        self.source.routes[ROOT] = 200, turtle(ROOT)
        self.assertEqual(self.submit()["checked"], 0)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.assertEqual(self.submit()["checked"], 1)
        self.assertEqual(catalog.submissions(self.data)[1]["latest"]["outcome"], "complete")

    def test_many_waiting_hosts_do_not_stop_the_runs(self):
        from ontology_catalog.evidence import MAX_RESULT
        name = ".".join(["x" * 60] * 4)
        waiting = {f"{name}.h{i}.example.org": "2099-01-01T00:00:00Z" for i in range(4200)}
        with patch("ontology_catalog.waits.current", return_value=waiting):
            self.assertEqual(self.submit()["checked"], 1)
            self.assertGreater((self.folder / "1/job.json").stat().st_size, MAX_RESULT)
            self.assertTrue(self.approve())
            self.assertEqual(self.submit(None)["checked"], 1)

    def test_unlisted_failures_also_wait_but_another_issue_can_be_checked(self):
        self.source.routes[ROOT] = 404, b""
        self.submit()
        self.assertEqual(self.submit()["checked"], 0)
        self.assertIn("six hours", self.reply.read_text())
        self.assertEqual(self.submit(2, LEAF)["checked"], 1)
        self.assertEqual(self.source.asked, [ROOT, LEAF])

    def test_over_limit_reopening_keeps_the_address_and_eligible_reading(self):
        self.submit()
        previous = catalog.submissions(self.data)[1]
        self.source.asked.clear()
        checked = datetime.fromisoformat(previous["latest"]["checked_at"])
        later = (checked + timedelta(hours=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for stamp in (previous["latest"]["checked_at"], later):
            with self.subTest(stamp=stamp), patch("ontology_catalog.jobs.utc_now", return_value=stamp):
                self.assertEqual(self.submit(count=26)["checked"], 0)
                self.assertIn("25 issues", self.reply.read_text())
                self.assertEqual(catalog.submissions(self.data)[1], previous)
        self.assertFalse(self.source.asked)
        self.assertTrue(self.approve())

    def test_unread_submission_never_claims_a_new_reference(self):
        self.source.routes[ROOT] = 404, b""
        self.submit()
        self.source.routes[ROOT] = 200, turtle(ROOT)
        self.submit(2)
        self.assertNotIn("#1", self.reply.read_text())
        self.assertIn("#2", self.reply.read_text())
        self.assertEqual(self.source.asked, [ROOT, ROOT])
        self.assertTrue(self.approve(2))
        self.submit(3)
        self.assertIn("#2", self.reply.read_text())
        self.assertEqual(self.source.asked, [ROOT, ROOT])

    def test_rejects_misdirected_or_changed_evidence(self):
        self.prepare()
        result = self.out / "result-0.json"
        other = self.out / "new.json"
        other.write_text("{}")
        with self.assertRaises(ValueError):
            self.command(*self.accept)
        other.unlink()
        original = result.read_bytes()
        path = self.data / "submissions/1.json"
        for key, value in (("ref", 8), ("alternate", {}), ("extra", True)):
            with self.subTest(key=key):
                save(result, {**json.loads(original), key: value})
                report = self.command(*self.accept)
                self.assertRegex(report["faults"].pop("1"), LINES)
                self.assertEqual(report.pop("faults"), {})
                self.assertEqual(report, dict(checked=1, not_checked=0, refused=1, results_excluded_from_waits=1))
                self.assertEqual(load(path)["latest"]["stop"]["code"], "catalog-error")
                self.assertFalse(load(path)["latest"]["documents"])
                path.unlink()
        result.write_bytes(original)
        self.assertEqual(catalog.submissions(self.data), {})
        self.command(*self.accept)
        saved = catalog.submissions(self.data)
        self.assertEqual(self.command(*self.accept)["skipped"], {"1": "submission-changed"})
        self.assertEqual(catalog.submissions(self.data), saved)

    def test_failed_retry_keeps_both_readings_but_starts_a_new_wait(self):
        self.source.routes[ROOT] = 200, turtle(LEAF, version=LEAF + "/first")
        self.source.routes[LEAF] = 200, turtle(LEAF, version=LEAF + "/current")
        self.submit()
        before = catalog.submissions(self.data)[1]
        self.assertEqual(before["listed_address"], LEAF)
        self.assertEqual(before["alternate"]["outcome"], "complete")
        later = datetime.fromisoformat(before["latest"]["checked_at"]) + timedelta(hours=7)
        stamp = later.strftime("%Y-%m-%dT%H:%M:%SZ")
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.prepare()
            save(self.out / "result-0.json", {"untrusted": "must not escape"})
            with patch.object(reading, "utc_now", return_value=stamp):
                report = self.command(*self.accept)
        self.assertRegex(report["faults"].pop("1"), LINES)
        self.assertEqual(report.pop("faults"), {})
        self.assertEqual(report, dict(checked=1, not_checked=0, refused=1, results_excluded_from_waits=1))
        after = catalog.submissions(self.data)[1]
        self.assertEqual(after["latest"]["stop"]["code"], "catalog-error")
        self.assertEqual(after["latest"]["checked_at"], stamp)
        self.assertEqual(after, dict(before, latest=after["latest"], recorded_at=after["recorded_at"]))
        self.assertNotIn("must not escape", self.reply.read_text())
        self.assertIsNone(self.approve())
        self.source.asked.clear()
        with patch.object(jobs, "utc_now", return_value=stamp):
            self.assertEqual(self.submit()["checked"], 0)
        self.assertFalse(self.source.asked)
        retry = later + timedelta(hours=6)
        self.assertIn(retry.strftime("%Y-%m-%dT%H:%M:%SZ"), self.reply.read_text())

    def test_edited_form_binds_a_fault_to_the_writers_address_only(self):
        self.prepare()
        self.body.write_text("### Address\n\n" + LEAF)
        with patch("ontology_catalog.accept._result", side_effect=AssertionError("read an unrelated result")):
            report = self.command(*self.accept)
        self.assertEqual(report, dict(checked=1, not_checked=0, refused=1, results_excluded_from_waits=1))
        row = catalog.submissions(self.data)[1]
        self.assertEqual(row["address"], LEAF)
        self.assertEqual(row["latest"]["outcome"], "error")
        self.assertNotIn(ROOT, json.dumps(row))
        self.assertEqual(self.submit(address=LEAF)["checked"], 0)

    def test_changed_form_cannot_replace_a_skipped_or_newer_submission(self):
        self.submit()
        saved = catalog.submissions(self.data)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.prepare()
            self.body.write_text("### Address\n\n" + LEAF)
            self.assertEqual(self.command(*self.accept)["skipped"], {"1": "submission-changed"})
            self.assertEqual(catalog.submissions(self.data), saved)
            self.prepare()
            stale = self.accept
            self.source.routes[ROOT] = 200, turtle(ROOT, version=ROOT + "/changed")
            self.submit()
            newer = catalog.submissions(self.data)
            self.assertNotEqual(newer, saved)
            stale[stale.index("--open-by-account") + 1] = 26
            self.assertEqual(self.command(*stale)["skipped"], {"1": "submission-changed"})
            self.assertEqual(catalog.submissions(self.data), newer)

    def test_count_change_starts_a_wait_without_accepting_the_other_plan(self):
        self.prepare(count=26)
        self.accept[self.accept.index("--open-by-account") + 1] = 25
        self.assertEqual(self.command(*self.accept)["refused"], 1)
        row = catalog.submissions(self.data)[1]
        self.assertEqual(row["address"], ROOT)
        self.assertEqual(row["latest"]["stop"]["code"], "catalog-error")
        self.assertEqual(self.submit()["checked"], 0)
        self.assertFalse(self.source.asked)

    def test_no_check_before_count_or_address_changed_keeps_the_old_reading(self):
        self.submit()
        old = catalog.submissions(self.data)
        self.source.asked.clear()
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            for address, count in ((LEAF, 1), (ROOT, 26)):
                with self.subTest(address=address, count=count):
                    self.prepare(address=address, count=count)
                    self.assertFalse(load(self.out / "summary.json")["binding"]["requested"])
                    self.body.write_text("### Address\n\n" + ROOT)
                    self.accept[self.accept.index("--open-by-account") + 1] = 25
                    self.assertEqual(self.command(*self.accept), {"checked": 0, "not_checked": 0})
                    self.assertEqual(catalog.submissions(self.data), old)
                    self.assertIn("reopen this issue now", self.reply.read_text())
        self.assertFalse(self.source.asked)
        self.assertTrue(self.approve())

    def test_writers_own_stop_survives_a_change_of_form_or_allowance(self):
        for n, (address, count, code) in enumerate((
            (ROOT + "?private", 1, "address-query"),
            ("https://files.example:8443/private", 1, "address-not-accepted"),
            (ROOT, 26, "open-limit"),
        ), 1):
            with self.subTest(code=code):
                self.prepare(n)
                self.body.write_text("### Address\n\n" + address)
                self.accept[self.accept.index("--open-by-account") + 1] = count
                with patch("ontology_catalog.accept._result", side_effect=AssertionError("unrelated result")):
                    report = self.command(*self.accept)
                self.assertEqual(report["results_excluded_from_waits"], 1)
                row = catalog.submissions(self.data)[n]
                self.assertIsNone(row["address"])
                self.assertEqual(row["latest"]["stop"]["code"], code)
                if code == "address-not-accepted":
                    self.assertEqual(row["latest"]["address_rule"], "port")
                self.assertNotIn("private", json.dumps(row))
                self.assertNotIn("private", self.reply.read_text())

    def test_older_binding_or_start_cannot_erase_the_wait_on_an_issue(self):
        for n, field in enumerate(("before", "started"), 1):
            with self.subTest(field=field), patch.dict(os.environ, GITHUB_EVENT_NAME="issues"):
                self.prepare(n)
                path = self.out / "summary.json"
                summary = load(path)
                if field == "before":
                    summary["binding"]["before"] = "0" * 64
                else:
                    start = datetime.fromisoformat(summary["started"]) - timedelta(hours=1, seconds=1)
                    summary["started"] = start.strftime("%Y-%m-%dT%H:%M:%SZ")
                save(path, summary)
                with patch("ontology_catalog.accept._result", side_effect=AssertionError("stale result")):
                    report = self.command(*self.accept)
                self.assertEqual(report["refused"], 1)
                row = catalog.submissions(self.data)[n]
                self.assertEqual(row["latest"]["stop"]["code"], "catalog-error")
                self.assertEqual(self.submit(n)["checked"], 0)

    def test_changed_binding_on_manual_retry_keeps_the_newer_success(self):
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.prepare()
            older = self.accept
            self.submit()
            saved = catalog.submissions(self.data)
            report = self.command(*older)
            self.assertEqual(report["skipped"], {"1": "submission-changed"})
            self.assertEqual(report["results_excluded_from_waits"], 1)
            self.assertEqual(catalog.submissions(self.data), saved)

    def test_late_intake_or_replayed_record_job_keeps_the_good_reading(self):
        with patch.dict(os.environ, GITHUB_EVENT_NAME="issues"):
            self.submit()
            replay = self.accept
            saved = catalog.submissions(self.data)
            checked = datetime.fromisoformat(saved[1]["latest"]["checked_at"])
            start = checked + timedelta(days=1)
            stamp = start.strftime("%Y-%m-%dT%H:%M:%SZ")
            with patch.object(jobs, "utc_now", return_value=stamp), \
                    patch.object(process, "utc_now", return_value=stamp), \
                    patch.object(reading, "utc_now", return_value=stamp), \
                    patch("tests.practice.utc_now", return_value=stamp):
                self.prepare()
            later = (start + timedelta(minutes=60, seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            for command in (self.accept, replay):
                with self.subTest(command=command), patch.object(jobs, "utc_now", return_value=later), \
                        patch("ontology_catalog.accept.utc_now", return_value=later), \
                        patch("ontology_catalog.accept._result", side_effect=AssertionError("stale result")):
                    report = self.command(*command)
                    self.assertEqual(report, dict(checked=0, not_checked=1, skipped={"1": "result-too-old"},
                                                  results_excluded_from_waits=1))
                    self.assertEqual(catalog.submissions(self.data), saved)
                    self.assertIn("request a new check", command[-1].read_text())
            self.assertTrue(self.approve())

    def test_late_daily_batch_fails_with_a_fresh_start_instruction_and_no_writes(self):
        self.submit()
        self.approve()
        self.submit(None)
        self.prepare(None)
        start = datetime.fromisoformat(load(self.out / "summary.json")["started"])
        limit = start + timedelta(minutes=190)
        late = (limit + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        previous = register.active(self.records, self.data)
        note = (self.data / "runs/latest.json").read_bytes()
        for _ in range(2):
            out = StringIO()
            with patch("ontology_catalog.accept.utc_now", return_value=late), redirect_stdout(out):
                self.assertEqual(main(list(map(str, self.accept))), 1)
            self.assertEqual(json.loads(out.getvalue()), {
                "error": "check-batch-too-old", "action": "Start a new Check run."})
            self.assertEqual(register.active(self.records, self.data), previous)
            self.assertEqual((self.data / "runs/latest.json").read_bytes(), note)
        with patch("ontology_catalog.accept.utc_now", return_value=limit.strftime("%Y-%m-%dT%H:%M:%SZ")):
            self.assertEqual(self.command(*self.accept)["checked"], 1)

    def test_writer_uses_its_issue_event_to_reject_backdating_on_a_saved_submission(self):
        for n, claimed in enumerate((True, False), 1):
            with self.subTest(requested=claimed):
                self.submit(n)
                checked = datetime.fromisoformat(catalog.submissions(self.data)[n]["latest"]["checked_at"])
                stamp = (checked + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
                event = self.folder / "event.json"
                save(event, {"issue": {"number": n, "updated_at": stamp}})
                with patch.dict(os.environ, GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="issues",
                                GITHUB_RUN_ID="104", GITHUB_EVENT_PATH=str(event)), \
                        patch.object(jobs, "utc_now", return_value=stamp), \
                        patch.object(reading, "utc_now", return_value=stamp), \
                        patch("ontology_catalog.accept.utc_now", return_value=stamp):
                    self.prepare(n)
                    path = self.out / "summary.json"
                    summary = load(path)
                    self.assertTrue(summary["binding"]["requested"])
                    summary["binding"]["requested"] = claimed
                    before = checked + timedelta(hours=6, seconds=-3601 if claimed else -1)
                    summary["started"] = before.strftime("%Y-%m-%dT%H:%M:%SZ")
                    save(path, summary)
                    if not claimed:
                        (self.out / "result-0.json").unlink()
                    with patch("ontology_catalog.accept._result", side_effect=AssertionError("backdated")):
                        self.assertEqual(self.command(*self.accept)["checked"], 1)
                    row = catalog.submissions(self.data)[n]
                    self.assertEqual(row["latest"]["stop"]["code"], "catalog-error")
                    self.assertEqual(row["latest"]["checked_at"], stamp)
                    self.assertEqual(jobs.retry_at(row, self.data),
                                     (checked + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ"))

    def test_event_in_a_pause_and_fetch_after_it_do_not_displace_the_saved_reading(self):
        self.submit()
        saved = catalog.submissions(self.data)[1]
        checked = datetime.fromisoformat(saved["latest"]["checked_at"])
        planned = checked + timedelta(hours=6, seconds=-1)
        stamp = planned.strftime("%Y-%m-%dT%H:%M:%SZ")
        fetched = (planned + timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        now = (planned + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        event = self.folder / "writer-event"
        event.write_text(json.dumps({"issue": {"number": 1, "updated_at": stamp}}, indent=2))
        with patch.dict(os.environ, GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="issues",
                        GITHUB_RUN_ID="104", GITHUB_EVENT_PATH=str(event)):
            with patch.object(jobs, "utc_now", return_value=stamp), \
                    patch.object(process, "utc_now", return_value=fetched):
                self.prepare()
            self.assertFalse(load(self.out / "summary.json")["binding"]["requested"])
            with patch.object(jobs, "utc_now", return_value=now), \
                    patch("ontology_catalog.accept.utc_now", return_value=now):
                report = self.command(*self.accept)
            self.assertEqual(report["checked"], 0)
            self.assertEqual(catalog.submissions(self.data)[1], saved)
            self.assertIn("reopen this issue now", self.reply.read_text())

    def test_issue_skip_must_match_a_recent_pause_at_the_start(self):
        with patch.dict(os.environ, GITHUB_EVENT_NAME="issues"):
            for n, offset, age, allowed in ((1, -1, 60, True), (2, 0, 1, False), (3, -1, 3601, True)):
                with self.subTest(offset=offset, age=age):
                    self.submit(n)
                    saved = catalog.submissions(self.data)[n]
                    checked = datetime.fromisoformat(saved["latest"]["checked_at"])
                    start = checked + timedelta(hours=6, seconds=offset)
                    stamp = start.strftime("%Y-%m-%dT%H:%M:%SZ")
                    with patch.object(jobs, "utc_now", return_value=stamp), \
                            patch.object(process, "utc_now", return_value=stamp):
                        self.prepare(n)
                    if offset == 0:
                        path = self.out / "summary.json"
                        summary = load(path)
                        self.assertTrue(summary["binding"]["requested"])
                        summary["binding"]["requested"] = False
                        save(path, summary)
                        (self.out / "result-0.json").unlink()
                    now = (start + timedelta(seconds=age)).strftime("%Y-%m-%dT%H:%M:%SZ")
                    with patch.object(jobs, "utc_now", return_value=now), \
                            patch.object(reading, "utc_now", return_value=now), \
                            patch("ontology_catalog.accept.utc_now", return_value=now):
                        report = self.command(*self.accept)
                        row = catalog.submissions(self.data)[n]
                        if allowed:
                            self.assertEqual(report, {"checked": 0, "not_checked": 0})
                            self.assertEqual(row, saved)
                            self.assertIn("reopen this issue now", self.reply.read_text())
                        else:
                            self.assertEqual(report, {"checked": 1, "not_checked": 0, "missing": 1})
                            self.assertEqual(row["latest"]["stop"]["code"], "catalog-error")
                            self.assertEqual(row["latest"]["checked_at"], now)
                            self.assertEqual(self.submit(n)["checked"], 0)

    def test_skip_during_a_server_pause_must_match_the_end_of_that_pause(self):
        """A pause shorter or longer than six hours can end between the two jobs."""
        self.source = Patient()
        anywhere = staticmethod(lambda address, submitted=True: None)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="issues"), patch.object(Patient, "check_address", anywhere):
            for n, (hours, offset) in enumerate(((1, -1), (20, -1), (1, 0), (20, 0)), 1):
                with self.subTest(hours=hours, offset=offset):
                    address, finished = f"http://h{n}.example.net/file", utc_now()
                    waits.record(self.data, [{"documents": [{"status": 429, "answered": address, "finished": finished,
                                                             "retry_after_seconds": hours * 3600}]}])
                    self.submit(n, address)
                    saved = catalog.submissions(self.data)[n]
                    self.assertEqual(saved["latest"]["stop"]["code"], "retry-later")
                    start = datetime.fromisoformat(finished) + timedelta(hours=hours, seconds=offset)
                    stamp = start.strftime("%Y-%m-%dT%H:%M:%SZ")
                    now = (start + timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
                    with patch.object(jobs, "utc_now", return_value=stamp), \
                            patch.object(process, "utc_now", return_value=stamp):
                        self.prepare(n, address)
                    summary = load(self.out / "summary.json")
                    self.assertEqual(summary["binding"]["requested"], offset == 0)
                    if offset == 0:
                        # The pause was over. The reader only claims that it was not.
                        summary["binding"]["requested"] = False
                        save(self.out / "summary.json", summary)
                        (self.out / "result-0.json").unlink()
                    with patch.object(jobs, "utc_now", return_value=now), \
                            patch.object(reading, "utc_now", return_value=now), \
                            patch("ontology_catalog.accept.utc_now", return_value=now):
                        report = self.command(*self.accept)
                    row = catalog.submissions(self.data)[n]
                    if offset:
                        self.assertEqual(report, {"checked": 0, "not_checked": 0})
                        self.assertEqual(row, saved)
                        self.assertIn("reopen this issue now", self.reply.read_text())
                    else:
                        self.assertEqual(report, {"checked": 1, "not_checked": 0, "missing": 1})
                        self.assertEqual(row["latest"]["stop"]["code"], "catalog-error")

    def test_skip_cannot_have_begun_before_the_saved_check(self):
        self.source = Patient()
        waits.record(self.data, [{"documents": [{
            "status": 429, "answered": ROOT, "finished": utc_now(), "retry_after_seconds": 600}]}])
        with patch.dict(os.environ, GITHUB_EVENT_NAME="issues"):
            self.submit()
            checked = datetime.fromisoformat(catalog.submissions(self.data)[1]["latest"]["checked_at"])
            self.prepare()
            summary = load(self.out / "summary.json")
            self.assertFalse(summary["binding"]["requested"])
            summary["started"] = (checked - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            save(self.out / "summary.json", summary)
            now = (checked + timedelta(minutes=11)).strftime("%Y-%m-%dT%H:%M:%SZ")
            with patch.object(jobs, "utc_now", return_value=now), patch.object(reading, "utc_now", return_value=now), \
                    patch("ontology_catalog.accept.utc_now", return_value=now):
                self.assertEqual(self.command(*self.accept), {"checked": 1, "not_checked": 0, "missing": 1})
        self.assertEqual(catalog.submissions(self.data)[1]["latest"]["stop"]["code"], "catalog-error")

    def test_wait_in_a_discarded_result_only_counts_in_the_log(self):
        from ontology_catalog import waits

        self.source.routes[ROOT] = 429, b""
        fetch = self.source.fetch

        def rate_limited(address, **kwargs):
            response = fetch(address, **kwargs)
            response["stop"].update(code="too-many-requests", detail={"retry_after_seconds": 3600})
            return response

        with patch.object(self.source, "fetch", side_effect=rate_limited):
            self.prepare()
            self.body.write_text("### Address\n\n" + LEAF)
            self.assertEqual(self.command(*self.accept)["results_excluded_from_waits"], 1)
            self.assertFalse(waits.current(self.data, submissions=True))
            self.assertNotIn("results_excluded_from_waits", self.submit(2))
            self.assertIn("example.org", waits.current(self.data, submissions=True))

    def test_reopening_after_a_success_keeps_the_entered_address_in_context(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit()
        before = catalog.submissions(self.data)[1]
        self.assertEqual(before["listed_address"], LEAF)
        later = datetime.fromisoformat(before["latest"]["checked_at"]) + timedelta(hours=7)
        stamp = later.strftime("%Y-%m-%dT%H:%M:%SZ")
        self.source.routes[ROOT] = 404, b""
        with patch.object(jobs, "utc_now", return_value=stamp), \
                patch.object(reading, "utc_now", return_value=stamp), \
                patch.object(process, "utc_now", return_value=stamp), \
                patch("tests.practice.utc_now", return_value=stamp), \
                patch("ontology_catalog.accept.utc_now", return_value=stamp):
            self.assertNotIn("refused", self.submit())
        after = catalog.submissions(self.data)[1]
        self.assertEqual(after, dict(before, latest=after["latest"], recorded_at=stamp))
        self.assertEqual(after["latest"]["documents"][0]["asked"], ROOT)
        page = (self.site("retry") / "submissions/1/index.html").read_text()
        for message in (page, self.reply.read_text()):
            self.assertIn("404", message)
            self.assertIn("This address returned a file", message)
            self.assertNotIn("submitter", message)
            self.assertNotIn("Check whether the ontology IRI", message)
        self.assertIsNone(self.approve())

    def test_pause_keeps_both_readings_but_prevents_approval(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.submit()
        before = catalog.submissions(self.data)[1]
        self.assertIsNotNone(before["alternate"])
        waits.record(self.data, [{"documents": [{
            "status": 429, "answered": ROOT, "finished": utc_now(), "retry_after_seconds": 600}]}])

        def paused(address, **kwargs):
            now = reading.utc_now()
            return dict(asked=address, started=now, finished=now, hops=[], answered=None,
                        status=None, media_type=None, etag=None, last_modified=None,
                        bytes=None, sha256=None, outcome="stopped",
                        stop={"stage": "lookup", "code": "retry-later", "detail": {}})

        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"), \
                patch.object(self.source, "fetch", side_effect=paused):
            self.assertNotIn("refused", self.submit())
        after = catalog.submissions(self.data)[1]
        self.assertEqual(after["latest"]["stop"]["code"], "retry-later")
        # Each save writes its own time of recording, and the two saves can fall in different seconds.
        self.assertEqual(after, dict(before, latest=after["latest"], recorded_at=after["recorded_at"]))
        self.assertIsNone(self.approve())
        self.assertEqual(self.submit()["checked"], 0)

    def test_valid_reader_fault_and_file_stop_are_not_writer_refusals(self):
        self.source.routes[ROOT] = 404, b""
        self.assertNotIn("refused", self.submit())
        self.assertEqual(catalog.submissions(self.data)[1]["latest"]["outcome"], "refused")
        with patch.object(process, "_readings", side_effect=ValueError("local fault")):
            self.assertNotIn("refused", self.submit(2, LEAF))
        self.assertEqual(catalog.submissions(self.data)[2]["latest"]["outcome"], "error")

    def test_reader_time_limit_is_named(self):
        def timeout(*args):
            raise subprocess.TimeoutExpired("reader", 90)
        self.submit(reader=timeout)
        self.assertEqual(catalog.submissions(self.data)[1]["latest"]["stop"]["code"], "axiom-time")
        self.assertTrue(self.approve())

    def test_writer_records_its_own_time_beside_the_time_of_the_check(self):
        def record():
            checked = load(self.out / "result-0.json")["submitted"]["checked_at"]
            later = (datetime.fromisoformat(checked) + timedelta(minutes=9)).strftime("%Y-%m-%dT%H:%M:%SZ")
            with patch.object(accept, "utc_now", return_value=later):
                self.command(*self.accept)
            return checked, later

        self.prepare()
        checked, recorded = record()
        shown = json.loads((self.site("intake") / "api/v1/submissions/1.json").read_bytes())
        self.assertEqual((shown["latest"]["checked_at"], shown["recorded_at"]), (checked, recorded))
        key = self.approve()
        self.prepare(None)
        following = record()
        shown = json.loads((self.site("check") / f"api/v1/ontologies/{key}.json").read_bytes())
        times = [(event["checked_at"], event["recorded_at"]) for event in shown["history"]]
        self.assertEqual(times, [(checked, recorded), following])

    def test_missing_record_repaired_with_same_key(self):
        self.submit()
        key = self.approve()
        reference = self.records / "ontologies" / f"{key}.json"
        original = reference.read_bytes()
        reference.unlink()
        with self.assertRaises(ValueError):
            self.site("stopped")
        self.assertEqual(self.approve(), key)
        self.assertEqual(reference.read_bytes(), original)

    def test_label_retry_keeps_earlier_decision(self):
        self.submit()
        with patch.dict(os.environ, GITHUB_RUN_ID="873", GITHUB_RUN_ATTEMPT="1"):
            key = self.approve()
        self.source.routes[ROOT] = 200, turtle(ROOT, version=ROOT + "/v2")
        self.submit(None)
        with patch.dict(os.environ, GITHUB_RUN_ID="873", GITHUB_RUN_ATTEMPT="2"):
            self.assertEqual(self.approve(), key)
        self.assertEqual(register.active(self.records, self.data)[key]["change"], "root")
        with patch.dict(os.environ, GITHUB_RUN_ID="874", GITHUB_RUN_ATTEMPT="1"):
            self.assertEqual(self.approve(), key)
        self.assertEqual(register.active(self.records, self.data)[key]["change"], "unchanged")

    def test_altered_curated_record_cannot_be_repaired_as_a_retry(self):
        self.submit()
        key = self.approve()
        path = self.records / "ontologies" / f"{key}.json"
        save(path, dict(load(path), name="A substituted name"))
        with self.assertRaises(ValueError):
            self.approve()

    def test_attempt_can_change_but_not_the_run(self):
        with patch.dict(os.environ, GITHUB_RUN_ID="899", GITHUB_RUN_ATTEMPT="1"):
            self.prepare(count=26)
            os.environ["GITHUB_RUN_ATTEMPT"] = "2"
            with patch.dict(os.environ, GITHUB_RUN_ID="900"), self.assertRaises(ValueError):
                self.command(*self.accept)
            self.assertEqual(self.command(*self.accept)["checked"], 1)
            self.assertIsNone(catalog.submissions(self.data)[1]["address"])

    def test_unrelated_listings_and_shared_waits_do_not_invalidate_a_check(self):
        self.submit()
        first = self.approve()
        self.prepare(None)
        batch = self.accept
        self.submit(2, LEAF)
        added = self.approve(2, LEAF)
        waits.record(self.data, [{"documents": [{"status": 429, "answered": "https://other.example.org/x",
                                                 "finished": utc_now(), "retry_after_seconds": 600}]}])
        self.assertEqual(self.command(*batch), {"checked": 1, "not_checked": 1, "catalog_errors": 0})
        rows = register.active(self.records, self.data)
        self.assertEqual([len(rows[k]["history"]) for k in (first, added)], [2, 1])
        self.assertEqual(load(self.data / "runs/latest.json")["not_checked"], [added])

    def test_parallel_wait_and_schedule_do_not_invalidate_an_intake(self):
        self.submit()
        self.approve()
        self.prepare(2, LEAF)
        submission = self.accept
        self.submit(None)
        waits.record(self.data, [{"documents": [{"status": 429, "answered": "https://other.example.org/x",
                                                 "finished": utc_now(), "retry_after_seconds": 600}]}])
        self.assertEqual(self.command(*submission)["checked"], 1)
        self.assertEqual(catalog.submissions(self.data)[2]["address"], LEAF)

    def test_new_curated_reading_supersedes_only_its_own_pending_check(self):
        self.submit()
        changed = self.approve()
        self.submit(2, LEAF)
        other = self.approve(2, LEAF)
        self.prepare(None)
        batch = self.accept
        self.source.routes[ROOT] = 200, turtle(ROOT, version=ROOT + "/v2")
        self.submit(None, only=changed)
        self.assertEqual(self.approve(), changed)
        result = self.command(*batch)
        self.assertEqual(result["skipped"], {changed: "listing-changed"})
        self.assertEqual(result["results_excluded_from_waits"], 1)
        self.assertEqual(result["checked"], 1)
        rows = register.active(self.records, self.data)
        self.assertEqual(rows[changed]["latest"]["version_iri"], ROOT + "/v2")
        self.assertEqual([len(rows[k]["history"]) for k in (changed, other)], [2, 2])

    def test_same_check_cannot_be_applied_a_second_time(self):
        self.submit()
        key = self.approve()
        self.submit(None)
        before = register.active(self.records, self.data)
        result = self.command(*self.accept)
        self.assertEqual(result["skipped"], {key: "same-or-newer-check"})
        self.assertEqual(result["results_excluded_from_waits"], 1)
        self.assertEqual(register.active(self.records, self.data), before)

    def test_withdrawal_during_a_check_keeps_the_other_listing_in_the_batch(self):
        self.submit()
        retired = self.approve()
        self.submit(2, LEAF)
        other = self.approve(2, LEAF)
        self.prepare(None)
        result = self.command("withdraw", "--key", retired, "--reason", "retired", *self.common)
        self.assertEqual(result["status"], "withdrawn")
        self.assertEqual(self.command(*self.accept)["skipped"], {retired: "no-longer-current"})
        self.source.asked.clear()
        self.submit(None)
        self.assertEqual(self.source.asked, [LEAF])
        rows = register.active(self.records, self.data)
        self.assertEqual([len(rows[k]["history"]) for k in (retired, other)], [1, 3])
        site = self.site("withdrawal")
        self.assertIn("Withdrawn", (site / f"ontologies/{retired}/index.html").read_text())
        self.assertEqual(load(site / f"api/v1/ontologies/{retired}.json")["status"], "withdrawn")
        self.submit(3)
        self.assertIn("withdrawn", self.reply.read_text())
        self.assertIn("submission #1", self.reply.read_text())
        self.assertEqual(self.source.asked, [LEAF])

    def test_recorded_reader_errors_are_counted_even_when_the_batch_finishes(self):
        def unavailable(folder, documents):
            raise ValueError("private error")

        self.submit()
        self.approve()
        self.submit(2, LEAF)
        self.approve(2, LEAF)
        report = self.submit(None, reader=unavailable)
        self.assertEqual(report["checked"], 2)
        self.assertEqual(report["catalog_errors"], 2)
        self.assertNotIn("private error", str(report))
        self.assertEqual(self.submit(None)["catalog_errors"], 0)

    def test_bad_result_has_no_effect_on_its_neighbor(self):
        self.submit()
        left = self.approve()
        self.submit(2, LEAF)
        right = self.approve(2, LEAF)
        self.prepare(None)
        item = self.out / "result-0.json"
        original = load(item)
        damaged = original["ref"]
        neighbor, = {left, right} - {damaged}
        original["submitted"]["documents"][0]["sha256"] = "bad digest"
        save(item, original)
        report = self.command(*self.accept)
        self.assertRegex(report["faults"].pop(damaged), LINES)
        self.assertEqual(report, dict(checked=2, not_checked=0, refused=1, faults={},
                                      results_excluded_from_waits=1, catalog_errors=1))
        rows = register.active(self.records, self.data)
        self.assertEqual(rows[damaged]["latest"]["outcome"], "error")
        self.assertEqual(rows[damaged]["last_successful"], rows[damaged]["listed"])
        self.assertEqual(rows[neighbor]["latest"]["outcome"], "complete")
        self.assertEqual([len(rows[key]["history"]) for key in (left, right)], [2, 2])
        site = self.site("independent")
        self.assertNotIn("bad digest", (site / f"api/v1/ontologies/{damaged}.json").read_text())

    def test_log_names_the_lines_of_a_fault_and_quotes_nothing(self):
        job = jobs.intake_plan(self.data, 7, ROOT)
        work = self.folder / "work"
        with patch.object(self.source, "fetch", side_effect=ValueError("hidden words")):
            report = process.fetch(job, work, self.source)
        self.assertRegex(report["faults"].pop("7"), LINES)
        self.assertEqual(report, {"started": 1, "not_checked": 0, "faults": {}})

        def unable(folder, documents):
            raise ValueError("hidden words")

        for folder, reader in (("other", unable), ("third", simulated_reader)):
            process.fetch(job, self.folder / folder, self.source)
            with patch.object(process, "_readings", side_effect=ValueError("hidden words")) if folder == "third" else (
                    patch.object(process, "RUN_SECONDS", process.RUN_SECONDS)):
                report = process.read(self.folder / folder, None, fixture_reader=reader)
            self.assertRegex(report["faults"]["7"], LINES)

        out = StringIO()
        with patch("ontology_catalog.__main__.run", side_effect=ValueError("hidden words")), redirect_stdout(out):
            self.assertEqual(main(["selfcheck", "tree", "."]), 1)
        reply = json.loads(out.getvalue())
        self.assertEqual(reply["error"], "selfcheck-failed")
        self.assertRegex(reply["at"], LINES)

    def test_address_rule_reaches_the_submitter_without_the_input(self):
        address = "https://files.example:8443/forest"
        self.submit(address=address)
        latest = catalog.submissions(self.data)[1]["latest"]
        self.assertEqual(latest["address_rule"], "port")
        self.assertIn("port", self.reply.read_text())
        self.assertNotIn(address, self.reply.read_text())
        self.assertFalse(self.source.asked)

    def test_interrupted_batch_only_moves_completed_checks(self):
        self.submit()
        key = self.approve()
        self.submit(2, LEAF)
        other = self.approve(2, LEAF)
        self.prepare(None)
        (self.out / "result-1.json").unlink()
        self.assertEqual(self.command(*self.accept), {"checked": 1, "not_checked": 1, "catalog_errors": 0})
        self.assertEqual(sorted(len(r["history"]) for r in register.active(self.records, self.data).values()), [1, 2])
        summary = load(self.data / "runs/latest.json")
        self.assertEqual(set(summary["checked"] + summary["not_checked"]), {key, other})

    def test_missing_import_does_not_hide_later_imports(self):
        missing = ORIGIN + "/absent"
        self.source.routes[ROOT] = 200, turtle(ROOT, [missing, LEAF])
        self.submit()
        self.assertEqual(self.source.asked, [ROOT, missing, LEAF])
        observed = catalog.submissions(self.data)[1]["latest"]
        self.assertEqual(observed["document_indices"], [0, 2])
        self.assertEqual(observed["outcome"], "incomplete")
        self.assertEqual(observed["documents"][1]["stop"]["code"], "status-not-200")
        self.assertTrue(self.approve())

    def test_zero_axioms_with_unread_statements_can_be_listed(self):
        def reader(folder, documents):
            report = simulated_reader(folder, documents)
            report["documents"][0].update(axioms=0, unparsed=1, unparsed_examples=["urn:test:triple"])
            return dict(report, code="axiom-unparsed", closure_axioms=0)

        self.source.routes[ROOT] = 200, turtle(ROOT)
        self.submit(reader=reader)
        latest = catalog.submissions(self.data)[1]["latest"]
        self.assertEqual(latest["outcome"], "refused")
        self.assertEqual(latest["stop"]["code"], "axiom-unparsed")
        for text in (self.reply.read_text(), (self.site("zero") / "submissions/1/index.html").read_text()):
            self.assertIn("A curator can now review", text)
            self.assertIn("close and reopen", text)
        self.assertTrue(self.approve())

    def test_reader_disagreement_is_visible_at_review_even_with_an_axiom_limit(self):
        for n, code in enumerate(("axiom-guessed", "axiom-unparsed", None), 1):
            def reader(folder, documents):
                report = simulated_reader(folder, documents)
                for doc in report["documents"]:
                    doc.update(version_iri=ORIGIN + "/another-version")
                    if code == "axiom-unparsed":
                        doc["unparsed"] = 1
                    if code == "axiom-guessed":
                        doc["undeclared_annotations"] = 1
                return dict(report, code=code)
            self.submit(n, reader=reader)
            page = (self.site(f"disagree-{n}") / f"submissions/{n}/index.html").read_text()
            for text in (self.reply.read_text(), page):
                self.assertIn("The two readers disagree", text)
                self.assertIn("disagree on the version IRI", text)
                self.assertIn("catalog’s readers may have resolved a relative name differently", text)
                self.assertNotIn("had to guess", text)
                self.assertNotIn("Declare these annotation properties", text)
                self.assertIn("A curator can now review", text)
                self.assertIn("close and reopen", text)
            self.assertIn("The check found a problem in 2 files", page)
            self.assertNotIn("The check stopped for 2 files", page)
        self.assertTrue(self.approve(n))

    def test_multiple_headers_explain_only_a_disagreement_in_that_file(self):
        extra = b'<urn:test:second> a owl:Ontology ; owl:imports <urn:test:extra> .\n'
        for n, (multiple, conflict) in enumerate(((0, 0), (1, 1), (0, 1)), 1):
            self.source.routes[ROOT] = 200, turtle(ROOT, [LEAF]) + (extra if multiple == 0 else b"")
            self.source.routes[LEAF] = 200, turtle(LEAF) + (extra if multiple == 1 else b"")

            def reader(folder, documents):
                report = simulated_reader(folder, documents)
                self.assertEqual(documents[multiple]["other_headers"], ["urn:test:second"])
                report["documents"][conflict]["imports"] = ["urn:test:extra"]
                return dict(report, code="axiom-scope", with_imports=False, closure_axioms=None)

            self.submit(n, reader=reader)
            page = (self.site(f"headers-{n}") / f"submissions/{n}/index.html").read_text()
            for text in (self.reply.read_text(), Markup(page).text):
                self.assertIn("The two readers disagree", text)
                self.assertIn("catalog maintainers", text)
                self.assertIn("A curator can now review", text)
                if multiple == conflict:
                    subject = "The main file" if conflict == 0 else "Imported file 1"
                    self.assertIn(subject + " has several ontology headers", text)
                    self.assertIn("may have used different headers", text)
                    self.assertIn("publisher can check", text)
                    self.assertNotIn("resolved a relative name differently", text)
                else:
                    self.assertNotIn("may have used different headers", text)
                    self.assertNotIn("publisher can check", text)
                    self.assertIn("resolved a relative name differently", text)
        self.assertTrue(self.approve(n))

    def test_no_header_selected_when_each_ontology_imports_the_other(self):
        self.source.routes[ROOT] = 200, (turtle(ROOT, [LEAF])
                                         + f"<{LEAF}> a owl:Ontology ; owl:imports <{ROOT}> .".encode())

        def reader(folder, documents):
            self.assertIsNone(documents[0]["ontology_iri"])
            report = simulated_reader(folder, documents)
            report["documents"][0]["ontology_iri"] = ROOT
            return report

        self.submit(reader=reader)
        page = (self.site("no-selection") / "submissions/1/index.html").read_text()
        for text in (self.reply.read_text(), Markup(page).text):
            self.assertIn("several ontology headers", text)
            self.assertIn("did not select a header", text)
            self.assertNotIn("used different headers", text)
            self.assertIn("publisher can check", text)

    def test_several_headers_at_the_other_address_are_explained_separately(self):
        self.source.routes[ROOT] = 200, turtle(LEAF)
        self.source.routes[LEAF] = 200, (turtle(LEAF + "/other", version=LEAF + "/v1")
                                          + b'<urn:test:second> a owl:Ontology .\n')

        def reader(folder, documents):
            report = simulated_reader(folder, documents)
            if documents[0]["asked"] == LEAF:
                report["documents"][0]["version_iri"] = None
            return report

        self.submit(reader=reader)
        reply = self.reply.read_text()
        key = self.approve()
        self.assertTrue(key)
        site = self.site("other-headers")
        for text in (reply, (site / "index.html").read_text(), (site / f"ontologies/{key}/index.html").read_text()):
            self.assertIn("several ontology headers", text)
            self.assertIn("may have used different headers", text)
            self.assertIn("publisher can check", text)
            self.assertIn("catalog maintainers", text)

    def test_disagreement_and_axiom_limit_in_different_files(self):
        for n, (index, field, code) in enumerate(((1, "undeclared_annotations", "axiom-guessed"),
                                                  (0, "unparsed", "axiom-unparsed")), 1):
            def reader(folder, documents):
                report = simulated_reader(folder, documents)
                report["documents"][index]["version_iri"] = ORIGIN + "/another-version"
                report["documents"][1 - index][field] = 1
                return dict(report, code=code)

            self.submit(n, reader=reader)
            site = self.site(f"apart-{n}")
            latest = load(site / f"api/v1/submissions/{n}.json")["latest"]
            self.assertEqual(latest["owl"]["code"], code)
            self.assertEqual(latest["stop"]["code"], "reader-disagreement")
            self.assertIn("maintainers", latest["stop"]["actor"])
            opening = Markup((site / f"submissions/{n}/index.html").read_text().split('id="evidence"')[0]).text
            expected = "imported file 1" if index else "the main file"
            for text in (opening, self.reply.read_text(), latest["stop"]["where"]):
                self.assertIn("found this in " + expected, text)
                self.assertIn(LEAF if index else ROOT, text)
            self.assertIn("declare the property" if index else "1 RDF statement unread", opening)
            self.assertIn("Imported file 1 · " + LEAF if index else "Main file · " + ROOT, opening)
            self.assertNotIn("problem in 2 files", opening)

    def test_separate_check_names_reader_disagreement_even_with_an_axiom_limit(self):
        for n, (code, field) in enumerate((("axiom-guessed", "undeclared_annotations"),
                                           ("axiom-unparsed", "unparsed")), 1):
            def reader(folder, documents):
                report = simulated_reader(folder, documents)
                if documents[0]["asked"] == iri:
                    report["documents"][0].update(version_iri=iri + "/v", **{field: 1})
                    report["code"] = code
                return report

            address, iri = ROOT + str(n), LEAF + str(n)
            self.source.routes.update({address: (200, turtle(iri)), iri: (200, turtle(iri + "/other"))})
            self.submit(n, address, reader=reader)
            reply = self.reply.read_text()
            key = self.approve(n, address)
            site = self.site(f"separate-{n}")
            for route in (f"submissions/{n}", f"ontologies/{key}"):
                alternate = load(site / f"api/v1/{route}.json")["alternate"]
                self.assertEqual(alternate["stop"]["code"], "reader-disagreement")
                self.assertEqual(alternate["owl"]["code"], code)
            for text in (reply, (site / f"submissions/{n}/index.html").read_text(),
                         (site / f"ontologies/{key}/index.html").read_text()):
                self.assertIn("The two readers disagree", text)
                self.assertIn(explain("reader-disagreement")["remedy"], text)
                self.assertNotIn(explain(code)["remedy"], text)

    def test_a_whole_reading_with_a_caveat_can_be_listed(self):
        """Every file arrived and was read. One annotation property has no declaration."""
        def reader(folder, documents):
            report = simulated_reader(folder, documents)
            report["documents"][0].update(undeclared_annotations=1, undeclared_examples=["urn:test:note"])
            return dict(report, code="axiom-guessed")
        self.submit(reader=reader)
        self.assertEqual(catalog.submissions(self.data)[1]["latest"]["outcome"], "incomplete")
        self.assertNotIn("stopped", self.reply.read_text())
        page = (self.site("awaiting") / "submissions/1/index.html").read_text()
        for text in (page, self.reply.read_text()):
            self.assertIn("The catalog read both files.", text)
            self.assertIn("1 annotation property", text)
            self.assertIn("neither this file nor its imports declare", text)
            self.assertIn("The publisher of the main file", text)
            self.assertNotIn("had to guess", text)
        self.assertIn("A curator can now review", page)
        key = self.approve()
        self.assertTrue(key)
        self.submit(None, reader=reader)
        row = register.active(self.records, self.data)[key]
        self.assertEqual((row["latest"]["outcome"], row["change"]), ("incomplete", "unchanged"))
        site = self.site("site")
        self.assertIn("Incomplete as read", (site / f"ontologies/{key}/index.html").read_text())
        for route in ("submissions/1", f"ontologies/{key}"):
            record = load(site / f"api/v1/{route}.json")
            self.assertNotIn("had to guess", str(record))
            self.assertIn("If it is correct", record["latest"]["stop"]["remedy"])
            self.assertEqual(record["history"][-1]["reason"], record["latest"]["stop"]["cause"])

    def test_changed_explanation_preserves_a_listing_but_requires_a_fresh_check_before_approval(self):
        from ontology_catalog import stops

        def reader(folder, documents):
            report = simulated_reader(folder, documents)
            report["documents"][0]["undeclared_annotations"] = 1
            return dict(report, code="axiom-guessed")

        old = ("The reader had to guess.", "Declare these annotation properties.", "The publisher can do this.")
        with patch.dict(stops._STOPS, {"axiom-guessed": old}):
            self.submit(reader=reader)
            key = self.approve()
            self.submit(2, LEAF, reader=reader)
        saved = self.data / "submissions/2.json"
        before = saved.read_bytes()
        with patch.dict(os.environ, GITHUB_REPOSITORY="example-org/collection"):
            site = self.site("older")
        record = load(site / f"api/v1/ontologies/{key}.json")
        self.assertEqual(record["listed"]["stop"]["cause"], old[0])
        note, = record["listed"].pop("limitations")
        self.assertEqual(note["code"], "axiom-guessed")
        self.assertNotEqual(note["cause"], old[0])
        self.assertEqual(record["history"][0]["reading_sha256"], digest(record["listed"]))
        self.assertEqual(record["history"][0]["reason"], explain("axiom-guessed")["cause"])
        listed = (site / f"ontologies/{key}/index.html").read_text()
        self.assertNotIn(old[0], listed)
        self.assertNotIn("needs a new check", listed)
        waiting = Markup((site / "submissions/2/index.html").read_text())
        self.assertIn("https://github.com/example-org/collection/issues/2", waiting.links)
        self.assertNotIn("A curator can now review", waiting.text)
        self.assertNotIn(old[0], waiting.text)
        self.assertIn("1 annotation property", waiting.text)
        self.assertIn("A curator needs a new check", waiting.text)
        self.assertIn("six hours", waiting.text)
        self.assertIn("close and reopen the same GitHub issue", waiting.text)
        self.assertIn("maintainer can also run Intake", waiting.text)
        self.assertIsNone(self.approve(2, LEAF))
        self.assertIn("Start a new check", self.reply.read_text())
        self.assertEqual(saved.read_bytes(), before)
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            self.submit(2, LEAF, reader=reader)
        updated = (self.site("newer") / "submissions/2/index.html").read_text()
        self.assertIn("A curator can now review", updated)
        self.assertNotIn("needs a new check", updated)
        self.assertTrue(self.approve(2, LEAF))

    def test_one_undeclared_annotation_in_an_import_follows_the_listed_reading(self):
        imports = [f"{ORIGIN}/branch-{i}" for i in range(1, 6)]
        self.source.routes[ROOT] = 200, turtle(ROOT, imports)
        for address in imports:
            self.source.routes[address] = 200, turtle(address)
        affected = imports[1]
        first, later = "urn:test:changeNote", "urn:test:editorNote"

        def check(number, example):
            self.source.routes[affected] = 200, turtle(affected, [imports[0]]) + (
                f'<{affected}#Tree> <{example}> "A note" .\n').encode()

            def reader(folder, documents):
                report = simulated_reader(folder, documents)
                self.assertEqual(documents[2]["asked"], affected)
                report["documents"][2].update(undeclared_annotations=1, undeclared_examples=[f"<{example}>"])
                return dict(report, code="axiom-guessed")

            self.submit(number, reader=reader)

        def opening(page):
            return Markup(page.partition('<section id="evidence"')[0]).text

        check(1, first)
        reply = self.reply.read_text()
        self.assertTrue(reply.startswith("Incomplete as read."))
        submission = "submissions/1/index.html"
        waiting = (self.site("waiting") / submission).read_text()
        self.assertNotIn(first, waiting)
        self.assertNotIn(first, reply)
        anchor = "evidence-latest-attempt-file-2"
        self.assertIn("#" + anchor, Markup(waiting).links)
        self.assertEqual(Markup(waiting).ids.count(anchor), 1)
        for source, text in (("issue", reply), ("page", opening(waiting))):
            with self.subTest(source=source):
                self.assertIn(affected, text)
                self.assertIn("publisher of imported file 2", text)
                self.assertIn("neither this file nor its imports declare", text)
                self.assertIn("shows property names only for the listed reading", text)
                for words in ("all 6 files", "1 annotation property", "publisher", "curator", "review"):
                    self.assertIn(words, text.lower())
                self.assertNotIn("had to guess", text.lower())

        key = self.approve()
        self.assertTrue(key)
        listed = self.site("listed")
        card = Markup((listed / "index.html").read_text())
        self.assertIn(f"ontologies/{key}/index.html#{anchor}", card.links)
        self.assertIn(first, card.text)
        check(None, later)
        changed = self.site("changed")
        self.assertEqual(register.active(self.records, self.data)[key]["change"], "imports")
        for route in (submission, f"ontologies/{key}/index.html"):
            with self.subTest(route=route):
                page = (changed / route).read_text()
                summary = opening(page)
                self.assertNotIn(later, summary)
                self.assertNotIn(first, summary)
                self.assertIn(first, page.partition('id="evidence-listed-reading"')[2])
                before = (listed / route).read_text()
                self.assertIn(first, opening(before))
                self.assertNotIn("shows property names only for the listed reading", opening(before))
                self.assertEqual(Markup(before).ids.count(anchor), 1)

    def test_home_and_api_index_follow_numeric_submission_order(self):
        keys = {}
        for number in (40, 4, 100, 10):
            address = f"{ORIGIN}/tree-{number}"
            self.source.routes[address] = 200, turtle(address)
            self.submit(number, address)
            keys[number] = self.approve(number, address)
        site = self.site("ordered")
        expected = [keys[n] for n in (4, 10, 40, 100)]
        home = Markup((site / "index.html").read_text())
        links = [link for link in home.links if link.startswith("ontologies/") and link.endswith("/index.html")]
        self.assertEqual(links, [f"ontologies/{key}/index.html" for key in expected])
        index = load(site / "api/v1/index.json")
        self.assertEqual([entry["id"] for entry in index["ontologies"]], expected)

    def test_api_gives_the_readings_of_a_listing_as_recorded(self):
        """A program can hold each of them to the digest in the history. A waiting submission has no history."""
        def check(number, name):
            def reader(folder, documents):
                report = simulated_reader(folder, documents)
                report["documents"][0].update(undeclared_annotations=1, undeclared_examples=[f"<urn:test:{name}>"])
                return dict(report, code="axiom-guessed")
            self.submit(number, reader=reader)

        def api(label, route):
            return json.loads((self.site(label) / "api/v1" / route).read_text(encoding="utf-8"))

        check(1, "Bäume")
        waiting = api("waiting", "submissions/1.json")
        self.assertNotIn("history", waiting)
        self.assertEqual(waiting["latest"]["owl"]["documents"][0]["undeclared_annotations"], 1)
        self.assertEqual(waiting["latest"]["owl"]["documents"][0]["undeclared_examples"], [])
        key = self.approve()
        check(None, "later")
        record = api("later", f"ontologies/{key}.json")
        for reading, event in zip(("listed", "latest"), record["history"], strict=True):
            saved = dict(record[reading])
            note, = saved.pop("limitations")
            self.assertEqual((note["code"], note["document_index"]), ("axiom-guessed", 0))
            plain = json.dumps(saved, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            self.assertEqual(sha256(plain.encode()).hexdigest(), event["reading_sha256"])
        self.assertIn("urn:test:later", str(record["latest"]["owl"]))

    def test_record_with_issue_title_is_not_a_form(self):
        self.prepare()
        self.body.write_text("## Request\n\n" + ROOT)
        with self.assertRaises(ValueError):
            self.command(*self.accept)
        self.assertFalse(catalog.submissions(self.data))

    def test_one_large_header_or_reader_reply_only_costs_one_result(self):
        from ontology_catalog.evidence import MAX_RESULT
        self.assertEqual(MAX_RESULT, 1024 * 1024)
        large = "x" * MAX_RESULT
        for n, (where, boundary) in enumerate(((process, "_transfer"), (process._Part, "reading")), 1):
            with self.subTest(boundary=boundary), patch.object(where, boundary, return_value={"field": large}):
                self.submit(n)
                reading = catalog.submissions(self.data)[n]["latest"]
                self.assertEqual(reading["outcome"], "error")
                self.assertEqual(reading["stop"]["code"], "catalog-error")
                self.assertLess((self.out / "result-0.json").stat().st_size, 4096)
                self.assertIsNone(self.approve(n))
        self.submit(3)
        self.assertTrue(self.approve(3))

    def test_document_excerpts_are_withheld_individually_across_rechecks(self):
        def title(address, text, imports=()):
            return 200, turtle(address, imports) + (
                f'<{address}> <http://purl.org/dc/terms/title> "{text}" .\n').encode()

        def reader(folder, documents):
            report = simulated_reader(folder, documents)
            report["documents"][1].update(unparsed=1, unparsed_examples=["term /tmp/absent"])
            return dict(report, code="axiom-unparsed")

        self.source.routes[ROOT] = title(ROOT, "Trees /tmp/seed", [LEAF])
        self.source.routes[LEAF] = title(LEAF, "Leaves /" + "home/" + "plants")
        self.submit(reader=reader)
        record = catalog.submissions(self.data)[1]["latest"]
        self.assertEqual(record["withheld_values"], 3)
        self.assertEqual(record["documents"][0]["title"], record["title"])
        self.assertIn("withheld", record["title"])
        self.assertEqual(record["ontology_iri"], ROOT)
        self.assertEqual(record["imports"], [LEAF])
        key = self.approve()
        self.assertTrue(key)
        self.submit(None, reader=reader)
        self.assertEqual(register.active(self.records, self.data)[key]["latest"]["outcome"], "incomplete")
        site = self.site("masked")
        for folder in (self.out, self.data, self.records, site):
            for path in folder.rglob("*"):
                if path.is_file():
                    contents = path.read_bytes()
                    for private in (b"/tmp/seed", b"/tmp/absent", b"/" + b"home/plants"):
                        self.assertNotIn(private, contents)

    def test_withheld_title_is_kept_when_the_reader_runs_out_of_time(self):
        def slow(folder, documents):
            raise subprocess.TimeoutExpired("reader", 90)

        self.source.routes[ROOT] = 200, turtle(ROOT) + (
            f'<{ROOT}> <http://purl.org/dc/terms/title> "Trees /tmp/seed" .\n').encode()
        self.submit(reader=slow)
        latest = catalog.submissions(self.data)[1]["latest"]
        self.assertEqual((latest["stop"]["code"], latest["withheld_values"]), ("axiom-time", 1))
        self.submit(2)
        key = self.approve(2)
        self.submit(None, reader=slow)
        row = register.active(self.records, self.data)[key]
        self.assertEqual(row["latest"]["stop"]["code"], "axiom-time")
        self.assertEqual((row["name"], row["name_source"]), ("grove", "Address"))

    def test_oversized_result_at_the_writer_is_never_opened_as_json(self):
        from ontology_catalog.evidence import MAX_RESULT
        self.prepare()
        (self.out / "result-0.json").write_bytes(b"x" * (MAX_RESULT + 1))
        self.assertEqual(self.command(*self.accept)["refused"], 1)
        self.assertEqual(catalog.submissions(self.data)[1]["latest"]["outcome"], "error")
        self.assertIn("Catalog error", self.reply.read_text())
        self.assertIsNone(self.approve())

    def test_mail_address_in_a_header_never_enters_a_submission(self):
        hidden = "MaIlTo:sample@example.org"
        self.source.routes[ROOT] = 200, turtle(hidden)
        self.submit()
        self.assertEqual(self.source.asked, [ROOT])
        self.assertEqual(catalog.submissions(self.data)[1]["latest"]["stop"]["code"], "invalid-iri")
        self.assertTrue(self.approve())
        for directory in (self.out, self.data, self.site("no-mail")):
            for path in directory.rglob("*"):
                if path.is_file():
                    self.assertNotIn("sample@example.org", path.read_text())

    def test_empty_schedule_still_writes_summary(self):
        self.assertEqual(self.submit(None), {"checked": 0, "not_checked": 0, "catalog_errors": 0})
        self.assertEqual(load(self.data / "runs/latest.json")["checked"], [])

    def test_older_issue_event_uses_rerun_start_to_verify_a_skipped_check(self):
        self.submit()
        saved = catalog.submissions(self.data)[1]
        checked = datetime.fromisoformat(saved["latest"]["checked_at"])
        origin = (checked - timedelta(minutes=8)).strftime("%Y-%m-%dT%H:%M:%SZ")
        event = self.folder / "event.json"
        save(event, {"issue": {"number": 1, "updated_at": origin}})
        end = checked + timedelta(hours=6)
        start = (end - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        now = (end + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with patch.dict(os.environ, GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="issues",
                        GITHUB_RUN_ID="104", GITHUB_RUN_ATTEMPT="2", GITHUB_EVENT_PATH=str(event)):
            with patch.object(jobs, "utc_now", return_value=start), patch.object(process, "utc_now", return_value=start):
                self.prepare()
            summary = load(self.out / "summary.json")
            self.assertFalse(summary["binding"]["requested"])
            with patch.object(jobs, "utc_now", return_value=now), patch.object(reading, "utc_now", return_value=now), \
                    patch.object(accept, "utc_now", return_value=now):
                self.assertEqual(self.command(*self.accept), {"checked": 0, "not_checked": 0})
                self.assertEqual(catalog.submissions(self.data)[1], saved)
                self.assertIn("reopen this issue now", self.reply.read_text())
                # An old event alone cannot justify a skip once the wait is over.
                summary["started"] = end.strftime("%Y-%m-%dT%H:%M:%SZ")
                save(self.out / "summary.json", summary)
                self.assertEqual(self.command(*self.accept)["missing"], 1)
                self.assertEqual(catalog.submissions(self.data)[1]["latest"]["stop"]["code"], "catalog-error")

    def test_pauses_at_the_chosen_iri_neither_count_as_failures_nor_erase_one(self):
        self.source = Patient()
        self.source.routes.update({ROOT: (200, turtle(OTHER)), OTHER: (200, turtle(OTHER))})
        self.submit()
        original = catalog.submissions(self.data)[1]
        self.source.routes[OTHER] = 404, b""
        waiting = {"other.example.net": "2099-01-01T00:00:00Z"}
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            failed_at = None
            for _ in range(2):
                with patch.object(waits, "current", return_value=waiting):
                    for _ in range(2):
                        self.source.asked.clear()
                        self.submit()
                        self.assertEqual(self.source.asked, [ROOT])
                        row = catalog.submissions(self.data)[1]
                        for field in ("submitted", "alternate", "listed_address"):
                            self.assertEqual(row[field], original[field])
                        self.assertEqual(row["latest"]["stop"]["code"], "retry-later")
                        self.assertEqual(row.get("pending_iri_stop_at"), failed_at)
                        self.assertNotIn("previous_iri_stop_at", row)
                        self.assertIn("pause prevented a request", self.reply.read_text())
                        self.assertNotIn("changed to the submitted address", self.reply.read_text())
                        self.assertIsNone(self.approve())
                self.submit()
                row = catalog.submissions(self.data)[1]
                self.assertNotIn("pending_iri_stop_at", row)
                if not failed_at:
                    self.assertEqual(row["listed_address"], OTHER)
                    self.assertEqual(row["latest"]["documents"][0]["status"], 404)
                    failed_at = row["latest"]["checked_at"]
        self.assertEqual(row["listed_address"], ROOT)
        self.assertEqual(row["previous_iri_stop_at"], failed_at)
        self.assertEqual(row["latest"], row["submitted"])

    def test_a_chosen_iri_survives_a_pause_and_one_failure_even_for_a_partial_or_normalized_match(self):
        self.source = Patient()
        for n, (iri, imports) in enumerate(((OTHER.replace("http:", "https:"), []),
                                             (OTHER, [ORIGIN + "/missing"])), 1):
            with self.subTest(iri=iri):
                address = ROOT + str(n)
                self.source.routes.update({address: (200, turtle(OTHER)), OTHER: (200, turtle(iri, imports))})
                self.submit(n, address)
                original = catalog.submissions(self.data)[n]
                self.assertEqual(original["listed_address"], OTHER)
                self.assertEqual(original["alternate"]["ontology_iri"], iri)
                self.assertEqual(bool(original["alternate"]["stop"]), bool(imports))
                self.source.routes[OTHER] = 404, b""
                with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
                    for waiting in ({"other.example.net": "2099-01-01T00:00:00Z"}, {}):
                        with patch.object(waits, "current", return_value=waiting):
                            self.submit(n, address)
                        row = catalog.submissions(self.data)[n]
                        for field in ("submitted", "alternate", "listed_address"):
                            self.assertEqual(row[field], original[field])
                        self.assertEqual(row["latest"]["stop"]["code"],
                                         "retry-later" if waiting else "status-not-200")
                        self.assertNotIn("previous_iri_stop_at", row)
                        self.assertIsNone(self.approve(n, address))
                    self.submit(n, address)
                    self.assertEqual(catalog.submissions(self.data)[n]["listed_address"], address)

    def test_redirect_pauses_at_the_chosen_iri_leave_the_failure_count_alone(self):
        self.source = Patient()
        self.source.routes.update({ROOT: (200, turtle(LEAF)), LEAF: (302, OTHER), OTHER: (200, turtle(LEAF))})
        self.submit()
        self.source.routes[OTHER] = 404, b""
        waiting = {"other.example.net": "2099-01-01T00:00:00Z"}
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
            failed_at = None
            for _ in range(2):
                with patch.object(waits, "current", return_value=waiting):
                    for _ in range(2):
                        self.source.asked.clear()
                        self.submit()
                        self.assertEqual(self.source.asked, [ROOT, LEAF])
                        row = catalog.submissions(self.data)[1]
                        self.assertFalse(jobs.unasked(row["latest"]))
                        self.assertIn("pause prevented the next request after a redirect", self.reply.read_text())
                        self.assertNotIn("If the next check also fails", self.reply.read_text())
                        self.assertEqual(row["latest"]["stop"]["code"], "retry-later")
                        self.assertEqual(row["listed_address"], LEAF)
                        self.assertEqual(row.get("pending_iri_stop_at"), failed_at)
                        self.assertIsNone(self.approve())
                self.submit()
                row = catalog.submissions(self.data)[1]
                if not failed_at:
                    self.assertEqual(row["listed_address"], LEAF)
                    self.assertEqual(row["latest"]["documents"][0]["status"], 404)
                    failed_at = row["latest"]["checked_at"]
        self.assertEqual(row["listed_address"], ROOT)
        self.assertEqual(row["previous_iri_stop_at"], failed_at)

    def test_only_a_real_failure_at_the_entered_address_resets_an_earlier_iri_failure(self):
        self.source = Patient()
        for n, interruption in enumerate(("pause", "redirect", "error", "failure"), 1):
            with self.subTest(interruption=interruption), patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
                address = ROOT + str(n)
                self.source.routes.update({address: (200, turtle(LEAF)), LEAF: (200, turtle(LEAF))})
                self.submit(n, address)
                self.source.routes[LEAF] = 404, b""
                self.submit(n, address)
                row = catalog.submissions(self.data)[n]
                failed_at = row["latest"]["checked_at"]
                if interruption == "error":
                    self.prepare(n, address)
                    save(self.out / "result-0.json", {})
                    self.command(*self.accept)
                elif interruption == "failure":
                    self.source.routes[address] = 404, b""
                    self.submit(n, address)
                else:
                    host = "example.org"
                    if interruption == "redirect":
                        self.source.routes[address] = 302, OTHER
                        host = "other.example.net"
                    with patch.object(waits, "current", return_value={host: "2099-01-01T00:00:00Z"}):
                        self.submit(n, address)
                row = catalog.submissions(self.data)[n]
                self.assertNotIn("retry_submitted", row)
                self.assertEqual(row.get("pending_iri_stop_at"), None if interruption == "failure" else failed_at)
                self.assertIsNone(self.approve(n, address))
                self.source.routes[address] = 200, turtle(LEAF)
                self.submit(n, address)
                row = catalog.submissions(self.data)[n]
                self.assertNotIn("pending_iri_stop_at", row)
                if interruption == "failure":
                    self.assertEqual(row["listed_address"], LEAF)
                    self.assertNotIn("previous_iri_stop_at", row)
                else:
                    self.assertEqual(row["listed_address"], address)
                    self.assertEqual(row["previous_iri_stop_at"], failed_at)
