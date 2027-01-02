"""One ontology in two versions: its own IRI still returns the old file, and the new one stands at another address."""

from contextlib import ExitStack
from datetime import datetime, timedelta
from functools import partial
from unittest import TestCase
from unittest.mock import patch

from ontology_catalog import accept, evidence, jobs, keys, process, reading, register
from ontology_catalog.evidence import digest, load
from ontology_catalog.files import save
from ontology_catalog.reading import target
from tests import practice, test_jobs
from tests.practice import LEAF, ORIGIN, turtle
from tests.test_pages import Markup

NAME = ORIGIN + "/forest.owl"
OLD, NEW = ORIGIN + "/forest/2019/forest.owl", ORIGIN + "/forest/2020/core.ttl"
CHOICE = ("--label", "listed as entered")
LIMIT = ("That holds until that listing or this submission is read again, by a daily check, a move, or a new check, or until the curator "
         "decides something else about that listing or the address entered. If that listing was then read later than this submission, "
         "the address entered needs a new check first.")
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

    def later(self, hours, act, *args):
        """Do one act some hours after the last one. The clock goes on by a second whenever it is read, as in a real run."""
        self.clock = getattr(self, "clock", datetime(2099, 1, 1)) + timedelta(hours=hours)

        def now():
            self.clock += timedelta(seconds=1)
            return self.clock.strftime("%Y-%m-%dT%H:%M:%SZ")

        with ExitStack() as stack:
            for module in (accept, jobs, process, reading, register, practice):
                stack.enter_context(patch.object(module, "utc_now", side_effect=now))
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

    def told_then_done(self, day, n, address, key):
        """The label says all that it would do, and does nothing. Set again after that answer, it does this."""
        before = {path: path.read_bytes() for tree in (self.records, self.data) for path in tree.rglob("*.json*")}
        said = self.folder / f"issue-{n}"
        said.write_text(self.reply.read_text())
        self.assertIsNone(self.on(day, partial(self.approve, once=True), n, address, *CHOICE, "--said", said))
        answer = self.reply.read_text()
        self.assertTrue(answer.startswith(f"The label ‘listed as entered’ moves the listing {key} to the address entered."), answer)
        self.assertIn(f"This submission is then marked as a duplicate of submission #1. {LIMIT} Nothing is done yet, since no answer on "
                      "this issue had said so before. If it should be done, set the label again.", answer)
        self.assertEqual({path: path.read_bytes() for tree in (self.records, self.data) for path in tree.rglob("*.json*")}, before)
        said.write_text(said.read_text() + "\n" + answer)
        self.assertEqual(self.on(day, partial(self.approve, once=True), n, address, *CHOICE, "--said", said), key)
        self.assertEqual(self.row(key)["listed_address"], address)
        return answer

    def test_a_label_moves_no_listing_of_which_its_issue_says_nothing(self):
        """Both are submitted before the first one is listed. So the answer to the second speaks of a listing of its own."""
        self.both()
        self.submit(1, NAME)
        self.submit(2, NEW)
        self.assertIn("The label ‘listed as entered’ selects the file at the submitted address.", self.reply.read_text())
        answer = self.reply.read_text()
        key = self.approve(1, NAME)
        self.reply.write_text(answer)
        told = self.told_then_done(2, 2, NEW, key)
        self.assertIn("It then shows the file read there at ", told)
        self.assertNotIn("With it, the listing takes", told)
        self.assertNotIn("loses it", told)

    def test_an_answer_that_names_the_move_is_enough(self):
        """The listing stands already. The answer to the check and the page hold the sentence that the label asks for."""
        key = self.listed()
        said = self.folder / "said"
        said.write_text(self.reply.read_text())
        home, entered = self.row(key), register.at_entered(register.submissions(self.data)[2])
        sentence = register.move_told(home, entered["latest"])
        self.assertIn(sentence, said.read_text())
        self.assertIn(sentence, Markup((self.site("offered") / "submissions/2/index.html").read_text()).text)
        # Another reading at that address makes the answer old.
        self.on(2, self.submit, 2, NEW)
        self.assertIsNone(self.on(2, partial(self.approve, once=True), 2, NEW, *CHOICE, "--said", said))
        self.assertIn("It then shows the file read there at 2099-01-02T05:17:00Z", self.reply.read_text())
        said.write_text(self.reply.read_text())
        self.assertEqual(self.on(2, partial(self.approve, once=True), 2, NEW, *CHOICE, "--said", said), key)

    def waiting(self):
        """Move a listing by a clock that goes on. The ontology IRI is read some seconds after the address entered."""
        self.both()
        self.later(0, self.submit, 1, NAME)
        key = self.later(1, self.approve, 1, NAME)
        self.later(7, self.submit, 2, NEW)
        return key, self.reply.read_text()

    def set_once(self, said, n=2, address=NEW):
        """Set the label once, with these answers on the issue."""
        words = self.folder / "on-the-issue"
        words.write_text(said)
        return self.later(1, partial(self.approve, once=True), n, address, *CHOICE, "--said", words), self.reply.read_text()

    def test_the_sentence_means_the_file_at_the_address_entered_and_names_its_own_end(self):
        """The answer to the check, the page, and the label hold the same one, whole. The page adds when one label is enough."""
        key, answer = self.waiting()
        row = register.submissions(self.data)[2]
        read, other = row["submitted"]["checked_at"], row["alternate"]["checked_at"]
        self.assertLess(read, other)
        words = (f"The label ‘listed as entered’ moves the listing {key} to the address entered. It then shows the file read there at "
                 f"{read}, and keeps its key and its earlier checks. This submission is then marked as a duplicate of submission #1. {LIMIT}")
        page = Markup((self.later(0, self.site, "waiting") / "submissions/2/index.html").read_text()).text
        once = (" Where an answer on the issue holds these sentences, the label acts at once. Otherwise it first writes them there, and "
                "acts when it is set again.")
        self.assertIn(words, answer)
        self.assertNotIn(once, answer)
        self.assertIn(words + once, page)
        # The page is no answer on the issue. So the label says it there first.
        self.assertEqual(self.set_once(""), (None, words + " Nothing is done yet, since no answer on this issue had said so before. If it "
                                                           "should be done, set the label again.\n"))
        self.assertEqual(self.set_once(answer)[0], key)
        self.assertEqual(self.row(key)["listed"]["checked_at"], read)

    def test_the_promise_of_a_move_ends_as_it_says(self):
        """Nothing else ends it. A move by a submission that was read before this one leaves it as it is."""
        third, again = ORIGIN + "/forest/2021/core.ttl", "was checked again after the last check of this submission. Start a new check"
        for end, words in (("nothing", ""), ("an earlier one moves it", ""), ("daily check", again), ("a later one moves it", again),
                           ("its own check", "The address entered gave no complete ontology file at the latest check."),
                           ("withdrawal", "The ontology IRI is that of the listing at #1"),
                           ("another listing there", "The address entered is that of the listing at #3")):
            with self.subTest(end=end):
                self.setUp()
                self.clock = datetime(2099, 1, 1)
                key, answer = self.waiting()
                self.source.routes[third] = 200, version(third, "Oak", "Ash")
                if end == "daily check":
                    self.later(20, self.submit, None)
                elif end.endswith("moves it"):
                    self.later(7, self.submit, 3, third)
                    other = self.reply.read_text()
                    if end.startswith("an earlier"):
                        self.later(7, self.submit, 2, NEW)
                        answer = self.reply.read_text()
                    self.assertEqual(self.set_once(other, 3, third)[0], key)
                elif end == "its own check":
                    self.source.routes[NEW] = 404, b""
                    self.later(7, self.submit, 2, NEW)
                elif end == "withdrawal":
                    self.later(1, register.withdraw, key, "retired", self.records, self.data)
                elif end == "another listing there":
                    self.source.routes[NEW] = 200, turtle(LEAF)
                    self.later(7, self.submit, 3, NEW)
                    self.assertTrue(self.later(1, self.approve, 3, NEW, *CHOICE))
                stood = self.row(key)["listed_address"]
                found, text = self.set_once(answer)
                self.assertEqual(found, None if words else key)
                self.assertIn(words, text)
                self.assertEqual(self.row(key)["listed_address"], stood if words else NEW)
                if words == again:
                    self.later(7, self.submit, 2, NEW)
                    self.assertEqual(self.set_once(self.reply.read_text())[0], key)

    def test_a_move_says_that_the_listing_takes_a_name(self):
        """Nobody could read the header of the listed file. A later check read the name, and the move records it for good."""
        self.source.routes = {OLD: (200, UNREAD), NEW: (200, version(NEW, "Oak"))}
        self.submit(1, OLD)
        key = self.approve(1, OLD)
        self.source.routes[OLD] = 200, version(OLD, "Oak")
        self.on(2, self.submit, None)
        self.on(3, self.submit, 2, NEW)
        words = "With it, the listing takes the ontology IRI that the file states, and keeps it from then on."
        self.assertIn(words, self.reply.read_text())
        self.reply.write_text("")
        self.assertIn(words, self.told_then_done(3, 2, NEW, key))
        self.assertEqual(self.record(key)["ontology_iri"], NAME)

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
