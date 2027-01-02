"""Contract checks for the listing API using only invented facts."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest

from ontology_catalog import exchange
from ontology_catalog.stops import explain


def entry():
    iri = "https://example.org/marsh"
    dependency = "https://example.org/water"
    title = "Marais d’été"
    reading = {
        "checked_at": "2026-01-02T08:00:00Z", "outcome": "complete",
        "ontology_iri": iri, "version_iri": iri + "/v1", "imports": [dependency + "#"],
        "title": title, "title_property": "dcterms:title", "syntax": "Turtle",
        "documents": [
            {"asked": iri, "answered": iri + ".ttl", "sha256": "a" * 64, "status": 200,
             "syntax": "Turtle", "bytes": 100, "accept": "text/turtle"},
            {"asked": dependency, "answered": dependency + ".owl", "sha256": "b" * 64, "status": 200,
             "syntax": "OWL/XML", "bytes": 80, "ontology_iri": dependency},
        ],
        "owl": {"documents": [{"axioms": 5, "logical_axioms": 0}],
                "with_imports": True, "closure_axioms": 8},
    }
    later = dict(deepcopy(reading), checked_at="2026-01-03T08:00:00Z", version_iri=iri + "/v2")
    later["documents"][0]["sha256"] = "c" * 64
    stopped = {
        "checked_at": "2026-01-04T08:00:00Z", "outcome": "refused",
        "stop": explain("status-not-200", status=404), "documents": [],
    }
    return {
        "key": "oc-hjm34571", "number": 8, "name": title, "former_ids": ["marsh"],
        "name_source": "dcterms:title", "practice": False, "status": "listed",
        "day_added": "2026-01-02", "address": iri + ".ttl", "listed_address": iri,
        "listed": reading, "last_successful": later, "latest": stopped, "change": "root",
        "compared_at": later["checked_at"], "submitted": reading, "alternate": None, "history": [stopped],
    }


def stopped_entry():
    row = entry()
    root = dict(row["listed"]["documents"][0], syntax=None)
    reading = {
        "checked_at": row["listed"]["checked_at"], "outcome": "refused",
        "stop": explain("parse-failed"), "syntax": None, "documents": [root],
        "ontology_iri": None, "version_iri": None, "title": None, "imports": [],
    }
    row.update(name="marsh", name_source="address", listed=reading, latest=reading, submitted=reading,
               last_successful=None, change="main-unchanged", compared_at=reading["checked_at"],
               history=[{"received": True, "read": False}])
    return row


class ExchangeTests(unittest.TestCase):
    def test_import_closure_note_distinguishes_absence_from_null(self):
        note = " ".join(exchange.about()["limits"])
        for text in ("catalog_name is present only when catalog_id is set",
                     "link.entry_name is present only when link.entry is set",
                     "received is null only when listed.documents has no record for the target",
                     "a received object even when the catalog sent no request"):
            self.assertIn(text, note)

    def test_data_license_is_text_on_the_index_alone(self):
        index = exchange.index([entry()], None, "")
        self.assertEqual(index["data_license"],
                         "CC0 1.0 Universal (CC0-1.0) https://creativecommons.org/publicdomain/zero/1.0/")
        self.assertNotIn("data_license", exchange.about()["not_yet_provided"]["index"])
        self.assertNotIn("data_license", index["ontologies"][0])
        self.assertNotIn("data_license", exchange.listing(entry()))

    def test_listing_and_main_file_comparison_limits(self):
        info = exchange.about()
        for phrase in ("file in any format", "web page", "empty response", "interrupted transfer"):
            self.assertIn(phrase, info["scope"]["status"])
        self.assertIn("different version IRI from the same bytes", " ".join(info["limits"]))

    def test_metadata_is_sourced_and_kept_separate_from_later_attempts(self):
        row = entry()
        item = exchange.listing(row)
        self.assertEqual(item["id"], row["key"])
        self.assertEqual(item["former_ids"], ["marsh"])
        self.assertEqual(item["added"], {"date": "2026-01-02", "source": "act", "by": None})
        self.assertEqual(item["name"], {
            "source": "header", "property": "dcterms:title", "value": "Marais d’été",
            "alternatives": [], "disagreement": False,
        })
        self.assertEqual(item["ontology_iri"]["value"], row["listed_address"])
        self.assertEqual(item["version_iri"], item["version"]["iri"])
        self.assertEqual(item["version_iri"]["value"], row["listed"]["version_iri"])
        self.assertEqual(item["inspected_at"], row["latest"]["checked_at"])
        for field in ("listed", "last_successful", "latest", "submitted", "alternate",
                      "history", "change", "compared_at", "address", "listed_address", "number"):
            if field in ("listed", "last_successful", "latest", "submitted"):
                public = dict(item[field])
                limits = public.pop("limitations")
                self.assertEqual([part["code"] for part in limits],
                                 ["status-not-200"] if field == "latest" else [])
                self.assertEqual(public, row[field])
            else:
                self.assertEqual(item[field], row[field])
        item["history"].clear()
        self.assertEqual(len(row["history"]), 1)

    def test_index_and_record_are_bound_by_the_exact_published_bytes(self):
        row = entry()
        original = deepcopy(row)
        root = "https://example.org/demo"
        run = {"checked_at": row["latest"]["checked_at"], "checked": 1, "not_checked": 0}
        result = exchange.index([row], run, root)
        self.assertEqual(result["catalog"]["api_base"], root + "/api/v1/")
        self.assertEqual(result["catalog"]["name"], result["name"])
        self.assertEqual(result["run"], run)
        self.assertEqual(result["schema_version"], "1.0")
        self.assertNotIn("artifacts", result)
        self.assertNotIn("artifacts", result["counts"])
        summary, = result["ontologies"]
        for field in ("artifact_url", "artifact_size", "artifact_sha256"):
            self.assertNotIn(field, summary)
        self.assertEqual(summary["url"], root + "/ontologies/oc-hjm34571/")
        self.assertEqual(summary["entry_url"], root + "/api/v1/ontologies/oc-hjm34571.json")
        detail = exchange.listing(row)
        for field in ("name", "ontology_iri", "version_iri"):
            self.assertEqual(summary[field], detail[field]["value"])
        self.assertEqual(summary["added"], detail["added"]["date"])
        self.assertEqual(summary["inspected_at"], detail["inspected_at"])
        for field in ("change", "compared_at"):
            self.assertEqual(summary[field], detail[field])
        encoded = (json.dumps(detail, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
        self.assertEqual(summary["entry_size"], len(encoded))
        self.assertEqual(summary["entry_sha256"], sha256(encoded).hexdigest())
        self.assertEqual(row, original)

    def test_practice_entries_stay_in_the_index_but_out_of_all_collection_counts(self):
        real = entry()
        example = dict(entry(), key="oc-xyz78959", number=9, practice=True)
        result = exchange.index([real, example], None, "https://example.org/")
        self.assertEqual(len(result["ontologies"]), 2)
        self.assertEqual(result["counts"]["ontologies"], 1)
        self.assertEqual(result["counts"]["distributions"], 1)
        self.assertEqual(result["counts"]["by_serialization"], {"Turtle": 1})
        self.assertEqual(result["counts"]["by_listing_status"], {"listed": 1, "withdrawn": 0})
        self.assertEqual(result["practice_count"], 1)
        self.assertEqual(result["count"], 1)
        self.assertEqual(exchange.index([example], None, "")["count"], 0)
        self.assertIsNone(result["run"])

    def test_no_header_uses_address_name_and_null_identifiers(self):
        row = entry()
        row.update(name="marsh", name_source="address")
        row["listed"].update(ontology_iri=None, version_iri=None, title=None, title_property=None)
        item = exchange.listing(row)
        self.assertEqual(item["name"]["source"], "rule")
        self.assertIsNone(item["name"]["property"])
        self.assertIsNone(item["ontology_iri"])
        self.assertIsNone(item["version_iri"])
        self.assertEqual(item["not_stated"], ["ontology_iri", "version_iri"])
        self.assertEqual(item["not_read"], [])
        summary, = exchange.index([row], None, "")["ontologies"]
        self.assertEqual(summary["absent"], {"ontology_iri": "not_stated", "version_iri": "not_stated"})
        self.assertIsNone(summary["ontology_iri"])

    def test_received_file_with_a_parse_stop_is_listed_with_unknown_identifiers(self):
        row = stopped_entry()
        item = exchange.listing(row)
        self.assertEqual(item["status"], "listed")
        self.assertEqual(item["distributions"][0]["source"]["outcome"], "yes")
        self.assertEqual(item["not_read"], ["ontology_iri", "version_iri"])
        self.assertEqual(item["not_stated"], [])
        self.assertEqual(item["statistics"], {"file": None, "closure": None})
        self.assertIsNone(item["last_successful"])
        self.assertEqual(item["change"], "main-unchanged")
        self.assertEqual(item["compared_at"], item["listed"]["checked_at"])
        self.assertEqual(item["listed"]["stop"], explain("parse-failed"))
        self.assertEqual(item["history"], [{"received": True, "read": False}])
        result = exchange.index([row], None, "")
        self.assertEqual(result["counts"]["ontologies"], 1)
        self.assertEqual(result["counts"]["by_serialization"], {"not-read": 1})
        summary, = result["ontologies"]
        self.assertEqual(summary["absent"], {"ontology_iri": "not_read", "version_iri": "not_read"})
        for scope in ("listed", "latest"):
            self.assertEqual(summary[scope + "_outcome"], "refused")
            self.assertEqual(summary[scope + "_stop_code"], "parse-failed")

    def test_unselected_headers_do_not_make_identifiers_absent_from_the_file(self):
        row = entry()
        check = row["listed"]
        check.update(ontology_iri=None, version_iri=None, other_headers=["urn:test:a", "urn:test:b"])
        item = exchange.listing(row)
        self.assertEqual(item["not_stated"], [])
        self.assertEqual(item["not_read"], ["ontology_iri", "version_iri"])
        self.assertEqual(item["listed"]["other_headers"], check["other_headers"])

    def test_missing_import_preserves_file_counts_and_the_failed_request(self):
        row = entry()
        check = row["listed"]
        stop = explain("status-not-200", status=404, imported=True)
        check.update(outcome="incomplete", stop=stop)
        check["documents"][1].update(status=404, sha256=None, bytes=None, syntax=None, ontology_iri=None, stop=stop)
        check["owl"].update(with_imports=False, closure_axioms=None)
        row.update(last_successful=None, change="main-unchanged", latest=check, compared_at=check["checked_at"])
        item = exchange.listing(row)
        self.assertEqual(item["listed"]["stop"], stop)
        self.assertEqual(item["listed"]["limitations"][0]["where"],
                         "The catalog did not receive imported file 1 (https://example.org/water).")
        dependency, = item["imports"]
        self.assertEqual(dependency["status"], 404)
        self.assertIsNone(dependency["sha256"])
        self.assertIs(dependency["loaded"], False)
        self.assertIs(dependency["received"]["loaded"], False)
        self.assertEqual(item["statistics"]["file"]["axioms"], 5)
        self.assertIsNone(item["statistics"]["closure"])
        summary, = exchange.index([row], None, "")["ontologies"]
        self.assertEqual(summary["listed_outcome"], "incomplete")
        self.assertEqual(summary["listed_stop_code"], "status-not-200")

    def test_identifier_disagreement_keeps_both_readers_and_the_listing(self):
        row = entry()
        check = row["listed"]
        check.update(outcome="incomplete", stop=explain("reader-disagreement"))
        report, = check["owl"]["documents"]
        report.update(ontology_iri=check["ontology_iri"], version_iri="urn:test:other", imports=check["imports"])
        row.update(last_successful=None, change="main-unchanged", latest=check, compared_at=check["checked_at"])
        item = exchange.listing(row)
        limited = item["listed"].copy()
        problem, = limited.pop("limitations")
        self.assertEqual(limited, check)
        self.assertEqual(problem["code"], "reader-disagreement")
        self.assertEqual(problem["document_index"], 0)
        self.assertIn("https://example.org/marsh", problem["where"])
        self.assertEqual(item["version_iri"]["value"], check["version_iri"])
        self.assertTrue(item["version_iri"]["disagreement"])
        self.assertFalse(item["ontology_iri"]["disagreement"])
        summary, = exchange.index([row], None, "")["ontologies"]
        self.assertEqual(summary["status"], "listed")
        self.assertEqual(summary["listed_stop_code"], "reader-disagreement")

        # A disagreement over imports does not turn a choice of another header
        # into a disagreement over the identifiers.
        check["other_headers"] = ["urn:test:b"]
        report.update(ontology_iri="urn:test:b", imports=[])
        item = exchange.listing(row)
        self.assertFalse(item["ontology_iri"]["disagreement"])
        self.assertFalse(item["version_iri"]["disagreement"])
        self.assertEqual(item["listed"]["stop"]["code"], "reader-disagreement")

    def test_recovery_retains_the_listed_stop_and_first_file(self):
        row = stopped_entry()
        before = exchange.listing(row)
        later = entry()["last_successful"]
        later.update(ontology_iri=None, version_iri=None)
        row.update(latest=later, last_successful=later, change="root", compared_at=later["checked_at"])
        row["history"].append({"received": True, "read": True})
        after = exchange.listing(row)
        for field in ("id", "name", "listed", "distributions", "not_read", "statistics"):
            self.assertEqual(after[field], before[field])
        self.assertEqual(after["last_successful"], dict(later, limitations=[]))
        self.assertEqual([event["read"] for event in after["history"]], [False, True])
        summary, = exchange.index([row], None, "")["ontologies"]
        self.assertEqual(summary["inspected_at"], later["checked_at"])
        self.assertEqual(summary["compared_at"], later["checked_at"])
        self.assertEqual(summary["change"], "root")
        self.assertEqual(summary["listed_stop_code"], "parse-failed")
        self.assertEqual(summary["latest_outcome"], "complete")
        self.assertIsNone(summary["latest_stop_code"])

    def test_comparison_can_rest_on_a_partial_check_between_an_older_success_and_an_outage(self):
        row = stopped_entry()
        older = entry()["listed"]
        older["checked_at"] = "2026-01-01T08:00:00Z"
        row.update(last_successful=older, latest=entry()["latest"], compared_at="2026-01-03T08:00:00Z")
        for change in ("main-unchanged", "root"):
            with self.subTest(change=change):
                row["change"] = change
                summary, = exchange.index([row], None, "")["ontologies"]
                for data in (exchange.listing(row), summary):
                    self.assertEqual(data["change"], change)
                    self.assertEqual(data["compared_at"], "2026-01-03T08:00:00Z")
                    self.assertEqual(data["inspected_at"], row["latest"]["checked_at"])
                self.assertEqual(exchange.listing(row)["last_successful"], dict(older, limitations=[]))

    def test_later_full_reading_of_the_same_main_file_has_its_own_result(self):
        row = entry()
        later = dict(deepcopy(row["listed"]), checked_at="2026-01-03T08:00:00Z")
        row["listed"].update(outcome="incomplete", stop=explain("status-not-200", status=404, imported=True))
        row["listed"]["documents"][1].update(status=404, sha256=None, bytes=None, syntax=None, ontology_iri=None)
        row["listed"]["owl"].update(with_imports=False, closure_axioms=None)
        row.update(last_successful=later, change="read-since-listing", compared_at=later["checked_at"])
        summary, = exchange.index([row], None, "")["ontologies"]
        self.assertEqual(summary["change"], "read-since-listing")
        self.assertEqual(summary["compared_at"], later["checked_at"])
        self.assertEqual(summary["latest_outcome"], "refused")
        self.assertEqual(exchange.listing(row)["change"], "read-since-listing")

    def test_imports_use_their_own_doc_and_statistics_distinguish_missing_from_zero(self):
        row = entry()
        result = exchange.listing(row)
        dependency, = result["imports"]
        self.assertEqual(dependency["iri"], "https://example.org/water#")
        self.assertTrue(dependency["loaded"])
        self.assertEqual(dependency["sha256"], "b" * 64)
        self.assertEqual(dependency["received"]["size"], 80)
        self.assertEqual(result["statistics"], {
            "file": {"axioms": 5, "logical_axioms": 0}, "closure": {"axioms": 8},
        })
        row["listed"]["owl"] = None
        self.assertIsNone(exchange.listing(row)["imports"][0]["loaded"])
        row["listed"]["documents"].pop()
        result = exchange.listing(row)
        self.assertIs(result["imports"][0]["loaded"], False)
        self.assertIsNone(result["imports"][0]["received"])
        self.assertEqual(result["statistics"], {"file": None, "closure": None})

    def test_each_reading_keeps_its_own_import_version_and_digest(self):
        row = entry()
        expected = {}
        for i, field in enumerate(("submitted", "alternate", "listed", "last_successful", "latest"), 1):
            reading = deepcopy(row["listed"])
            doc = reading["documents"][1]
            doc.update(version_iri=f"{doc['asked']}/v{i}", sha256=str(i) * 64)
            expected[field] = (doc["version_iri"], doc["sha256"])
            row[field] = reading
        result = exchange.listing(row)
        for field, pair in expected.items():
            with self.subTest(reading=field):
                doc = result[field]["documents"][1]
                self.assertEqual((doc["version_iri"], doc["sha256"]), pair)
        received = result["imports"][0]["received"]
        self.assertEqual((received["declares"]["version_iri"], received["sha256"]), expected["listed"])

        row["latest"].update(outcome="incomplete",
                             stop=explain("status-not-200", status=404, imported=True))
        row["latest"]["owl"].update(with_imports=False, closure_axioms=None)
        failed = row["latest"]["documents"][1]
        failed.update(status=404, bytes=None, sha256=None, version_iri=None, syntax=None, ontology_iri=None)
        result = exchange.listing(row)
        doc = result["latest"]["documents"][1]
        self.assertIsNone(doc["version_iri"])
        self.assertIsNone(doc["sha256"])
        self.assertEqual(result["last_successful"]["documents"][1]["sha256"], expected["last_successful"][1])

    def test_about_explains_unlisted_submissions_and_history(self):
        limits = " ".join(exchange.about()["limits"])
        self.assertIn("key and listed are null", limits)
        self.assertIn("latest for the result", limits)
        self.assertIn("listed_address is a candidate address", limits)
        self.assertIn("previous_iri_stop_at is present, it dates the earlier of the two", limits)
        self.assertIn("If local_names is present on a document", limits)
        self.assertIn("a reference that looks like a path on one computer", limits)
        self.assertIn("If encoding is present on a document", limits)
        self.assertNotIn("the first unsuccessful retry", limits)
        self.assertIn("pending_iri_stop_at", limits)
        self.assertIn("unchanged when the listed reading is the only one", limits)
        self.assertIn("last_successful null until a curator lists", limits)
        self.assertIn("even when the check stops", limits)
        self.assertIn("file in any format", limits)
        self.assertIn("digest of the main response body, even for a web page or an empty response", limits)
        self.assertIn("null on a catalog error", limits)
        self.assertIn("When imported is false", limits)
        self.assertIn("last_successful stays null until a check supports comparison", limits)
        self.assertIn("Only an unlisted submission has a null change", limits)
        self.assertIn("compared_at dates the check behind change", limits)
        self.assertIn("last_successful is older or null", limits)
        self.assertIn("main-unchanged", limits)
        self.assertIn("read-since-listing", limits)
        self.assertIn("not_read means the header reader could not read or choose a header", limits)
        self.assertIn("version_iri and sha256", limits)
        self.assertIn("recorded_at is the time at which the catalog recorded the latest check", limits)
        self.assertIn("imports lists the recorded imports", limits)
        self.assertIn("After a catalog error, requests may have been made without a record", limits)
        self.assertIn("An event may give imports_as_in in place of imports", limits)
        self.assertIn("An event with neither field cannot establish which imports were checked", limits)
        self.assertIn("header_read", limits)
        self.assertIn("query_omitted", limits)
        self.assertIn("did not confirm that the whole file arrived", limits)
        self.assertIn("recorded no version IRI", limits)
        self.assertIn("skipped a header that declares one", limits)
        self.assertIn("reason gives the current explanation", limits)
        self.assertIn("stop keeps the recorded explanation", limits)
        self.assertIn("remove limitations", limits)
        self.assertIn("remove where_as_recorded", limits)
        self.assertIn("readings/<key>/<position>.json", limits)
        self.assertIn("In both imports and import_closure", limits)
        self.assertIn("axiom-guessed or axiom-unparsed can also contain a disagreement", limits)
        self.assertIn("document_indices to match each entry in owl.documents", limits)
        self.assertIn("ontology_iri, version_iri and imports", limits)
        self.assertIn("other_headers, the catalog compares only the imports", limits)
        self.assertIn("on the header reader alone", limits)
        self.assertIn("recorded as reader-disagreement keeps that result", limits)
        self.assertIn("event_sha256 covers all stored fields except itself", limits)
        self.assertIn("The records do not store it", limits)

    def test_withdrawal_is_explicit_in_both_records(self):
        row = dict(entry(), status="withdrawn", withdrawn_reason="The publisher retired this address.")
        result = exchange.index([row], None, "")
        self.assertEqual(result["counts"]["by_listing_status"], {"listed": 0, "withdrawn": 1})
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["practice_count"], 0)
        self.assertEqual(result["counts"]["by_serialization"], {})
        for doc in (exchange.listing(row), result["ontologies"][0]):
            self.assertEqual(doc["status"], "withdrawn")
            self.assertEqual(doc["withdrawn_reason"], row["withdrawn_reason"])

    def test_ineligible_and_duplicate_entries_are_refused(self):
        row = entry()
        for item in (dict(row, key=None), dict(row, duplicate_of=2), dict(row, listed=None),
                     dict(row, change=None), dict(row, compared_at=None)):
            with self.assertRaises(ValueError):
                exchange.listing(item)
        with self.assertRaises(ValueError):
            exchange.index([row, row], None, "")
        with self.assertRaises(ValueError):
            exchange.index([], None, "javascript:alert()")

    def test_omissions_are_named_and_never_turn_into_verdicts(self):
        info = exchange.about()
        self.assertNotIn("conformance_claimed", info)
        item = exchange.listing(entry())
        index = exchange.index([], None, "")
        for record in (index, item, info):
            self.assertEqual(record["non_endorsement"], record["notice"])
            self.assertIn("endorsement", record["notice"])
        self.assertNotIn("family", str(info))
        for field in ("import_closure", "imported_by", "imported_by_closure"):
            self.assertNotIn(field, info["not_yet_provided"]["entry"])
        for label in ("checks", "indicators", "receipt", "license"):
            self.assertNotIn(label, item)
            self.assertIn(label, info["not_yet_provided"]["entry"])
        self.assertNotIn("schema_version", info["not_yet_provided"]["index"])
        self.assertNotIn("term_search", index)
        self.assertIn("term_search", info["not_yet_provided"]["index"])
        self.assertEqual(index["ontologies"], [])
