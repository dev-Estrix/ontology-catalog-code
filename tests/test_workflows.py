"""Check hosted calls against the real CLI parser without running any scripts."""

from pathlib import Path
import re
import shlex
import unittest

from ontology_catalog.__main__ import parse
from ontology_catalog.evidence import READER_SHA256


WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
TEMP = Path("runner temp")
TREES = dict(records=Path("catalog"), data=Path("data"))
ISSUE = dict(number=17, body_file=TEMP / "body.txt")
COMMENT = TEMP / "answer" / "comment.md"


def commands(text, only="chosen"):
    """Join the shell continuations and replace only the expected inputs with examples."""
    text = re.sub(r"\\\n[ \t]*", " ", text)
    calls = []
    for line in text.splitlines():
        line = line.strip().removeprefix("run: ").strip()
        if line.startswith("#"):
            continue
        match = re.search(r"\bpython\s+-m\s+ontology_catalog\s+(.+)$", line)
        if not match:
            continue
        args = match[1].replace('"$(cat "$RUNNER_TEMP/open.txt")"', '"9"')
        args = args.replace("$RUNNER_TEMP", str(TEMP)).replace("$NUMBER", "17")
        args = args.replace("$ONLY", only).replace("$BASE_URL", "site-base")
        args = args.replace("$decided", "2025-04-03T02:01:00Z")
        # The loop records the exit status to decide whether to retry.
        words = shlex.split(args.removesuffix(" || code=$?"))
        options = [word for word in words if word.startswith("--")]
        if len(options) != len(set(options)):
            raise ValueError("A workflow passes the same option more than once")
        calls.append(vars(parse(words)))
    return calls


def workflow(name):
    return (WORKFLOWS / (name + ".yml")).read_text(encoding="utf-8")


