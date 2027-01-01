"""One ontology in two versions: its own IRI still returns the old file, and the new one stands at another address."""

from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import accept, evidence, jobs, keys, process, reading, register
from ontology_catalog.evidence import digest, load
from ontology_catalog.files import save
from ontology_catalog.reading import target
from tests import practice, test_jobs
from tests.practice import LEAF, ORIGIN, turtle

NAME = ORIGIN + "/forest.owl"
OLD, NEW = ORIGIN + "/forest/2019/forest.owl", ORIGIN + "/forest/2020/core.ttl"
CHOICE = ("--label", "listed as entered")
UNREAD = b"@prefix owl: <x> . <"


def version(iri, *classes, title=None, imports=()):
    words = "".join(f"\n<{NAME}#{name}> a owl:Class ." for name in classes)
    extra = f' ; <http://purl.org/dc/terms/title> "{title}"' if title else ""
    extra += "".join(f" ; owl:imports <{iri}>" for iri in imports)
    return (f"@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
            f"<{NAME}> a owl:Ontology ; owl:versionIRI <{iri}>{extra} .{words}\n").encode()


class Forest:
    """The acts of the intake, the check, and the curator, each on a day of its own."""

    setUp, command, prepare, submit, approve, site = (getattr(test_jobs.Jobs, name) for name in (
        "setUp", "command", "prepare", "submit", "approve", "site"))

    def on(self, day, act, *args):
        """Do one act as on another day, so that no two checks share their second."""
        with ExitStack() as stack:
            for module in (accept, jobs, process, reading, register, practice):
                stack.enter_context(patch.object(module, "utc_now", return_value=f"2099-01-{day:02}T05:17:00Z"))
            return act(*args)

    def both(self):
        self.source.routes = {NAME: (200, version(OLD, "Oak")), NEW: (200, version(NEW, "Oak", "Elm", title="Forest 2020"))}

    def row(self, key):
        return register.active(self.records, self.data)[key]

    def record(self, key):
        return load(self.records / "ontologies" / f"{key}.json")

    def choice(self, n):
        """What the label would do, by the word of the function that the pages ask. To ask draws no key."""
        with patch.object(keys, "draw", side_effect=AssertionError("a page drew a key")):
            return register.entered_choice(self.records, register.active(self.records, self.data),
                                           register.submissions(self.data)[n])

    def listed(self):
        """The ontology is listed at its own IRI, and its new version is submitted at another address."""
        self.both()
        self.submit(1, NAME)
        key = self.approve(1, NAME)
        self.on(1, self.submit, 2, NEW)
        return key


