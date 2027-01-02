"""Visitor questions about invented checks. No server, stored evidence or hosted job."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ontology_catalog import accept, pages, register, stops
from tests.test_pages import Markup, matching_report, reading, row


def text(html):
    return Markup(html).text.lower().replace("’", "'")


def missing(address, day=4, status=404):
    stop = stops.explain("status-not-200", status=status)
    doc = dict(asked=address, answered=address, status=status, depth=0, hops=[], sha256=None, stop=stop)
    return dict(reading(day, None, "refused"), documents=[doc], syntax=None, stop=stop,
                imports=[], ontology_iri=None, fingerprint=None)


def event(check, n):
    doc = check["documents"][0]
    stop = check["stop"] or {}
    return dict(ordinal=n, checked_at=check["checked_at"], outcome=check["outcome"],
                ontology_iri=check["ontology_iri"],
                root_sha256=doc["sha256"], received=bool(doc["sha256"]), status=doc["status"],
                read=check["outcome"] == "complete", imported=False, code=stop.get("code"),
                reason=stop.get("cause"), fingerprint=check["fingerprint"], reading_sha256=str(n) * 64)


def sequence(entry, *checks):
    entry["history"] = [event(check, n) for n, check in enumerate(checks, 1)]
    entry["latest"] = checks[-1]
    entry["last_successful"] = next((c for c in reversed(checks) if c["outcome"] == "complete"), None)


class VisitorFollowup(unittest.TestCase):
    def setUp(self):
        self.item = row()
        self.address = self.item["address"]
        self.item.update(name="Tree types", listed_address=self.address, listed_at="2026-01-02T11:00:00Z")
        self.first = self.item["listed"]
        self.first["imports"] = []
        self.good = dict(deepcopy(self.first), checked_at="2026-01-03T10:00:00Z")
        self.stop = missing(self.address)

    def test_first_missing_file_explains_both_possibilities_and_retry(self):
        item = register.pending(12, self.address, self.stop)
        page = text(pages.submission(item))
        for fragment in ("http 404", "not found", "no file received", "publisher",
                         "submitter", "reopen", "no axioms", "outcome"):
            self.assertIn(fragment, page)
        for fragment in ("before a file arrived", "label refused", "reading refused"):
            self.assertNotIn(fragment, page)
        self.assertNotRegex(page, r"(will|asks|tries) .{0,30}again at the next daily check")
        self.assertRegex(page, r"outcome.{0,35}no file received.{0,40}no axioms")
        self.assertEqual(self.stop["outcome"], "refused")

    def test_an_earlier_file_at_this_address_rules_out_typo_advice(self):
        sequence(self.item, self.first, self.good, self.stop)
        for html in (pages.submission(self.item), pages.listing(self.item), pages.home([self.item])):
            page = text(html)
            for fragment in (self.address, "http 404", "not found", "2026-01-03", "2026-01-04",
                             "nobody needs to act yet", "daily", "last successful"):
                self.assertIn(fragment, page)
            for fragment in ("wrongly", "submit the right", "reading refused", "label refused",
                             "publisher can check the address", "this comparison uses"):
                self.assertNotIn(fragment, page)
        detail = text(pages.listing(self.item)).split("reading history")[0]
        self.assertRegex(detail, r"(returned|received|sent|provided|served|retrieved).{0,55}2026-01-03")
        self.assertRegex(detail, r"(cannot tell|does not know|unknown|cannot say|can't tell)")
        self.assertRegex(detail, r"(nothing .{0,25}compar|could not compare|no comparison|cannot compare)")
        self.assertRegex(detail, r"last successful.{0,45}2026-01-03.{0,100}match")

    def test_another_address_is_not_proof_this_one_returned_a_file(self):
        other = "https://example.org/other"
        earlier = deepcopy(self.good)
        earlier["documents"][0].update(asked=other, answered=other)
        # The submitted URL worked. Its declared ontology IRI did not.
        item = register.pending(12, other, earlier, self.stop)
        page = text(pages.submission(item))
        self.assertIn("http 404", page)
        self.assertIn(other, page)
        self.assertNotIn("entered correctly", page)
        self.assertNotIn("this address returned the file", page)
        self.assertNotIn("submitter", page)
        self.assertNotIn("entered wrongly", page)

    def test_one_missing_file_cannot_clear_pending_review(self):
        for change in ("root", "imports", "address", "unchanged"):
            with self.subTest(change=change):
                sequence(self.item, self.first, self.good, self.stop)
                self.item["change"] = change
                if change == "unchanged":
                    self.item["history"][-2]["ontology_iri"] = self.address + "/other"
                for render in (pages.submission, pages.listing, lambda r: pages.home([r])):
                    self.assertNotIn("nobody needs to act", text(render(self.item)))
        sequence(self.item, self.first, self.good, self.stop)
        self.assertIn("if the next check also finds no file", text(pages.listing(self.item)))
        self.stop["documents"].append(dict(asked=self.address + "/leaf", depth=1,
                                           stop=stops.explain("timed-out", imported=True)))
        self.assertNotIn("nobody needs to act", text(pages.listing(self.item)))

    def test_iri_transfer_stops_always_identify_the_separate_request(self):
        for code in ("connect-failed", "tls-failed", "timed-out", "redirect-limit", "retry-later",
                     "too-many-requests", "host-not-found", "body-cut"):
            with self.subTest(code=code):
                other = missing(self.address, status=None)
                doc = other["documents"][0]
                details = {"reason": "lookup-failed"} if code == "host-not-found" else {}
                doc["detail"] = details
                doc["stop"] = other["stop"] = stops.explain(code, detail=details)
                item = register.pending(12, "https://example.org/input", self.first, other)
                page = text(pages.submission(item))
                self.assertIn("file at the ontology iri", page)
                self.assertNotIn("publisher can say whether", page)
                if code == "host-not-found":
                    self.assertIn("lookup failed", page)
                    self.assertIn("repeat the check later", page)

    def test_unlisted_parser_and_catalog_stops_explain_retry(self):
        for code in ("parse-failed", "empty-body", "catalog-error", "header-time", "axiom-time"):
            with self.subTest(code=code):
                latest = dict(self.first, stop=stops.explain(code), outcome="refused")
                if code == "catalog-error":
                    latest.update(documents=[], outcome="error")
                item = register.pending(12, self.address, latest)
                for answer in (text(pages.submission(item)), pages.issue_stop(item)):
                    self.assertIn("does not automatically retry", answer)
                    self.assertIn("close and reopen", answer)

    def test_an_eligible_limitation_is_reviewable_without_another_attempt(self):
        limited = dict(self.first, outcome="incomplete", stop=stops.explain("axiom-guessed"))
        limited["owl"] = matching_report(limited)
        item = register.pending(12, self.address, limited)
        answer = pages.issue_stop(item)
        self.assertIn("curator", answer)
        self.assertNotIn("close and reopen", answer)

    def test_separate_iri_check_names_its_own_address_in_summary_and_evidence(self):
        source = "https://example.org/trees.ttl"
        first = deepcopy(self.first)
        first["documents"][0]["asked"] = source
        for code, status, detail in (
            ("web-page", 200, None), ("status-not-200", 404, None),
            ("status-not-200", 503, None), ("host-not-found", None, {"reason": "no-address"}),
            ("host-not-public", None, None), ("address-query", None, None),
        ):
            with self.subTest(code=code, status=status):
                other = missing(self.address)
                why = stops.explain(code, status=status, detail=detail)
                other["stop"] = why
                doc = other["documents"][0]
                doc.update(status=status, stop=why)
                if code == "web-page":
                    doc["sha256"] = "3" * 64
                if code == "address-query":
                    other["documents"] = []
                item = register.pending(12, source, first, other)
                saved = deepcopy(item)
                page = text(pages.submission(item))
                self.assertEqual(item, saved)
                self.assertIn("latest attempt · complete as read", page)
                self.assertNotIn("submitter", page)
                self.assertNotIn("examining the submitted file", page)
                self.assertNotIn("submitted address contains a query", page)
                self.assertNotIn("submit the direct address", page)
                owner = "the ontology's publisher can say whether"
                count = 1 if other["documents"] else 0
                self.assertEqual(page.count(owner), 0 if status == 503 or code == "web-page" else count)
                if status == 503:
                    # Both the current panel and the original advice identify the server.
                    self.assertEqual(page.count("the publisher can check the server"), 2)
                    self.assertIn("advice recorded at this check", page)
                if code == "web-page":
                    self.assertIn("optional for the publisher", page)
                    self.assertIn("reader recognized html", page)
                    self.assertNotIn("general file label", page)
                    self.assertEqual(page.count("examining the file at the ontology iri"), 2)
                    self.assertIn("submit the direct address", text(pages.submission(
                        register.pending(13, self.address, other))))

    def test_separate_result_on_the_issue_card_and_both_pages(self):
        source = "https://example.org/submitted.ttl"
        first = deepcopy(self.first)
        first["documents"][0]["asked"] = source
        for code, status, role in (
            ("web-page", 200, "publisher"), ("status-not-200", 404, "publisher"),
            ("status-not-200", 503, "publisher"), ("connect-failed", None, "maintainers"),
            ("host-not-found", None, "publisher"), ("retry-later", None, "maintainers"),
        ):
            with self.subTest(code=code, status=status):
                other = missing(self.address, status=status)
                other["documents"][0]["stop"] = other["stop"] = stops.explain(code, status=status)
                if code == "web-page":
                    other["documents"][0]["sha256"] = "2" * 64
                item = register.pending(12, source, first, other)
                answer = pages.separate_result(item)
                self.assertIn("read the file at the submitted address", answer)
                self.assertIn("Requested file at the ontology IRI · `" + self.address + "`", answer)
                self.assertNotIn(source, answer)
                if status == 404:
                    self.assertEqual(answer.count("HTTP 404"), 1)
                item.update(key=self.item["key"], listed=first, last_successful=first, change="unchanged")
                detail = text(pages.listing(item))
                for view in (answer, text(pages.home([item])), detail, text(pages.submission(item))):
                    self.assertIn("returned a web page" if code == "web-page" else "received no ontology file", view)
                    self.assertIn(role, view)
                    if status == 404:
                        self.assertIn("http 404", view.lower())
                    self.assertNotIn("try again later", view)
                    self.assertNotIn("check again when", view)
                self.assertIn("does not repeat this separate check", detail)
                self.assertEqual(pages.separate_result(dict(item, listed_address=self.address)), "")

    def test_separate_check_keeps_the_role_and_remedy_for_the_actual_stop(self):
        for code, detail, received, remedy, role in (
            ("header-time", None, True, "review the reading time", "maintainers"),
            ("header-memory", None, True, "review the reader's memory limit", "maintainers"),
            ("unsupported-syntax", None, True, "review support for this format", "maintainers"),
            ("too-large", None, False, "review the file size", "maintainers"),
            ("scope-time", None, True, "review the response times", "maintainers"),
            ("tls-failed", {"reason": "expired"}, False, "renew the expired certificate", "publisher"),
            ("answer-not-read", {"rule": "length"}, False, "send one content-length header", "publisher"),
            ("connect-failed", {"reason": "only-ipv6"}, False, "review ipv6 support", "maintainers"),
        ):
            with self.subTest(code=code):
                other = missing(self.address, status=200 if received else None)
                stop = other["stop"] = stops.explain(code, detail=detail, total_limit=False)
                other["documents"][0].update(detail=detail, stop=stop, sha256="a" * 64 if received else None)
                item = register.pending(12, "https://example.org/submitted", self.first, other)
                answer = text(pages.separate_result(item))
                item.update(key=self.item["key"], listed=self.first, last_successful=self.first, change="unchanged")
                for view in (answer, text(pages.home([item])), text(pages.listing(item)), text(pages.submission(item))):
                    self.assertIn(remedy, view)
                    self.assertIn(role, view)
                    self.assertNotIn("publisher can say whether", view)
                    self.assertNotIn("schedule another check", view)
                    if role == "publisher":
                        self.assertNotIn("maintainers can investigate", view)

    def test_separate_import_uses_its_own_limit_and_role(self):
        other = deepcopy(self.first)
        stop = stops.explain("too-large", imported=True, total_limit=True)
        doc = missing(self.address + "/leaf")["documents"][0]
        doc.update(stop=stop, depth=1, status=200)
        other["documents"].append(doc)
        other.update(ontology_iri=self.address + "/other", outcome="incomplete", stop=stop)
        item = register.pending(12, "https://example.org/input", self.first, other)
        answer = text(pages.separate_result(item))
        item.update(key=self.item["key"], listed=self.first, last_successful=self.first, change="unchanged")
        for view in (answer, text(pages.home([item])), text(pages.listing(item))):
            self.assertIn("imported file 1 · " + self.address + "/leaf", view.replace("`", ""))
            self.assertIn("size of the imported files and the total limit", view)
            self.assertIn("catalog maintainers can investigate", view)
            self.assertNotIn("publisher can check the import", view)

    def test_an_iri_outside_the_address_rules_was_never_requested(self):
        for code, rule, iri, reason in (
            ("address-not-accepted", "scheme", "urn:x:y", "http or https"),
            ("address-not-accepted", "host-name", "http://localhost/trees", "cannot use"),
            ("address-not-accepted", "port", "https://example.org:8443/trees", "unsupported port"),
            ("address-query", None, "https://example.org/trees", "contains a query"),
        ):
            with self.subTest(code=code, rule=rule):
                stop = stops.explain(code, detail={"rule": rule})
                other = dict(missing(iri), documents=[], stop=stop, address_rule=rule)
                first = dict(self.first, ontology_iri=iri)
                item = register.pending(12, "https://example.org/input", first, other)
                answer, submission = text(pages.separate_result(item)), text(pages.submission(item))
                self.assertIn("outcome no request made", submission)
                item.update(key=self.item["key"], listed=first, last_successful=first,
                            latest=self.good, change="unchanged")
                for render in (pages.submission, pages.listing):
                    html = render(item)
                    anchor = "evidence-check-at-the-ontology-iri"
                    self.assertIn(f'href="#{anchor}">See the recorded reason</a>', html)
                    linked = html.split(f'<summary id="{anchor}">', 1)[1].split("</details>", 1)[0]
                    evidence = Markup(linked).text
                    if code == "address-query":
                        self.assertIn("The ontology IRI contains a query.", evidence)
                        self.assertNotIn("Recorded at this check", evidence)
                    else:
                        self.assertIn("Recorded at this check · " + stop["cause"], evidence)
                for view in (answer, submission, text(pages.home([item])), text(pages.listing(item))):
                    self.assertIn("did not request the ontology iri", view)
                    self.assertIn(reason, view)
                    self.assertIn("not an error in the ontology", view)
                    for wrong in ("received no ontology file", "no file received", "publisher can say whether",
                                  "could not confirm a complete document", "two requests", "repeat this separate check"):
                        self.assertNotIn(wrong, view)

    def test_all_files_read_even_when_no_axioms_could_be_used(self):
        refusal = deepcopy(self.good)
        refusal["ontology_iri"] = "https://example.org/another"
        refusal["outcome"] = "refused"
        refusal["stop"] = stops.explain("axiom-unparsed")
        refusal["stop"]["where"] = "The check read every file and found this in the submitted file."
        refusal["owl"] = matching_report(refusal)
        refusal["owl"]["documents"][0].update(axioms=0, unparsed=1)
        item = register.pending(12, "https://example.org/submitted", self.first, refusal)
        self.assertIn("read every file but found a problem", pages.separate_result(item))
        item.update(retry_submitted=refusal, latest=self.stop)
        answer = pages.issue_stop(item)
        self.assertIn("read every file", answer)
        self.assertNotIn("its check also stopped", answer)

    def test_a_different_ontology_read_with_a_limitation_did_not_stop(self):
        other = deepcopy(self.good)
        other.update(ontology_iri="https://example.org/another", outcome="incomplete",
                     stop=stops.explain("axiom-guessed"))
        other["owl"] = matching_report(other)
        item = register.pending(12, "https://example.org/submitted", self.first, other)
        answer = pages.separate_result(item)
        item.update(key=self.item["key"], listed=self.first, last_successful=self.first, change="unchanged")
        for view in (answer, text(pages.home([item])), text(pages.listing(item)), text(pages.submission(item))):
            self.assertIn("finished with a limitation", view)
            self.assertIn("declares a different ontology identifier", view)
            self.assertNotIn("separate check at the ontology iri stopped", view)

    def test_later_checks_at_the_declared_iri_do_not_treat_it_as_typed(self):
        self.item["address"] = "https://example.org/entered"
        self.item["latest"] = missing(self.address, status=503)
        for html in (pages.listing(self.item), pages.home([self.item])):
            page = text(html)
            self.assertIn("503", page)
            self.assertNotIn("submitter", page)

    def test_import_stops_keep_their_subject_in_the_separate_iri_check(self):
        other = deepcopy(self.first)
        doc = missing(self.address + "/leaf")["documents"][0]
        doc.update(stop=stops.explain("web-page", imported=True), depth=1)
        other["documents"].append(doc)
        other.update(outcome="incomplete", stop=doc["stop"])
        item = register.pending(12, "https://example.org/input", self.first, other)
        page = text(pages.submission(item))
        self.assertIn("examining imported file 1", page)
        self.assertNotIn("the ontology's publisher can say whether", page)

    def test_what_the_http_codes_mean(self):
        for status, meaning in ((404, "not found"), (503, "unavailable")):
            item = register.pending(12, self.address, missing(self.address, status=status))
            page = text(pages.submission(item))
            self.assertIn(f"http {status}", page)
            self.assertIn(meaning, page)
            self.assertNotIn("before a file arrived", page)

    def test_prior_evidence_applies_to_more_than_a_missing_file(self):
        for code, status, detail in (
            ("host-not-found", None, {"reason": "no-address"}), ("host-not-public", None, None),
            ("web-page", 200, None), ("status-not-200", 403, None), ("status-not-200", 503, None),
        ):
            with self.subTest(code=code, status=status):
                failed = missing(self.address)
                failed["stop"] = stops.explain(code, status=status, detail=detail)
                failed["documents"][0].update(status=status, stop=failed["stop"])
                sequence(self.item, self.first, self.good, failed)
                for html in (pages.listing(self.item), pages.submission(self.item), pages.home([self.item])):
                    page = text(html)
                    self.assertIn("returned a file on 2026-01-03", page)
                    for wrong in ("submitter", "check the spelling", "submit the direct address"):
                        self.assertNotIn(wrong, page)

    def test_only_an_earlier_readable_file_counts(self):
        for code in ("web-page", "empty-body"):
            failed = missing(self.address, day=3, status=200)
            failed["stop"] = stops.explain(code)
            failed["documents"][0].update(sha256="c" * 64, syntax=None, stop=failed["stop"])
            sequence(self.item, self.first, failed, self.stop)
            self.item["alternate"] = failed
            page = text(pages.listing(self.item))
            self.assertNotIn("returned a file on 2026-01-03", page)
            self.assertIn("returned a file on 2026-01-01", page)
            self.assertNotIn("nobody needs to act yet", page)

    def test_429_alone_is_not_a_recorded_wait(self):
        for delay in (None, 0):
            limited = missing(self.address, status=429)
            stop = stops.explain("too-many-requests", status=429, detail={"retry_after_seconds": delay})
            doc = limited["documents"][0]
            doc["stop"] = limited["stop"] = stop
            if delay is not None:
                doc["retry_after_seconds"] = delay
            sequence(self.item, self.first, limited)
            for html in (pages.listing(self.item), pages.home([self.item]),
                         pages.submission(register.pending(12, self.address, limited))):
                page = text(html)
                self.assertIn("429", page)
                self.assertNotIn("pause is over", page)
                self.assertNotIn("again at the next daily check", page)

    def test_a_missing_import_needs_its_own_previous_success_and_retry_advice(self):
        leaf = self.address + "/leaf"
        failed = missing(leaf)
        doc = failed["documents"][0]
        doc["depth"] = 1
        latest = dict(deepcopy(self.good), checked_at=failed["checked_at"], stop=doc["stop"],
                      outcome="incomplete")
        latest["documents"].append(doc)
        sequence(self.item, self.first, self.good, latest)
        imported = dict(asked=leaf, header_read=True, sha256="4" * 64, query_omitted=False)
        self.item["history"][0]["imports"] = [imported]
        page = text(pages.listing(self.item))
        self.assertIn("returned a file on 2026-01-01", page)
        self.assertNotIn("nobody needs to act yet", page)
        self.item["history"][1]["imports"] = [imported]
        self.assertIn("nobody needs to act yet", text(pages.listing(self.item)))
        del self.item["history"][1]["imports"]
        self.item["history"][1]["imports_as_in"] = 1
        html = pages.listing(self.item)
        self.assertIn("nobody needs to act yet", text(html))
        self.assertIn("returned a file on 2026-01-03", text(html))
        self.assertIn('The same record as at <a href="#check-1">check 1</a>.', html)
        doc["stop"] = latest["stop"] = stops.explain("retry-later", imported=True)
        self.assertIn("once the server's pause is over, or after seven days", text(pages.listing(self.item)))
        pending = register.pending(12, self.address, latest)
        self.assertIn("close and reopen", text(pages.submission(pending)))
        # Its own server was asked. So the six hours stay, and the pause of the import's server counts too.
        self.assertIn("six hours and until the server's pause is over", text(pages.submission(pending)))

    def test_address_that_was_held_back_waits_for_the_server_alone(self):
        held = missing(self.address, status=None)
        held["documents"][0]["stop"] = held["stop"] = stops.explain("retry-later")
        row = register.pending(12, self.address, held)
        page = text(pages.submission(row))
        self.assertIn("wait until the server's pause is over. if you reopen the issue too early", page)
        self.assertNotIn("six hours", page)
        self.assertNotIn("429", page)
        held["documents"][0]["hops"] = [{"status": 302, "to": self.address + "/next"}]
        self.assertIn("six hours and until the server's pause is over", pages.issue_stop(row).replace("’", "'"))
        held["documents"][0]["hops"] = []
        # The submitted address was asked here. The pause held back only the ontology's own IRI.
        row["address"] = self.address + "/entered"
        self.assertIn("six hours and until the server's pause is over", text(pages.submission(row)))

    def test_503_that_names_a_time_is_a_wait(self):
        both = "six hours and until the server's pause is over"
        for delay, wait in ((600, both), (None, "wait six hours after")):
            busy = missing(self.address, status=503)
            if delay:
                busy["documents"][0]["retry_after_seconds"] = delay
            sequence(self.item, self.first, busy)
            self.assertEqual(bool(delay), "once the server's pause is over" in text(pages.listing(self.item)))
            self.assertIn(wait, text(pages.submission(register.pending(12, self.address, busy))))

    def test_history_extension_cannot_override_received_evidence(self):
        record = dict(outcome="refused", received=True, code="status-not-200",
                      reading_sha256="a" * 64, root_sha256="b" * 64)
        for extra in ([], True):
            self.assertEqual(pages._outcome(dict(record, documents=extra)), "No axioms read")

    def test_pending_title_and_unused_reader_settings(self):
        item = register.pending(12, self.address, self.first)
        html = pages.submission(item)
        self.assertEqual(text(html.split("<h1>")[1].split("</h1>")[0]), "submission #12")
        self.assertIn("Submitted address", html)
        self.stop["readers"] = [{"name": "Header reader"}]
        html = pages.submission(register.pending(12, self.address, self.stop))
        self.assertNotIn("Reader settings and limits", html)
        self.assertIn("HTTP 404", html)

    def test_waiting_host_is_not_promised_a_request_tomorrow(self):
        limited = missing(self.address, status=429)
        stop = stops.explain("too-many-requests", status=429, detail={"retry_after_seconds": 172800})
        limited["documents"][0]["stop"] = limited["stop"] = stop
        limited["documents"][0]["retry_after_seconds"] = 172800
        sequence(self.item, self.first, limited)
        page = text(pages.listing(self.item))
        self.assertIn("172800 seconds", page)
        self.assertIn("once the server's pause is over", page)
        self.assertNotIn("asks this address again at the next daily check", page)
        page = text(pages.submission(register.pending(12, self.address, limited)))
        self.assertIn("six hours and until the server's pause is over", page)

    def test_history_names_a_missing_answer_only_for_the_exact_retained_reading(self):
        from ontology_catalog.evidence import digest
        failed = missing(self.address, status=None)
        doc = failed["documents"][0]
        doc["detail"] = {"rule": "no-answer"}
        doc["stop"] = failed["stop"] = stops.explain("answer-not-read", detail=doc["detail"])
        sequence(self.item, self.first, failed)
        line = self.item["history"][-1]
        line["reading_sha256"] = digest(failed)
        line["imports"] = []
        self.item["history"][0]["imports"] = []
        before = deepcopy(self.item)
        for html in (pages.submission(self.item), pages.listing(self.item)):
            page = text(html)
            self.assertIn("newest first (2) no file received", page)
            self.assertIn("outcome no file received", page.split("check records")[-1])
            self.assertNotIn("no complete file confirmed", page)
            self.assertIn("before the catalog received an http response", page)
        self.assertEqual(self.item, before)
        line["reading_sha256"] = "a" * 64
        page = text(pages.listing(self.item))
        self.assertIn("newest first (2) no complete file confirmed", page)
        self.assertIn("outcome no complete file confirmed", page.split("check records")[-1])

    def test_a_cut_transfer_cannot_be_compared(self):
        for code in ("body-cut", "too-large", "answer-not-read"):
            cut = missing(self.address, status=200)
            cut["documents"][0]["stop"] = cut["stop"] = stops.explain(code)
            sequence(self.item, self.first, cut)
            page = text(pages.listing(self.item))
            self.assertIn("no complete file confirmed", page)
            self.assertIn("could not compare the files", page)
            self.assertNotIn("no complete file received", page)
            self.assertNotIn("received no file,", page)

    def test_recovery_and_ordinary_match_name_the_next_action(self):
        recovered = dict(self.good, checked_at="2026-01-05T10:00:00Z")
        for checks in ((self.first, self.good), (self.first, self.stop, recovered)):
            sequence(self.item, *checks)
            for html in (pages.listing(self.item), pages.home([self.item])):
                page = text(html)
                self.assertRegex(page, r"(nobody needs to act|no action|no one needs to act)")
                self.assertNotIn("reading refused", page)
        page = text(pages.listing(self.item))
        self.assertIn("previous attempt", page)
        self.assertIn("http 404", page)

    def test_digest_of_a_check_is_not_a_file_fingerprint(self):
        sequence(self.item, self.first, self.good)
        page = text(pages.listing(self.item))
        self.assertRegex(page, r"sha-256.{0,35}(check|record).{0,100}(differ|change)")
        self.assertRegex(page, r"fingerprint.{0,200}same bytes")
        self.assertIn("2" * 64, page)
        self.assertNotIn("reading sha-256", page)

    def test_distinguish_reading_date_and_curator_choice(self):
        first = text(pages.listing(self.item)).split("latest attempt")[0]
        for marker in ("listed reading", "2026-01-01", "curator", "2026-01-02", "endorse"):
            self.assertIn(marker, first)
        self.assertNotIn("curator accepted", first)
        about = text(pages.about())
        for marker in ("header", "axiom", "curator", "decides what", "two programs"):
            self.assertIn(marker, about)
        self.assertNotIn("reading refused", about)

    def test_import_change_names_the_file_and_earliest_observed_match(self):
        address = "https://example.org/plants"
        for check, version, digest in ((self.first, "v1", "a"), (self.good, "v2", "b")):
            check["fingerprint"] = digest * 64
            check["imports"] = [address]
            check["documents"].append(dict(asked=address, answered=address, depth=1, status=200,
                                           version_iri=address + "/" + version, sha256=digest * 64))
        repeated = dict(deepcopy(self.good), checked_at="2026-01-05T10:00:00Z")
        sequence(self.item, self.first, self.good, repeated)
        self.item["change"] = "imports"
        for html in (pages.home([self.item]), pages.listing(self.item)):
            page = text(html).split("reading history")[0]
            for marker in (address + "/v1", address + "/v2", "curator", "2026-01-05"):
                self.assertIn(marker, page)
            self.assertRegex(page, r"(first|earliest).{0,125}2026-01-03")
            self.assertNotIn("released on", page)
            self.assertIn("the listed copy had version iri " + address + "/v1", page)
            self.assertIn("the check on 2026-01-05 10:00:00 utc recorded version iri " + address + "/v2", page)
            self.assertIn("first matching fingerprint for this set of files was on 2026-01-03", page)
            self.assertIn("the check history has no separate record of the import's new digest", page)
            self.assertNotIn("first separate record", page)
            self.assertNotIn("the catalog first saw", page)

        # A separate import record can fall between the first fingerprint and the latest check.
        stored = dict(asked=address, sha256="b" * 64)
        middle = dict(self.item["history"][1], checked_at="2026-01-04T10:00:00Z", imports=[stored])
        self.item["history"].insert(2, middle)
        page = text(pages.home([self.item]))
        self.assertIn("the catalog can infer that the import already had these bytes then", page)
        self.assertIn("first separate record of the import's new digest is from 2026-01-04", page)
        self.item["history"][1]["imports"] = [stored]
        self.assertIn("this listing's checks first recorded the changed file's bytes on 2026-01-03",
                      text(pages.home([self.item])))

        # A different set between the two observed versions could already have
        # contained today's import. Its compact record has no per-file digests.
        between = dict(self.first, checked_at="2026-01-02T10:00:00Z", fingerprint="c" * 64)
        sequence(self.item, self.first, between, self.good, repeated)
        page = text(pages.listing(self.item))
        self.assertIn("earliest recorded match for this set of files was on 2026-01-03", page)
        self.assertNotIn("first recorded the changed file's bytes", page)

    def test_each_failed_import_link_on_the_front_page_leads_to_its_listing(self):
        latest = deepcopy(self.good)
        latest["documents"].extend(dict(missing(self.address + suffix)["documents"][0], depth=1)
                                    for suffix in ("/summer", "/winter"))
        latest.update(outcome="incomplete", stop=latest["documents"][1]["stop"])
        self.item["latest"] = latest
        home = Markup(pages.home([self.item]))
        self.assertNotIn("#evidence", home.links)
        self.assertIn(f'ontologies/{self.item["key"]}/index.html#evidence', home.links)
        self.assertIn(self.address + "/summer", home.text)
        self.assertNotIn("nothing could be compared", home.text)

    def test_only_practice_attempts_are_labelled_as_such(self):
        rows = [dict(self.item, number=n, key=f"oc-qw23456{n}", practice=True) for n in range(1, 5)]
        sequence(rows[-1], self.first, self.stop)
        keys = [entry["key"] for entry in rows]
        run = dict(checked_at=self.stop["checked_at"], checked=keys, read=keys[:3],
                   not_received=keys[3:], other=[], not_checked=[])
        page = text(pages.home(rows, run))
        for marker in ("4 practice entries attempted", "3 read", "1 not received", "0 listings"):
            self.assertIn(marker, page)
        rows[0]["practice"] = False
        self.assertNotIn("4 practice entries attempted", text(pages.home(rows, run)))

    def test_a_withdrawn_listing_means_there_was_a_listing(self):
        self.item.update(status="withdrawn", withdrawn_reason="The maintainer requested withdrawal.")
        page = text(pages.home([self.item]))
        for marker in ("0 listings", "withdrawn", self.item["key"], "requested withdrawal"):
            self.assertIn(marker, page)
        self.assertNotIn("listed yet", page)
        self.assertNotIn("next daily check", page)
        self.assertIn("listed yet", text(pages.home([])))

    def test_local_names_are_explained_or_hidden_at_zero(self):
        doc = dict(axioms=1, file_names=0)
        self.first["owl"] = {"documents": [doc]}
        page = text(pages.listing(self.item))
        if "local names withheld" in page:
            self.assertRegex(page, r"(local|computer).{0,150}(path|privacy|private|personal)")
        doc["file_names"] = 2
        page = text(pages.listing(self.item))
        self.assertRegex(page, r"(local|computer|file names).{0,100}\b2\b")
        self.assertRegex(page, r"(path|privacy|private|personal)")

    def test_replies_to_open_issues_explain_both_steps(self):
        later = "2026-01-04T16:00:00Z"
        for reason, when, held in (("retry-now", None, False), ("cooldown", later, False), ("cooldown", later, True)):
            expected = dict(number=12, skip=reason, retry_at=when, held_back=held)
            reply = accept._intake(None, expected, []).lower()
            self.assertIn("close and reopen", reply)
            if when:
                self.assertIn(when.lower(), reply)
                self.assertEqual("the server asked the catalog to wait" in reply, held)
                self.assertEqual("once every six hours" in reply, not held)

    def test_new_issue_reply_says_what_happened(self):
        with patch.object(accept, "save") as save, patch.object(accept, "submissions", return_value={}):
            for first in (self.stop, dict(self.first, outcome="refused", stop=stops.explain("axiom-parse"))):
                reply = accept._intake(SimpleNamespace(data=Path("example"), records=None), dict(number=12, skip=None),
                                       [({"address": self.address}, first, None)]).lower()
                self.assertNotIn("reading refused", reply)
                self.assertIn("no file received" if first is self.stop else "no axioms read", reply)
            self.assertEqual(save.call_count, 2)
