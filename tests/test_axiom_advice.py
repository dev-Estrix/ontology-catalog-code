"""A failed axiom check or skipped examples must be visible beside the result they qualify."""

import os
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import axioms, pages, register
from ontology_catalog.evidence import load
from ontology_catalog.stops import explain
from tests.practice import LEAF, ROOT, turtle
from tests.test_as_entered import Forest, NEW
from tests.test_evidence import simulated_reader
from tests.test_pages import Markup, matching_report, reading, row


class AxiomAdvice(TestCase):
    def openings(self, check):
        pending = register.pending(12, check["documents"][0]["asked"], check)
        listed = dict(row(), listed=check, latest=check, last_successful=None)
        yield pages.issue_stop(pending)
        for html in (pages.submission(pending), pages.listing(listed)):
            yield Markup(html).text.split("Evidence as read", 1)[0]

    def test_import_failure_and_axiom_reader_limit(self):
        check = reading(1, None, "refused")
        address = check["imports"][0]
        missing = explain("status-not-200", status=404, imported=True)
        check["documents"].append(dict(asked=address, depth=1, status=404, stop=missing))
        limit = explain("axiom-time")
        limit["where"] = "The axiom reader stopped while checking the submitted file and its imports."
        check.update(stop=missing, previous_stop=missing, axiom_stop=limit, fingerprint=None)
        for text in self.openings(check):
            self.assertIn(address, text)
            self.assertIn("HTTP 404", text)
            self.assertIn("publisher can correct the import declaration", text)
            self.assertIn(limit["cause"], text)
            self.assertIn(limit["remedy"], text)

    def test_separate_check_at_a_different_ontology_keeps_both_causes(self):
        item = row()
        check = reading(1, None, "refused")
        check["ontology_iri"] = "https://example.org/different"
        check["axiom_stop"] = check["stop"] = explain("axiom-memory")
        item.update(submitted=item["latest"], listed_address=item["address"], alternate=check)
        self.assertEqual(pages.separate_result(item).count(check["stop"]["cause"]), 1)
        check["stop"] = explain("status-not-200", status=404, imported=True)
        check["documents"].append(dict(asked=check["imports"][0], depth=1, status=404, stop=check["stop"]))
        summary = pages.separate_result(item)
        self.assertIn("different ontology identifier", summary)
        self.assertIn("HTTP 404", summary)
        self.assertIn(check["axiom_stop"]["cause"], summary)
        self.assertNotIn("submitted file", summary)

    def test_one_stop_is_not_told_twice(self):
        check = reading(1, None, "refused")
        limit = explain("axiom-memory")
        check.update(imports=[], stop=limit, previous_stop=None, axiom_stop=limit, fingerprint=None)
        for text in self.openings(check):
            self.assertEqual(text.count(limit["cause"]), 1)

    def test_a_complete_reading_can_also_lose_examples(self):
        check = reading(1, None)
        check["imports"] = []
        check["owl"] = matching_report(check)
        check["owl"]["examples_left_out"] = True
        item = dict(row(), listed=check, latest=check, last_successful=check)
        for html in (pages.home([item]), pages.listing(item)):
            self.assertIn("It left out the examples to keep the record within the size limit.", html)

    def test_counts_without_examples(self):
        check = reading(1, None, "incomplete")
        check.update(imports=[], stop=explain("axiom-unparsed"))
        report = matching_report(check)
        report.update(code="axiom-unparsed", closure_axioms=32, examples_left_out=True)
        report["documents"][0].update(axioms=32, unparsed=7)
        check["owl"] = report
        notice = "The catalog kept the counts. It left out the examples to keep the record within the size limit."
        for text in self.openings(check):
            self.assertIn("32 axioms", text)
            self.assertIn("7 RDF statements unread", text)
            self.assertIn(notice, text)
            self.assertNotIn("shows examples of unread statements only for the listed reading", text)

        # A later successful check must not erase the explanation for the listed one.
        later = reading(2, None)
        item = dict(row(), listed=check, latest=later, last_successful=later)
        page = Markup(pages.listing(item)).text
        self.assertIn(notice, page.split("Evidence as read", 1)[1])
        self.assertNotIn(notice, page.split("Evidence as read", 1)[0])


