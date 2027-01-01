"""The listed files, the last complete check and the newest attempt can differ."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import evidence, history
from ontology_catalog.reading import MAX_DOCUMENTS, inspect
from ontology_catalog.stops import explain
from tests.practice import LEAF, ROOT, Practice, turtle
from tests.test_evidence import answer


class HistoryTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "history" / "entry.jsonl"
        headers = inspect(ROOT, Practice())
        self.listed = evidence.combine(headers, answer(headers["documents"]))

    def test_distinct_checks_with_unchanged_files(self):
        self.assertEqual(history.load_history(self.path), [])
        history.append(self.path, self.listed)
        original = self.path.read_bytes()
        later = dict(self.listed, checked_at="2099-02-01T14:10:00Z")
        history.append(self.path, later)
        history.append(self.path, later)
        self.assertTrue(self.path.read_bytes().startswith(original))
        rows = history.load_history(self.path)
        self.assertEqual([r["ordinal"] for r in rows], [1, 2, 3])
        self.assertIsNone(rows[0]["previous_sha256"])
        self.assertEqual(rows[1]["previous_sha256"], rows[0]["event_sha256"])
        self.assertFalse(history.matches(rows[-1], self.listed))
        self.assertTrue(history.matches(rows[-1], later))
        self.assertNotIn("documents", rows[0])
        self.assertNotIn("owl", rows[0])
        self.assertEqual(history.project(self.listed, later, later), "unchanged")

    def test_address_and_content_changes_survive_a_later_stop(self):
        for index, changed in ((0, "root"), (1, "imports")):
            for field, expected in (("answered", "address"), ("sha256", changed)):
                with self.subTest(index=index, field=field):
                    other = deepcopy(self.listed)
                    document = other["documents"][index]
                    document[field] = document[field] + "/new" if field == "answered" else "0" * 64
                    self.assertEqual(history.project(self.listed, None, other), expected)
                    self.assertEqual(history.project(self.listed, other, evidence.fault()), expected)
        self.assertIsNone(history.project(self.listed, None, evidence.fault()))

    def test_byte_changes_take_precedence_over_moves(self):
        changed = deepcopy(self.listed)
        changed["documents"][0]["answered"] += "/new"
        changed["documents"][1]["sha256"] = "0" * 64
        self.assertEqual(history.project(self.listed, None, changed), "imports")
        changed["documents"][0]["sha256"] = "1" * 64
        self.assertEqual(history.project(self.listed, None, changed), "root")

    def test_version_and_base(self):
        changed = deepcopy(self.listed)
        changed["version_iri"] = ROOT + "/v2"
        self.assertEqual(history.project(self.listed, None, changed), "root")
        changed["documents"][0]["answered"] += "/new"
        self.assertEqual(history.project(self.listed, None, changed), "address")

    def test_identity_alert_applies_even_when_check_stops(self):
        changed = dict(evidence.fault(), ontology_iri=LEAF)
        self.assertEqual(history.project(self.listed, self.listed, changed), "identity")
        unnamed = dict(deepcopy(self.listed), ontology_iri=None)
        unnamed["documents"][0]["sha256"] = "1" * 64
        self.assertEqual(history.project(self.listed, self.listed, unnamed), "identity-missing")
        self.assertEqual(history.project(unnamed, unnamed, unnamed), "unchanged")
        self.assertEqual(history.project(unnamed, unnamed, self.listed), "identity")

    def test_a_name_written_another_way_is_the_same_name(self):
        changed = deepcopy(self.listed)
        changed["ontology_iri"] = ROOT.replace("http:", "https:")
        changed["documents"][0]["answered"] = changed["ontology_iri"]
        self.assertEqual(history.project(self.listed, changed, changed), "address")
        changed["documents"][0]["sha256"] = "1" * 64
        self.assertEqual(history.project(self.listed, changed, changed), "root")
        self.assertEqual(history.project(self.listed, changed, evidence.fault()), "root")

    def test_earlier_format_keeps_its_bytes_and_has_no_invented_imports(self):
        history.append(self.path, self.listed)
        old = evidence.decode(self.path.read_bytes())
        del old["imports"], old["event_sha256"]
        old["event_sha256"] = evidence.digest(old)
        original = evidence.packed(old) + b"\n"
        self.path.write_bytes(original)
        history.append(self.path, self.listed)
        self.assertTrue(self.path.read_bytes().startswith(original))
        before, after = history.load_history(self.path)
        self.assertNotIn("imports", before)
        self.assertTrue(history.matches(before, self.listed))
        self.assertEqual(after["previous_sha256"], old["event_sha256"])
        self.assertEqual(after["imports"], [{
            "asked": LEAF, "ontology_iri": LEAF, "version_iri": None, "sha256": self.listed["documents"][1]["sha256"],
            "header_read": True, "query_omitted": False, "status": 200, "code": None,
        }])
        self.assertTrue(history.matches(after, self.listed))

    def test_a_line_of_the_first_days_still_counts(self):
        """Its imports lack their name, status, and stop. No line is ever rewritten."""
        history.append(self.path, self.listed)
        old = evidence.decode(self.path.read_bytes())
        for doc in old["imports"]:
            del doc["ontology_iri"], doc["status"], doc["code"]
        del old["event_sha256"]
        old["event_sha256"] = evidence.digest(old)
        self.path.write_bytes(evidence.packed(old) + b"\n")
        for _ in range(2):
            history.append(self.path, self.listed)
        first, second, third = history.load_history(self.path)
        self.assertEqual(first, dict(old, reason=None))
        # The fuller list stands once, and the next line names it.
        self.assertEqual([doc["ontology_iri"] for doc in second["imports"]], [LEAF])
        self.assertEqual(third["imports_as_in"], 2)
        for field, value in (("ontology_iri", 7), ("ontology_iri", ""), ("status", 99), ("status", "200"), ("status", True),
                             ("code", "Two words"), ("code", 404)):
            with self.subTest(field, value=value), self.assertRaises(ValueError):
                history._verify_imports(dict(second, imports=[dict(second["imports"][0], **{field: value})]))
        with self.assertRaises(ValueError):
            unread = dict(second["imports"][0], header_read=False)
            history._verify_imports(dict(second, outcome="refused", imports=[unread]))

    def test_history_keeps_direct_and_indirect_import_evidence_in_order(self):
        fixture = Practice()
        third = LEAF + "/third"
        fixture.routes[LEAF] = 200, turtle(LEAF, [third], LEAF + "/v2")
        fixture.routes[third] = 200, turtle(third)
        headers = inspect(ROOT, fixture)
        reading = evidence.combine(headers, answer(headers["documents"]))
        history.append(self.path, reading)
        row, = history.load_history(self.path)
        self.assertEqual([i["asked"] for i in row["imports"]], [LEAF, third])
        self.assertEqual([i["version_iri"] for i in row["imports"]], [LEAF + "/v2", None])
        self.assertEqual([i["sha256"] for i in row["imports"]], [d["sha256"] for d in reading["documents"][1:]])
        for field, replacement in (("asked", third), ("version_iri", None), ("sha256", "1" * 64),
                                   ("header_read", 1), ("query_omitted", True)):
            with self.subTest(field=field):
                changed = deepcopy(reading)
                if field == "header_read":
                    changed["documents"][1]["syntax"] = None
                else:
                    changed["documents"][1][field] = replacement
                self.assertFalse(history.matches(row, changed))
        del row["reason"]
        row["imports"][0]["version_iri"] = None
        self.path.write_bytes(evidence.packed(row) + b"\n")
        with self.assertRaises(ValueError):
            history.load_history(self.path)

    def test_older_writer_between_current_events_keeps_all_three_lines_readable(self):
        history.append(self.path, self.listed)
        first = evidence.decode(self.path.read_bytes())
        old = dict(first, ordinal=2, previous_sha256=first["event_sha256"])
        del old["imports"], old["event_sha256"]
        old["event_sha256"] = evidence.digest(old)
        prefix = self.path.read_bytes() + evidence.packed(old) + b"\n"
        self.path.write_bytes(prefix)
        history.append(self.path, self.listed)
        self.assertTrue(self.path.read_bytes().startswith(prefix))
        events = history.load_history(self.path)
        self.assertEqual(["imports" in event for event in events], [True, False, False])
        self.assertEqual([event.get("imports_as_in") for event in events], [None, None, 1])
        self.assertTrue(all(history.matches(event, self.listed) for event in events))
        self.assertEqual(events[-1]["previous_sha256"], old["event_sha256"])

    def test_unchanged_imports_name_the_line_that_lists_them(self):
        other = deepcopy(self.listed)
        other["documents"][1]["sha256"] = "1" * 64
        other = evidence.combine(evidence.reading(other["documents"], reader=evidence.HEADER), other["owl"])
        for check in (self.listed, self.listed, other, evidence.fault(), other, self.listed):
            history.append(self.path, dict(check, checked_at="2099-02-01T14:10:00Z"))
        rows = history.load_history(self.path)
        self.assertEqual([row.get("imports_as_in") for row in rows], [None, 1, None, None, 3, 1])
        self.assertEqual([len(row["imports"]) if "imports" in row else None for row in rows], [1, None, 1, 0, None, None])
        self.assertEqual(rows[2]["imports"][0]["sha256"], "1" * 64)
        self.assertTrue(history.matches(rows[-1], dict(self.listed, checked_at="2099-02-01T14:10:00Z")))

    def test_a_line_can_only_name_an_earlier_line_with_a_list(self):
        for check in (self.listed, evidence.fault(), self.listed):
            history.append(self.path, dict(check, checked_at="2099-02-01T14:10:00Z"))
        lines = self.path.read_bytes().splitlines(keepends=True)
        row = evidence.decode(lines[-1])
        self.assertEqual(row["imports_as_in"], 1)
        imports = evidence.decode(lines[0])["imports"]
        for bad in (dict(row, imports_as_in=n) for n in (0, -2, 2, 3, 4, True, "1", None, [1])):
            self.refused(lines[:-1], bad)
        self.refused(lines[:-1], dict(row, imports=imports))
        first = evidence.decode(lines[0])
        del first["imports"]
        self.refused([], dict(first, imports_as_in=1))

    def refused(self, before, row):
        with self.subTest(row=row.get("imports_as_in")):
            row = {k: v for k, v in row.items() if k != "event_sha256"}
            row["event_sha256"] = evidence.digest(row)
            self.path.write_bytes(b"".join(before) + evidence.packed(row) + b"\n")
            with self.assertRaises(ValueError):
                history.load_history(self.path)

    def test_time_of_recording_has_to_be_a_time(self):
        history.append(self.path, self.listed, "2099-02-01T14:10:00Z")
        row = evidence.decode(self.path.read_bytes())
        self.assertEqual(row["recorded_at"], "2099-02-01T14:10:00Z")
        for bad in ("", "2099-02-01", "2099-02-30T00:00:00Z", 5, None):
            self.refused([], dict(row, recorded_at=bad))

    def test_a_list_of_imports_over_the_bound_stays_out_of_its_line(self):
        history.append(self.path, self.listed)
        size = len(evidence.packed(history.load_history(self.path)[0]["imports"]))
        for bound, kept in ((size, True), (size - 1, False)):
            with self.subTest(bound=bound), patch.object(history, "MOST_IMPORT_BYTES", bound):
                self.path.unlink()
                history.append(self.path, self.listed)
                history.append(self.path, self.listed)
                first, second = history.load_history(self.path)
                self.assertEqual(("imports" in first, second.get("imports_as_in")), (kept, 1 if kept else None))
                self.assertNotIn("imports", second)
                self.assertTrue(history.matches(second, self.listed))

    def test_bound_covers_every_import_that_a_check_can_have(self):
        self.assertLessEqual(MAX_DOCUMENTS - 1, history.MOST_IMPORTS)

    def test_a_line_does_not_say_on_which_side_a_connection_broke(self):
        for code in ("connect-failed", "tls-failed", "answer-not-read", "body-cut"):
            words = history.reason({"code": code, "status": None, "imported": False})
            self.assertTrue(explain(code)["cause"].startswith(words))
            self.assertNotIn("side", words)

    def test_extensions_are_kept_and_covered_by_the_event_digest(self):
        history.append(self.path, self.listed)
        row = evidence.decode(self.path.read_bytes())
        row["extra"] = {"count": 8}
        row["imports"][0]["extra"] = "a future field"
        del row["event_sha256"]
        row["event_sha256"] = evidence.digest(row)
        original = evidence.packed(row) + b"\n"
        self.path.write_bytes(original)
        event, = history.load_history(self.path)
        self.assertEqual(event["extra"], row["extra"])
        self.assertEqual(event["imports"], row["imports"])
        with patch.object(history, "_event", side_effect=AssertionError):
            self.assertTrue(history.matches(event, self.listed))
        history.append(self.path, self.listed)
        self.assertTrue(self.path.read_bytes().startswith(original))
        for source, replacement in ((b'"count":8', b'"count":9'), (b"a future field", b"a changed field")):
            self.path.write_bytes(original.replace(source, replacement))
            with self.assertRaises(ValueError):
                history.load_history(self.path)

    def test_malformed_import_details_even_with_updated_digest(self):
        history.append(self.path, self.listed)
        row = evidence.decode(self.path.read_bytes())
        doc, = row["imports"]
        cases = [None, [doc, doc], [None], [{k: v for k, v in doc.items() if k != "asked"}], [{}],
                 [dict(doc, asked=f"{LEAF}/{i}") for i in range(100)]]
        for field, value in (("asked", None), ("asked", LEAF + "?secret"), ("asked", LEAF + "x" * 2000),
                             ("query_omitted", 1), ("header_read", False), ("header_read", 1),
                             ("version_iri", LEAF + "x" * 2000), ("version_iri", 23),
                             ("sha256", None), ("sha256", "z" * 64), ("sha256", "a" * 63)):
            cases.append([dict(doc, **{field: value})])
        for i, bad in enumerate(cases):
            with self.subTest(case=i):
                changed = dict(row, imports=bad)
                del changed["event_sha256"]
                changed["event_sha256"] = evidence.digest(changed)
                self.path.write_bytes(evidence.packed(changed) + b"\n")
                with self.assertRaises(ValueError):
                    history.load_history(self.path)

    def test_missing_import(self):
        fixture = Practice()
        fixture.routes.pop(LEAF)
        stopped = inspect(ROOT, fixture)
        history.append(self.path, stopped)
        event, = history.load_history(self.path)
        self.assertEqual(event["code"], "status-not-200")
        self.assertTrue(event["received"])
        self.assertFalse(event["read"])
        self.assertTrue(event["imported"])
        self.assertEqual(event["imports"], [{
            "asked": LEAF, "ontology_iri": None, "version_iri": None, "sha256": None,
            "header_read": False, "query_omitted": False, "status": 404, "code": "status-not-200",
        }])
        self.assertIn("HTTP 404", event["reason"])
        self.assertIsNone(event["fingerprint"])
        self.assertEqual(event["root_sha256"], stopped["documents"][0]["sha256"])
        stopped["stop"]["cause"] = "untrusted"
        with self.assertRaises(ValueError):
            history.append(self.path, stopped)
        self.assertEqual(history.load_history(self.path), [event])

    def test_broken_history(self):
        history.append(self.path, self.listed)
        history.append(self.path, self.listed)
        first, second = self.path.read_bytes().splitlines(keepends=True)
        for raw in (b"", first[:-1], second, first + first, first + second[:-1],
                    first.replace(b'"ordinal":1', b'"ordinal":true') + second):
            self.path.write_bytes(raw)
            with self.assertRaises(ValueError):
                history.append(self.path, self.listed)
            self.assertEqual(self.path.read_bytes(), raw)

    def test_interrupted_write(self):
        history.append(self.path, self.listed)
        before = self.path.read_bytes()
        with patch("ontology_catalog.history.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                history.append(self.path, self.listed)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
