"""Each reading explains the limits of the files that it actually checked."""

from copy import deepcopy
from unittest import TestCase

from ontology_catalog import pages, stops
from tests.practice import ORIGIN, ROOT, turtle
from tests.test_as_entered import Forest
from tests.test_pages import Markup, matching_report, row


def evidence_text(html, anchor):
    panel = html.split(f'<summary id="evidence-{anchor}">', 1)[1].split("</details>", 1)[0]
    return Markup(panel).text


class SubmittedImport(Forest, TestCase):
    def test_import_limit_at_the_submitted_address_survives_listing_elsewhere(self):
        entered = ORIGIN + "/entered"
        imports = [ORIGIN + f"/copy-{i}" for i in range(1, 7)]
        self.source.routes = {entered: (200, turtle(ROOT, imports[:1])), ROOT: (200, turtle(ROOT))}
        for left, right in zip(imports, imports[1:]):
            self.source.routes[left] = 200, turtle(left, [right])
        self.on(1, self.submit, 1, entered)
        key = self.on(1, self.approve, 1, entered)
        item = self.row(key)
        self.assertEqual(item["listed_address"], ROOT)
        stop = item["submitted"]["stop"]
        self.assertEqual(stop["code"], "import-limit")
        finding, = pages.limitations(item["submitted"])
        self.assertEqual((finding["document_index"], finding["asked"]), (5, imports[4]))
        site = self.site("limited")
        for path in (f"ontologies/{key}", "submissions/1"):
            html = (site / path / "index.html").read_text()
            early = evidence_text(html, "earlier-reading-at-the-submitted-address")
            for phrase in ("Imported file 5 · " + imports[4], "listing the imports of imported file 5",
                           stop["cause"], stop["remedy"], stop["actor"]):
                self.assertIn(phrase, early)
            self.assertNotIn(stop["cause"], evidence_text(html, "listed-reading"))


class TwoCopies(TestCase):
    def test_each_finding_names_the_copy_and_the_request_in_its_own_panel(self):
        # Like 38 and 46, two different sets of bytes with the same limitation.
        item = row()
        alternate = item["listed"]
        iri, entered = item["address"], ORIGIN + "/entered"
        alternate.update(outcome="incomplete", imports=[], stop=stops.explain("axiom-unparsed"))
        alternate["stop"]["where"] = "The check read every file and found this in the submitted file."
        alternate["owl"] = matching_report(alternate)
        alternate["owl"]["documents"][0].update(unparsed=5)
        submitted = deepcopy(alternate)
        submitted["documents"][0].update(asked=entered, answered=entered, sha256="a" * 64)
        item.update(address=entered, listed_address=iri, submitted=submitted, alternate=alternate)
        for render in (pages.submission, pages.listing):
            html = render(item)
            panel = html.split("<h2>Check at the ontology IRI</h2>", 1)[1].split("</aside>", 1)[0]
            # The panel explains each limitation. The two evidence sections
            # also name the file in the account of the saved stop.
            summary = Markup(panel).text
            separate = evidence_text(html, "check-at-the-ontology-iri")
            listed = evidence_text(html, "listed-reading")
            self.assertIn("limitation in the file at the ontology IRI.", summary)
            self.assertEqual(summary.split().count(iri), 1)
            self.assertNotIn("limitation in the main file", summary)
            self.assertIn("left 5 RDF statements unread", summary)
            for section in (separate, listed):
                self.assertIn("found this in the file at the ontology IRI", section)
                self.assertIn("Main file · " + iri, section)
                self.assertIn("Recorded at this check · " + alternate["stop"]["cause"], section)
                self.assertIn("Advice recorded at this check · " + alternate["stop"]["remedy"], section)
                self.assertNotIn("Next step", section)
            for section in (summary, separate, listed):
                self.assertNotIn("Main file · " + entered, section)
            earlier = evidence_text(html, "earlier-reading-at-the-submitted-address")
            self.assertIn("Main file · " + entered, earlier)
            self.assertNotIn("found this in the file at the ontology IRI", earlier)


class EarlierSteps(TestCase):
    def test_failed_followup_keeps_each_earlier_step_in_its_own_evidence(self):
        from tests.test_visitor_followup import missing

        item = row()
        first = item["listed"]
        first.update(outcome="incomplete", stop=stops.explain("axiom-unparsed"))
        first["documents"].append(dict(first["documents"][0], asked=first["imports"][0],
                                       answered=first["imports"][0], imports=[], depth=1,
                                       syntax="Turtle", version_iri=None, ontology_iri=first["imports"][0]))
        first["owl"] = matching_report(first)
        main, imported = first["owl"]["documents"]
        main.update(unparsed=14, guessed_annotations=2)
        imported.update(guessed_annotations=3)
        item["latest"] = missing(item["address"])
        notes = pages.limitations(first, item)
        self.assertEqual(len(notes), 3)
        for render in (pages.listing, pages.submission):
            html = render(item)
            for title in ("listed-reading", "last-successful-reading"):
                earlier = evidence_text(html, title)
                for note in notes:
                    for field in ("cause", "remedy"):
                        self.assertIn(note[field], earlier)
                self.assertIn("Advice recorded at this check", earlier)
                self.assertIn("The catalog maintainers can check", earlier)
            self.assertNotIn("14 RDF statements", evidence_text(html, "latest-attempt"))

    def test_withdrawn_listing_keeps_the_steps_for_its_latest_attempt(self):
        item = row()
        latest = deepcopy(item["listed"])
        latest.update(outcome="incomplete", imports=[], stop=stops.explain("axiom-guessed"))
        latest["owl"] = matching_report(latest)
        latest["owl"]["documents"][0].update(undeclared_annotations=1)
        item.update(status="withdrawn", withdrawn_reason="Retired", latest=latest)
        note, = pages.limitations(latest, item)
        for render in (pages.listing, pages.submission):
            html = render(item)
            self.assertIn(note["remedy"], evidence_text(html, "latest-attempt"))
            self.assertNotIn(note["remedy"], evidence_text(html, "listed-reading"))
