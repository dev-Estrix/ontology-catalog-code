"""Check the separate IRI panel itself, without borrowing advice from the evidence below it."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import accept, exchange, pages, reading, stops
from tests.test_pages import Markup, matching_report, reading as sample


class LimitSurfaces(TestCase):
    def compare(self, alternate, codes):
        address = "https://example.org/submitted"
        first = sample(1, None)
        first["imports"] = []
        first["documents"][0]["asked"] = address
        args = SimpleNamespace(data=Path("example"), records=None)
        with patch.object(accept, "save") as save, patch.object(accept, "submissions", return_value={}):
            reply = accept._intake(args, dict(number=12, skip=None), [({"address": address}, first, alternate)])
        item = json.loads(json.dumps(save.call_args.args[1]))
        self.check_views(item, codes, pages.submission(item), reply)
        listed = dict(item, key="oc-qw234567", listed=item["latest"], change="unchanged")
        # The scheduled retry policy can change after approval. Compare each state to its own list.
        self.check_views(listed, codes, pages.listing(listed))

    def check_views(self, item, codes, html, reply=None):
        notes = exchange.public_readings(item)["alternate"]["limitations"]
        self.assertEqual([n["code"] for n in notes], codes)
        panel = html.split("<h2>Check at the ontology IRI</h2>", 1)[1].split("</aside>", 1)[0]
        views = {"submission" if reply else "listing": Markup(panel).text}
        if reply:
            views["reply"] = reply.replace("`", "")
        if item["listed_address"] == item["address"]:
            views["separate check"] = pages.separate_result(item)
            if item["key"]:
                views["list card"] = Markup(pages.home([item])).text

        for note in notes:
            for view, text in views.items():
                with self.subTest(view=view, code=note["code"]):
                    step, actor = note["remedy"], note["actor"]
                    self.assertTrue(step and actor)
                    self.assertNotRegex(text, r"(?:^|[.] )(?:The publisher|The catalog maintainers)[.](?: |$)")
                    self.assertIn(step, text)
                    # The step can name the responsible parties in full.
                    if actor not in text:
                        parties = actor.rstrip(".").lower().split(" and ")
                        for party in parties:
                            self.assertIn(party.removeprefix("the "), step.lower())
                    if len(notes) > 1:
                        self.assertIn(note["cause"], text)

    def test_each_stop_through_the_panel_issue_answer_and_api_list(self):
        # Exercise the wording even for stops normally recorded on different checks.
        for code in stops._STOPS:
            with self.subTest(stop=code):
                check = reading.reading([], stop=stops.explain(code), fault=code == "catalog-error")
                self.compare(check, [code])

    def test_unread_statements_and_missing_declarations_in_the_same_file(self):
        for same in (True, False):
            with self.subTest(same=same):
                check = sample(2, None, "incomplete")
                check.update(imports=[], stop=stops.explain("axiom-unparsed"))
                check["documents"][0]["sha256"] = "8" * 64
                if not same:
                    check["ontology_iri"] += "/other"
                check["owl"] = matching_report(check)
                check["owl"]["code"] = "axiom-unparsed"
                check["owl"]["documents"][0].update(unparsed=2, undeclared_annotations=21)
                self.compare(check, ["axiom-unparsed", "axiom-guessed"])

    def test_large_separate_check_bounds_the_reply_opening_and_card(self):
        first = sample(1, None)
        address = "https://example.org/submitted"
        first.update(imports=[])
        first["documents"][0]["asked"] = address
        alt = sample(2, None, "incomplete")
        files = [f"https://example.org/import-{i:02d}" for i in range(1, 99)]
        alt.update(ontology_iri="https://example.org/other", imports=files, stop=stops.explain("axiom-unparsed"))
        for iri in files:
            alt["documents"].append(dict(alt["documents"][0], asked=iri, answered=iri, ontology_iri=iri,
                                         syntax="Turtle", version_iri=None, imports=[], depth=1))
        alt["owl"] = matching_report(alt)
        alt["owl"]["code"] = "axiom-unparsed"
        for report in alt["owl"]["documents"]:
            report.update(unparsed=1234, undeclared_annotations=34, guessed_annotations=12, guessed=12)
        args = SimpleNamespace(data=Path("example"), records=None)
        with patch.object(accept, "save") as save, patch.object(accept, "submissions", return_value={}):
            reply = accept._intake(args, dict(number=12, skip=None), [({"address": address}, first, alt)])
        item = json.loads(json.dumps(save.call_args.args[1]))
        self.assertEqual(len(pages.limitations(item["alternate"], item)), 198)
        listed = dict(item, key="oc-qw234567", listed=item["latest"], change="unchanged")
        card = Markup(pages.home([listed])).text
        html = pages.listing(listed)
        opening = Markup(html.split("<h2>Check at the ontology IRI</h2>", 1)[0]).text
        panel = Markup(html.split("<h2>Check at the ontology IRI</h2>", 1)[1].split("</aside>", 1)[0]).text
        self.assertIn("Imported file 98 · " + files[-1], panel)
        self.assertEqual(panel.count("Next step"), 198)
        for view in (reply, opening, card):
            self.assertLess(len(view), 8000)
            self.assertIn("Requested file at the ontology IRI · " + first["ontology_iri"], view.replace("`", ""))
            self.assertIn("Imported file 1 · " + files[0], view.replace("`", ""))
            self.assertNotIn(files[1], view)
            self.assertIn("The submission page gives 195 more limitations from this check.", view)

    def test_separate_check_leads_with_the_stop_before_truncating(self):
        first = sample(1, None)
        address = "https://example.org/submitted"
        first.update(imports=[])
        first["documents"][0]["asked"] = address
        alt = sample(2, None, "incomplete")
        alt.update(ontology_iri="https://example.org/other",
                   imports=[f"https://example.org/import-{i}" for i in range(1, 5)])
        for i, iri in enumerate(alt["imports"][:3], 1):
            doc = dict(asked=iri, depth=1, status=404)
            doc["stop"] = stops.at_document(stops.explain("status-not-200", imported=True, status=404), doc, i)
            alt["documents"].append(doc)
        alt["stop"] = stops.collection_stop(stops.explain("scope-time", imported=True), alt["documents"])
        args = SimpleNamespace(data=Path("example"), records=None)
        with patch.object(accept, "save") as save, patch.object(accept, "submissions", return_value={}):
            reply = accept._intake(args, dict(number=12, skip=None), [({"address": address}, first, alt)])
        item = save.call_args.args[1]
        listed = dict(item, key="oc-qw234567", listed=item["latest"], change="unchanged")
        notes = exchange.public_readings(listed)["alternate"]["limitations"]
        self.assertEqual([n["code"] for n in notes], ["status-not-200"] * 3 + ["scope-time"])
        opening = pages.listing(listed).split("<h2>Check at the ontology IRI</h2>", 1)[0]
        for view in (reply, Markup(opening).text, Markup(pages.home([listed])).text):
            self.assertIn(notes[-1]["cause"], view)
            self.assertIn(notes[-1]["remedy"], view)
            self.assertLess(view.index(notes[-1]["remedy"]), view.index(alt["imports"][0]))
            self.assertIn(alt["imports"][1], view)
            self.assertNotIn(alt["imports"][2], view)
            self.assertIn("The submission page gives 1 more limitation from this check.", view)

    def test_two_failed_imports_are_named_in_the_issue_and_card(self):
        check = sample(1, None, "incomplete")
        problem = stops.explain("status-not-200", imported=True, status=404)
        check.update(stop=problem, imports=["https://example.org/a", "https://example.org/b"])
        for iri in check["imports"]:
            check["documents"].append(dict(asked=iri, depth=1, status=404, stop=problem))
        item = dict(submitted=sample(1, None), latest=sample(1, None), alternate=check,
                    listed_address="https://example.org/start", address="https://example.org/start")
        for issue in (True, False):
            text = pages.separate_result(item, issue=issue)
            for i, iri in enumerate(check["imports"], 1):
                self.assertIn(f"Imported file {i} · " + iri, text.replace("`", ""))
            self.assertEqual(text.count("HTTP 404"), 2)
