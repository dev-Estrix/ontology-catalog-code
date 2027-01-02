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
        # The check keeps the program's one line of report in a file.
        args = match[1].replace(' > "$RUNNER_TEMP/report.json"', "")
        args = args.replace('"$(cat "$RUNNER_TEMP/open.txt")"', '"9"')
        args = args.replace("$RUNNER_TEMP", str(TEMP)).replace("$NUMBER", "17")
        args = args.replace("$ONLY", only).replace("$BASE_URL", "site-base")
        args = args.replace("$decided", "2025-04-03T02:01:00Z").replace("$label", "listed as entered")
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
            dict(command="approve", decided_at="2025-04-03T02:01:00Z", said=TEMP / "said.txt", label="listed as entered",
                 comment=COMMENT, listed=TEMP / "answer" / "listed", **ISSUE, **TREES)
        ])

    def test_either_of_two_labels_starts_a_decision_and_the_answer_takes_the_same_one_off(self):
        text = workflow("list")
        self.assertIn("    if: github.event_name == 'workflow_dispatch' || github.event.label.name == 'listed' || "
                      "github.event.label.name == 'listed as entered'\n", text)
        self.assertIn('index($label) != null', text)
        self.assertIn('--remove-label "${LABEL:-listed}" || true', text)
        self.assertIn('if [ -n "$LABEL" ] && again gh issue edit "$NUMBER"', text)
        self.assertNotIn("--remove-label listed", text)

    def test_only_the_catalogs_own_comments_before_the_label_reach_the_decision(self):
        text = workflow("list")
        line = next(line for line in text.splitlines() if line.endswith('> "$RUNNER_TEMP/said.txt"'))
        self.assertIn('select(.user.login == \\"github-actions[bot]\\" and .created_at < \\"$decided\\") | .body', line)
        # A request that fails has to end the step. So its answer goes to a file and through no pipe.
        self.assertNotIn('" | ', line)
        self.assertLess(text.index("          decided="), text.index(line))

    def test_a_failed_reading_that_was_still_recorded_is_answered_once(self):
        text = workflow("intake")
        fault = text[text.index("\n  fault:\n"):]
        self.assertIn("    if: always() && ((needs.record.result != 'success' && (needs.read.result == 'failure' || "
                      "needs.read.result == 'cancelled' || needs.record.result == 'failure' || "
                      "needs.record.result == 'cancelled')) || ", fault)
        check = workflow("check")
        self.assertIn("    if: always() && (contains(needs.*.result, 'failure') || needs.read.result == 'cancelled' || "
                      "needs.record.result == 'cancelled' || ", check[check.index("\n  fault:\n"):])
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
        # The count takes every issue that the account opened in the day: a label can be missing and a text can be edited.
        self.assertNotIn("-f labels=", text)
        self.assertNotIn("startswith(", text)
        # A run started by hand is a maintainer's and is not held to the submitter's count.
        self.assertEqual(text.count('if [ "$GITHUB_EVENT_NAME" = "workflow_dispatch" ]; then level=write; fi'), 2)
        # No text of the page is put into a script: the expression stands in the job's condition alone.
        self.assertEqual(text.count("github.event.issue.body"), 1)
        form = (WORKFLOWS.parent / "ISSUE_TEMPLATE" / "add-an-ontology.yml").read_text(encoding="utf-8")
        self.assertIn('labels: ["submission"]', form)

    def test_the_form_text_is_read_with_the_line_ends_of_a_browser(self):
        from tempfile import TemporaryDirectory
        from ontology_catalog import jobs
        address = "https://example.org/onto.owl"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "body.txt"
            for text in ("### Address\n\n" + address, "### Address\r\n\r\n" + address + "\r\n", "### Address \r\n\r\n" + address):
                path.write_bytes(text.encode())
                self.assertEqual(jobs.form(path), address)
            path.write_bytes(("### Address\r\n\r\n" + address + "\r\nand more").encode())
            self.assertIsNone(jobs.form(path))

    def test_only_what_was_recorded_is_published_and_every_result_is_answered(self):
        text = workflow("intake")
        record = text[text.index("\n  record:\n"):text.index("\n  publish:\n")]
        self.assertIn("      recorded: ${{ steps.place.outputs.recorded }}\n", record)
        push = record.index(' push "$remote" HEAD:refs/heads/data || took; then')
        self.assertIn('echo "recorded=yes" >> "$GITHUB_OUTPUT"', record[push:record.index("exit 0", push)])
        self.assertEqual(record.count('echo "recorded=yes"'), 2)
        publish = text[text.index("\n  publish:\n"):text.index("\n  answer:\n")]
        self.assertIn("    if: always() && needs.record.result == 'success' && needs.record.outputs.recorded == 'yes'\n", publish)
        answer = text[text.index("\n  answer:\n"):text.index("\n  fault:\n")]
        for words in ('if [ -n "$EXPECT" ] && [ "$sum" = "$EXPECT" ]; then', "recorded nothing new", "failure)", "cancelled)"):
            self.assertIn(words, answer)
        # The answer job posts only the text whose sum the recording job itself named, whatever file arrives.
        self.assertIn("      answer: ${{ steps.place.outputs.answer }}\n", record)
        self.assertEqual(record.count("              told\n              exit 0\n"), 2)
        self.assertIn("          EXPECT: ${{ needs.record.outputs.answer }}\n", answer)
        self.assertIn('if [ -s "$file" ]; then say --body-file "$file"; fi', answer)
        self.assertEqual(answer.count("--body-file"), 1)
        # A push whose answer was lost is found recorded at the next try, and is then published.
        nothing = record[record.index('echo "Nothing to record."'):record.index("git -C \"$data\" commit")]
        self.assertIn('if [ "$attempt" -gt 1 ]; then echo "recorded=yes" >> "$GITHUB_OUTPUT"; fi', nothing)

    def test_reading_jobs_take_both_branches_in_one_fetch(self):
        # A listing moves both branches in one push. Two separate checkouts can catch one branch before it and one after.
        pair = '"+refs/heads/main:refs/remotes/tip/main" "+refs/heads/data:refs/remotes/tip/data"'
        for name, job, command in (("check", "read", "ontology_catalog plan check"), ("publish", "build", "ontology_catalog build")):
            with self.subTest(name=name):
                text = workflow(name)
                part = text[text.index(f"\n  {job}:\n"):]
                self.assertLess(part.index(pair), part.index(command))
                self.assertLess(part.index("reset --quiet --hard refs/remotes/tip/data"), part.index(command))

    def test_a_job_at_its_time_limit_is_told(self):
        listing = workflow("list")
        self.assertIn("    if: always() && (needs.list.result == 'failure' || needs.list.result == 'cancelled' || ",
                      listing[listing.index("\n  fault:\n"):])
        withdrawal = workflow("withdraw")
        fault = withdrawal[withdrawal.index("\n  fault:\n"):]
        self.assertIn("needs.withdraw.outputs.curator == 'yes'", fault)
        # A publication that a newer one replaced is no failure, and the program's own refusal of a key opens no page.
        self.assertIn("(needs.withdraw.outputs.recorded == 'yes' && needs.publish.result == 'failure')", fault)
        self.assertIn("needs.withdraw.outputs.refused != 'yes'", fault)
        self.assertIn('title="A withdrawal did not finish: $KEY"', fault)
        first = withdrawal[withdrawal.index("CURATORS:"):withdrawal.index("actions/checkout")]
        self.assertLess(first.index('echo "passed=yes"'), first.index("/permission"))
        self.assertLess(first.index('echo "passed=no"'), first.index("exit 1", first.index('echo "passed=no"')))
        self.assertIn("      issues: write\n", fault)
        self.assertNotIn("contents:", fault)
        self.assertIn("  group: check-${{ github.event_name }}\n", workflow("check"))

    def test_a_check_that_ended_well_still_tells_of_its_own_faults(self):
        text = workflow("check")
        record = text[text.index("\n  record:\n"):text.index("\n  publish:\n")]
        self.assertIn("      faults: ${{ steps.place.outputs.faults }}\n", record)
        self.assertIn("jq --raw-output '.catalog_errors // 0' \"$RUNNER_TEMP/report.json\"", record)
        self.assertIn('--records catalog --data data > "$RUNNER_TEMP/report.json" || code=$?', record)
        # The report is shown before the step ends on the program's failure, and the counts are told on both good endings.
        self.assertLess(record.index('cat "$RUNNER_TEMP/report.json"'), record.index('if [ "$code" -ne 0 ]; then exit "$code"; fi'))
        self.assertEqual(record.count("              tell\n              exit 0\n"), 2)
        fault = text[text.index("\n  fault:\n"):]
        self.assertIn("needs.record.result == 'cancelled' || needs.record.outputs.faults != '')\n", fault)
        # The program's count of listings without a result also takes one that was listed during the run. It opens no page.
        self.assertNotIn("unreached", text)
        self.assertNotIn(".not_checked", text)
        self.assertIn('elif [ "$FAULTS" -gt 0 ]; then', fault)
        from ontology_catalog import accept
        import inspect
        self.assertIn('report["catalog_errors"]', inspect.getsource(accept))

    def test_a_failure_before_or_during_the_daily_step_does_not_imply_missing_results(self):
        # A later checkout can fail even on a completed day. The gate may have failed or never run.
        text = workflow("check")
        fault = text[text.index("\n  fault:\n"):]
        self.assertIn("          DAILY_GATE: ${{ needs.read.outputs.gate }}\n", fault)
        message = fault[fault.index('if [ "$RECORDED" != "success" ]'):fault.index('elif [ "$READ" != "success" ]')]
        self.assertIn("The read job ended with '$READ'. The record job ended with '$RECORDED'.", message)
        self.assertIn('if [ "$GITHUB_EVENT_NAME" = "schedule" ] && [ "${DAILY_GATE:-skipped}" != "success" ]; then\n'
                      '              text="$text This run could not tell whether the scheduled check was already complete."', message)
        self.assertNotIn("stopped before it had recorded all its results", fault)

    def test_an_open_fault_page_hides_no_later_fault(self):
        # One page for each kind of fault. A later fault is added to the open page, and only the catalog's own page counts.
        for name in ("check", "intake", "list", "withdraw"):
            with self.subTest(name=name):
                text = workflow(name)
                fault = text[text.index("\n  fault:\n"):]
                self.assertIn("-f state=open -f creator='github-actions[bot]'", fault)
                self.assertIn("select((.pull_request | not) and .title == $title)", fault)
                self.assertLess(fault.index('gh issue comment "$number"'), fault.index("gh issue create"))
                self.assertNotIn("already open", text)
                self.assertNotIn("--search", text)
        check = workflow("check")
        fault = check[check.index("\n  fault:\n"):]
        # A run that stopped early or was not published names the results that need a maintainer beside the other fault.
        self.assertEqual(fault.count('$own$more"\n'), 2)
        # Pages that were not published are not said to show anything.
        self.assertIn('shown="After the next publication, see each listing\'s latest attempt for what stopped', fault)
        self.assertIn('if [ "$PUBLISHED" = "success" ]; then shown="See each listing\'s latest attempt for what stopped and '
                      'what the catalog could establish."; fi', fault)
        self.assertEqual(fault.count('$shown"\n'), 2)
        # A counted result can be an axiom step whose cause is not established. Of such results the page does not say
        # whose fault they were. It says so only of a failure of the run itself.
        self.assertNotIn("the catalog's own program failed on those listings", fault)
        self.assertIn('text="A check of the listed ontologies ended. Listings that need a maintainer to check the run: '
                      '$FAULTS. $shown"', fault)
        self.assertEqual(fault.count("$own"), 4)
        self.assertIn('own=" The fault is the catalog\'s, not an ontology\'s."', fault)
        self.assertIn('page "$title" "$text The run: $RUN_URL"', fault)

    def test_an_answer_that_could_not_be_written_is_tried_again_and_then_told(self):
        for name, needs in (("intake", "read, record, publish, answer"), ("list", "list, publish, answer")):
            with self.subTest(name=name):
                text = workflow(name)
                answer = text[text.index("\n  answer:\n"):text.index("\n  fault:\n")]
                self.assertIn("for try in 1 2 3; do", answer)
                # Every comment of the answer goes through the helper that tries again.
                self.assertEqual(answer.count("gh issue comment"), 1)
                fault = text[text.index("\n  fault:\n"):]
                self.assertIn(f"    needs: [{needs}]\n", fault)
                self.assertIn("needs.answer.result == 'failure' || needs.answer.result == 'cancelled' || "
                              "needs.publish.result == 'failure')\n", fault)
                # A publication that failed is told to the maintainers on a page of the catalog's own.
                self.assertIn('page "The catalog\'s pages could not be published"', fault)
                self.assertIn('exit "$told"', fault)
        # A decision that listed nothing can have recorded something, and its failed publication is told as well.
        listing = workflow("list")
        answer = listing[listing.index("\n  answer:\n"):listing.index("\n  fault:\n")]
        self.assertLess(answer.index("          esac\n"), answer.index('if [ "$PUBLISHED" = "failure" ]; then'))
        self.assertLess(answer.index('if [ "$PUBLISHED" = "failure" ]; then'), answer.index("again gh issue close"))
        # A publication that a newer one replaced is told, a label is said to be off only when it is,
        # and an issue that could not be closed is told as that.
        self.assertIn('          elif [ "$PUBLISHED" = "cancelled" ]; then\n', answer)
        self.assertIn('&& again gh issue edit "$NUMBER" --repo "$GITHUB_REPOSITORY" --remove-label "$LABEL"; then', answer)
        self.assertIn('|| say --body "The listing is recorded. This issue could not be closed just now', answer)
        # The maintainers' page is written with the same three tries.
        for name in ("check", "intake", "list", "withdraw"):
            text = workflow(name)
            page = text[text.index("          page() {\n"):]
            page = page[:page.index("\n          }\n")]
            self.assertIn("for try in 1 2 3; do", page)
            self.assertEqual(page.count("&& return 0"), 2)

    def test_the_time_of_a_decision_is_held_to_its_form_before_a_filter_uses_it(self):
        text = workflow("list")
        form = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z) ;;"
        self.assertLess(text.index('decided="${LABEL_TIME:-'), text.index(form))
        self.assertLess(text.index(form), text.index('.created_at < \\"$decided\\"'))

    def test_a_push_whose_answer_was_lost_is_not_made_again(self):
        one, two = 'push "$remote" HEAD:refs/heads/data || took; then', "HEAD:refs/heads/main || took; then"
        for name, push in (("check", one), ("intake", one), ("list", two), ("withdraw", two)):
            with self.subTest(name=name):
                text = workflow(name)
                self.assertEqual(text.count(push), 1)
                took = text[text.index("          took() {\n"):text.index("for attempt in")]
                # GitHub is asked again when it gives no answer, and only a commit that stands there counts as taken.
                self.assertIn("            for ask in 1 2 3 4; do\n", took)
                if push == one:
                    self.assertIn('                git -C "$data" merge-base --is-ancestor HEAD FETCH_HEAD\n'
                                  "                return\n", took)
                else:
                    self.assertIn('                git -C "$main" merge-base --is-ancestor HEAD refs/remotes/took/main || return 1\n'
                                  '                git -C "$main" merge-base --is-ancestor "$(git -C "$data" rev-parse HEAD)" '
                                  "refs/remotes/took/data\n                return\n", took)
                self.assertIn("            done\n            return 1\n          }\n", took)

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
        checks = [step for step in steps if "CURATORS:" in step or "index($label)" in step]
        self.assertEqual(len(checks), 2)
        for step in checks:
            self.assertNotIn("if: github.event_name", step)
        self.assertIn("/permission", checks[0])
        self.assertIn("github.triggering_actor", checks[0])
        self.assertIn('" $STARTER "', checks[0])
        self.assertIn('" $ACCOUNT "', checks[0])
        self.assertIn("yes/admin|yes/write", checks[0])
        self.assertIn("steps.curator.outputs.outcome != 'not-curator'", checks[1])
        self.assertLess(checks[1].index('index($label)'), checks[1].index("ontology_catalog approve"))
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

    def test_runs_that_start_together_all_get_a_turn(self):
        # Each push lets one run through, so twenty labels set at once need many tries. A growing pause would use up their time.
        for name in ("check", "intake", "list", "withdraw"):
            with self.subTest(name=name):
                text = workflow(name)
                loop = text[text.index("for attempt in $(seq 40); do\n"):text.index("after forty tries")]
                self.assertEqual(loop.count("sleep $(( (RANDOM % 10) + 2 ))\n"), 1)
        loop = workflow("list").split("for attempt in")[1].split("after forty tries")[0]
        self.assertEqual(loop.count("gh api"), 1)

    def test_offline_and_isolated_suites(self):
        text = workflow("test")
        self.assertIn(READER_SHA256, text)
        self.assertIn("unshare --net", text)
        self.assertEqual(commands(text), [
            dict(command="selftest", robot=None),
            dict(command="selftest", robot=TEMP / "robot.jar"),
            dict(command="selfcheck", target="tree", directory=Path("."))
        ])