class WorkflowCommands(unittest.TestCase):
    def test_submit_and_recheck(self):
        for kind, selection in (("intake", dict(**ISSUE, open_by_account=9)),
                                ("check", dict(only="chosen")), ("check", dict(only=""))):
            with self.subTest(kind=kind, selection=selection):
                text = workflow(kind)
                common = dict(kind=kind, **TREES, **selection)
                reply = dict(comment=COMMENT) if kind == "intake" else {}
                self.assertEqual(commands(text, selection.get("only", "")), [
                    dict(command="plan", out=TEMP / "job.json", **common),
                    dict(command="fetch", job=TEMP / "job.json", work=TEMP / "work"),
                    dict(command="read", work=TEMP / "work", robot=TEMP / "robot.jar"),
                    dict(command="accept", results=TEMP / "out", **common, **reply),
                ])
                self.assertIn("ROBOT_SHA256: " + READER_SHA256, text)
                self.assertIn("path: ${{ runner.temp }}/work/out", text)
                self.assertIn("path: ${{ runner.temp }}/out", text)

    def test_a_submission_has_one_run_at_a_time_and_one_text_for_both_jobs(self):
        text = workflow("intake")
        self.assertIn("  group: intake-${{ github.event_name }}-${{ github.event.issue.number || inputs.number }}\n  cancel-in-progress: false", text)
        steps = [step for step in text.split("      - name: ") if step.startswith("Take the submission")]
        self.assertEqual(len(steps), 2)
        for step in steps:
            event, other = step.split("          else\n")[:2]
            self.assertIn(""".issue.body // ""' "$GITHUB_EVENT_PATH" > "$RUNNER_TEMP/body.txt\"""", event)
            self.assertNotIn("gh api", event)
            self.assertIn('(.created_at <= \\"$until\\")', other)
            self.assertIn('or (.number == $NUMBER)', other)
            self.assertIn("sort --unique", other)
            self.assertNotIn("| length", other)
        self.assertEqual(*[step[step.index("if ["):step.index("account=")] for step in steps])

    def test_list(self):
        self.assertEqual(commands(workflow("list")), [
            dict(command="approve", decided_at="2025-04-03T02:01:00Z", comment=COMMENT, listed=TEMP / "answer" / "listed",
                 **ISSUE, **TREES)
        ])

    def test_a_failed_reading_that_was_still_recorded_is_answered_once(self):
        text = workflow("intake")
        fault = text[text.index("\n  fault:\n"):]
        self.assertIn("    if: always() && needs.record.result != 'success' && (needs.read.result == 'failure' || "
                      "needs.read.result == 'cancelled' || needs.record.result == 'failure' || "
                      "needs.record.result == 'cancelled')\n", fault)
        check = workflow("check")
        self.assertIn("    if: always() && (contains(needs.*.result, 'failure') || needs.read.result == 'cancelled' || "
                      "needs.record.result == 'cancelled')\n", check[check.index("\n  fault:\n"):])
        answer = text[text.index("\n  answer:\n"):text.index("\n  fault:\n")]
        self.assertIn("    if: always() && needs.record.result == 'success'\n", answer)

    def test_only_a_page_that_the_form_opened_is_taken_up_and_counted(self):
        text = workflow("intake")
        read = text[text.index("\n  read:\n"):text.index("\n  record:\n")]
        self.assertIn("    if: github.event_name == 'workflow_dispatch' || "
                      "contains(github.event.issue.labels.*.name, 'submission') || "
                      "startsWith(github.event.issue.body, '### Address')\n", read)
        record = text[text.index("\n  record:\n"):text.index("\n  publish:\n")]
        self.assertIn("    if: always() && needs.read.result != 'cancelled' && needs.read.result != 'skipped'\n", record)
        # The count knows a submission by the form's heading, so that it does not rest on the label.
        self.assertNotIn("-f labels=", text)
        self.assertEqual(text.count('((.body // \\"\\") | startswith(\\"### Address\\"))'), 2)
        # No text of the page is put into a script: the expression stands in the job's condition alone.
        self.assertEqual(text.count("github.event.issue.body"), 1)
        form = (WORKFLOWS.parent / "ISSUE_TEMPLATE" / "add-an-ontology.yml").read_text(encoding="utf-8")
        self.assertIn('labels: ["submission"]', form)

    def test_withdraw(self):
        from ontology_catalog.register import WITHDRAWAL_REASONS
        text = workflow("withdraw")
        self.assertEqual(commands(text), [dict(command="withdraw", key="$KEY", reason="$REASON", **TREES)])
        options = re.search(r"        options:\n((?:          - .+\n)+)", text)[1]
        # The first choice is no reason, so that a reason is never recorded by a slip.
        self.assertEqual([line.split("- ")[1] for line in options.splitlines()], ["choose-a-reason", *WITHDRAWAL_REASONS])
        self.assertIn("|".join(WITHDRAWAL_REASONS) + ") ;;", text)
        # What the maintainer types travels in the environment alone.
        self.assertNotIn("${{ inputs", text.split("\njobs:\n")[1])
        check = [step for step in text.split("      - name: ") if "CURATORS:" in step]
        self.assertEqual(len(check), 1)
        for words in ("/permission", "github.triggering_actor", '" $STARTER "', '" $ACCOUNT "'):
            self.assertIn(words, check[0])
        self.assertIn("exit 1", check[0].split("yes/admin|yes/write)")[1])
        self.assertLess(text.index("CURATORS:"), text.index("ontology_catalog withdraw"))
        self.assertIn("push --atomic", text)

    def test_a_refused_decision_is_told_from_a_race(self):
        # The server lists the tip of 'data' before the tip of 'main', whatever the order asked.
        for name in ("list", "withdraw"):
            with self.subTest(name=name):
                text = workflow(name)
                self.assertIn("refs/heads/main refs/heads/data | sort --key=2 | cut -f1", text)
                self.assertIn("rev-parse refs/remotes/tip/data refs/remotes/tip/main", text)
                self.assertNotIn("rev-parse refs/remotes/tip/main refs/remotes/tip/data", text)

    def test_a_withdrawal_that_stands_already_is_published_again(self):
        text = workflow("withdraw")
        unchanged = text[text.index('if [ "$changed" = no ]; then'):text.index("# One push for both branches")]
        self.assertIn('echo "recorded=yes" >> "$GITHUB_OUTPUT"', unchanged)
        self.assertIn("if: needs.withdraw.outputs.recorded == 'yes'", text)

    def test_publish(self):
        self.assertEqual(commands(workflow("publish")), [
            dict(command="build", out=TEMP / "site", base_url="site-base", **TREES)
        ])

    def test_both_listing_routes_check_the_curator_and_current_label(self):
        steps = workflow("list").split("      - name: ")
        checks = [step for step in steps if "CURATORS:" in step or "index(\"listed\")" in step]
        self.assertEqual(len(checks), 2)
        for step in checks:
            self.assertNotIn("if: github.event_name", step)
        self.assertIn("/permission", checks[0])
        self.assertIn("github.triggering_actor", checks[0])
        self.assertIn('" $STARTER "', checks[0])
        self.assertIn('" $ACCOUNT "', checks[0])
        self.assertIn("yes/admin|yes/write", checks[0])
        self.assertIn("steps.curator.outputs.outcome != 'not-curator'", checks[1])
        self.assertLess(checks[1].index('index("listed")'), checks[1].index("ontology_catalog approve"))
        self.assertIn("push --atomic", checks[1])

    def test_recording_loops_repeat_the_decision_with_both_tips(self):
        for name, command in (("check", "accept check"), ("intake", "accept intake"), ("list", "approve"),
                              ("withdraw", "withdraw")):
            with self.subTest(name=name):
                text = workflow(name)
                self.assertNotIn("git rebase", text)
                loop = text.index("for attempt in")
                refresh = text.index("fresh", loop)
                decision = text.index("env --unset=GITHUB_TOKEN python -m ontology_catalog " + command, refresh)
                self.assertLess(decision, text.index(" push ", decision))

    def test_offline_and_isolated_suites(self):
        text = workflow("test")
        self.assertIn(READER_SHA256, text)
        self.assertIn("unshare --net", text)
        self.assertEqual(commands(text), [
            dict(command="selftest", robot=None),
            dict(command="selftest", robot=TEMP / "robot.jar"),
            dict(command="selfcheck", target="tree", directory=Path("."))
        ])
