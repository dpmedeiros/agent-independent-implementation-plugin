"""Black-box acceptance tests for the `ship` setting and the instruction argument of `improve fix`.

The contract is docs/design/improvement-loop-reduction.md: "The `ship` setting" in section 1, and section 4, "Release 7:
an instruction is an argument".
"""

import json
import os
from pathlib import Path
import signal
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from test_loop_acceptance import BRANCH, PLUGIN, calls_named, loop_branch  # noqa: E402
from test_loop_any_repo_acceptance import FIX_CONSENT, FIX_PREPARED, STORED_BRIEF, joined  # noqa: E402
from test_loop_items_acceptance import S1, SKILL_CHANGE, commit, wait_until  # noqa: E402
from test_loop_ship_draft_acceptance import ONE_TEST, PREFIX, URL, DraftShipTestCase  # noqa: E402
from terminal import WaitingCommand, run_on_terminal  # noqa: E402

INSTRUCTION = "Name the step in the heading and keep the list as it is."
REVISED = loop_branch(PLUGIN, 2)
EARLIER_LINE = "+Earlier line.\r\n"
EARLIER_FILES = {**SKILL_CHANGE, "docs/notes.md": "# About notes\r\nEarlier line.\r\n"}
REVISED_FILES = {**SKILL_CHANGE, "docs/notes.md": "# About notes\nRevised line.\n"}
PR_CONSENT = (
    f"This starts a model run that prepares a fix for #1 in a copy of {PLUGIN}. When it prepares one, this command "
    "tests it in the sandbox and pushes it to origin, and opens a draft pull request when origin is on github.com and "
    "gh is signed in."
)
PR_QUESTION = "Prepare and ship a fix for #1? [y/N]"
OPENED = f"draft pull request opened: {URL}{ONE_TEST}"


class FixAndShipTestCase(DraftShipTestCase):
    """The ship tests' GitHub world, with `improve fix` run by a person at a terminal and the claude stub as agent."""

    def seed_brief(self):
        return self.seed(files=[], brief=STORED_BRIEF, last_fix=None)

    def ready_fix(self):
        """A ready fix, item 1, that holds EARLIER_FILES and has a brief. Return its commit."""
        sha = self.prepared_branch(files=EARLIER_FILES)
        self.only_listed_item()
        self.edit_item(1, brief=STORED_BRIEF)
        return sha

    def agent(self, number=1, branch=BRANCH, files=SKILL_CHANGE, changed=True):
        note = {"item": number, "verdict": "changed" if changed else "note-only", "branch": branch if changed else None,
                "reason": None if changed else "no longer in the current code", "tests": None}
        return {"IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(),
                "STUB_CLAUDE_NOTE": json.dumps({f"fix:{number}": [note]}),
                "STUB_CLAUDE_COMMIT": json.dumps([commit(branch, files)] if changed else [])}

    def fix(self, *instruction, number=1, typed="y\n", env=None, **agent):
        result = run_on_terminal(self.improve_command("fix", str(number), *instruction),
                                 self.sandbox.env(**{**self.agent(number, **agent), **(env or {})}),
                                 self.sandbox.root, typed, timeout=180)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])
        return result

    def fix_runs(self):
        return [run for run in self.sandbox.claude_runs() if str(run["session"]).startswith("fix:")]

    def only_fix_run(self, result):
        runs = self.fix_runs()
        self.assertEqual(len(runs), 1, result.stdout + result.stderr)
        return runs[0]

    @staticmethod
    def given_to(run):
        """Every text the agent of a run was handed: the strings of its input and its run directory's files."""
        def strings(value):
            if isinstance(value, str):
                yield value
            elif isinstance(value, (dict, list)):
                for inner in value.values() if isinstance(value, dict) else value:
                    yield from strings(inner)
        return [*strings(run["input"]), *run["run_files"].values()]

    def assertGiven(self, run, text):
        self.assertTrue(any(text in given for given in self.given_to(run)), f"the run wasn't given {text!r}")

    def assertNotGiven(self, run, text):
        self.assertFalse([given for given in self.given_to(run) if text in given])

    def replies(self, number=1):
        return [reply["text"] for reply in self.item(number)["replies"]]


