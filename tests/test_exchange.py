"""Contract checks for the listing API using only invented facts."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest

from ontology_catalog import exchange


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
    later = dict(reading, checked_at="2026-01-03T08:00:00Z", version_iri=iri + "/v2")
    stopped = {
        "checked_at": "2026-01-04T08:00:00Z", "outcome": "refused",
        "stop": {"code": "status-not-200"}, "documents": [],
    }
    return {
        "key": "oc-hjm34571", "number": 8, "name": title, "former_ids": ["marsh"],
        "name_source": "dcterms:title", "practice": False, "status": "listed",
        "day_added": "2026-01-02", "address": iri + ".ttl", "listed_address": iri,
        "listed": reading, "last_successful": later, "latest": stopped, "change": "root",
        "submitted": reading, "alternate": None, "history": [stopped],
    }


class ExchangeTests(unittest.TestCase):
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
                      "history", "change", "address", "listed_address", "number"):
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
        summary, = exchange.index([row], None, "")["ontologies"]
        self.assertEqual(summary["absent"], {"ontology_iri": "not_stated", "version_iri": "not_stated"})
        self.assertIsNone(summary["ontology_iri"])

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
        self.assertIsNone(result["imports"][0]["loaded"])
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

        row["latest"].update(outcome="incomplete", stop={"code": "status-not-200"})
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
        self.assertNotIn("the first unsuccessful retry", limits)
        self.assertIn("pending_iri_stop_at", limits)
        self.assertIn("unchanged when the listed reading is the only one", limits)
        self.assertIn("last_successful null until a curator lists", limits)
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
        self.assertIn("stop keeps the explanation recorded at the time of the check", limits)
        self.assertIn("axiom-guessed or axiom-unparsed can also contain a disagreement", limits)
        self.assertIn("document_indices to match each entry in owl.documents", limits)
        self.assertIn("ontology_iri, version_iri and imports", limits)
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
        for item in (dict(row, key=None), dict(row, duplicate_of=2), dict(row, listed=None)):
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
        for label in ("checks", "indicators", "family", "receipt", "license"):
            self.assertNotIn(label, item)
            self.assertIn(label, info["not_yet_provided"]["entry"])
        self.assertNotIn("schema_version", info["not_yet_provided"]["index"])
        self.assertNotIn("term_search", index)
        self.assertIn("term_search", info["not_yet_provided"]["index"])
        self.assertEqual(index["ontologies"], [])