class AsEntered(Forest, TestCase):
    def test_a_new_listing_can_stand_at_the_address_entered(self):
        self.both()
        self.submit(1, NEW)
        pending = register.submissions(self.data)[1]
        self.assertEqual((pending["listed_address"], pending["latest"]["version_iri"], self.choice(1)), (NAME, OLD, "list"))
        key = self.approve(1, NEW, *CHOICE)
        row = self.row(key)
        self.assertEqual((row["listed_address"], row["listed"]["version_iri"], row["name"]), (NEW, NEW, "Forest 2020"))
        self.assertEqual((row["change"], row["latest"], row["last_successful"]), ("unchanged", row["listed"], row["listed"]))
        # The page can still tell what the ontology IRI returned.
        self.assertEqual(row["alternate"]["version_iri"], OLD)
        self.assertNotIn("moves", self.record(key))
        self.on(2, self.submit, None)
        row = self.row(key)
        self.assertEqual((row["latest"]["documents"][0]["asked"], row["change"], len(row["history"])), (NEW, "unchanged", 2))
        self.site("site")

    def test_the_usual_label_still_takes_the_ontology_iri(self):
        self.both()
        self.submit(1, NEW)
        row = self.row(self.approve(1, NEW))
        self.assertEqual((row["listed_address"], row["listed"]["version_iri"]), (NAME, OLD))

    def test_a_listing_moves_to_the_address_entered_and_keeps_its_key_and_its_history(self):
        key = self.listed()
        before = self.row(key)
        self.assertEqual((self.choice(1), self.choice(2)), ("", "move"))
        plan = jobs.check_plan(self.records, self.data)
        self.assertEqual(self.on(2, self.approve, 2, NEW, *CHOICE), key)
        self.assertIn(f"The listing for {key} now stands at the address entered here", self.reply.read_text())
        row, record = self.row(key), self.record(key)
        self.assertEqual((row["number"], row["listed_address"], row["listed"]["version_iri"]), (1, NEW, NEW))
        self.assertEqual((record["address"], record["entered"], record["submission"], record["name"]),
                         (NEW, NAME, 1, "Forest 2020"))
        self.assertEqual(record["moves"], [{"from": NAME, "to": NEW, "submission": 2, "moved_at": "2099-01-02T05:17:00Z",
                                            "first_check": 2}])
        self.assertEqual(row["history"][:1], before["history"])
        self.assertEqual([register.address_at(row, event["ordinal"]) for event in row["history"]], [NAME, NEW])
        self.assertEqual((row["change"], row["last_successful"]), ("unchanged", row["listed"]))
        self.assertEqual((register.submissions(self.data)[2]["duplicate_of"], self.choice(2)), (1, ""))
        # A check that was planned before the move speaks of another address.
        now = jobs.check_plan(self.records, self.data)
        self.assertEqual([item["address"] for item in now["items"]], [NEW])
        self.assertNotEqual(plan["items"][0]["listed"], now["items"][0]["listed"])
        self.on(3, self.submit, None)
        row = self.row(key)
        self.assertEqual((row["latest"]["version_iri"], row["change"], len(row["history"])), (NEW, "unchanged", 3))
        self.site("site")

    def test_a_listing_can_move_back(self):
        """One day the ontology IRI returns the new version, and the curator lets the listing stand there again."""
        key = self.listed()
        self.on(2, self.approve, 2, NEW, *CHOICE)
        self.source.routes[NAME] = self.source.routes[NEW]
        self.on(3, self.submit, 3, NAME)
        self.assertEqual(register.submissions(self.data)[3]["latest"]["version_iri"], NEW)
        self.assertEqual(self.on(4, self.approve, 3, NAME, *CHOICE), key)
        row = self.row(key)
        self.assertEqual([(move["from"], move["to"]) for move in row["moves"]], [(NAME, NEW), (NEW, NAME)])
        self.assertEqual([register.address_at(row, event["ordinal"]) for event in row["history"]], [NAME, NEW, NAME])

    def test_the_usual_label_moves_nothing_and_leaves_the_choice_open(self):
        key = self.listed()
        self.assertIsNone(self.on(2, self.approve, 2, NEW))
        self.assertEqual(self.row(key)["listed_address"], NAME)
        self.assertIsNone(self.on(2, self.approve, 2, NEW))
        self.assertIn("marked as a duplicate of submission #1", self.reply.read_text())
        # Such a submission is not checked again, so a label that comes too late needs a new form.
        self.on(3, self.submit, None)
        self.assertIsNone(self.on(4, self.approve, 2, NEW, *CHOICE))
        self.assertIn("Submit the address on a new form, and set the label there.", self.reply.read_text())
        self.on(5, self.submit, 3, NEW)
        self.assertIsNone(self.on(6, self.approve, 3, NEW))
        self.assertEqual(self.on(6, self.approve, 3, NEW, *CHOICE), key)
        self.assertEqual(self.row(key)["listed_address"], NEW)

    def test_a_second_run_of_one_decision_changes_nothing(self):
        key = self.listed()
        with patch.dict("os.environ", {"GITHUB_RUN_ID": "77"}):
            self.assertEqual(self.on(2, self.approve, 2, NEW, *CHOICE), key)
            before = self.row(key)
            self.assertEqual(self.on(3, self.approve, 2, NEW, *CHOICE), key)
        self.assertEqual(self.row(key), before)
        self.assertIsNone(self.on(4, self.approve, 2, NEW, *CHOICE))
        self.assertIn("already stands at the address entered here", self.reply.read_text())
        self.assertIsNone(self.on(4, self.approve, 2, NEW))
        self.assertIn(f"The listing for {key} stands at this address", self.reply.read_text())
        self.assertEqual(self.row(key), before)

    def test_a_listing_that_was_checked_since_does_not_go_back_in_time(self):
        key = self.listed()
        self.on(2, self.submit, None)
        before = self.row(key)
        self.assertEqual(self.choice(2), "")
        self.assertIsNone(self.on(3, self.approve, 2, NEW, *CHOICE))
        self.assertIn("was checked again after the last check of this submission", self.reply.read_text())
        self.assertEqual(self.row(key), before)
        self.assertIsNone(register.submissions(self.data)[2]["duplicate_of"])

    def test_a_listing_says_where_to_enter_another_address(self):
        """Its own issue holds a reading of the entered address from the day of the submission alone."""
        self.both()
        self.submit(1, NEW)
        key = self.approve(1, NEW)
        before = self.row(key)
        self.assertIsNone(self.on(1, self.approve, 1, NEW, *CHOICE))
        self.assertIn("submit the address on a new form", self.reply.read_text())
        self.assertEqual(self.row(key), before)
        self.on(2, self.submit, 2, NEW)
        self.assertEqual(self.on(3, self.approve, 2, NEW, *CHOICE), key)
        self.assertEqual(self.row(key)["listed_address"], NEW)

    def test_the_same_file_with_an_import_away_does_not_replace_a_whole_reading(self):
        file = version(NEW, "Oak", imports=(LEAF,))
        self.source.routes = {NAME: (200, file), NEW: (200, file), LEAF: (200, turtle(LEAF))}
        self.submit(1, NAME)
        key = self.approve(1, NAME)
        self.source.routes.pop(LEAF)
        self.on(1, self.submit, 2, NEW)
        before = self.row(key)
        self.assertEqual(self.choice(2), "")
        self.assertIsNone(self.on(2, self.approve, 2, NEW, *CHOICE))
        self.assertIn("read less of it", self.reply.read_text())
        self.assertEqual(self.row(key), before)
        # Another file is the curator's to choose, whatever came of its imports. The last successful reading stays.
        self.source.routes[NEW] = 200, version(NEW, "Oak", "Elm", imports=(LEAF,))
        self.on(3, self.submit, 3, NEW)
        self.assertEqual(self.on(4, self.approve, 3, NEW, *CHOICE), key)
        row = self.row(key)
        self.assertEqual((row["listed"]["stop"]["code"], row["change"]), ("status-not-200", "main-unchanged"))
        self.assertEqual(digest(row["last_successful"]), digest(before["last_successful"]))
        self.source.routes[LEAF] = 200, turtle(LEAF)
        self.on(5, self.submit, None)
        self.assertEqual(self.row(key)["last_successful"]["documents"][0]["asked"], NEW)
        self.site("site")

    def test_a_file_at_the_entered_address_can_be_listed_while_the_iri_is_away(self):
        self.both()
        self.submit(1, NEW)
        self.source.routes.pop(NAME)
        self.on(1, self.submit, 1, NEW)
        row = register.submissions(self.data)[1]
        self.assertEqual((register.can_be_listed(row), self.choice(1)), (False, "list"))
        key = self.on(2, self.approve, 1, NEW, *CHOICE)
        row = self.row(key)
        self.assertEqual((row["listed_address"], row["listed"]["checked_at"]), (NEW, "2099-01-01T05:17:00Z"))
        self.assertEqual(row["alternate"]["stop"]["code"], "status-not-200")

    def test_an_earlier_file_is_not_listed_for_an_address_that_failed_since(self):
        """The pair of an earlier check is kept as evidence. It authorizes nothing."""
        self.both()
        self.submit(1, NEW)
        self.source.routes[NEW] = 404, b""
        self.on(1, self.submit, 1, NEW)
        self.assertEqual(register.submissions(self.data)[1]["submitted"]["version_iri"], NEW)
        self.assertEqual(self.choice(1), "")
        self.assertIsNone(self.on(2, self.approve, 1, NEW, *CHOICE))
        self.assertIn("The address entered gave no complete ontology file", self.reply.read_text())
        self.assertEqual(register.active(self.records, self.data), {})

    def test_a_listing_does_not_move_to_the_address_of_another(self):
        key = self.listed()
        self.source.routes[NEW] = 200, UNREAD
        self.on(2, self.submit, 3, NEW)
        other = self.on(3, self.approve, 3, NEW)
        self.assertEqual(self.choice(2), "")
        self.assertIsNone(self.on(4, self.approve, 2, NEW, *CHOICE))
        self.assertIn(f"The address entered is that of the listing at #3 ({other})", self.reply.read_text())
        self.assertEqual({self.row(key)["listed_address"], self.row(other)["listed_address"]}, {NAME, NEW})

    def test_the_listing_that_states_the_name_is_the_one_that_moves(self):
        """An older listing without a name read the same one later. It can never take it."""
        self.source.routes = {LEAF: (200, UNREAD), NAME: (200, version(OLD, "Oak"))}
        self.submit(1, LEAF)
        nameless = self.approve(1, LEAF)
        self.submit(2, NAME)
        key = self.approve(2, NAME)
        self.source.routes.update({LEAF: (200, version(OLD, "Ash")), NEW: (200, version(NEW, "Oak", "Elm"))})
        self.on(1, self.submit, None)
        self.assertEqual(register.known_iri(self.row(nameless)), NAME)
        self.on(2, self.submit, 3, NEW)
        self.assertEqual(self.choice(3), "move")
        self.assertIsNone(self.on(3, self.approve, 3, NEW))
        self.assertIn("Review the existing listing at #2", self.reply.read_text())
        self.assertEqual(self.on(3, self.approve, 3, NEW, *CHOICE), key)
        self.assertEqual({k: row["listed_address"] for k, row in register.active(self.records, self.data).items()},
                         {nameless: LEAF, key: NEW})
        self.assertIn(f"the listing at #2 ({key})", register.identity_notice(
            self.records, register.active(self.records, self.data), self.row(nameless)))

    def test_a_label_that_was_set_earlier_does_not_undo_a_later_decision(self):
        """Runs take turns by chance, and a failed one can be started again days later."""
        key = self.listed()
        third = ORIGIN + "/forest/2021/core.ttl"
        self.source.routes[third] = 200, version(third, "Yew")
        self.on(1, self.submit, 3, third)
        self.assertEqual(self.on(3, self.approve, 3, third, *CHOICE, "--decided-at", "2099-01-03T05:17:00Z"), key)
        before = self.row(key)
        self.assertIsNone(self.on(4, self.approve, 2, NEW, *CHOICE, "--decided-at", "2099-01-02T05:17:00Z"))
        self.assertIn("was decided again after this label was set", self.reply.read_text())
        self.assertEqual(self.row(key), before)
        self.assertEqual(self.on(4, self.approve, 2, NEW, *CHOICE, "--decided-at", "2099-01-04T05:17:00Z"), key)
        self.assertEqual([move["to"] for move in self.row(key)["moves"]], [third, NEW])

    def test_a_listing_does_not_move_to_an_address_of_an_earlier_entry(self):
        """The November catalog recorded that address for another ontology, whose key stays reserved."""
        key = self.listed()
        entry = {"key": "oc-0bhsrz94", "former_id": "meadow", "ontology_iri": ORIGIN + "/meadow", "submit_first": NEW,
                 "submit_second": None}
        with patch("ontology_catalog.earlier._load", return_value=[entry]):
            self.assertEqual(self.choice(2), "")
            self.assertIsNone(self.on(2, self.approve, 2, NEW, *CHOICE))
        self.assertIn("does not agree with an earlier entry of the catalog: ‘meadow’", self.reply.read_text())
        self.assertEqual(self.row(key)["listed_address"], NAME)
        self.assertEqual(self.on(2, self.approve, 2, NEW, *CHOICE), key)

    def test_a_match_in_part_is_told_before_the_label_lists(self):
        """At the ontology IRI the November entry agrees in both. At the address entered only the name does."""
        self.both()
        self.submit(1, NEW)
        entry = {"key": "oc-0bhsrz94", "former_id": "forest", "ontology_iri": NAME, "submit_first": NAME, "submit_second": None}
        with patch("ontology_catalog.earlier._load", return_value=[entry]), \
                patch("ontology_catalog.register.practice", return_value=False):
            row = register.submissions(self.data)[1]
            save(self.data / "submissions/1.json", dict(row, practice=False))
            self.assertEqual(self.choice(1), "notice")
            self.assertIsNone(self.on(1, self.approve, 1, NEW, *CHOICE))
            notice = self.reply.read_text()
            self.assertIn("After that check, set the label again.", notice)
            said = self.folder / "said"
            said.write_text(notice)
            self.assertEqual(self.on(1, self.approve, 1, NEW, *CHOICE, "--said", said), "oc-0bhsrz94")
        self.assertEqual(self.record("oc-0bhsrz94")["address"], NEW)

    def test_a_reading_that_the_program_no_longer_accepts_is_not_offered(self):
        self.both()
        self.submit(1, NEW)
        with patch.dict(evidence.READER, release="2.0.0"):
            self.assertEqual(self.choice(1), "")
            self.assertIsNone(self.on(1, self.approve, 1, NEW, *CHOICE))
            self.assertIn("does not accept the latest recorded reading", self.reply.read_text())
        self.assertEqual(self.choice(1), "list")

    def test_a_name_that_an_earlier_entry_keeps_goes_to_the_file_from_its_own_address(self):
        """A listing without a name read it later under a key of its own. That listing can never take it."""
        entry = {"key": "oc-0bhsrz94", "former_id": "forest", "ontology_iri": NAME, "submit_first": NAME, "submit_second": None}
        self.source.routes = {LEAF: (200, UNREAD), NAME: (200, version(OLD, "Oak"))}
        with patch("ontology_catalog.earlier._load", return_value=[entry]), \
                patch("ontology_catalog.register.practice", return_value=False):
            self.submit(1, LEAF)
            nameless = self.approve(1, LEAF)
            self.source.routes[LEAF] = 200, version(OLD, "Ash")
            self.on(1, self.submit, None)
            rows = register.active(self.records, self.data)
            self.assertEqual(register.known_iri(rows[nameless]), NAME)
            self.assertIn("whose key is oc-0bhsrz94", register.identity_notice(self.records, rows, rows[nameless]))
            self.assertIsNone(register.holder(self.records, rows, NAME))
            self.on(2, self.submit, 2, NAME)
            self.assertEqual(self.on(3, self.approve, 2, NAME), "oc-0bhsrz94")
            rows = register.active(self.records, self.data)
            self.assertEqual(register.holder(self.records, rows, NAME)["key"], "oc-0bhsrz94")
            self.assertIsNone(rows[nameless]["listed"]["ontology_iri"])

    def test_a_name_of_a_withdrawn_listing_moves_to_no_other(self):
        self.source.routes = {LEAF: (200, UNREAD), NAME: (200, version(OLD, "Oak"))}
        self.submit(1, LEAF)
        nameless = self.approve(1, LEAF)
        self.submit(2, NAME)
        register.withdraw(self.approve(2, NAME), "identity", self.records, self.data)
        self.source.routes[LEAF] = 200, version(OLD, "Ash")
        self.on(1, self.submit, None)
        self.on(2, self.submit, 3, NAME)
        before = self.row(nameless)
        self.assertEqual(self.choice(3), "")
        self.assertIsNone(self.on(3, self.approve, 3, NAME, *CHOICE))
        self.assertIn("withdrawn). The catalog cannot list it again yet", self.reply.read_text())
        self.assertEqual(self.row(nameless), before)

    def test_nothing_is_listed_where_the_entered_address_gave_no_file(self):
        self.both()
        self.source.routes[NEW] = 404, b""
        self.submit(1, NEW)
        self.assertEqual(self.choice(1), "")
        self.assertIsNone(self.approve(1, NEW, *CHOICE))
        self.assertIn("The address entered gave no complete ontology file", self.reply.read_text())

    def test_a_withdrawn_listing_does_not_move(self):
        key = self.listed()
        register.withdraw(key, "retired", self.records, self.data)
        self.assertEqual(self.choice(2), "")
        self.assertIsNone(self.on(2, self.approve, 2, NEW, *CHOICE))
        self.assertIn("The catalog cannot list it again yet", self.reply.read_text())
        self.assertEqual(self.row(key)["listed_address"], NAME)

    def test_a_damaged_move_is_refused(self):
        key = self.listed()
        self.on(2, self.approve, 2, NEW, *CHOICE)
        row = load(self.data / "submissions" / "1.json", 6 * 1024 * 1024)
        for change in ({"to": NAME}, {"from": None}, {"first_check": 1}, {"first_check": 3}, {"submission": 0}):
            with self.subTest(change), self.assertRaises((ValueError, TypeError)):
                register.current(dict(row, moves=[dict(row["moves"][0], **change)]), self.data)
        with self.assertRaises(ValueError):
            register.current(dict(row, listed_address=NAME), self.data)
        self.assertEqual(target(row["listed_address"]), NEW)