class InstructionTests(FixAndShipTestCase):
    """Section 4."""

    def assertReplaced(self, result, branch, earlier):
        """The run's commit is the item's one fix, still ready, and nothing left the machine."""
        self.assertIn(FIX_PREPARED.format(number=1), result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        head = self.committed(branch)
        self.assertNotEqual(head, earlier)
        item = self.only_listed_item()
        self.assertEqual((item["id"], item["state"], item["reason"]), (1, "waiting", "ready-to-ship"))
        change = self.item(1)["change"]
        self.assertEqual((change["branch"], change["head"]), (branch, head))
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, branch): head})
        self.assertEqual((self.branches(), self.commands()), (["main"], []))

    def test_given_a_ready_fix_when_instructed_then_the_run_gets_brief_instruction_and_diff_and_replaces_it(self):
        # Given
        earlier = self.ready_fix()

        # When
        result = self.fix(INSTRUCTION, branch=REVISED, files=REVISED_FILES)

        # Then today's consent and question came first.
        self.assertIn(f"{FIX_CONSENT} Prepare a fix for #1? [y/N]", joined(result.stdout))
        run = self.only_fix_run(result)
        self.assertEqual((run["input"]["mode"], run["input"]["item"]["brief"]["change"]),
                         ("fix", STORED_BRIEF["change"]))
        self.assertIsNone(run["input"]["transcript_path"])
        self.assertGiven(run, INSTRUCTION)
        self.assertGiven(run, EARLIER_LINE)  # With its carriage return: the diff's bytes.
        self.assertReplaced(result, REVISED, earlier)
        self.assertIn(INSTRUCTION, self.replies())
        self.assertIn(INSTRUCTION, self.improve("show", "1").stdout)

    def test_given_a_run_that_names_the_earlier_branch_again_when_instructed_then_its_commit_replaces_the_fix(self):
        earlier = self.ready_fix()

        result = self.fix(INSTRUCTION, files=REVISED_FILES)

        self.assertReplaced(result, BRANCH, earlier)

    def test_given_an_instructed_run_that_prepares_nothing_then_the_earlier_fix_stays_ready(self):
        earlier = self.ready_fix()

        result = self.fix(INSTRUCTION, changed=False)

        self.only_fix_run(result)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        item = self.only_listed_item()
        self.assertEqual((item["state"], item["reason"]), ("waiting", "ready-to-ship"))
        self.assertEqual(self.item(1)["change"]["head"], earlier)
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, BRANCH): earlier})

    def test_given_an_open_item_when_instructed_then_the_run_gets_the_brief_and_the_instruction(self):
        self.seed_brief()

        result = self.fix(INSTRUCTION)

        run = self.only_fix_run(result)
        self.assertEqual(run["input"]["item"]["brief"]["change"], STORED_BRIEF["change"])
        self.assertGiven(run, INSTRUCTION)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.item(1)["change"]["head"], self.committed(BRANCH))
        self.assertIn(INSTRUCTION, self.replies())

    def test_given_the_question_answered_no_when_instructed_then_nothing_runs_or_changes(self):
        self.ready_fix()
        before = (self.items(), self.quarantined())

        result = self.fix(INSTRUCTION, typed="n\n")

        self.assertIn("Prepare a fix for #1? [y/N]", result.stdout, result.stderr)
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.fix_runs(), self.items(), self.quarantined()), ([], *before))

    def test_given_a_blocked_fix_when_instructed_then_the_run_replaces_it(self):
        earlier = self.prepared_branch(files={**SKILL_CHANGE, "docs/setup.md": "password: hunter2hunter2\n"})
        self.only_listed_item()
        self.edit_item(1, brief=STORED_BRIEF)
        self.assertEqual(self.item(1)["state"], "blocked")

        result = self.fix(INSTRUCTION, branch=REVISED, files=REVISED_FILES)

        self.only_fix_run(result)
        self.assertReplaced(result, REVISED, earlier)

    def test_given_an_earlier_diff_that_cannot_be_read_when_instructed_then_no_run_starts(self):
        earlier = self.ready_fix()
        blob = fixtures.git(self.sandbox, self.repo, "rev-parse", f"{earlier}:docs/notes.md").strip()
        (self.repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()

        result = self.fix(INSTRUCTION)

        self.assertIn("no fix run: the diff of #1's fix can't be read: ", result.stdout + result.stderr)
        self.assertEqual((result.returncode, self.fix_runs()), (1, []))

    def test_given_a_wrong_instruction_argument_then_it_is_a_usage_error(self):
        self.seed_brief()
        for arguments, message in ((("",), "the instruction is empty"), (("one", "two"), "unknown argument: two"),
                                   (("--force",), "unknown argument: --force")):
            with self.subTest(arguments):
                result = self.improve("fix", "1", *arguments)

                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)
        self.assertEqual(self.fix_runs(), [])

    def test_given_the_ref_moved_by_the_user_when_the_instructed_run_fails_then_it_says_failed(self):
        earlier = self.ready_fix()
        ready, release = self.sandbox.root / "ready", self.sandbox.root / "release"
        env = {**self.agent(changed=False), "STUB_CLAUDE_NOTE": "{}",
               "STUB_CLAUDE_GATE": json.dumps({"ready": str(ready), "release": str(release)})}
        command = WaitingCommand(self.improve_command("fix", "1", INSTRUCTION), self.sandbox.env(**env),
                                 self.sandbox.root)
        self.addCleanup(command.close)
        self.assertTrue(command.wait_for("[y/N]"))
        command.type("y\n")
        self.assertTrue(wait_until(ready.exists, 60), command.shown())
        moved = fixtures.git(self.sandbox, self.repo, "commit-tree", f"{earlier}^{{tree}}", "-p", earlier,
                             "-m", "moved").strip()
        fixtures.git(self.sandbox, self.repo, "update-ref", fixtures.quarantine_ref(PLUGIN, BRANCH), moved)
        self.status()  # A load takes the moved ref's commit, without the run lock.
        self.assertEqual(self.item(1)["change"]["head"], moved)

        release.touch()
        result = command.finish(timeout=60)

        self.assertIn("fix: failed", result.stdout, result.stderr)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_given_an_open_pull_request_when_instructed_then_the_user_is_sent_there(self):
        self.opened()
        self.status()  # A load may store the item's due check; it never moves an item with an open pull request.
        before = self.items()
        self.assertPullRequestOpen()

        result = self.fix(INSTRUCTION)

        self.assertIn("improve: #1 has an open pull request; comment there, or close it and run improve ship, then "
                      "improve fix 1 ", result.stderr)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertNotIn("[y/N]", result.stdout)
        self.assertEqual((self.fix_runs(), self.items()), ([], before))

    def test_given_a_closed_pull_request_when_instructed_then_the_run_starts_without_the_earlier_diff(self):
        # Given
        self.opened(EARLIER_FILES)
        self.edit_item(1, brief=STORED_BRIEF)
        self.sandbox.settle_pr(URL, "CLOSED")
        self.ship()
        self.assertEqual(self.item(1)["state"], "open")

        # When
        result = self.fix(INSTRUCTION, branch=REVISED, files=REVISED_FILES)

        # Then
        run = self.only_fix_run(result)
        self.assertGiven(run, INSTRUCTION)
        self.assertNotGiven(run, "Earlier line.")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_given_an_instructed_fix_when_a_later_review_runs_then_its_issue_record_holds_the_instruction(self):
        self.seed_brief()
        result = self.fix(INSTRUCTION)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        self.review(S1, self.noted())

        (run,) = [run for run in self.sandbox.claude_runs() if run["session"] == S1]
        self.assertIn(INSTRUCTION, run["run_files"].get("issues/1.txt", ""))

    def test_given_a_dismissed_item_when_instructed_then_it_is_refused_as_today(self):
        self.seed_brief()
        self.dismiss(1)
        before = self.items()

        result = self.fix(INSTRUCTION)

        self.assertEqual((result.returncode, result.stderr.strip()), (2, "#1 is dismissed"), result.stdout)
        self.assertEqual((self.fix_runs(), self.items()), ([], before))


