"""The actor follows the actual request. Historical advice stays in the saved stop."""

from copy import deepcopy
from unittest import TestCase

from ontology_catalog import exchange, pages, reading
from ontology_catalog.stops import explain
from tests.practice import ORIGIN, ROOT, Practice


class CheckAdvice(TestCase):
    def test_page_and_list_name_publisher_for_a_web_page_at_an_unentered_address(self):
        source = Practice()
        source.routes[ROOT] = 200, b"<!doctype html><html><title>Page</title></html>"
        check = reading.inspect(ROOT, source)
        saved = deepcopy(check)
        entered = ORIGIN + "/entered"
        submitted = dict(ontology_iri=ORIGIN + "/other")
        for field, values in (("alternate", dict(submitted=submitted, listed_address=entered)),
                              ("latest", dict(moves=[dict(first_check=2)], listed_address=ROOT,
                                              last_successful=None, listed=dict(check, **submitted)))):
            with self.subTest(field=field):
                row = dict(values, key="oc-qvr40m47", address=entered, **{field: check})
                note, = exchange.public_readings(row)[field]["limitations"]
                self.assertIn("publisher", note["actor"])
                self.assertIn("publisher", note["remedy"])
                self.assertNotIn("submitter", str(note))
                self.assertIn(note["remedy"], pages._stop_text(check["stop"], row=row, reading=check))
                self.assertEqual(check, saved)
        direct = exchange.public_readings(dict(address=ROOT, submitted=check))
        self.assertIn("submitter", direct["submitted"]["limitations"][0]["actor"])

    def test_no_request_at_an_ontology_iri_with_a_query(self):
        check = reading.reading([], stop=explain("address-query"))
        row = dict(address=ROOT, submitted=dict(ontology_iri=ROOT + "?q"), alternate=check)
        note, = exchange.public_readings(row)["alternate"]["limitations"]
        self.assertIn("publisher", note["actor"])
        self.assertNotIn("submitter", str(note))

    def test_a_pause_requires_no_action_and_only_a_listing_gets_a_scheduled_retry(self):
        check = reading.reading([], stop=explain("retry-later"))
        for key in ("oc-qvr40m47", None):
            row = dict(address=ROOT, key=key, latest=check)
            public = exchange.public_readings(row)["latest"]
            note, = public["limitations"]
            self.assertIn("Nobody needs to act", note["actor"])
            self.assertIn("server", note["actor"])
            self.assertEqual("catalog will check again" in note["remedy"], bool(key))
            self.assertEqual(public["stop"], check["stop"])