class CheckRecords(Forest, TestCase):
    def test_pending_address_advice_follows_the_retry_that_failed(self):
        self.both()
        self.submit(1, NEW)

        def retry(at_iri, day):
            def reader(folder, documents):
                if (folder.name == "alternate") == at_iri:
                    raise axioms.StepFault("not-started")
                return simulated_reader(folder, documents)

            with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"):
                self.on(day, lambda: self.submit(1, NEW, reader=reader))
            pending = register.submissions(self.data)[1]
            self.assertFalse(register.can_be_listed(pending))
            self.assertEqual(register.can_be_listed(register.at_entered(pending)), at_iri)
            page = (self.site(f"retry-{day}") / "submissions/1/index.html").read_text()
            self.assertIn("Earlier reading at the submitted address", page)
            return self.reply.read_text(), Markup(page).text.split("Evidence as read")[0]

        for text in retry(True, 1):
            self.assertIn("does not count as a failed request", text)
            self.assertIn("can use ‘listed as entered’", text)
            self.assertNotIn("can choose either address", text)
            self.assertNotIn("If the next check also fails", text)
        self.source.routes[NEW] = 200, turtle(ROOT)
        for text in retry(False, 2):
            self.assertIn("kept the earlier reading", text)
            self.assertNotIn("writes that IRI another way", text)
            self.assertNotIn("can use ‘listed as entered’", text)
            self.assertNotIn("can choose either address", text)

    def test_history_keeps_both_explanations_after_recovery(self):
        self.submit()
        key = self.approve()
        saved = self.source.routes[LEAF]
        self.source.routes[LEAF] = 404, b""

        def unavailable(folder, documents):
            raise axioms.StepFault("report-too-large")

        self.on(1, lambda: self.submit(None, reader=unavailable))
        detail = self.row(key)
        event = detail["history"][-1]
        self.assertEqual((event["code"], event["axiom_code"]), ("status-not-200", "axiom-reader-stop"))
        self.assertIn("HTTP 404", event["reason"])
        self.assertEqual(detail["change"], "unchanged")
        self.assertEqual(event["axiom_reason"], detail["latest"]["axiom_stop"]["cause"])
        for view in (pages.listing, pages.submission, lambda r: pages.home([r])):
            words = Markup(view(detail)).text
            self.assertIn("No axiom count", words)
            self.assertNotIn("Nobody needs to act yet", words)
            self.assertNotIn("No axioms read", words)

        self.source.routes[LEAF] = saved
        self.on(2, self.submit, None)
        page = (self.site("later") / f"ontologies/{key}/index.html").read_text()
        for part in (page.split("Recorded listing checks,", 1)[1].split("</ol>", 1)[0],
                     page.split('id="check-2"', 1)[1].split("</summary>", 1)[1].split("</dl>", 1)[0]):
            text = Markup(part).text
            self.assertIn("No axiom count", text)
            self.assertIn("HTTP 404", text)
            self.assertEqual(text.count(event["axiom_reason"]), 1)

    def test_time_limit_counts_only_files_given_to_the_axiom_reader(self):
        import subprocess

        def timeout(folder, documents):
            raise subprocess.TimeoutExpired("java", 90)

        self.source.routes[LEAF] = 404, b""
        self.submit(reader=timeout)
        reply = self.reply.read_text()
        self.assertIn("HTTP 404", reply)
        self.assertIn("The axiom reader stopped while checking the main file.", reply)
        self.assertIn("reached its time limit", reply)

        self.source.routes[LEAF] = 200, turtle(LEAF)
        self.on(1, self.submit)
        key = self.on(1, self.approve)
        self.source.routes[LEAF] = 404, b""
        self.on(2, lambda: self.submit(None, reader=timeout))
        for html in (pages.home([self.row(key)]), pages.listing(self.row(key))):
            self.assertIn("reached its time limit", html)
            self.assertNotIn("Nobody needs to act yet", html)

    def test_a_single_failure_is_explained_once(self):
        def unable(folder, documents):
            raise axioms.StepFault("input-refused")

        self.submit(reader=unable)
        self.assertIn("No axiom count", self.reply.read_text())
        key = self.approve()
        event = self.row(key)["history"][0]
        self.assertEqual(event["code"], event["axiom_code"])
        self.assertEqual(pages._event_words(event, {}), ("No axiom count", event["reason"]))

    def test_count_of_zero_is_a_recorded_count(self):
        self.source.routes[ROOT] = 200, f"<{ROOT}> a <http://www.w3.org/2002/07/owl#Ontology> .".encode()

        def empty(folder, documents):
            report = simulated_reader(folder, documents)
            report["closure_axioms"] = report["documents"][0]["axioms"] = 0
            return report

        self.submit(reader=empty)
        key = self.approve()
        reading = self.row(key)["listed"]
        self.assertEqual((reading["outcome"], reading["owl"]["closure_axioms"]), ("refused", 0))
        self.assertEqual(pages._outcome(reading), "No axioms read")
        site = self.site("empty")
        about = load(site / "api/v1/about.json")
        self.assertIn("zero or missing", " ".join(about["limits"]))
        self.assertNotIn("no axiom count is recorded", " ".join(about["limits"]))

    def test_a_lost_report_says_what_the_catalog_kept(self):
        names = [f"{LEAF}/{i}" for i in range(2)]
        self.source.routes[ROOT] = 200, turtle(ROOT, names)
        self.source.routes.update({name: (200, turtle(name)) for name in names})

        def discarded(folder, documents):
            self.assertEqual(len(documents), 1 + len(names))
            raise axioms.StepFault("report-refused")

        self.submit(reader=discarded)
        pending = register.submissions(self.data)[1]
        self.assertEqual(pending["latest"]["axiom_fault"], "report-refused")
        issue = self.reply.read_text()
        submission = Markup(pages.submission(pending)).text
        key = self.approve()
        listing = Markup(pages.listing(self.row(key))).text
        for text in (issue, submission, listing):
            self.assertIn("No axiom count", text)
            self.assertIn(f"no axiom counts for the {len(names)} imports", text)
            self.assertNotIn("reported axiom counts for 0", text)
            self.assertNotIn("No axioms read", text)

    def test_issue_and_listing_when_examples_did_not_fit(self):
        def shortened(folder, documents):
            report = simulated_reader(folder, documents)
            report.update(code="axiom-unparsed", examples_left_out=True)
            report["documents"][0]["unparsed"] = 7
            return report

        self.submit(reader=shortened)
        reply = self.reply.read_text()
        key = self.approve()
        page = (self.site("short") / f"ontologies/{key}/index.html").read_text()
        for text in (reply, Markup(page).text):
            self.assertIn("7 RDF statements unread", text)
            self.assertIn("It left out the examples", text)
            self.assertNotIn("shows examples of unread statements", text)