class ShipSettingTests(FixAndShipTestCase):
    """Section 1, "The `ship` setting". No run here may call `gh pr merge` (`fix` and `ship` assert it)."""

    def set_ship(self, value):
        self.sandbox.write_config([self.repo], self.marketplace)
        with open(self.sandbox.state / "config.toml", "a", encoding="utf-8") as config:
            config.write(f"\n[repo.{json.dumps(str(self.repo))}]\nkey = {json.dumps(PLUGIN)}\n"
                         f"ship = {json.dumps(value)}\n")

    def assertNothingPublished(self):
        self.assertEqual((self.branches(), self.commands()), (["main"], []))

    def assertReady(self, number):
        self.assertEqual((self.item(number)["state"], self.item(number)["reason"]), ("waiting", "ready-to-ship"))

    def test_given_prepare_or_any_other_value_when_fixed_then_nothing_is_published(self):
        for value in ("prepare", "merge", "sometimes"):
            with self.subTest(value):
                number = self.seed_brief()
                self.set_ship(value)

                result = self.fix(number=number, branch=loop_branch(PLUGIN, number))

                self.assertIn(f"Prepare a fix for #{number}? [y/N]", result.stdout, result.stderr)
                self.assertIn(FIX_PREPARED.format(number=number), result.stdout)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNothingPublished()
                self.assertReady(number)

    def test_given_each_value_when_repos_are_listed_then_the_line_says_what_acts(self):
        self.set_ship("prepare")
        plain, *rest = self.improve("repos").stdout.splitlines()
        # Release 6, section 3: the marketplace's other entries follow the repos.
        self.assertEqual(rest[:1], ["In the marketplace as last fetched, but not added to the loop:"])
        self.assertNotIn("ship", plain.replace(str(self.repo), ""))
        for value, ending in (("pr", "; ship = pr"), ("merge", "; ship = merge, which acts as prepare"),
                              ("sometimes", "; ship = sometimes, which acts as prepare")):
            with self.subTest(value):
                self.set_ship(value)

                result = self.improve("repos")

                self.assertEqual(result.stdout.splitlines(), [plain + ending, *rest], result.stderr)

    def test_given_pr_when_the_fix_is_prepared_then_the_same_command_opens_a_draft(self):
        # Given
        self.seed_brief()
        self.set_ship("pr")

        # When
        result = self.fix()

        # Then
        self.assertIn(f"{PR_CONSENT} {PR_QUESTION}", joined(result.stdout), result.stderr)
        lines = result.stdout.splitlines()
        self.assertIn(PREFIX + OPENED, lines, result.stdout + result.stderr)
        self.assertLess(lines.index(FIX_PREPARED.format(number=1)), lines.index(PREFIX + OPENED))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.commands(), ["pr list", "pr create"])
        self.assertIn("--draft", self.gh()[-1])
        self.assertPullRequestOpen()

    def test_given_pr_and_other_work_when_one_item_is_fixed_then_only_that_fix_is_shipped(self):
        # Given an open pull request, item 1, another ready fix, item 2, and the finding to fix, item 3.
        self.opened()
        other, third = loop_branch(PLUGIN, 2), loop_branch(PLUGIN, 3)
        sha = self.prepared_branch(other, files={"docs/other.md": "# About other\nFrom another fix.\n"})
        self.assertEqual(len(self.listed()), 2)
        self.assertEqual(self.seed_brief(), 3)
        self.set_ship("pr")
        before, branches = len(self.gh()), self.branches()

        # When
        result = self.fix(number=3, branch=third)

        # Then
        self.assertEqual(self.commands(before), ["pr list", "pr create"], result.stdout + result.stderr)
        self.assertEqual(len(set(self.branches()) - set(branches)), 1)
        self.assertTrue(set(self.branches()) - set(branches) <= {f"auto-improve/3-{self.committed(third)[:12]}"})
        self.assertReady(2)
        self.assertEqual(self.quarantined()[fixtures.quarantine_ref(PLUGIN, other)], sha)

    def test_given_pr_and_a_ready_fix_when_instructed_then_the_replacement_is_shipped(self):
        self.ready_fix()
        self.set_ship("pr")

        result = self.fix(INSTRUCTION, branch=REVISED, files=REVISED_FILES)

        self.assertIn(f"{PR_CONSENT} {PR_QUESTION}", joined(result.stdout), result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.branches(), sorted(["main", f"auto-improve/1-{self.committed(REVISED)[:12]}"]))
        self.assertPullRequestOpen()

    def test_given_pr_answered_no_then_no_run_starts(self):
        self.seed_brief()
        self.set_ship("pr")

        result = self.fix(typed="n\n")

        self.assertIn(PR_QUESTION, result.stdout, result.stderr)
        self.assertEqual((result.returncode, self.fix_runs()), (1, []))
        self.assertNothingPublished()

    def test_given_pr_and_a_run_that_prepares_nothing_then_nothing_is_shipped(self):
        self.seed_brief()
        self.set_ship("pr")

        result = self.fix(changed=False)

        self.assertIn(PR_QUESTION, result.stdout, result.stderr)
        self.only_fix_run(result)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNothingPublished()

    def test_given_pr_and_a_ship_that_fails_then_the_command_exits_1_and_the_fix_stays_ready(self):
        self.seed_brief()
        self.set_ship("pr")

        result = self.fix(env={"STUB_GH_FAIL_ON": "pr create"})

        self.assertIn(f"{PREFIX}failed: pushed to origin as auto-improve/1-", result.stdout, result.stderr)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertReady(1)
        self.assertLine(self.ship(), OPENED)

    def test_given_pr_when_ctrl_c_stops_the_ship_step_then_it_says_how_to_go_on(self):
        # Given a fix whose test waits.
        self.seed_brief()
        self.set_ship("pr")
        ready = self.sandbox.root / "test.pid"
        waits = ("import os\nimport pathlib\nimport time\nimport unittest\n\n\nclass Waits(unittest.TestCase):\n"
                 f"    def test_waits(self):\n        pathlib.Path({str(ready)!r}).write_text(str(os.getpid()))\n"
                 "        time.sleep(60)\n")
        command = WaitingCommand(
            self.improve_command("fix", "1"),
            self.sandbox.env(**self.agent(files={**SKILL_CHANGE, "tests/test_waits.py": waits})), self.sandbox.root)
        self.addCleanup(command.close)
        self.assertTrue(command.wait_for("[y/N]"))
        self.assertIn(PR_QUESTION, command.shown())
        command.type("y\n")
        self.assertTrue(wait_until(lambda: ready.exists() and ready.read_text() or command.process.poll() is not None,
                                   60))
        self.assertIsNone(command.process.poll(), command.shown())

        # When
        os.killpg(command.process.pid, signal.SIGINT)
        result = command.finish(timeout=60)

        # Then
        self.assertIn("stopped while shipping the fix for #1; run improve ship to go on", result.stdout, result.stderr)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(wait_until(lambda: not running(int(ready.read_text())), 10), "the test still runs")
        self.assertReady(1)
        # Ship lists the branch's pull requests before it runs the tests (step 3), and publishes nothing.
        self.assertEqual((self.branches(), self.commands()), (["main"], ["pr list"]))

    def test_given_pr_and_a_check_of_ships_that_fails_then_ships_line_ends_the_command_before_the_question(self):
        self.set_ship("pr")
        published = self.sandbox.state / "published.json"

        def without(*tools):
            directory = self.sandbox.install_tools(directory=self.sandbox.root / f"without-{tools[0]}")
            for tool in tools:
                (directory / tool).unlink()
            return {"PATH": str(directory)}

        def hold_published():
            published.write_text('{"widget-plugin auto-improve/x": {}}', encoding="utf-8")
            return {}

        def lose_default_branch():
            published.unlink(missing_ok=True)
            for ref in ("refs/remotes/origin/HEAD", "refs/remotes/origin/main"):
                fixtures.git(self.sandbox, self.repo, "update-ref", "--no-deref", "-d", ref)
            return {}

        cases = (("no git", lambda: without("git"), "missing required tools: git", 2),
                 ("no sandbox", lambda: without("bwrap", "sandbox-exec"), "cannot run branch tests in a sandbox: ", 2),
                 ("published.json", hold_published, "cannot ship: published.json holds branches", 1),
                 ("default branch", lose_default_branch, f"{PLUGIN}: ", 1))
        for name, broken, start, code in cases:
            with self.subTest(name):
                number = self.seed_brief()
                env = broken()
                shipped = self.improve("ship", **env)
                (line,) = [line for line in (shipped.stdout + shipped.stderr).splitlines() if line.startswith(start)]

                result = self.fix(number=number, env=env, branch=loop_branch(PLUGIN, number))

                self.assertIn(line, (result.stdout + result.stderr).splitlines())
                self.assertEqual((result.returncode, shipped.returncode), (code, code), result.stderr)
                self.assertNotIn("[y/N]", result.stdout)
                self.assertEqual(self.fix_runs(), [])

    def test_given_pr_when_a_review_and_the_timers_run_happen_then_nothing_is_published(self):
        self.ready_fix()
        self.set_ship("pr")

        self.review(S1, self.noted())
        result = self.improve("review", "--auto", IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command())

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNothingPublished()
        self.assertReady(1)


def running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True
