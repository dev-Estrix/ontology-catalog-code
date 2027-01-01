"""Public stop explanations use only the documented diagnostic vocabulary."""

from unittest import TestCase

from ontology_catalog.fetch import CODES, WORDS
from ontology_catalog.stops import explain


class Explanations(TestCase):
    def test_server_error_does_not_prompt_an_address_change(self):
        for status in range(500, 505):
            for imported in (False, True):
                reply = explain("status-not-200", status=status, imported=imported)
                self.assertIn("Try again later", reply["remedy"])
                self.assertIn("publisher can check the server", reply["actor"])
                self.assertNotIn("submitter", str(reply))
                self.assertNotIn("import declaration", str(reply))

    def test_history_without_detail_reports_the_stop_only(self):
        for code in ("connect-failed", "tls-failed", "answer-not-read", "body-cut"):
            self.assertNotIn("either side", explain(code)["cause"])
        self.assertIn("expired", explain("tls-failed", detail={"reason": "expired"})["cause"])

    def test_interrupted_connections_do_not_identify_who_caused_them(self):
        for code, detail in (("connect-failed", "reset"), ("tls-failed", "connection-lost"),
                             ("answer-not-read", "no-answer"), ("answer-not-read", "cut-head"),
                             ("body-cut", "shorter-than-stated"), ("body-cut", "no-last-chunk")):
            for imported in (True, False):
                with self.subTest(code=code, detail=detail, imported=imported):
                    field, _ = WORDS[code]
                    result = explain(code, detail={field: detail}, imported=imported)
                    self.assertIn("either side", result["cause"])
                    self.assertIn("maintainers", result["actor"])
                    self.assertNotIn("publisher", result["actor"])

    def test_pause_names_the_server_and_no_status(self):
        for imported in (False, True):
            stop = explain("retry-later", imported=imported)
            self.assertIn("asked the catalog to wait", stop["cause"])
            self.assertIn("says nothing about the file or its address", stop["actor"])
            # How long the catalog itself waits depends on who met the pause. Only a page can know that.
            self.assertEqual(stop["remedy"], "Check again when the pause is over.")
            # The pause can follow HTTP 503, and it can lack a named end.
            self.assertNotRegex(" ".join(stop.values()), "429|period")

    def test_reference_may_be_a_web_address(self):
        stop = explain("local-reference")
        self.assertIn("looks like a path on one computer", stop["cause"])
        self.assertIn("write the full address", stop["remedy"])

    def test_fetch_vocabulary(self):
        for code in CODES:
            generic = explain(code)
            self.assertEqual(set(generic), {"code", "where", "cause", "remedy", "actor"})
            self.assertEqual(generic["code"], code)
            self.assertTrue(all(generic.values()))
            if code not in WORDS:
                continue
            field, options = WORDS[code]
            causes = {generic["cause"]}
            for word in options:
                with self.subTest(code=code, word=word):
                    detail = {field: word}
                    result = explain(code, detail=detail)
                    self.assertEqual(set(result), set(generic))
                    self.assertTrue(all(result.values()))
                    self.assertNotIn(result["cause"], causes)
                    causes.add(result["cause"])
                    imported = explain(code, imported=True, detail=detail)
                    self.assertIn("imported file", imported["where"])
                    self.assertEqual(imported["cause"], result["cause"])
                    self.assertNotIn("submitter", imported["actor"])

    def test_untrusted_details_are_ignored(self):
        secret = "invented?private=<script>"
        for code, (field, options) in WORDS.items():
            for bad in [secret, None, {}, [secret], True, 1]:
                self.assertEqual(explain(code, detail={field: bad}), explain(code))
            self.assertEqual(explain(code, detail=[secret]), explain(code))
            self.assertEqual(explain(code, detail={"unknown": options[0]}), explain(code))
            good = {field: options[0]}
            extra = dict(good, unknown=secret, retry_after_seconds=12345)
            self.assertEqual(explain(code, detail=extra), explain(code, detail=good))
        self.assertEqual(explain("redirect-not-accepted", detail={"rule": "query"}),
                         explain("redirect-not-accepted"))

    def test_import_and_redirect_have_different_responsibilities(self):
        rule = {"rule": "user-name"}
        root = explain("address-not-accepted", detail=rule)
        child = explain("address-not-accepted", imported=True, detail=rule)
        redirect = explain("redirect-not-accepted", detail=rule)
        self.assertIn("submitter", root["actor"])
        self.assertIn("publisher", child["actor"])
        self.assertIn("import declaration", child["remedy"])
        self.assertIn("user name", child["remedy"])
        self.assertIn("redirect destination", redirect["cause"])
        self.assertIn("publisher", redirect["actor"])

    def test_redirect_responsibility_and_total_limit(self):
        for code, why in (("host-not-found", "no-address"), ("host-not-public", None),
                          ("connect-failed", "only-ipv6")):
            result = explain(code, detail={"reason": why}, redirected=True)
            self.assertIn("redirect", result["cause"].lower())
            self.assertNotIn("submitter", result["actor"])
        self.assertIn("all its files", explain("too-large", total_limit=True)["cause"])

    def test_cause_tracks_exact_stage(self):
        connect = explain("connect-failed", detail={"reason": "no-answer"})
        request = explain("answer-not-read", detail={"rule": "no-answer"})
        self.assertIn("connection attempt", connect["cause"])
        self.assertIn("HTTP response", request["cause"])
        for code, reason in (("host-not-found", "lookup-failed"), ("connect-failed", "unreachable")):
            reason = explain(code, imported=True, detail={"reason": reason})
            self.assertIn("either side", reason["cause"])
            self.assertIn("maintainers", reason["actor"])
        self.assertIn("Renew", explain("tls-failed", detail={"reason": "expired"})["remedy"])
        self.assertIn("whole listing", explain("timed-out", detail={"reason": "whole-listing"})["cause"])
        self.assertIn("could not tell", explain("body-cut", detail={"reason": "end-not-shown"})["cause"])

    def test_only_checked_numeric_fields_can_appear(self):
        code = "status-not-200"
        self.assertIn("HTTP 404", explain(code, status=404)["cause"])
        for value in (False, 200, 429, 600, "404", "<private>"):
            self.assertEqual(explain(code, status=value), explain(code))
        code = "too-many-requests"
        for seconds in (0, 1, 60):
            result = explain(code, detail={"retry_after_seconds": seconds})
            self.assertIn(f"{seconds} second", result["remedy"])
        absent = explain(code, detail={"retry_after_seconds": None})
        self.assertIn("no waiting time", absent["cause"])
        for value in (-1, 10**100, True, 2.5, "60", "<private>"):
            self.assertEqual(explain(code, detail={"retry_after_seconds": value}), explain(code))

    def test_unknown_code_cannot_become_public_text(self):
        with self.assertRaises(KeyError):
            explain("unrecognized")

    def test_no_response_does_not_blame_the_publisher(self):
        for code in ("address-query", "connect-failed", "host-not-found", "open-limit", "status-not-200"):
            self.assertEqual(explain(code)["where"], "The catalog received no ontology file.")
        self.assertNotIn("correct the address", explain("open-limit")["actor"])
        reason = explain("status-not-200", status=404)
        self.assertEqual(reason["where"], "The catalog received no ontology file.")
        self.assertIn("not found", reason["cause"])
        self.assertIn("cannot tell why", reason["remedy"])
        self.assertIn("submitter", reason["actor"])
        self.assertIn("correct the import", explain("status-not-200", imported=True, status=404)["actor"])
        # This sentence gives only what the server asked for.
        long = explain("too-many-requests", detail={"retry_after_seconds": 999999999})["remedy"]
        self.assertIn("Allow at least 999999999 seconds", long)
        self.assertNotIn("seven days", long)
