"""Offline exercises of the job boundaries. No issued keys leave the temporary catalog."""

from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog.__main__ import parse, run
from ontology_catalog import catalog, history, process, register
from ontology_catalog.evidence import load
from ontology_catalog.files import save
from tests.practice import Practice, ROOT, LEAF, ORIGIN, turtle
from tests.test_evidence import simulated_reader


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

    def approve(self, n=1, address=ROOT):
        self.counter += 1
        self.marker = self.folder / f"listed-{self.counter}"
        self.body.write_text("### Address\n\n" + address)
        result = self.command("approve", *self.common, "--number", n, "--body-file", self.body,
                              "--comment", self.reply, "--listed", self.marker)
        key = result["listed"]
        self.assertEqual(self.marker.exists(), bool(key))
        return key

    def site(self, label):
        site = self.folder / label
        self.command("build", *self.common, "--out", site, "--base-url", "https://catalog.example.org")
        return site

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
        self.assertEqual(index["artifacts"][0]["artifact_sha256"], sha256(first).hexdigest())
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
        self.assertIn("Only the imports changed", (two / "submissions/1/index.html").read_text())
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

    def test_missing_alternate_and_duplicate_identity(self):
        iri = ORIGIN + "/same"
        self.source.routes[ROOT] = 200, turtle(iri)
        self.source.routes[LEAF] = 200, turtle(iri + "#")
        self.submit()
        key = self.approve()
        self.assertEqual(register.active(self.records, self.data)[key]["listed_address"], ROOT)
        self.submit(2, LEAF)
        self.assertIsNone(self.approve(2, LEAF))
        self.assertEqual(catalog.submissions(self.data)[2]["duplicate_of"], 1)
        self.assertEqual(len(register.active(self.records, self.data)), 1)

    def test_skip_other_issue_and_cap_then_retry(self):
        self.submit(address=None)
        self.assertEqual(self.reply.read_bytes(), b"")
        self.assertEqual(catalog.submissions(self.data), {})
        self.submit(count=26)
        self.assertFalse(self.source.asked)
        self.assertIn("25 submissions in the last 24 hours", self.reply.read_text())
        self.assertIsNone(catalog.submissions(self.data)[1]["address"])
        self.submit()
        self.submit(2, ROOT + "#more")
        self.assertIn("#1", self.reply.read_text())
        self.assertEqual(self.source.asked, [ROOT, LEAF, ROOT, LEAF])
        self.assertEqual(len(catalog.submissions(self.data)), 2)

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
        self.body.write_text("### Address\n\n" + LEAF)
        with self.assertRaises(ValueError):
            self.command(*self.accept)
        self.body.write_text("### Address\n\n" + ROOT)
        for key, value in (("ref", 8), ("alternate", {}), ("extra", True)):
            save(result, {**json.loads(original), key: value})
            with self.assertRaises(ValueError):
                self.command(*self.accept)
        result.write_bytes(original)
        self.assertEqual(catalog.submissions(self.data), {})
        self.command(*self.accept)
        saved = catalog.submissions(self.data)
        self.assertEqual(self.command(*self.accept)["skipped"], {"1": "submission-changed"})
        self.assertEqual(catalog.submissions(self.data), saved)

    def test_reader_time_limit_is_named(self):
        def timeout(*args):
            raise subprocess.TimeoutExpired("reader", 90)
        self.submit(reader=timeout)
        self.assertEqual(catalog.submissions(self.data)[1]["latest"]["stop"]["code"], "axiom-time")
        self.assertIsNone(self.approve())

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

    def test_attempt_can_change_but_not_the_run_or_limit_decision(self):
        with patch.dict(os.environ, GITHUB_RUN_ID="899", GITHUB_RUN_ATTEMPT="1"):
            self.prepare(count=26)
            self.accept[self.accept.index(26)] = 0
            with self.assertRaises(ValueError):
                self.command(*self.accept)
            self.accept[self.accept.index(0)] = 26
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
        save(self.data / "runs/wait.json", {"other.example.org": "2099-01-01T00:00:00Z"})
        self.assertEqual(self.command(*batch), {"checked": 1, "not_checked": 1})
        rows = register.active(self.records, self.data)
        self.assertEqual([len(rows[k]["history"]) for k in (first, added)], [2, 1])
        self.assertEqual(load(self.data / "runs/latest.json")["not_checked"], [added])

    def test_parallel_wait_and_schedule_do_not_invalidate_an_intake(self):
        self.submit()
        self.approve()
        self.prepare(2, LEAF)
        submission = self.accept
        self.submit(None)
        save(self.data / "runs/wait.json", {"other.example.org": "2099-01-01T00:00:00Z"})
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
        self.assertEqual(self.command(*self.accept), {"checked": 2, "not_checked": 0})
        rows = register.active(self.records, self.data)
        self.assertEqual(rows[damaged]["latest"]["outcome"], "error")
        self.assertEqual(rows[damaged]["last_successful"], rows[damaged]["listed"])
        self.assertEqual(rows[neighbor]["latest"]["outcome"], "complete")
        self.assertEqual([len(rows[key]["history"]) for key in (left, right)], [2, 2])
        site = self.site("independent")
        self.assertNotIn("bad digest", (site / f"api/v1/ontologies/{damaged}.json").read_text())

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
        self.assertEqual(self.command(*self.accept), {"checked": 1, "not_checked": 1})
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
        self.assertIsNone(self.approve())

    def test_a_whole_reading_with_a_caveat_can_be_listed(self):
        """Every file arrived and was read. One annotation property has no declaration."""
        def reader(folder, documents):
            report = simulated_reader(folder, documents)
            report["documents"][0].update(undeclared_annotations=1, undeclared_examples=["urn:test:note"])
            return dict(report, code="axiom-guessed")
        self.submit(reader=reader)
        self.assertEqual(catalog.submissions(self.data)[1]["latest"]["outcome"], "incomplete")
        self.assertIn("The check read every file and found this in the submitted file.", self.reply.read_text())
        self.assertNotIn("stopped", self.reply.read_text())
        page = (self.site("awaiting") / "submissions/1/index.html").read_text()
        self.assertIn("The check read every file and found this in the submitted file.", page)
        self.assertIn("A curator can now review", page)
        key = self.approve()
        self.assertTrue(key)
        self.submit(None, reader=reader)
        row = register.active(self.records, self.data)[key]
        self.assertEqual((row["latest"]["outcome"], row["change"]), ("incomplete", "unchanged"))
        self.assertIn("Incomplete as read", (self.site("site") / f"ontologies/{key}/index.html").read_text())

    def test_record_with_issue_title_is_not_a_form(self):
        self.prepare()
        self.body.write_text("## Request\n\n" + ROOT)
        with self.assertRaises(ValueError):
            self.command(*self.accept)
        self.assertFalse(catalog.submissions(self.data))

    def test_empty_schedule_still_writes_summary(self):
        self.assertEqual(self.submit(None), {"checked": 0, "not_checked": 0})
        self.assertEqual(load(self.data / "runs/latest.json")["checked"], [])
