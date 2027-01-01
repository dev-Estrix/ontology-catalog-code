"""Integration checks for the offline practice site."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import catalog, keys
from tests import preview


class PreviewTests(TestCase):
    def test_practice_site_and_command(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "preview"
            output = StringIO()
            with patch("sys.argv", ["tests.preview", "--out", str(out)]), redirect_stdout(output):
                preview.main()
            answer = json.loads(output.getvalue())
            self.assertTrue(answer["practice"] and answer["simulated"])
            self.assertIn("simulated", answer["reader"].lower())
            home = (out / answer["start"]).read_text(encoding="utf-8")
            index = json.loads((out / "api/v1/index.json").read_bytes())
            self.assertEqual(index["count"], 0)
            self.assertEqual(index["practice_count"], 4)
            self.assertEqual(index["unavailable_submissions"], [])
            self.assertTrue(index["simulated"])
            self.assertIn("4 practice entries attempted · 3 read · 1 not received", home)
            self.assertIn("addresses, dates and check scenarios are invented", home)
            self.assertIn("No file received at the latest check · submission #3", home)
            self.assertIn("File received again after one attempt that received none · submission #4", home)
            self.assertIn("It skips some daily checks", home)
            self.assertIn("run count excludes submissions awaiting review and entries listed after that run", home)
            self.assertNotIn("Recovered after a stop", home)
            self.assertEqual(len(index["run"]["read"]), 3)
            self.assertEqual(len(index["run"]["not_received"]), 1)
            for path in out.rglob("*.html"):
                page = path.read_text()
                self.assertNotIn("OWL API", page)
                self.assertIn("simulated", page[:page.index("<h1>")])
            rows = answer["examples"]
            self.assertEqual([row["number"] for row in rows], [1, 2, 3, 4, 5])
            self.assertEqual(len({row["key"] for row in rows}), 5)
            records = []
            for row in rows:
                number, key = row["number"], row["key"]
                path = f"submissions/{number}/index.html"
                self.assertIn(path, home)
                self.assertIn(row["scenario"], home)
                page = (out / path).read_text(encoding="utf-8")
                self.assertIn("simulated", page.lower())
                record = json.loads((out / f"api/v1/submissions/{number}.json").read_bytes())
                self.assertTrue(record["practice"] and record["simulated"])
                self.assertEqual(record["key"], key)
                if number == 5:
                    self.assertIsNone(key)
                    self.assertEqual(record["latest"]["outcome"], "complete")
                    self.assertIsNone(record["listed"])
                    continue
                self.assertTrue(keys.valid(key))
                self.assertNotIn(key[3:9], keys.reserved())
                listing = (out / f"ontologies/{key}/index.html").read_text(encoding="utf-8")
                self.assertIn("simulated", listing.lower())
                detail = json.loads((out / f"api/v1/ontologies/{key}.json").read_bytes())
                self.assertTrue(detail["practice"] and detail["simulated"])
                for event in detail["history"]:
                    record = listing.split(f'id="check-{event["ordinal"]}"', 1)[1].split("</details>", 1)[0]
                    if "imports_as_in" in event:
                        self.assertIn(f'href="#check-{event["imports_as_in"]}"', record)
                    for doc in event.get("imports", []):
                        self.assertIn(doc["asked"], record)
                        absent = "None recorded" if doc["header_read"] else "Unknown. No header reading."
                        self.assertIn(doc["version_iri"] or absent, record)
                        self.assertIn(doc["sha256"] or "No complete file confirmed", record)
                records.append(detail)
            matching, changed, stopped, recovered = records
            first = json.loads((out / "api/v1/submissions/1.json").read_bytes())
            first.update(latest=first["listed"], last_successful=first["listed"], history=first["history"][:1],
                         compared_at=first["listed"]["checked_at"], change="unchanged")
            with TemporaryDirectory() as blank:
                site = Path(blank)
                self.assertFalse(catalog._render([first], site, None, "", True))
                initial = (site / "index.html").read_text()
                self.assertIn("Listed, not checked again yet", initial)
                self.assertNotIn("Matches the listed reading", initial)
            self.assertEqual(matching["change"], "unchanged")
            self.assertEqual(matching["latest"]["fingerprint"], matching["listed"]["fingerprint"])
            self.assertEqual(changed["change"], "imports")
            before = changed["listed"]["documents"]
            after = changed["latest"]["documents"]
            self.assertEqual(before[0]["sha256"], after[0]["sha256"])
            self.assertNotEqual(before[1]["sha256"], after[1]["sha256"])
            self.assertEqual(stopped["latest"]["stop"]["code"], "status-not-200")
            self.assertEqual(stopped["last_successful"]["outcome"], "complete")
            self.assertEqual([event["outcome"] for event in recovered["history"]],
                             ["complete", "refused", "complete"])
            self.assertEqual(recovered["latest"], recovered["last_successful"])
            earlier = recovered["history"][1]
            self.assertIn("HTTP 404", earlier["reason"])
            self.assertEqual(earlier["status"], 404)
            self.assertIs(earlier["received"], False)
            self.assertIs(earlier["read"], False)
            self.assertFalse(list(out.rglob("document")))
            with self.assertRaises(ValueError):
                preview.build(out)
            self.assertEqual(home, (out / answer["start"]).read_text(encoding="utf-8"))
