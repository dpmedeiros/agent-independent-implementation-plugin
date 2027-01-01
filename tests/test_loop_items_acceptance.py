"""Black-box acceptance tests for the improvement loop's numbered items (Release 1 of the loop redesign).

They run loop/improve.py as a subprocess against a 0.2.81 state directory, and check the commands' results, the
user repo's refs and the files in the state directory. The requirements are sections 4.3, 6, 13 and 14 of
docs/design/improvement-loop-redesign.md; R1-n names a choice listed in section 14. O, C, K and R4-A numbers are
answers, rules and acceptance cases of Releases 4.1 and 4.3 in docs/design/improvement-loop-release-4.md. Only
`improve fix <id>` prepares a fix (K37), so a test that needs one runs it (`FixRuns.prepare_fix`).
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from typing import NamedTuple
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, REAL_GIT, read_json_lines, run, write_executable  # noqa: E402
from terminal import WaitingCommand, run_on_terminal  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, EARLIER_SESSION, IMPROVE, PLUGIN, ImproveTestCase, calls_named, jira_style_key, loop_branch, seed_finding,
    session_entry, session_id, stop_process, wait_until,
)
from timer_fixtures import turn_timer_on  # noqa: E402

OTHER_PLUGIN = "gadget-plugin"
S1, S2, S3, S4 = (session_id(name) for name in ("s1", "s2", "s3", "s4"))
SKILL_CHANGE = {fixtures.SKILL_PATH: fixtures.SKILL_FRONTMATTER + "Prefer the shorter form.\n"}
AGENT_CHANGE = {"agents/helper.md": "Be brief.\n"}
CI_CHANGE = {".github/workflows/check.yml": "on: push\n"}
FOUND_OUTSIDE = "prepared outside the item list"
NEWER_SCHEMA_MESSAGE = (
    "the loop was updated by a newer plugin version; run improve from a session started after the update"
)
STATUS_KEYS = {"schema", "generation", "paused", "running", "items", "upgrades", "finished", "warnings", "expired"}
STATUS_ITEM_KEYS = {
    "id", "label", "state", "reason", "repo", "head", "protected", "github_only", "via_agent", "sessions", "project",
    "date", "pr",
}
# C4 of Release 4.1: what logs/worker.log says about each staged branch that no quarantine ref holds.
NOT_KEPT = re.compile(r"(?m)^\S+ (\S+) of (\S+) wasn't kept \(commit ([0-9a-f]+)\)$")
EVERY_STATE_COMMAND = ((), ("--json",), ("show", "1"), ("dismiss", "1"), ("ship",), ("review", S1))
RUN_SECONDS = 60
SOURCE = "skills/example/SKILL.md"
# `last_fix`'s result when 6.5's rule 5 or the import refuses the branch a fix note names (K40).
REFUSED = "not kept: the branch was refused"
# Characters a terminal shows as nothing or obeys, which `show` leaves out: an escape, a soft hyphen, zero-width and
# bidirectional ones, variation selectors, a byte order mark and tag characters, which can spell a hidden sentence.
HIDDEN_TEXT = "\x1b\u00ad\u200b\u200d\u202e\u2066\ufe0f\ufeff\U000e0041\U000e0100"
NO_BRIEF = "brief: none; a review that sees the problem again writes one"
NO_PLAN = "no planned change in your repos; only the changes it strongly suggests can fix it"
BRIEF_HEADING = "brief, written by a review, untrusted:"
MORE = "more: improve show 1 --detail"
ISSUES_HEADER = "issue, state, repo, source, files, cause"
# What a stored item of an earlier version lacks, and what that means.
ITEM_DEFAULTS = {"files": [], "brief": None, "last_fix": None}


def finding(cause="The guide repeats a step.", **fields):
    return {"cause": cause, "source": SOURCE, **fields}


def brief(**fields):
    """The plan for a fix as a review writes it (K42)."""
    return {"place": "The heading on setup.", "evidence": "The session ran one step twice.", "lines": [12, 15, 27],
            "change": "Remove the second copy of the step.", "ruled_out": "A missing hook, which ran.",
            "verify": "Read the list of steps once more.", **fields}


def none_yet(number=1):
    return f"fix: none yet; run improve fix {number} to prepare one"


def fix_key(number):
    """What the claude stub calls a fix run where a review has its session id."""
    return f"fix:{number}"


def commit(branch, files=None, **fields):
    """One commit request for the claude stub; see STUB_CLAUDE_COMMIT."""
    return {"branch": branch, "files": SKILL_CHANGE if files is None else files, **fields}


class ItemsTestCase(ImproveTestCase):
    """A widget-plugin checkout and a marketplace as 0.2.81 left them, with helpers that read the loop's items."""

    def state_file(self, name):
        path = self.sandbox.state / name
        self.assertTrue(path.is_file(), f"the loop wrote no {name}")
        return path

    def stored_state(self):
        return json.loads(self.state_file("state.json").read_text(encoding="utf-8"))

    def items(self):
        return self.stored_state()["items"]

    def item(self, number):
        items = self.items()
        self.assertIn(str(number), items)
        return items[str(number)]

    def edit_item(self, number, **changes):
        """Store an item as a later step or release would have left it."""
        document = self.stored_state()
        document["items"][str(number)].update(changes)
        self.state_file("state.json").write_text(json.dumps(document), encoding="utf-8")

    def seed(self, repo=PLUGIN, **fields):
        """Add an open finding that an earlier session showed, as an earlier version stored it."""
        return seed_finding(self.sandbox, repo, **fields)

    def assertSessions(self, number, *sessions):
        """These sessions showed the item, each once and in this order, and `count` is their number."""
        item = self.item(number)
        self.assertEqual(([entry["id"] for entry in item["sessions"]], item["count"]), (list(sessions), len(sessions)))

    def worker_log(self):
        path = self.sandbox.state / "logs" / "worker.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def assertNotKept(self, *branches):
        """The log names exactly these branches as not kept, each (branch, repo key, commit) once."""
        self.assertEqual(sorted(NOT_KEPT.findall(self.worker_log())), sorted(branches), self.worker_log())

    def pull_request(self):
        (pull_request,) = self.sandbox.prs()
        return pull_request

    def set_pull_request_state(self, state):
        path = self.sandbox.gh_log.with_suffix(".prs.json")
        path.write_text(json.dumps([{**self.pull_request(), "state": state}]), encoding="utf-8")

    def status(self, **env):
        """What `improve --json` prints, which loads, reconciles and checks first."""
        result = self.improve("--json", **env)
        self.assertSucceeded(result)
        return json.loads(result.stdout)

    def listed(self, **env):
        return {item["id"]: item for item in self.status(**env)["items"]}

    def only_listed_item(self, **env):
        listed = list(self.listed(**env).values())
        self.assertEqual(len(listed), 1, listed)
        return listed[0]

    def dismiss(self, number, *reason, **env):
        result = self.improve("dismiss", str(number), *reason, **env)
        self.assertSucceeded(result)
        return result

    def assertItem(self, item, /, **expected):
        self.assertEqual({key: item.get(key) for key in expected}, expected)

    def assertState(self, number, state, reason):
        self.assertItem(self.item(number), state=state, reason=reason)

    def prepared_branch(self, branch=BRANCH, files=None, **options):
        """A branch an earlier 0.2.81 review left in the quarantine refs."""
        return fixtures.create_branch(self.sandbox, self.clone, branch, SKILL_CHANGE if files is None else files,
                                      **options)

    def name_the_repo_the_loops(self):
        """Publish manifests that name this plugin, and let the user's checkout and the agent's clone see them."""
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, fixtures.manifests("independent-implementation", "1.2.3"))
        for checkout in (self.repo, self.clone):
            fixtures.git(self.sandbox, checkout, "fetch", "-q", "origin")

    def add_other_plugin(self):
        """Configure a second plugin repo, with a clone to prepare its branches in."""
        repo = fixtures.create_plugin_repo(self.sandbox, OTHER_PLUGIN)
        fixtures.create_clone(self.sandbox, OTHER_PLUGIN)
        self.sandbox.write_config([self.repo, repo], self.marketplace)
        return repo

    def prepare_other_branch(self):
        branch = loop_branch(OTHER_PLUGIN)
        fixtures.create_branch(self.sandbox, fixtures.clone_path(self.sandbox, OTHER_PLUGIN), branch, SKILL_CHANGE)
        return branch

    def quarantined(self, name=PLUGIN):
        return fixtures.refs_under(self.sandbox, name, fixtures.QUARANTINE)

    def assertNoStagingRefs(self, name=PLUGIN):
        self.assertEqual(fixtures.refs_under(self.sandbox, name, fixtures.INCOMING), {})

    def start(self, relative, *arguments, **env):
        """Start a loop command in the background; the test's cleanup kills it if it is still running."""
        process = subprocess.Popen(
            [sys.executable, str(PLUGIN_ROOT / relative), *arguments], env=self.sandbox.env(**env),
            cwd=self.sandbox.root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.addCleanup(self.stop, process)
        return process

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.kill()
        process.communicate()

    def finish(self, process):
        stdout, stderr = process.communicate(timeout=RUN_SECONDS)
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)

    @contextmanager
    def held_run_lock(self, what="review", content=None):
        """Hold worker.lock as another run would: name the holder, and empty the file before letting go."""
        holder = {"pid": os.getpid(), "agent_pid": None, "what": what, "started_by": "user",
                  "started_at": datetime.now(timezone.utc).isoformat()}
        with open(self.sandbox.state / "worker.lock", "a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lock.write(json.dumps(holder) + "\n" if content is None else content)
            lock.flush()
            yield Path(lock.name)
            os.ftruncate(lock.fileno(), 0)


class FixRuns:
    """`improve fix <id>` as a person at a terminal runs it, with the claude stub as its agent. For a test case with a
    `sandbox`."""

    def requested_fix(self, repo="api", **fields):
        """An open finding for this repo, and the commit that an agent makes for it, changed by these fields. Return the
        item's number, the branch and the commit, for `prepare_fix`."""
        branch = loop_branch(repo)
        return seed_finding(self.sandbox, repo), branch, commit(branch, {"docs/fix.md": "Fixed.\n"}, **fields)

    def fix_environment(self, number, branch, files, note, commits, base, env):
        """The environment in which the agent makes these commits, by default one on the branch, and writes a fix note
        that names the branch, changed by the fields of `note`. `base` is the environment to start from."""
        noted = {"item": number, "verdict": "changed", "branch": branch, "reason": None, "tests": None, **(note or {})}
        made = [commit(branch, files)] if commits is None else list(commits)
        return {**(self.sandbox.env() if base is None else base),
                "IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(),
                "STUB_CLAUDE_NOTE": json.dumps({fix_key(number): [noted]}), "STUB_CLAUDE_COMMIT": json.dumps(made),
                **env}

    def prepare_fix(self, number, branch=BRANCH, files=None, note=None, commits=None, code=0, command=None, base=None,
                    **env):
        """Run `improve fix <number>` at a terminal and answer `y`. The run starts its agent and exits with the code: 0
        when the fix is kept, 1 when not. Return the command's result. `command` runs improve in another way."""
        result = run_on_terminal(command or fix_command(number),
                                 self.fix_environment(number, branch, files, note, commits, base, env),
                                 self.sandbox.root, "y\n", timeout=RUN_SECONDS)
        return self.checked_fix(number, result, code)

    def checked_fix(self, number, result, code):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertEqual(self.sandbox.claude_runs()[-1]["session"], fix_key(number))
        self.assertIn(f"prepared a fix for #{number}; run improve show {number}" if code == 0 else "fix: ",
                      result.stdout + result.stderr)
        return result

    def start_gated_fix(self, number, branch=BRANCH, files=None, note=None, commits=None, base=None, **env):
        """Start a fix run, and return it with a function that lets its agent end, once the agent has done its work."""
        gate = {name: str(self.sandbox.root / f"fix-{number}.{name}") for name in ("ready", "release")}
        for path in gate.values():
            Path(path).unlink(missing_ok=True)
        environment = self.fix_environment(number, branch, files, note, commits, base,
                                           {"STUB_CLAUDE_GATE": json.dumps(gate), **env})
        running = WaitingCommand(fix_command(number), environment, self.sandbox.root)
        self.addCleanup(self.stop_fix, running)
        running.type("y\n")
        wait_until(lambda: Path(gate["ready"]).exists() or running.process.poll() is not None, 20)
        if not Path(gate["ready"]).exists():
            self.fail(f"no fix run started:\n{running.shown()}")
        return running, Path(gate["release"]).touch

    def stop_fix(self, running):
        """End a fix run that a failed test left, and its agent."""
        for entry in self.sandbox.claude_runs() if running.process.poll() is None else ():
            stop_process(entry["pid"])
        running.close()

    def finish_fix(self, number, running, code=0, timeout=RUN_SECONDS):
        """Wait for the end of a fix run that `start_gated_fix` started, and check it as `prepare_fix` does."""
        return self.checked_fix(number, running.finish(timeout), code)

    def assertLastFix(self, number, result):
        """The item is open without a change, and says this of its last fix run."""
        stored = json.loads((self.sandbox.state / "state.json").read_text(encoding="utf-8"))["items"][str(number)]
        self.assertEqual((stored["state"], stored["change"]), ("open", None))
        self.assertEqual((stored.get("last_fix") or {}).get("result"), result)


def fix_command(number):
    return [sys.executable, str(PLUGIN_ROOT / IMPROVE), "fix", str(number)]


class Issues(NamedTuple):
    """The issues file a review was given, its records by issue number, and the review's result."""

    text: str
    records: dict
    result: subprocess.CompletedProcess


class ReviewTestCase(FixRuns, ItemsTestCase):
    """Adds real reviews and fix runs with the claude stub."""

    def review_environment(self, session, note, commits=(), **env):
        """The environment in which the session's agent makes these commits and writes this note, or no valid one."""
        notes = {session: [{"session": session, **note}]} if note is not None else {}
        return {"STUB_CLAUDE_NOTE": json.dumps(notes), "STUB_CLAUDE_COMMIT": json.dumps(list(commits)), **env}

    def review(self, session, note, commits=(), cwd=None, code=0, **env):
        """Review one session whose agent makes these commits and writes this note. A failed review exits 1. Return the
        command's result."""
        self.add_session(session, cwd or self.repo)
        result = self.review_command(session, **self.review_environment(session, note, commits, **env))
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertIn(session, [entry["session"] for entry in self.sandbox.claude_runs()])
        return result

    def start_gated_review(self, session, note, commits=(), cwd=None, **env):
        """Start a review and return it with a function that lets its agent end, once the agent has done its work."""
        gate = {name: str(self.sandbox.root / f"{session}.{name}") for name in ("ready", "release")}
        self.add_session(session, cwd or self.repo)
        environment = self.review_environment(session, note, commits, STUB_CLAUDE_GATE=json.dumps(gate),
                                              IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command(), **env)
        review = self.start(IMPROVE, "review", session, **environment)
        self.addCleanup(self.stop_agent_of, review)
        self.assertTrue(wait_until(Path(gate["ready"]).exists, 20), "the agent did not start")
        return review, Path(gate["release"]).touch

    def stop_agent_of(self, review):
        """Kill the agents of a review a failed test left running; a review that ended has ended its agents."""
        for entry in self.sandbox.claude_runs() if review.poll() is None else ():
            stop_process(entry["pid"])

    def changed(self, *findings):
        return {"verdict": "changed", "findings": list(findings)}

    def noted(self, *findings):
        return {"verdict": "note-only", "findings": list(findings)}

    def committed(self, branch):
        """The commit the agent made on a branch in the latest run that made one."""
        records = read_json_lines(Path(f"{self.sandbox.claude_record}.commits"))
        return next(record["sha"] for record in reversed(records) if record["branch"] == branch)

    def run_date(self, session):
        """The UTC date on which a session's review started, which its item and listing show."""
        started = next(note["run_started"] for note in read_json_lines(self.sandbox.state / "notes.jsonl")
                       if note["session"] == session)
        return datetime.fromisoformat(started).astimezone(timezone.utc).date().isoformat()

    def repeat(self, number, branch=None, **fields):
        """A finding that names an item of the plugin repo, with other words for its cause."""
        return finding("The same problem in other words.",
                       **{"target": str(self.repo), "same_as": number, "branch": branch, **fields})

    def input_of(self, session):
        """The input of the latest run for a session, or for a fix run's key."""
        return next(entry["input"] for entry in reversed(self.sandbox.claude_runs()) if entry["session"] == session)

    def issues_given_to(self, session, note=None, commits=(), cwd=None):
        """Review a session, and read the issues file while its agent runs, since the run directory goes at the end."""
        review, release = self.start_gated_review(session, note or {"verdict": "clean"}, commits, cwd)
        named = self.input_of(session).get("issues")
        self.assertIsNotNone(named, "the input names no issues file")
        path = Path(self.sandbox.claude_runs()[-1]["cwd"]) / named
        text = path.read_bytes().decode("utf-8")
        records = {int(record.stem): record.read_bytes().decode("utf-8")
                   for record in (path.parent / "issues").glob("*.txt")}
        release()
        result = self.finish(review)
        self.assertSucceeded(result)
        return Issues(text, records, result)

    def shown(self, number=1, *options):
        """The lines `improve show` prints."""
        result = self.improve("show", str(number), *options)
        self.assertSucceeded(result)
        return result.stdout.splitlines()

    def listing_line(self, number=1):
        """The item's line of a bare `improve`."""
        result = self.improve()
        self.assertSucceeded(result)
        return next(line for line in result.stdout.splitlines() if line.startswith(f"#{number} "))

    def assertWithoutChange(self, item):
        self.assertItem(item, state="open", change=None)

    def assertOnlyCounted(self, before, session, project=PLUGIN):
        """The session was added to the item, and nothing else about the item changed but when it was last seen."""
        after = self.item(before["id"])
        self.assertEqual(after["sessions"],
                         [*before["sessions"], session_entry(session, project, self.run_date(session))])
        self.assertEqual(after["count"], len(after["sessions"]))
        ignored = dict.fromkeys(("sessions", "count", "updated", "last_seen"))
        self.assertEqual({**ITEM_DEFAULTS, **after, **ignored}, {**ITEM_DEFAULTS, **before, **ignored})


class MigrationTests(ItemsTestCase):
    def test_given_a_0_2_81_state_when_first_loaded_then_each_branch_is_one_numbered_item(self):
        # Given
        when = {"GIT_AUTHOR_DATE": "2026-03-04T12:00:00+00:00", "GIT_COMMITTER_DATE": "2026-03-04T12:00:00+00:00"}
        first = self.prepared_branch(extra_env=when)
        second = self.prepared_branch(loop_branch(PLUGIN, 1), {"docs/second.md": "Second.\n"}, extra_env=when)

        # When
        listed = self.listed()

        # Then
        self.assertEqual(set(listed), {1, 2})
        self.assertEqual({item["head"] for item in listed.values()}, {first, second})
        for item in listed.values():
            self.assertItem(item, label="approval", state="waiting", reason="ready-to-ship", repo=PLUGIN, sessions=[],
                            project=PLUGIN, date="2026-03-04", pr=None, protected=False, github_only=False,
                            via_agent=False)
        self.assertEqual((self.stored_state()["schema"], self.stored_state()["next_id"]), (1, 3))

    def test_given_a_migrated_state_when_loaded_again_then_no_byte_of_the_state_changes(self):
        # Given
        self.prepared_branch()
        self.prepared_branch(loop_branch(PLUGIN, 1), AGENT_CHANGE)
        self.status()
        names = ("state.json", "status.json", "config.toml")
        before = {name: self.state_file(name).read_bytes() for name in names}

        # When
        for arguments in (("--json",), (), ("show", "1")):
            self.assertSucceeded(self.improve(*arguments))

        # Then
        self.assertEqual({name: self.state_file(name).read_bytes() for name in names}, before)

    def test_given_a_0_2_81_config_when_migrated_then_it_gains_repo_tables_and_keeps_every_setting(self):
        # Given
        self.sandbox.write_config([self.repo], self.marketplace, model="claude-hand-set")

        # When
        self.status()

        # Then
        config = tomllib.loads(self.state_file("config.toml").read_text(encoding="utf-8"))
        self.assertItem(config, repos=[str(self.repo)], marketplace=str(self.marketplace), model="claude-hand-set")
        self.assertItem(config["repo"][str(self.repo)], key=PLUGIN, ship="prepare")
        self.assertIsNotNone(datetime.fromisoformat(config["installed_at"]).tzinfo)

    def test_given_installed_at_and_a_repo_table_when_migrated_then_both_are_kept(self):
        # Given
        path = self.sandbox.state / "config.toml"
        path.write_text(f'installed_at = "2026-01-01T00:00:00+00:00"\nrepos = [{json.dumps(str(self.repo))}]\n'
                        f"marketplace = {json.dumps(str(self.marketplace))}\n\n[repo.{json.dumps(str(self.repo))}]\n"
                        f'key = "{PLUGIN}"\nship = "pr"\nhold = ["Mon-Fri 09:00-18:00 America/Los_Angeles"]\n',
                        encoding="utf-8")

        # When
        self.status()

        # Then
        config = tomllib.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(config["installed_at"], "2026-01-01T00:00:00+00:00")
        self.assertItem(config["repo"][str(self.repo)], key=PLUGIN, ship="pr",
                        hold=["Mon-Fri 09:00-18:00 America/Los_Angeles"])

    def test_given_a_config_value_the_writer_cannot_represent_when_migrating_then_nothing_is_rewritten(self):
        # Given
        path = self.sandbox.state / "config.toml"
        path.write_text("limit = 1.5\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
        before = path.read_bytes()

        # When
        result = self.improve("--json")

        # Then
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("config.toml has a value improve can't rewrite: limit", result.stderr)
        self.assertEqual(path.read_bytes(), before)

    def test_given_a_branch_that_changes_an_agent_file_when_migrated_then_it_lists_as_protected_path(self):
        # Given
        self.prepared_branch(files=AGENT_CHANGE)

        # When / Then
        self.assertItem(self.only_listed_item(), label="approval", state="waiting", reason="protected-path",
                        protected=True, github_only=False)
        self.assertIn("agents/helper.md", self.item(1)["detail"])

    def test_given_a_branch_with_a_private_term_when_migrated_then_it_is_blocked_for_privacy(self):
        # Given
        self.prepared_branch(files={"docs/note.md": f"See {jira_style_key()}.\n"})

        # When / Then
        self.assertItem(self.only_listed_item(), label="finding", state="blocked", reason="privacy", protected=None,
                        github_only=None)

    def test_given_a_branch_that_changes_github_files_when_migrated_then_it_is_blocked_for_ci(self):
        # Given
        self.prepared_branch(files=CI_CHANGE)

        # When / Then
        self.assertItem(self.only_listed_item(), label="finding", state="blocked", reason="ci-config", protected=None,
                        github_only=None)

    def test_given_published_branches_when_migrated_then_a_check_keeps_pull_request_open(self):
        # Given
        for second, files in enumerate((SKILL_CHANGE, AGENT_CHANGE, CI_CHANGE)):
            sha = self.prepared_branch(loop_branch(PLUGIN, second), files)
            fixtures.write_published_entry(self.sandbox, self.repo, loop_branch(PLUGIN, second), sha)

        # When
        listed = self.listed()

        # Then
        self.assertEqual({(item["state"], item["reason"]) for item in listed.values()},
                         {("waiting", "pull-request-open")})
        self.assertEqual(len(listed), 3)
        by_branch = {item["change"]["branch"]: listed[item["id"]]["protected"] for item in self.items().values()}
        self.assertIs(by_branch[loop_branch(PLUGIN, 0)], False)
        self.assertIs(by_branch[loop_branch(PLUGIN, 1)], True)

    def test_given_old_notes_and_a_merged_ref_when_migrated_then_neither_makes_an_item(self):
        # Given
        notes = [{"session": f"old-{verdict}", "verdict": verdict, "cause": "Old finding.", "target": str(self.repo),
                  "at": "2026-01-01T00:00:00+00:00"} for verdict in ("note-only", "changed", "failed", "clean")]
        (self.sandbox.state / "notes.jsonl").write_text("".join(json.dumps(note) + "\n" for note in notes))
        base = fixtures.ref_sha(self.sandbox, self.repo, "refs/remotes/origin/main")
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, BRANCH, base)

        # When / Then
        self.assertEqual(self.status()["items"], [])
        self.assertEqual(self.items(), {})

    def test_given_a_migrated_and_a_later_ref_when_shown_then_only_the_first_is_summarized_by_its_subject(self):
        # Given
        self.prepared_branch(message="Shorten the example")
        self.status()
        self.prepared_branch(loop_branch(PLUGIN, 1), message="A commit made by hand")

        # When
        self.status()

        # Then
        self.assertEqual(self.item(1)["summary"], "Shorten the example")
        self.assertEqual(self.item(2)["summary"], FOUND_OUTSIDE)

    def test_given_loop_files_beside_another_protected_file_when_checked_then_github_only_is_set(self):
        """R1-5: github_only covers every changed path, not only the first one that matches a rule."""
        # Given the repo that holds the loop (N3 of Release 5).
        self.name_the_repo_the_loops()
        self.prepared_branch(files={**AGENT_CHANGE, "loop/extra.py": "VALUE = 1\n"})

        # When / Then
        self.assertItem(self.only_listed_item(), reason="protected-path", protected=True, github_only=True)
        self.assertIs(self.item(1)["change"]["check"]["github_only"], True)

    def test_given_a_loop_file_renamed_away_when_checked_then_github_only_is_set(self):
        # Given the repo that holds the loop (N3 of Release 5).
        self.name_the_repo_the_loops()
        moved = "".join(f"STEP_{index} = {index}\n" for index in range(20))
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, {"loop/steps.py": moved})
        for checkout in (self.repo, self.clone):
            fixtures.git(self.sandbox, checkout, "fetch", "-q", "origin")
        self.prepared_branch(files={"loop/steps.py": None, "tools/steps.py": moved})

        # When / Then
        self.assertItem(self.only_listed_item(), protected=True, github_only=True)

    def test_given_an_unreadable_repo_when_migrated_then_its_items_come_with_the_first_load_that_reads_it(self):
        # Given
        other = self.add_other_plugin()
        self.prepared_branch()
        self.prepare_other_branch()
        hidden = other.with_name("hidden")
        other.rename(hidden)

        # When
        during = self.status()
        hidden.rename(other)
        after = self.status()

        # Then
        self.assertEqual([item["repo"] for item in during["items"]], [PLUGIN])
        self.assertIn("repo-unreadable", during["warnings"]["messages"])
        self.assertEqual({item["id"]: item["repo"] for item in after["items"]}, {1: PLUGIN, 2: OTHER_PLUGIN})
        self.assertNotIn("repo-unreadable", after["warnings"]["messages"])


class ReconciliationTests(ItemsTestCase):
    def test_given_a_ref_moved_outside_when_loaded_then_the_item_takes_the_new_head_and_is_checked_again(self):
        # Given
        old = self.prepared_branch()
        self.assertItem(self.only_listed_item(), head=old, protected=False)
        new = fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, AGENT_CHANGE)

        # When / Then
        self.assertItem(self.only_listed_item(), id=1, head=new, label="approval", state="waiting",
                        reason="commit-changed", protected=True)
        self.assertItem(self.item(1)["change"]["check"], sha=new)

    def test_given_approvals_when_one_ref_moved_then_only_that_approval_is_cleared(self):
        # Given
        moved, kept = loop_branch(PLUGIN, 0), loop_branch(PLUGIN, 1)
        self.prepared_branch(moved)
        self.prepared_branch(kept, {"docs/second.md": "Second.\n"})
        self.status()
        numbers = {item["change"]["branch"]: number for number, item in self.items().items()}
        for number, item in self.items().items():
            self.edit_item(number, state="approved", reason="held", approval={
                "sha": item["change"]["head"], "at": "2026-12-20T00:00:00+00:00", "via": "terminal", "scope": "merge"})
        approval = self.item(numbers[kept])["approval"]
        fixtures.add_branch_commit(self.sandbox, self.clone, moved, {"docs/more.md": "More.\n"})

        # When
        self.status()

        # Then
        self.assertItem(self.item(numbers[moved]), state="waiting", reason="commit-changed", approval=None)
        self.assertItem(self.item(numbers[kept]), state="approved", reason="held", approval=approval)

    def test_given_a_blocked_change_when_its_ref_moves_to_a_clean_commit_then_it_waits_as_changed(self):
        # Given a clean commit in place of the blocked one, not on top of it: the check reads every commit of the fix
        # (H8 of Release 4.2).
        blocked = self.prepared_branch(files=CI_CHANGE)
        self.assertItem(self.only_listed_item(), state="blocked")
        fixtures.git(self.sandbox, self.clone, "branch", "-q", "-D", BRANCH)
        clean = self.prepared_branch()
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, BRANCH): clean})
        self.assertNotIn(blocked, fixtures.git(self.sandbox, self.repo, "rev-list", clean).split())

        # When / Then
        self.assertItem(self.only_listed_item(), state="waiting", reason="commit-changed", protected=False)

    def test_given_a_ref_deleted_by_hand_when_loaded_then_only_its_item_is_done_as_gone(self):
        # Given
        self.prepared_branch()
        self.prepared_branch(loop_branch(PLUGIN, 1))
        self.status()
        gone = next(item for item in self.items().values() if item["change"]["branch"] == BRANCH)["id"]
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)

        # When
        listed = self.listed()

        # Then
        self.assertEqual(set(listed), {1, 2} - {gone})
        self.assertState(gone, "done", "gone")

    def test_given_a_change_merged_by_hand_when_loaded_then_its_item_is_done_as_gone(self):
        # Given
        head = self.prepared_branch()
        self.status()
        fixtures.git(self.sandbox, self.repo, "update-ref", "refs/remotes/origin/main", head)

        # When / Then
        self.assertEqual(self.listed(), {})
        self.assertState(1, "done", "gone")

    def test_given_items_past_waiting_when_their_refs_are_gone_then_they_do_not_change(self):
        # Given
        sha = self.prepared_branch()
        self.status()

        # When / Then
        for state, reason, published in (("merged", "marketplace-not-updated", False),
                                         ("shipping", "waiting-for-checks", False),
                                         ("waiting", "pull-request-open", True)):
            with self.subTest(state=state):
                fixtures.set_quarantine_ref(self.sandbox, PLUGIN, BRANCH, sha)
                if published:
                    fixtures.write_published_entry(self.sandbox, self.repo, BRANCH, sha)
                self.edit_item(1, state=state, reason=reason)
                fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)

                self.status()

                self.assertState(1, state, reason)

    def test_given_a_ref_made_by_hand_when_loaded_then_it_is_a_new_item_and_the_old_one_is_unchanged(self):
        # Given
        self.prepared_branch()
        self.status()
        before = self.item(1)
        head = self.prepared_branch(loop_branch(PLUGIN, 1), {"docs/by-hand.md": "By hand.\n"})

        # When
        listed = self.listed()

        # Then
        self.assertEqual(self.item(1), before)
        self.assertItem(listed[2], label="approval", state="waiting", reason="ready-to-ship", head=head, sessions=[])

    def test_given_an_open_item_that_names_a_change_when_its_ref_goes_then_the_change_is_cleared(self):
        """R1-2: the state ship leaves when it records a closed pull request before its cleanup."""
        # Given
        self.prepared_branch()
        self.status()
        self.edit_item(1, state="open", reason=None)

        # When
        self.assertEqual(set(self.listed()), {1})
        self.assertState(1, "open", None)
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)

        # Then
        self.assertItem(self.only_listed_item(), id=1, label="finding", state="open", head=None)
        self.assertItem(self.item(1), state="open", change=None)

    def test_given_a_published_entry_that_comes_and_goes_when_loaded_then_the_check_decides_the_reason_again(self):
        """R1-3: a load during a ship can see an entry that a failed push then removes."""
        # Given
        for branch, files in ((loop_branch(PLUGIN, 0), SKILL_CHANGE), (loop_branch(PLUGIN, 1), AGENT_CHANGE)):
            fixtures.write_published_entry(self.sandbox, self.repo, branch, self.prepared_branch(branch, files))
        published = fixtures.published_file(self.sandbox)
        entries = published.read_bytes()
        published.unlink()
        before = {number: item["reason"] for number, item in self.listed().items()}
        published.write_bytes(entries)

        # When
        during = {number: item["reason"] for number, item in self.listed().items()}
        published.unlink()
        after = {number: item["reason"] for number, item in self.listed().items()}

        # Then
        self.assertEqual(sorted(before.values()), ["protected-path", "ready-to-ship"])
        ready = next(number for number, reason in before.items() if reason == "ready-to-ship")
        self.assertEqual(during[ready], "pull-request-open")
        self.assertEqual(after, before)

    def test_given_a_repo_removed_from_the_config_when_loaded_then_its_item_stays_and_can_be_dismissed(self):
        """R1-8."""
        # Given
        self.prepared_branch()
        self.status()
        before = self.item(1)
        self.sandbox.write_config([], self.marketplace)

        # When / Then
        self.assertEqual(set(self.listed()), {1})
        self.assertEqual(self.item(1), before)
        self.dismiss(1)
        self.assertEqual(self.listed(), {})


class UnreadableRepoTests(ItemsTestCase):
    """D4: a read that fails says nothing about an item, so nothing about the item changes."""

    def setUp(self):
        super().setUp()
        self.prepared_branch()
        self.prepared_branch(loop_branch(PLUGIN, 1), AGENT_CHANGE)

    def assertItemsKept(self, break_repo, repair):
        self.status()
        before = self.items()
        self.assertEqual(len(before), 2)
        break_repo()

        during = self.status()
        listing = self.improve()

        self.assertEqual(self.items(), before)
        self.assertEqual(len(during["items"]), 2)
        self.assertIn("repo-unreadable", during["warnings"]["messages"])
        self.assertSucceeded(listing)
        self.assertIn(f"can't read {PLUGIN}; their items are shown as last seen", listing.stdout)
        repair()
        after = self.status()
        self.assertEqual(self.items(), before)
        self.assertNotIn("repo-unreadable", after["warnings"]["messages"])

    def assertItemsKeptWhileGitFails(self, words):
        flag = self.sandbox.root / "git-fails"
        fixtures.fail_git_while(self.sandbox, flag, words)
        self.assertItemsKept(flag.touch, flag.unlink)

    def test_given_the_base_ref_is_deleted_when_loaded_then_every_item_stays(self):
        # When / Then
        base = "refs/remotes/origin/main"
        sha = fixtures.ref_sha(self.sandbox, self.repo, base)
        self.assertItemsKept(lambda: fixtures.git(self.sandbox, self.repo, "update-ref", "-d", base),
                             lambda: fixtures.git(self.sandbox, self.repo, "update-ref", base, sha))

    def test_given_the_checkout_is_renamed_when_loaded_then_every_item_stays(self):
        # When / Then
        hidden = self.repo.with_name("renamed")
        self.assertItemsKept(lambda: self.repo.rename(hidden), lambda: hidden.rename(self.repo))

    def test_given_listing_refs_fails_when_loaded_then_every_item_stays(self):
        # When / Then
        self.assertItemsKeptWhileGitFails("for-each-ref")

    def test_given_counting_commits_fails_when_loaded_then_every_item_stays(self):
        # When / Then
        self.assertItemsKeptWhileGitFails("rev-list --count")

    def test_given_one_repo_is_unreadable_when_loaded_then_the_other_is_still_reconciled(self):
        # Given
        other = self.add_other_plugin()
        branch = self.prepare_other_branch()
        self.status()
        number = next(item["id"] for item in self.items().values() if item["repo"] == OTHER_PLUGIN)
        kept = {key: item for key, item in self.items().items() if item["repo"] == PLUGIN}
        self.repo.rename(self.repo.with_name("renamed"))
        fixtures.delete_quarantine_ref(self.sandbox, other.name, branch)

        # When
        self.status()

        # Then
        self.assertState(number, "done", "gone")
        self.assertEqual({key: item for key, item in self.items().items() if item["repo"] == PLUGIN}, kept)

    def test_given_published_json_does_not_parse_when_loaded_then_no_item_changes_until_it_does(self):
        # Given
        self.status()
        before = self.items()
        published = fixtures.published_file(self.sandbox)
        published.write_text('{"broken', encoding="utf-8")
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)

        # When
        self.status()

        # Then
        self.assertEqual(self.items(), before)
        self.assertEqual(published.read_text(encoding="utf-8"), '{"broken')
        published.write_text("{}", encoding="utf-8")
        self.assertEqual(len(self.listed()), 1)


class LeftOutRepoTests(ReviewTestCase):
    """R4-A16, C6: the clone of item 1's repo is skipped, so no path in `user_repos` fits its repeats."""

    def setUp(self):
        super().setUp()
        self.other = self.add_other_plugin()
        self.sandbox.write_git_identity(identity=False)
        for key, value in (("user.name", "Loop Tester"), ("user.email", "tester@example.com")):
            fixtures.git(self.sandbox, self.other, "config", key, value)

    def review_without_the_clone(self, *findings):
        """Review s1, which worked in the other repo, and check that only that repo was cloned. Return the issues file
        the review had, with its result."""
        issues = self.issues_given_to(S1, self.noted(*findings), cwd=self.other)
        self.assertEqual(self.input_of(S1)["user_repos"], [str(self.other)])
        return issues

    def test_given_an_open_item_when_a_repeat_has_no_target_then_it_joins_the_item(self):
        # Given
        self.seed()
        before = self.item(1)

        # When
        issues = self.review_without_the_clone(self.repeat(1, target=None))

        # Then
        self.assertOnlyCounted(before, S1, OTHER_PLUGIN)
        self.assertEqual(set(self.items()), {"1"})
        self.assertIn(f"{S1[:8]}  done: item #1", issues.result.stdout.splitlines())
        self.assertIn(f"\n#1\tlisted\t{PLUGIN}\t", issues.text)

    def test_given_a_dismissed_item_when_a_repeat_has_no_target_then_it_is_counted_there(self):
        # Given
        self.seed()
        self.dismiss(1, "not a real problem")
        before = self.item(1)

        # When
        issues = self.review_without_the_clone(self.repeat(1, target=None))

        # Then
        self.assertOnlyCounted(before, S1, OTHER_PLUGIN)
        self.assertEqual(set(self.items()), {"1"})
        self.assertEqual(self.listed(), {})
        self.assertIn(f"\n#1\tdismissed\t{PLUGIN}\t", issues.text)

    def test_given_an_item_when_a_repeat_has_another_repo_as_its_target_then_a_new_item_is_made(self):
        # Given
        self.seed()
        before = self.item(1)

        # When
        self.review_without_the_clone(self.repeat(1, target=str(self.other)))

        # Then
        self.assertEqual(self.item(1), before)
        self.assertEqual(set(self.items()), {"1", "2"})
        self.assertItem(self.item(2), state="open", repo=OTHER_PLUGIN)
        self.assertSessions(2, S1)

    def test_given_items_of_no_configured_repo_when_named_without_a_target_then_no_item_is_made(self):
        """Rule 4 of 6.5: an item of a repo that isn't configured, and one without a repo. A finding without a repo
        stays in the note only (K34 of Release 4.3)."""
        # Given
        self.seed("removed-plugin")
        self.seed(None)
        before = self.items()

        # When
        self.review_without_the_clone(*(self.repeat(number, target=None) for number in (1, 2)))

        # Then
        self.assertEqual(self.items(), before)

    def test_given_a_done_item_that_never_shipped_when_named_without_a_target_then_a_new_item_takes_its_repo(self):
        """W4 of Release 4.5: the named item's repo, and a new item that repeats no more than the `gone` one did."""
        # Given
        self.seed(state="done", reason="gone")
        before = self.item(1)

        # When
        self.review_without_the_clone(self.repeat(1, target=None))

        # Then
        self.assertEqual(self.item(1), before)
        self.assertEqual(set(self.items()), {"1", "2"})
        self.assertItem(self.item(2), state="open", repo=PLUGIN, repeat_of=None)
        self.assertSessions(2, S1)


class ImportTests(ReviewTestCase):
    def test_given_a_fix_run_with_a_branch_when_it_ends_then_the_item_has_the_change_and_its_ref_exists(self):
        # Given
        self.seed(summary="The guide repeats a step.", source=SOURCE)

        # When
        self.prepare_fix(1, note={"tests": "42 passed"})

        # Then
        head = self.committed(BRANCH)
        item = self.item(1)
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, BRANCH): head})
        self.assertItem(item, kind="finding", state="waiting", reason="ready-to-ship", repo=PLUGIN, count=1,
                        source=SOURCE, sessions=[session_entry(EARLIER_SESSION)])
        self.assertIn("The guide repeats a step.", item["summary"])
        self.assertRegex(item["token"], r"^[0-9a-f]{8}$")
        self.assertItem(item["change"], branch=BRANCH, head=head, tests={"ran": None, "result": "42 passed"})
        self.assertItem(item["change"]["check"], sha=head, github_only=False)
        self.assertNoStagingRefs()
        self.assertItem(self.only_listed_item(), id=1, label="approval", sessions=[EARLIER_SESSION])

    def test_given_a_note_without_findings_when_reviewed_then_it_still_makes_one_item(self):
        """No review keeps a branch (K37)."""
        # When
        self.review(S1, {"verdict": "note-only", "cause": "A rule is unclear.", "source": "README.md",
                           "target": str(self.repo), "branch": None})
        self.review(S2, {"verdict": "changed", "cause": "A step is missing.", "source": "README.md",
                           "target": str(self.repo), "branch": BRANCH}, [commit(BRANCH)])

        # Then
        self.assertWithoutChange(self.item(1))
        self.assertIn("A rule is unclear.", self.item(1)["summary"])
        self.assertWithoutChange(self.item(2))
        self.assertItem(self.item(2), repo=PLUGIN, count=1)
        self.assertIn("A step is missing.", self.item(2)["summary"])
        self.assertEqual(set(self.items()), {"1", "2"})
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()

    def test_given_a_branch_named_like_an_existing_ref_when_a_fix_run_ends_then_the_ref_and_its_item_do_not_change(
            self):
        # Given
        existing = self.prepared_branch()
        self.status()
        before = self.item(1)
        self.seed()

        # When
        self.prepare_fix(2, files={"docs/clash.md": "Clash.\n"}, code=1)

        # Then
        self.assertNotEqual(self.committed(BRANCH), existing)
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, BRANCH): existing})
        self.assertEqual(self.item(1), before)
        self.assertLastFix(2, REFUSED)
        self.assertSessions(2, EARLIER_SESSION)
        self.assertNoStagingRefs()

    def test_given_a_branch_the_fix_note_does_not_name_when_the_run_ends_then_it_leaves_no_ref_and_no_item(self):
        # Given
        self.seed()

        # When
        self.prepare_fix(1, commits=[commit(BRANCH),
                                     commit(loop_branch(PLUGIN, 1), {"docs/unnamed.md": "Unnamed.\n"})])

        # Then
        self.assertEqual(set(self.quarantined()), {fixtures.quarantine_ref(PLUGIN, BRANCH)})
        self.assertNoStagingRefs()
        self.assertEqual(set(self.listed()), {1})

    def test_given_no_valid_note_when_reviewed_then_the_branch_is_dropped_and_no_item_is_made(self):
        """R1-20: 0.2.81 imported the branches of such a run."""
        # When
        self.review(S1, None, [commit(BRANCH)], code=1)

        # Then
        self.assertIsNotNone(self.committed(BRANCH))
        self.assertEqual(self.items(), {})
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertEqual(self.listed(), {})

    def test_given_findings_that_share_a_branch_and_one_with_its_own_when_reviewed_then_the_log_names_each_once(self):
        """K37, C4: a review still stages what its findings name, and keeps none of it."""
        # Given
        shared, own = loop_branch(PLUGIN, 0), loop_branch(PLUGIN, 1)
        for _ in range(3):
            self.seed()

        # When
        self.review(S1, self.changed(self.repeat(1, shared), self.repeat(2, shared), self.repeat(3, own)),
                    [commit(shared), commit(own, {"docs/own.md": "Own.\n"})])

        # Then
        self.assertEqual(self.quarantined(), {})
        for number in (1, 2, 3):
            self.assertWithoutChange(self.item(number))
            self.assertSessions(number, EARLIER_SESSION, S1)
        self.assertNoStagingRefs()
        self.assertNotKept(*((branch, PLUGIN, self.committed(branch)) for branch in (shared, own)))

    def test_given_a_branch_for_the_wrong_repo_when_a_fix_run_ends_then_neither_repo_gets_it(self):
        # Given
        self.add_other_plugin()
        own_name, other_name = loop_branch(PLUGIN), loop_branch(OTHER_PLUGIN)
        self.seed()
        self.seed(OTHER_PLUGIN)

        # When the branch is in the item's clone under the other repo's name, and then in the other repo's clone.
        self.prepare_fix(1, other_name, commits=[commit(other_name, repo=PLUGIN)], code=1)
        self.prepare_fix(2, own_name, commits=[commit(own_name, repo=PLUGIN)], code=1)

        # Then
        self.assertEqual([self.item(number)["repo"] for number in (1, 2)], [PLUGIN, OTHER_PLUGIN])
        self.assertEqual(len(self.items()), 2)
        for name in (PLUGIN, OTHER_PLUGIN):
            self.assertEqual(self.quarantined(name), {})
            self.assertNoStagingRefs(name)
        self.assertLastFix(1, REFUSED)
        self.assertLastFix(2, REFUSED)

    def test_given_a_branch_without_commits_when_a_fix_run_ends_then_there_is_no_change(self):
        # Given
        self.seed()

        # When
        self.prepare_fix(1, files={}, code=1)

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertLastFix(1, REFUSED)
        self.assertSessions(1, EARLIER_SESSION)

    def test_given_a_finding_with_an_unknown_target_when_reviewed_then_only_the_note_has_it(self):
        """K34, O48: a finding that no configured repo showed makes no item, and joins none."""
        # Given
        self.seed()
        before = self.item(1)

        # When
        self.review(S1, self.changed(self.repeat(1, BRANCH, target=str(self.sandbox.root / "elsewhere"))),
                    [commit(BRANCH)])

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(self.items(), {"1": before})
        self.assertIn("The same problem in other words.",
                      (self.sandbox.state / "notes.jsonl").read_text(encoding="utf-8"))

    def test_given_a_ref_git_refuses_when_a_fix_run_ends_then_the_item_has_no_change_and_the_log_names_the_commit(
            self):
        """C4: git can't make a ref below another ref's name. The commit was staged, and no quarantine ref holds it."""
        # Given
        existing = self.prepared_branch()
        refused = f"{BRANCH}/nested"
        self.status()
        self.seed()

        # When
        self.prepare_fix(2, refused, {"docs/refused.md": "Refused.\n"}, code=1)

        # Then
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, BRANCH): existing})
        self.assertLastFix(2, REFUSED)
        self.assertNoStagingRefs()
        self.assertSessions(2, EARLIER_SESSION)
        self.assertEqual(set(self.listed()), {1, 2})
        self.assertNotKept((refused, PLUGIN, self.committed(refused)))

        # And when the user asks again
        later = loop_branch(PLUGIN, 2)
        self.prepare_fix(2, later)

        # Then
        self.assertItem(self.item(2), state="waiting", count=1)
        self.assertItem(self.item(2)["change"], branch=later, head=self.committed(later))

    def test_given_checks_that_fail_when_a_fix_run_ends_then_the_worker_stores_their_results(self):
        # Given
        cases = [AGENT_CHANGE, CI_CHANGE, {"docs/note.md": f"See {jira_style_key()}.\n"}]
        numbers = [self.seed() for _ in cases]

        # When
        for number, files in zip(numbers, cases):
            self.prepare_fix(number, loop_branch(PLUGIN, number), files)

        # Then
        self.assertState(1, "waiting", "protected-path")
        self.assertState(2, "blocked", "ci-config")
        self.assertState(3, "blocked", "privacy")
        self.assertEqual(len(self.quarantined()), 3)

    def test_given_prepared_branches_when_a_review_runs_then_its_clone_does_not_get_them(self):
        # Given
        self.prepared_branch()

        # When
        self.review(S1, {"verdict": "clean"})

        # Then
        (clone,) = self.sandbox.claude_runs()[0]["clones"].values()
        self.assertTrue(clone["exists"])
        self.assertEqual([ref for ref in clone["refs"] if "auto-improve" in ref or "improvement-loop" in ref], [])

    def test_given_staging_refs_a_crash_left_when_a_review_runs_then_they_are_deleted(self):
        # Given
        sha = self.prepared_branch()
        stale = f"{fixtures.INCOMING}/crashed-run/{PLUGIN}/20260101000000"
        fixtures.git(self.sandbox, self.repo, "update-ref", stale, sha)

        # When
        self.review(S1, {"verdict": "clean"})

        # Then
        self.assertNoStagingRefs()
        self.assertEqual(set(self.quarantined()), {fixtures.quarantine_ref(PLUGIN, BRANCH)})
        self.assertEqual(set(self.listed()), {1})


class NoteItemTests(ReviewTestCase):
    def test_given_more_than_five_findings_when_reviewed_then_the_first_five_become_items(self):
        # When
        self.review(S1, self.noted(*(finding(f"Cause number {index}.", target=str(self.repo)) for index in range(7))))

        # Then
        items = self.items()
        self.assertEqual(set(items), {"1", "2", "3", "4", "5"})
        for index in range(5):
            self.assertIn(f"Cause number {index}.", items[str(index + 1)]["summary"])

    def test_given_a_long_question_when_reviewed_then_it_is_cut_and_labels_the_item(self):
        # When
        self.review(S1, self.noted(finding(target=str(self.repo), question="q" * 600)))

        # Then
        self.assertItem(self.item(1)["question"], text="q" * 500, choices=None, origin="review", answered=False)
        self.assertItem(self.only_listed_item(), label="question", state="open")

    def test_given_clean_and_failed_notes_when_reviewed_then_neither_makes_an_item(self):
        # When
        self.review(S1, {"verdict": "clean", "findings": [finding(target=str(self.repo))]})
        self.review(S2, {"verdict": "failed", "findings": [finding(target=str(self.repo))]}, code=1,
                    STUB_CLAUDE_EXIT_CODES=json.dumps({S2: 1}))

        # Then
        status = self.status()
        self.assertEqual(self.items(), {})
        self.assertEqual(status["items"], [])
        self.assertEqual(status["warnings"]["failed_runs"], 1)

    def test_given_an_agent_note_when_reviewed_then_the_worker_adds_the_run_field(self):
        """R1-19: `run` is the worker's, whatever the agent wrote."""
        # When
        self.review(S1, {"verdict": "clean", "run": "revise"})
        self.review(S2, None, code=1)

        # Then
        notes = {note["session"]: note for note in read_json_lines(self.sandbox.state / "notes.jsonl")}
        self.assertItem(notes[S1], verdict="clean", run="review")
        self.assertItem(notes[S2], verdict="failed", run="review")

    def test_given_sessions_from_several_directories_when_reviewed_then_project_names_their_repo(self):
        """R1-22: a linked worktree counts as its repo; another repo gives its root's name; the date is the run's."""
        # Given
        worktree = self.sandbox.root / "linked" / "feature"
        fixtures.git(self.sandbox, self.repo, "worktree", "add", "-q", "--detach", str(worktree))
        unknown = fixtures.create_checkout(self.sandbox, "notes-app", {"src/app.py": "VALUE = 1\n"}, "elsewhere")

        # When
        self.review(S1, self.noted(finding(target=str(self.repo))), cwd=worktree)
        self.review(S2, self.noted(finding(target=str(self.repo))), cwd=unknown / "src")

        # Then
        self.assertEqual(self.item(1)["sessions"], [{"id": S1, "project": PLUGIN, "date": self.run_date(S1)}])
        self.assertEqual(self.item(2)["sessions"], [{"id": S2, "project": "notes-app", "date": self.run_date(S2)}])


class SameAsTests(ReviewTestCase):
    def review_again(self, *findings, commits=()):
        self.review(S2, {"verdict": "changed", "findings": list(findings)}, commits)

    def test_given_a_target_without_a_change_when_named_with_a_branch_then_only_the_session_joins_it(self):
        """R4-A58, K37."""
        # Given
        self.review(S1, self.noted(finding(target=str(self.repo))))
        before = self.item(1)

        # When
        self.review_again(finding(target=str(self.repo), same_as=1, branch=BRANCH), commits=[commit(BRANCH)])

        # Then
        self.assertEqual(set(self.items()), {"1"})
        self.assertOnlyCounted(before, S2)
        self.assertWithoutChange(self.item(1))
        self.assertEqual(self.quarantined(), {})

    def test_given_a_target_with_a_change_when_named_with_a_branch_then_it_keeps_its_first_change(self):
        """R4-A6: one item has one change."""
        # Given
        first, second = loop_branch(PLUGIN, 0), loop_branch(PLUGIN, 1)
        self.seed()
        self.prepare_fix(1, first)
        before = self.item(1)

        # When
        self.review_again(self.repeat(1, second), commits=[commit(second, {"docs/second.md": "Second.\n"})])

        # Then
        self.assertItem(before, state="waiting", count=1)
        self.assertOnlyCounted(before, S2)
        self.assertEqual(set(self.items()), {"1"})
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, first): self.committed(first)})
        self.assertNotKept((second, PLUGIN, self.committed(second)))

    def test_given_a_listed_target_when_named_without_a_branch_then_only_its_count_and_sessions_grow(self):
        # Given
        self.seed()
        self.prepare_fix(1)
        before = self.item(1)

        # When
        self.review_again(finding(target=str(self.repo), same_as=1))

        # Then
        self.assertEqual(set(self.items()), {"1"})
        self.assertItem(self.item(1), count=2, **{key: before[key] for key in ("state", "reason", "change", "token")})

    def assertNewItemBeside(self, done):
        """The done item is as it was, and the finding is a separate item at one session that names no other."""
        self.assertEqual(done["state"], "done")
        self.assertEqual(self.item(1), done)
        self.assertEqual(set(self.items()), {"1", "2"})
        self.assertWithoutChange(self.item(2))
        self.assertSessions(2, S1)
        self.assertItem(self.item(2), repo=PLUGIN, related=None)
        self.assertEqual(self.quarantined(), {})

    def test_given_a_done_target_when_named_then_it_stays_done_and_a_new_item_starts_at_one_session(self):
        """R4-A9, R4-A61."""
        # Given
        self.prepared_branch()
        self.status()
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)
        self.status()
        done = self.item(1)

        # When
        self.review(S1, self.noted(self.repeat(1)))

        # Then
        self.assertNewItemBeside(done)

    def test_given_a_target_that_became_done_during_the_run_when_named_with_a_branch_then_a_new_item_starts(self):
        """R4-A9."""
        # Given
        self.prepared_branch()
        self.status()
        self.edit_item(1, sessions=[session_entry(EARLIER_SESSION)])
        new = loop_branch(PLUGIN, 1)
        review, release = self.start_gated_review(S1, self.changed(self.repeat(1, new)), [commit(new)])
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)
        self.status()
        done = self.item(1)

        # When
        release()
        self.assertSucceeded(self.finish(review))

        # Then
        self.assertNewItemBeside(done)
        self.assertNotKept((new, PLUGIN, self.committed(new)))

    def test_given_targets_that_are_unknown_or_in_another_repo_when_named_then_unrelated_items_are_made(self):
        """R4-A61."""
        # Given
        other = self.add_other_plugin()
        self.review(S1, self.noted(finding(target=str(self.repo))))
        before = self.item(1)

        # When
        self.review(S2, self.noted(finding(target=str(other), same_as=1), finding(target=str(self.repo), same_as=99)))

        # Then
        self.assertEqual(self.item(1), before)
        self.assertItem(self.item(2), repo=OTHER_PLUGIN, related=None, count=1)
        self.assertItem(self.item(3), repo=PLUGIN, related=None, count=1)

    def dismissable_fix(self):
        """A fix, item 1, for a problem an earlier session showed."""
        self.prepared_branch()
        self.status()
        self.edit_item(1, sessions=[session_entry(EARLIER_SESSION)])

    def test_given_a_dismissed_fix_when_named_with_and_without_a_branch_then_the_repeats_are_only_counted(self):
        """R4-A3, O14."""
        # Given
        self.dismissable_fix()
        self.dismiss(1, "not a real problem")
        dismissed = self.item(1)
        self.assertItem(dismissed, state="dismissed", count=1)
        self.assertEqual(dismissed["change"]["branch"], BRANCH)
        new = loop_branch(PLUGIN, 1)

        # When
        without = self.review(S1, self.noted(self.repeat(1)))
        counted_once = self.item(1)
        self.assertOnlyCounted(dismissed, S1)
        with_branch = self.review(S2, self.changed(self.repeat(1, new)), [commit(new)])

        # Then
        self.assertOnlyCounted(counted_once, S2)
        self.assertSessions(1, EARLIER_SESSION, S1, S2)
        self.assertEqual([(reply["via"], reply["text"]) for reply in self.item(1)["replies"]],
                         [("dismiss", "not a real problem")])
        self.assertEqual(set(self.items()), {"1"})
        self.assertEqual(self.listed(), {})
        for session, result in ((S1, without), (S2, with_branch)):
            self.assertIn(f"{session[:8]}  done: item #1", result.stdout.splitlines())
        self.assertNotKept((new, PLUGIN, self.committed(new)))

        # And nothing ships.
        self.assertSucceeded(self.improve("ship"))
        self.assertNotShipped()
        self.assertEqual(self.quarantined(), {})

    def test_given_items_dismissed_during_the_run_when_named_with_a_branch_then_neither_gets_a_fix(self):
        """R4-A3: no sweep has deleted item 1's ref yet."""
        # Given
        self.dismissable_fix()
        self.seed()
        first, second = loop_branch(PLUGIN, 1), loop_branch(PLUGIN, 2)
        review, release = self.start_gated_review(
            S1, self.changed(self.repeat(1, first), self.repeat(2, second)), [commit(first), commit(second)])
        self.dismiss(1, "wrong fix")
        self.dismiss(2, "not a real problem")
        dismissed = [self.item(1), self.item(2)]
        self.assertEqual(set(self.quarantined()), {fixtures.quarantine_ref(PLUGIN, BRANCH)})
        release()

        # When
        self.assertSucceeded(self.finish(review))

        # Then
        for before in dismissed:
            self.assertEqual(before["state"], "dismissed")
            self.assertOnlyCounted(before, S1)
        self.assertEqual(set(self.items()), {"1", "2"})
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertEqual(self.listed(), {})
        self.assertNotKept(*((branch, PLUGIN, self.committed(branch)) for branch in (first, second)))


class CountingTests(ReviewTestCase):
    """R4-A58: a review counts who showed a problem, and only `improve fix` prepares a fix (K37, O42, O46)."""

    def test_given_a_first_finding_when_it_names_a_branch_then_only_the_finding_is_kept_and_the_log_names_the_commit(
            self):
        """R4-A4."""
        # When
        self.review(S1, self.changed(finding(target=str(self.repo), branch=BRANCH)), [commit(BRANCH)])

        # Then
        sha = self.committed(BRANCH)
        self.assertEqual(set(self.items()), {"1"})
        self.assertWithoutChange(self.item(1))
        self.assertSessions(1, S1)
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertNotKept((BRANCH, PLUGIN, sha))
        self.assertTrue(fixtures.has_commit(self.sandbox, self.repo, sha), "the commit can't be recovered")
        self.assertItem(self.only_listed_item(), id=1, label="finding", state="open")

    def test_given_a_finding_one_session_showed_when_two_others_name_it_with_branches_then_they_are_only_counted(self):
        """R4-A58."""
        # Given
        self.review(S1, self.noted(finding(target=str(self.repo))))
        first, second = loop_branch(PLUGIN, 0), loop_branch(PLUGIN, 1)
        found = self.item(1)

        # When
        self.review(S2, self.changed(self.repeat(1, first)), [commit(first)])

        # Then
        counted = self.item(1)
        self.assertOnlyCounted(found, S2)
        self.assertSessions(1, S1, S2)
        self.assertWithoutChange(counted)
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertNotKept((first, PLUGIN, self.committed(first)))
        self.assertTrue(fixtures.has_commit(self.sandbox, self.repo, self.committed(first)))
        self.assertIn("seen in 2 sessions", self.shown())
        self.assertIn(none_yet(), self.shown())
        self.assertTrue(self.listing_line().endswith("  seen in 2 sessions"), self.listing_line())

        # And when
        self.review(S3, self.changed(self.repeat(1, second)), [commit(second, {"docs/second.md": "Second.\n"})])

        # Then
        self.assertOnlyCounted(counted, S3)
        self.assertWithoutChange(self.item(1))
        self.assertEqual(set(self.items()), {"1"})
        self.assertEqual(self.quarantined(), {})
        self.assertNotKept(*((branch, PLUGIN, self.committed(branch)) for branch in (first, second)))
        self.assertItem(self.only_listed_item(), id=1, label="finding", state="open")

    def test_given_an_open_item_when_the_next_session_is_reviewed_then_its_input_has_the_issues_and_no_due_fix(self):
        """R4-A58: `open_items` and `reasons` are gone, and with them `fix_due`."""
        # Given
        self.review(S1, self.noted(finding(target=str(self.repo), same_as=None, branch=None)))

        # When
        issues = self.issues_given_to(S2)

        # Then
        data = self.input_of(S2)
        self.assertEqual({"open_items", "reasons", "fix_due"} & set(data), set())
        self.assertNotIn("fix_due", json.dumps(data))
        self.assertItem(data, mode="review", item=None, left_out={"commits": 0})
        self.assertEqual(issues.text.splitlines(), [
            ISSUES_HEADER, f"#1\tlisted\t{PLUGIN}\t{SOURCE}\t-\tThe guide repeats a step."])
        self.assertEqual(set(issues.records), {1})

    def test_given_a_session_that_is_reviewed_again_when_it_names_its_finding_then_it_adds_nothing(self):
        """R4-A7."""
        # Given
        self.review(S1, self.noted(finding(target=str(self.repo))))
        before = self.item(1)

        # When
        self.review(S1, self.changed(self.repeat(1, BRANCH)), [commit(BRANCH)])

        # Then
        ignored = {"updated": None, "last_seen": None}
        self.assertEqual({**self.item(1), **ignored}, {**before, **ignored})
        self.assertEqual(set(self.items()), {"1"})
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertNotKept((BRANCH, PLUGIN, self.committed(BRANCH)))
        self.assertIn("seen in 1 session", self.shown())
        self.assertTrue(self.listing_line().endswith("  seen in 1 session"), self.listing_line())

    def test_given_findings_that_name_one_item_when_each_has_a_branch_then_it_counts_once_and_none_is_kept(self):
        # Given
        self.prepared_branch()
        self.status()
        self.review(S1, self.noted(finding(target=str(self.repo))))
        taken, first, second = (loop_branch(PLUGIN, number) for number in range(3))
        self.assertEqual(taken, BRANCH)

        # When
        self.review(S2, self.changed(self.repeat(2), self.repeat(2, taken), self.repeat(2, first),
                                     self.repeat(2, second)),
                    [commit(branch, {"tests/test_fix.py": f"# {branch}\n"}) for branch in (taken, second, first)])

        # Then
        self.assertEqual(set(self.items()), {"1", "2"})
        self.assertSessions(2, S1, S2)
        self.assertWithoutChange(self.item(2))
        self.assertEqual(set(self.quarantined()), {fixtures.quarantine_ref(PLUGIN, taken)})
        self.assertNoStagingRefs()
        self.assertNotKept(*((branch, PLUGIN, self.committed(branch)) for branch in (taken, first, second)))

    def test_given_a_fix_at_the_commit_a_review_names_when_it_is_reviewed_then_the_log_names_no_branch(self):
        """C4: a quarantine ref holds the commit, so nothing is lost."""
        # Given
        self.seed()
        first, second = loop_branch(PLUGIN, 0), loop_branch(PLUGIN, 1)
        # The agent's git sets the dates itself: the loop drops GIT_*_DATE from its environment (R3-15).
        when = "2026-12-20T12:00:00+00:00"
        dated_git = self.sandbox.root / "dated-git"
        write_executable(dated_git, f"""#!/bin/sh
export GIT_AUTHOR_DATE={when} GIT_COMMITTER_DATE={when}
exec {shlex.quote(REAL_GIT)} "$@"
""")
        self.prepare_fix(1, first, FAKE_SSH_GIT=str(dated_git))

        # When
        self.review(S1, self.changed(self.repeat(1, second)), [commit(second)], FAKE_SSH_GIT=str(dated_git))

        # Then
        self.assertEqual(self.committed(first), self.committed(second), "the agents made two commits")
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, first): self.committed(first)})
        self.assertEqual(set(self.items()), {"1"})
        self.assertNotKept()

    def test_given_a_problem_two_sessions_showed_when_the_user_asks_for_a_fix_then_it_is_kept(self):
        """R4-A58, K40: the fix run is no session, so the count stays."""
        # Given
        self.review(S1, self.noted(finding("The cause S1 gave.", target=str(self.repo))))
        found = self.item(1)
        self.review(S2, self.noted(self.repeat(1)))
        self.assertOnlyCounted(found, S2)
        self.assertWithoutChange(self.item(1))
        self.assertIn("The cause S1 gave.", self.item(1)["summary"])

        # When
        self.prepare_fix(1)

        # Then
        self.assertItem(self.item(1), state="waiting", reason="ready-to-ship", summary=found["summary"],
                        token=found["token"])
        self.assertItem(self.item(1)["change"], branch=BRANCH, head=self.committed(BRANCH))
        self.assertSessions(1, S1, S2)
        self.assertEqual(set(self.items()), {"1"})
        self.assertEqual([line for line in self.shown() if line.startswith("fix: ")], [])

    def test_given_two_sessions_and_no_change_when_one_of_them_is_reviewed_again_then_its_branch_is_not_kept(self):
        # Given
        self.review(S1, self.noted(finding(target=str(self.repo))))
        self.review(S2, self.noted(self.repeat(1)))

        # When
        self.review(S1, self.changed(self.repeat(1, BRANCH)), [commit(BRANCH)])

        # Then
        self.assertSessions(1, S1, S2)
        self.assertWithoutChange(self.item(1))
        self.assertEqual(self.quarantined(), {})
        self.assertNotKept((BRANCH, PLUGIN, self.committed(BRANCH)))

    def test_given_a_pull_request_that_closed_unmerged_when_the_problem_recurs_then_only_improve_fix_prepares_again(
            self):
        # Given a protected fix, whose pull request ship leaves open.
        self.review(S1, self.noted(finding(target=str(self.repo))))
        first, second, third = (loop_branch(PLUGIN, number) for number in range(3))
        self.prepare_fix(1, first, AGENT_CHANGE)
        self.assertSucceeded(self.improve("ship"))
        self.set_pull_request_state("CLOSED")
        self.assertSucceeded(self.improve("ship"))
        self.assertWithoutChange(self.item(1))
        self.assertSessions(1, S1)

        # When
        self.review(S2, self.changed(self.repeat(1, second)), [commit(second)])

        # Then
        self.assertSessions(1, S1, S2)
        self.assertWithoutChange(self.item(1))
        self.assertIn(none_yet(), self.shown())

        # And when
        self.prepare_fix(1, third)

        # Then
        self.assertItem(self.item(1), state="waiting", reason="ready-to-ship")
        self.assertItem(self.item(1)["change"], branch=third, head=self.committed(third))
        self.assertEqual(set(self.items()), {"1"})

    def test_given_items_in_every_state_when_one_note_names_each_with_a_branch_then_each_is_only_counted(self):
        """K37, C4: not even the open one that another session showed gets its branch."""
        # Given a ready fix, a blocked one and a dismissed one from an earlier session, a finding only s1 showed, and
        # one that the earlier session showed.
        held = [loop_branch(PLUGIN, number) for number in range(3)]
        for branch, files in zip(held, (SKILL_CHANGE, CI_CHANGE, AGENT_CHANGE)):
            self.prepared_branch(branch, files)
        self.status()
        numbers = {item["change"]["branch"]: item["id"] for item in self.items().values()}
        ready, blocked, dismissed = (numbers[branch] for branch in held)
        for number in (ready, blocked, dismissed):
            self.edit_item(number, sessions=[session_entry(EARLIER_SESSION)])
        self.dismiss(dismissed)
        shown_by_s1 = self.seed(sessions=[session_entry(S1)])
        shown_before = self.seed()
        named = {number: loop_branch(PLUGIN, 10 + number)
                 for number in (ready, blocked, dismissed, shown_by_s1, shown_before)}
        before = {number: self.item(number) for number in named}
        self.assertEqual([before[number]["state"] for number in named],
                         ["waiting", "blocked", "dismissed", "open", "open"])
        refs = self.quarantined()

        # When
        self.review(S1, self.changed(*(self.repeat(number, branch) for number, branch in named.items())),
                    [commit(branch, {"docs/fix.md": f"{branch}\n"}) for branch in named.values()])

        # Then
        self.assertEqual(self.quarantined(), refs)
        for number in (ready, blocked, dismissed, shown_before):
            self.assertOnlyCounted(before[number], S1)
        ignored = {"updated": None, "last_seen": None}
        self.assertEqual({**ITEM_DEFAULTS, **self.item(shown_by_s1), **ignored},
                         {**ITEM_DEFAULTS, **before[shown_by_s1], **ignored})
        self.assertEqual(len(self.items()), len(before))
        self.assertNotKept(*((branch, PLUGIN, self.committed(branch)) for branch in named.values()))

    def test_given_a_note_that_names_the_item_its_own_first_finding_makes_when_reviewed_then_no_branch_is_kept(self):
        """The next number can be guessed, and no review keeps a branch."""
        # When
        self.review(S1, self.changed(finding(target=str(self.repo)), self.repeat(1, BRANCH)), [commit(BRANCH)])

        # Then
        self.assertSessions(1, S1)
        self.assertEqual({item["state"] for item in self.items().values()}, {"open"})
        self.assertEqual([item["change"] for item in self.items().values() if item["change"]], [])
        self.assertEqual(self.quarantined(), {})
        self.assertNotKept((BRANCH, PLUGIN, self.committed(BRANCH)))

    def test_given_an_item_of_another_repo_when_named_with_a_branch_then_a_new_item_is_made_without_it(self):
        """C6: a target in another repo is still refused, and the branch goes to neither item."""
        # Given
        other = self.add_other_plugin()
        self.seed()
        before, branch = self.item(1), loop_branch(OTHER_PLUGIN)

        # When
        self.review(S1, self.changed(self.repeat(1, branch, target=str(other))), [commit(branch, repo=OTHER_PLUGIN)])

        # Then
        self.assertEqual(self.item(1), before)
        self.assertEqual(set(self.items()), {"1", "2"})
        self.assertWithoutChange(self.item(2))
        self.assertItem(self.item(2), repo=OTHER_PLUGIN)
        self.assertSessions(2, S1)
        for name in (PLUGIN, OTHER_PLUGIN):
            self.assertEqual(self.quarantined(name), {})
            self.assertNoStagingRefs(name)
        self.assertNotKept((branch, OTHER_PLUGIN, self.committed(branch)))

    def test_given_a_repeat_without_a_target_when_it_names_a_branch_then_it_is_counted_and_brings_no_branch(self):
        """C6."""
        # Given
        self.seed()
        before = self.item(1)

        # When
        self.review(S1, self.changed(self.repeat(1, BRANCH, target=None)), [commit(BRANCH)])

        # Then
        self.assertOnlyCounted(before, S1)
        self.assertEqual(set(self.items()), {"1"})
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()

    def test_given_a_count_that_an_earlier_version_raised_when_a_new_session_joins_then_it_is_the_number_of_sessions(
            self):
        """C2: 0.5.4 also counted repeats within one session."""
        # Given
        self.seed(count=5)

        # When
        self.review(S1, self.noted(self.repeat(1)))

        # Then
        self.assertSessions(1, EARLIER_SESSION, S1)

    def test_given_a_session_with_five_items_of_its_own_when_it_shows_more_then_only_its_repeats_are_applied(self):
        """R4-A48, K19: an item is the session's own when the session is the first that showed it, in any state."""
        # Given four items the session showed first, one of them dismissed, and two that an earlier session did.
        self.seed()
        self.seed(sessions=[session_entry(EARLIER_SESSION), session_entry(S1)], count=2)
        causes = [f"Problem number {number}." for number in range(1, 7)]
        self.review(S1, self.noted(*(finding(cause, target=str(self.repo)) for cause in causes[:4])))
        self.assertEqual(set(self.items()), {"1", "2", "3", "4", "5", "6"})
        self.dismiss(4)
        logged = self.worker_log()

        # When
        self.review(S1, self.noted(finding(causes[4], target=str(self.repo)), finding(causes[5], target=str(self.repo)),
                                   self.repeat(1)))

        # Then the fifth is made, the sixth isn't, and the repeat after it still counts.
        self.assertEqual({item["summary"] for item in self.items().values() if item["sessions"][0]["id"] == S1},
                         set(causes[:5]))
        self.assertEqual(self.stored_state()["next_id"], 8)
        self.assertSessions(1, EARLIER_SESSION, S1)

        # And the note keeps the sixth, and the log says that something was left out, without its text.
        notes = read_json_lines(self.sandbox.state / "notes.jsonl")
        self.assertIn(causes[5], [each["cause"] for each in notes[-1]["findings"]])
        self.assertNotIn("unapplied", notes[-1])
        added = self.worker_log()[len(logged):]
        self.assertNotEqual(added.strip(), "", "the log doesn't say that a finding made no item")
        self.assertNotIn(causes[5], added)

        # And another session can still make one.
        self.review(S2, self.noted(finding(causes[5], target=str(self.repo))))
        self.assertItem(self.item(8), summary=causes[5], state="open")

    def test_given_a_pushed_fix_when_the_problem_recurs_then_a_new_item_starts_and_can_have_a_fix_of_its_own(self):
        """R4-A29: a pushed fix is finished, so what its sessions showed no longer counts. A review is still shown the
        issue as shipped, and a repeat of it says which fix came back (W2 and W4 of Release 4.5)."""
        # Given a fix that ship pushed and left there, as nobody is signed in to gh.
        first, second = loop_branch(PLUGIN, 0), loop_branch(PLUGIN, 1)
        self.review(S1, self.noted(finding(target=str(self.repo))))
        self.prepare_fix(1, first)
        self.assertSucceeded(self.improve("ship", STUB_GH_FAIL_ON="auth token"))
        self.assertState(1, "done", "pushed")
        self.assertIsNotNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{first}"))
        self.assertIn("pushed to origin; merge it there", self.improve("show", "1").stdout)
        pushed = self.item(1)

        # When
        issues = self.issues_given_to(S3, self.noted(self.repeat(1)))

        # Then
        header, line = issues.text.splitlines()
        self.assertEqual((header, set(issues.records)), (ISSUES_HEADER, {1}))
        self.assertTrue(line.startswith(f"#1\tshipped\t{PLUGIN}\t"), line)
        self.assertEqual(self.item(1), pushed)
        self.assertEqual(set(self.items()), {"1", "2"})
        self.assertWithoutChange(self.item(2))
        self.assertItem(self.item(2), repeat_of=1, fixed_at=pushed["shipped_at"])
        self.assertSessions(2, S3)

        # And when
        self.prepare_fix(2, second)

        # Then
        self.assertState(2, "waiting", "ready-to-ship")
        self.assertItem(self.item(2)["change"], branch=second, head=self.committed(second))
        self.assertSessions(2, S3)
        self.assertEqual(self.item(1), pushed)
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, second): self.committed(second)})

    def test_given_a_fix_an_earlier_version_prepared_when_its_problem_recurs_then_the_item_keeps_it_and_it_ships(self):
        """R4-A58, K37."""
        # Given
        head = self.prepared_branch()
        self.status()
        self.edit_item(1, sessions=[session_entry(EARLIER_SESSION)], count=1, source=SOURCE)
        before, new = self.item(1), loop_branch(PLUGIN, 1)

        # When
        self.review(S1, self.changed(self.repeat(1, new)), [commit(new, {"docs/new.md": "New.\n"})])

        # Then
        self.assertOnlyCounted(before, S1)
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, BRANCH): head})
        self.assertNotKept((new, PLUGIN, self.committed(new)))
        self.assertEqual([line for line in self.shown() if line.startswith(("fix: ", "brief: "))], [])
        self.assertIn("seen in 2 sessions", self.shown())

        # And ship handles it as before.
        self.assertSucceeded(self.improve("ship"))
        self.assertEqual(self.pull_request()["state"], "MERGED")
        self.assertState(1, "done", "shipped")

    def session_for_the_timer(self, session):
        """A session that ended three hours ago and in whose repo the user committed since, so `--auto` reviews it."""
        path = self.add_session(session, self.repo)
        ended = datetime.now(timezone.utc) - timedelta(hours=3)
        entries = [{**entry, "timestamp": ended.isoformat(timespec="milliseconds").replace("+00:00", "Z")}
                   for entry in read_json_lines(path)]
        path.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")
        os.utime(path, (ended.timestamp(), ended.timestamp()))
        when = (ended + timedelta(minutes=5)).isoformat()
        fixtures.write_files(self.repo, {"notes.txt": f"{session}\n"})
        fixtures.git(self.sandbox, self.repo, "add", "-A")
        fixtures.git(self.sandbox, self.repo, "commit", "-q", "-m", "By hand",
                     extra_env={"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})

    def test_given_a_problem_two_sessions_showed_when_the_timer_runs_then_it_starts_reviews_and_no_fix_run(self):
        """R4-A58: the timer's service runs `improve review --auto`."""
        # Given
        self.review(S1, self.noted(finding(target=str(self.repo))))
        self.review(S2, self.noted(self.repeat(1)))
        turn_timer_on(self.sandbox)
        self.session_for_the_timer(S3)
        environment = {"IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(),
                       **self.review_environment(S3, self.changed(self.repeat(1, BRANCH)), [commit(BRANCH)])}

        # When the timer runs, and then runs again with no session to review.
        for _ in range(2):
            self.assertSucceeded(self.improve("review", "--auto", **environment))

        # Then
        self.assertEqual([entry["session"] for entry in self.sandbox.claude_runs()], [S1, S2, S3])
        self.assertSessions(1, S1, S2, S3)
        self.assertWithoutChange(self.item(1))
        self.assertEqual(self.quarantined(), {})

    def test_given_items_of_each_kind_when_shown_and_listed_then_only_those_with_sessions_say_how_many(self):
        """K37, and the `fix:` line only for an open item in a repo."""
        # Given
        self.prepared_branch()
        self.status()
        cases = {"open": self.seed(sessions=[session_entry(S1), session_entry(S2)], count=3),
                 "no repo": self.seed(None), "no session": self.seed(sessions=[], count=0),
                 "dismissed": self.seed(state="dismissed")}

        # When
        listing = self.improve().stdout.splitlines()
        shown = {name: self.shown(number) for name, number in cases.items()}

        # Then
        seen = {name: [line for line in lines if line.startswith("seen in ")] for name, lines in shown.items()}
        self.assertEqual(seen, {"open": ["seen in 3 sessions"], "no repo": ["seen in 1 session"], "no session": [],
                                "dismissed": ["seen in 1 session"]})
        fixes = {name: [line for line in lines if line.startswith("fix: ")] for name, lines in shown.items()}
        self.assertEqual(fixes, {"open": [none_yet(cases["open"])], "no repo": [],
                                 "no session": [none_yet(cases["no session"])], "dismissed": []})
        self.assertEqual([line for lines in shown.values() for line in lines if line.startswith("count: ")], [])
        ends = {int(line.split()[0][1:]): line.partition("  seen in ")[2] for line in listing if line.startswith("#")}
        self.assertEqual(ends, {1: "", cases["open"]: "3 sessions", cases["no repo"]: "1 session",
                                cases["no session"]: ""})


class BriefTests(ReviewTestCase):
    """R4-A62 and R4-A64: an item's diagnosis, its brief and the files tied to it (K42, K43)."""

    OTHER_SOURCE = "docs/guide.md"
    TEXT_PARTS = ("place", "evidence", "change", "ruled_out", "verify")

    def found(self, cause="The guide repeats a step.", **fields):
        return finding(cause, **{"target": str(self.repo), **fields})

    def file(self, path):
        return f"{PLUGIN}:{path}"

    def files_of(self, number=1):
        return self.item(number).get("files") or []

    def brief_of(self, number=1):
        """The brief the item holds."""
        stored = self.item(number).get("brief")
        self.assertIsNotNone(stored, f"item {number} has no brief")
        return stored

    def assertNoBrief(self, number):
        self.assertIsNone(self.item(number).get("brief"))
        self.assertIn(NO_BRIEF, self.shown(number))

    def logged_since(self, before):
        """What the worker's log gained, each line without its time."""
        return [line.partition(" ")[2] for line in self.worker_log()[len(before):].splitlines()]

    def assertSameDiagnosis(self, item, before):
        """The item has the cause, source and brief it had."""
        parts = ("summary", "source", "brief")
        self.assertEqual({part: item.get(part) for part in parts}, {part: before.get(part) for part in parts})

    # The brief, as stored

    def test_given_a_full_brief_when_reviewed_then_the_item_holds_it_with_its_session_base_and_time(self):
        # Given a main that moves on while the agent works: the base is what the clone held.
        started = datetime.now(timezone.utc) - timedelta(seconds=1)
        review, release = self.start_gated_review(S1, self.noted(self.found(brief=brief())))
        (clone,) = self.sandbox.claude_runs()[0]["clones"].values()
        base = clone["refs"]["refs/remotes/origin/main"]
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, {"docs/later.md": "Later.\n"})
        fixtures.git(self.sandbox, self.repo, "fetch", "-q", "origin")
        self.assertNotEqual(fixtures.ref_sha(self.sandbox, self.repo, "refs/remotes/origin/main"), base)

        # When
        release()
        self.assertSucceeded(self.finish(review))

        # Then
        stored = self.brief_of()
        self.assertItem(stored, **brief(), session=S1, base=base)
        self.assertLessEqual(started, datetime.fromisoformat(stored["at"]))
        self.assertItem(self.item(1), summary="The guide repeats a step.", source=SOURCE)

    def test_given_parts_at_and_past_their_limits_when_reviewed_then_each_is_cut_there(self):
        # Given
        limits = {"place": 200, "evidence": 1000, "change": 1000, "ruled_out": 500, "verify": 500}
        for number, (case, extra) in enumerate({"at the limit": 0, "one more": 1}.items(), 1):
            with self.subTest(case):
                long = {part: "x" * (limit + extra) for part, limit in limits.items()}
                lines = list(range(1, 21 + 5 * extra))

                # When
                self.review(session_id(case), self.noted(self.found(brief=brief(**long, lines=lines))))

                # Then
                stored = self.brief_of(number)
                self.assertEqual({part: len(stored[part]) for part in limits}, limits)
                self.assertEqual(stored["lines"], list(range(1, 21)))

    def test_given_parts_of_the_wrong_type_when_reviewed_then_only_they_are_dropped(self):
        # When
        self.review(S1, self.noted(self.found(brief=brief(lines="12", ruled_out=["A list."], verify=7))))

        # Then
        stored = self.brief_of()
        self.assertItem(stored, **{part: brief()[part] for part in ("place", "evidence", "change")})
        for part in ("lines", "ruled_out", "verify"):
            self.assertIn(stored.get(part), (None, []), part)

    def test_given_a_brief_without_evidence_or_with_half_a_plan_when_reviewed_then_it_is_dropped_and_logged(self):
        # Given
        whole = {part: f"MARKER{part.upper()} words" for part in self.TEXT_PARTS}
        cases = {"no evidence": {"evidence": None}, "evidence of the wrong type": {"evidence": ["A list."]},
                 "only the place": {"change": None}, "only the change": {"place": None},
                 "a place of the wrong type": {"place": 7}}
        for number, (case, parts) in enumerate(cases.items(), 1):
            with self.subTest(case):
                before = self.worker_log()

                # When
                self.review(session_id(case), self.noted(self.found(brief=brief(**{**whole, **parts}))))

                # Then
                self.assertItem(self.item(number), state="open", summary="The guide repeats a step.", source=SOURCE)
                self.assertNoBrief(number)
                self.assertIn(none_yet(number), self.shown(number))
                self.assertTrue([line for line in self.logged_since(before) if "brief" in line.lower()],
                                "the log doesn't say that the brief was dropped")
                self.assertNotIn("MARKER", self.worker_log())

    def test_given_hidden_text_in_a_finding_when_reviewed_then_the_item_is_stored_without_it(self):
        """The user agrees to a fix run on what `show` prints (K38), so nothing else may be kept for the run."""
        def hiding(text):
            return text.replace(" ", f"{HIDDEN_TEXT} ") + HIDDEN_TEXT

        # Given
        cause, plan = "The guide repeats\n\ta step.", brief(change="Remove the copy.\n\tKeep the first.")

        # When
        self.review(S1, self.noted(self.found(
            hiding(cause), source=f"docs/{HIDDEN_TEXT}guide.md",
            brief={**plan, **{part: hiding(plan[part]) for part in self.TEXT_PARTS}})))

        # Then
        self.assertItem(self.item(1), summary=cause, source="docs/guide.md")
        self.assertItem(self.brief_of(), **plan)

    def test_given_a_planned_change_of_hidden_text_only_when_reviewed_then_the_brief_is_dropped_as_half_a_plan(self):
        # Given
        changes = {"hidden": HIDDEN_TEXT, "hidden and spaces": f"{HIDDEN_TEXT} \n{HIDDEN_TEXT}"}
        for number, (label, change) in enumerate(changes.items(), 1):
            with self.subTest(change=label):
                before = self.worker_log()

                # When
                self.review(session_id(label), self.noted(self.found(brief=brief(change=change))))

                # Then
                self.assertNoBrief(number)
                self.assertTrue([line for line in self.logged_since(before) if "brief" in line.lower()],
                                "the log doesn't say that the brief was dropped")

    def test_given_a_brief_that_is_no_object_when_reviewed_then_the_finding_is_kept_without_one(self):
        for number, value in enumerate(("Do it.", ["Do it."], 7, True), 1):
            with self.subTest(value=value):
                self.review(session_id(f"brief-{number}"), self.noted(self.found(brief=value)))
                self.assertItem(self.item(number), state="open", summary="The guide repeats a step.")
                self.assertNoBrief(number)

    def test_given_a_brief_without_a_planned_change_when_shown_then_it_says_so_and_improve_fix_refuses(self):
        # Given
        self.review(S1, self.noted(self.found(brief=brief(place=None, change=None))))
        self.assertItem(self.brief_of(), evidence=brief()["evidence"], place=None, change=None)

        # When
        shown = self.shown()
        environment = self.sandbox.env(IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command())
        result = run_on_terminal(fix_command(1), environment, self.sandbox.root, "y\n")

        # Then
        self.assertIn(NO_PLAN, shown)
        self.assertEqual([line for line in shown if line.startswith(("fix: ", "brief: none"))], [])
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(f"#1 has {NO_PLAN}", result.stderr)
        self.assertEqual([entry["session"] for entry in self.sandbox.claude_runs()], [S1])
        self.assertWithoutChange(self.item(1))

    # Repeats and the diagnosis

    def test_given_a_repeat_with_a_brief_when_reviewed_then_the_whole_diagnosis_is_replaced_everywhere(self):
        """`show`, the issue's record and the next fix run pair the new cause with the new brief."""
        # Given
        old, new = self.file("docs/old.md"), self.file("docs/new.md")
        self.review(S1, self.noted(self.found("The first cause.", files=[old], brief=brief())))
        plan = brief(place="The second paragraph.", evidence="The session undid an edit.", lines=[3],
                     change="Say it once.", ruled_out="A stale cache.", verify="Run the link check.")

        # When
        self.review(S2, self.noted(self.repeat(1, source=self.OTHER_SOURCE, files=[new], brief=plan)))

        # Then
        item, cause = self.item(1), "The same problem in other words."
        self.assertItem(item, summary=cause, source=self.OTHER_SOURCE, count=2, files=[SOURCE, new, old])
        self.assertItem(self.brief_of(), **plan, session=S2)
        issues = self.issues_given_to(S3)
        self.assertEqual(issues.text.splitlines()[1:], [
            f"#1\tlisted\t{PLUGIN}\t{self.OTHER_SOURCE}\t{SOURCE} ; {new} ; {old}\t{cause}"])
        record = issues.records[1].splitlines()
        for line in (f"cause: {cause}", f"source: {self.OTHER_SOURCE}",
                     *(f"{part}: {plan[part]}" for part in self.TEXT_PARTS)):
            self.assertIn(line, record)
        texts = {"show": "\n".join(self.shown(1, "--detail")), "the issue's record": issues.records[1]}
        for name, text in texts.items():
            with self.subTest(name):
                for part in (cause, self.OTHER_SOURCE, SOURCE, new, old, *(plan[part] for part in self.TEXT_PARTS)):
                    self.assertIn(part, text)
                for part in ("The first cause.", *(brief()[part] for part in self.TEXT_PARTS)):
                    self.assertNotIn(part, text)

        # And the fix run gets the same.
        self.prepare_fix(1)
        self.assertEqual(self.input_of(fix_key(1))["item"], {
            "id": 1, "repo": PLUGIN, "source": self.OTHER_SOURCE, "files": [SOURCE, new, old], "cause": cause,
            "count": 2, "sessions": [self.run_date(S1), self.run_date(S2)], "replies": [], "brief": item["brief"],
            "suggestions": []})

    def test_given_a_repeat_with_a_brief_and_no_source_when_reviewed_then_the_item_has_none_either(self):
        # Given
        old, new = self.file("docs/old.md"), self.file("docs/new.md")
        self.review(S1, self.noted(self.found("The first cause.", files=[old], brief=brief())))
        plan = brief(change="Say it once.")

        # When
        self.review(S2, self.noted(self.repeat(1, source=None, files=[new], brief=plan)))

        # Then
        cause = "The same problem in other words."
        self.assertItem(self.item(1), summary=cause, source=None, files=[SOURCE, new, old])
        self.assertItem(self.brief_of(), **plan, session=S2)
        shown = self.shown(1, "--detail")
        self.assertEqual([line for line in shown if line.startswith("source")], [])
        self.assertIn(f"files: {SOURCE}, {new}, {old}", shown)
        issues = self.issues_given_to(S3)
        self.assertEqual(issues.text.splitlines()[1:],
                         [f"#1\tlisted\t{PLUGIN}\t-\t{SOURCE} ; {new} ; {old}\t{cause}"])
        record = issues.records[1].splitlines()
        self.assertEqual([line for line in record if line.startswith("source")], [])
        self.assertIn(f"files: {SOURCE} ; {new} ; {old}", record)

    def test_given_repeats_without_a_valid_brief_when_reviewed_then_the_diagnosis_stays_and_their_files_join(self):
        # Given
        self.review(S1, self.noted(self.found("The first cause.", brief=brief())))
        before = self.item(1)
        self.assertItem(self.brief_of(), **brief())
        for session, given in ((S2, None), (S3, brief(evidence=None))):
            with self.subTest(brief=given):
                named = self.file(f"docs/{session[:8]}.md")

                # When
                self.review(session, self.noted(self.repeat(1, source=self.OTHER_SOURCE, files=[named], brief=given)))

                # Then
                self.assertSameDiagnosis(self.item(1), before)
                self.assertEqual(self.files_of()[:1], [named])
                self.assertNotIn(SOURCE, self.files_of())
        self.assertSessions(1, S1, S2, S3)

    def test_given_an_item_with_a_change_when_a_repeat_has_a_brief_then_its_diagnosis_stays(self):
        # Given
        self.review(S1, self.noted(self.found("The first cause.", brief=brief())))
        self.assertItem(self.brief_of(), **brief())
        self.prepare_fix(1)
        before, named = self.item(1), self.file("docs/new.md")

        # When
        self.review(S2, self.noted(self.repeat(1, source=self.OTHER_SOURCE, files=[named],
                                               brief=brief(change="Something else."))))

        # Then
        self.assertSameDiagnosis(self.item(1), before)
        self.assertEqual(self.item(1)["change"], before["change"])
        self.assertEqual(self.files_of(), [named])
        self.assertSessions(1, S1, S2)

    def test_given_a_session_already_counted_when_it_brings_a_brief_then_the_diagnosis_is_replaced_all_the_same(self):
        # Given
        self.review(S1, self.noted(self.found("The first cause.")))
        plan, named = brief(change="Say it once."), self.file("docs/new.md")

        # When
        self.review(S1, self.noted(self.repeat(1, source=self.OTHER_SOURCE, files=[named], brief=plan)))

        # Then
        self.assertSessions(1, S1)
        self.assertItem(self.item(1), summary="The same problem in other words.", source=self.OTHER_SOURCE,
                        files=[SOURCE, named])
        self.assertItem(self.brief_of(), **plan)

    def test_given_a_dismissed_item_without_a_change_when_a_repeat_has_a_brief_then_it_stays_dismissed_with_it(self):
        # Given
        self.review(S1, self.noted(self.found("The first cause.")))
        self.dismiss(1, "not a real problem")
        replies = self.item(1)["replies"]

        # When
        self.review(S2, self.noted(self.repeat(1, source=self.OTHER_SOURCE, brief=brief())))

        # Then
        self.assertItem(self.item(1), state="dismissed", summary="The same problem in other words.",
                        source=self.OTHER_SOURCE, files=[SOURCE], replies=replies, count=2)
        self.assertItem(self.brief_of(), **brief())
        self.assertEqual([line for line in self.shown() if line.startswith("fix: ")], [])

    def test_given_items_without_a_brief_when_a_repeat_brings_one_then_it_replaces_their_cause_and_source(self):
        """An item of an earlier version has only `source`; the other one's brief was dropped."""
        # Given
        self.seed(summary="The cause an earlier version stored.", source=SOURCE)
        self.review(S1, self.noted(self.found("The cause S1 gave.", brief=brief(evidence=None))))
        for number in (1, 2):
            self.assertNoBrief(number)
            self.assertEqual([line for line in self.shown(number) if line.startswith("more: ")], [])

        # When
        self.review(S2, self.noted(*(self.repeat(number, source=self.OTHER_SOURCE, brief=brief())
                                     for number in (1, 2))))

        # Then
        for number in (1, 2):
            with self.subTest(item=number):
                self.assertItem(self.item(number), summary="The same problem in other words.",
                                source=self.OTHER_SOURCE, files=[SOURCE])
                self.assertItem(self.brief_of(number), **brief(), session=S2)
                self.assertNotIn(NO_BRIEF, self.shown(number))

    # What show prints

    def test_given_items_with_no_brief_when_shown_then_only_those_a_review_may_give_one_say_so(self):
        # Given
        self.prepared_branch()
        self.status()
        cases = {"a change": 1, "open": self.seed(), "dismissed": self.seed(state="dismissed"),
                 "no repo": self.seed(None)}

        # When
        said = {name: NO_BRIEF in self.shown(number) for name, number in cases.items()}

        # Then
        self.assertEqual(said, {"a change": False, "open": True, "dismissed": True, "no repo": False})

    def test_given_a_brief_when_shown_then_the_plan_is_printed_and_the_rest_waits_for_detail(self):
        # Given
        named = self.file("docs/other.md")
        self.review(S1, self.noted(self.found(files=[named], brief=brief())))
        base = fixtures.ref_sha(self.sandbox, self.repo, "refs/remotes/origin/main")
        rest = [brief()["evidence"], brief()["ruled_out"], brief()["verify"], named, "judged against", "transcript"]

        # When
        plain, detail = self.shown(), self.shown(1, "--detail")

        # Then
        for lines in (plain, detail):
            self.assertIn(BRIEF_HEADING, lines)
            heading = lines.index(BRIEF_HEADING)
            self.assertEqual(lines[heading + 1:heading + 3],
                             [f"    place: {brief()['place']}", f"    change: {brief()['change']}"])
            self.assertIn("    The guide repeats a step.", lines)
            self.assertTrue([line for line in lines if line.startswith("source") and line.endswith(SOURCE)])
            self.assertIn("seen in 1 session", lines)
            self.assertIn(none_yet(), lines)
        text = "\n".join(detail)
        self.assertEqual(plain[-1], MORE)
        self.assertNotIn(MORE, detail)
        self.assertEqual([part for part in rest if part in "\n".join(plain)], [])
        self.assertEqual([part for part in rest if part not in text], [])
        self.assertRegex(text, rf"transcript {S1[:8]}, lines 12\D+15\D+27\b")
        judged = re.search(r"judged against ([0-9a-f]{7,40})\b", text)
        self.assertIsNotNone(judged, text)
        self.assertTrue(base.startswith(judged[1]), text)

    def test_given_an_item_with_a_change_or_only_files_when_shown_then_the_last_line_offers_the_detail(self):
        # Given
        self.review(S1, self.noted(self.found(brief=brief())))
        self.prepare_fix(1)
        self.review(S2, self.noted(self.found(files=[self.file("docs/other.md")])))

        # When / Then
        self.assertEqual(self.shown(1)[-1], MORE)
        self.assertEqual(self.shown(2)[-1], "more: improve show 2 --detail")

    def test_given_detail_with_json_when_shown_then_it_is_a_usage_error_and_json_alone_prints_the_brief(self):
        # Given
        self.review(S1, self.noted(self.found(brief=brief())))

        # When
        detail, alone = self.improve("show", "1", "--detail"), self.improve("show", "1", "--json")
        both = [self.improve("show", "1", *options) for options in (("--detail", "--json"), ("--json", "--detail"))]

        # Then
        self.assertSucceeded(detail)
        for result in both:
            self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        self.assertSucceeded(alone)
        self.assertEqual(json.loads(alone.stdout)["brief"], self.brief_of())

    def test_given_the_help_when_printed_then_it_names_the_detail_option(self):
        text = " ".join(self.improve("--help").stdout.split())
        self.assertIn("improve show <id> --detail Also show the files tied to the problem and the rest of the "
                      "review's brief.", text)

    # Where the text goes

    def test_given_a_shipped_fix_when_everything_is_read_then_no_text_of_its_brief_or_files_left_the_item(self):
        """P6, K42: not in the log, `status.json`, the pull request or a commit message."""
        # Given markers in every part, also in a brief and in files the loop drops.
        plan = {part: f"MARKER{part.upper()} words" for part in self.TEXT_PARTS}
        files = [self.file("docs/MARKERFILE.md"), self.file("../MARKERFILE.md"), "nope:MARKERFILE.md"]
        self.review(S1, self.noted(self.found("MARKERCAUSE words", files=files, brief=brief(**plan)),
                                   self.found(files=files, brief=brief(**{**plan, "evidence": None}))))
        self.assertItem(self.brief_of(), **plan)
        self.assertEqual(self.files_of(), files[:1])

        # When
        self.prepare_fix(1)
        printed = self.improve("--json").stdout
        self.assertSucceeded(self.improve("ship"))

        # Then
        self.assertEqual(self.pull_request()["state"], "MERGED")
        bare = fixtures.bare_path(self.sandbox, PLUGIN)
        places = {"status.json": self.state_file("status.json").read_text(encoding="utf-8"), "--json": printed,
                  "gh": json.dumps(self.sandbox.gh_calls()),
                  "commits": fixtures.git(self.sandbox, bare, "log", "--all", "--format=%an %ae %cn %ce %B"),
                  **{path.name: path.read_text(encoding="utf-8", errors="replace")
                     for path in (self.sandbox.state / "logs").iterdir()}}
        self.assertIn("worker.log", places)
        self.assertEqual([name for name, text in places.items() if "MARKER" in text], [])

    def test_given_hostile_text_in_a_diagnosis_when_shown_then_no_control_is_printed_and_no_line_is_forged(self):
        # Given
        forged = ["fix: prepared", "change: another", "more: improve show 9", "#9 approval - waiting"]
        text = "\n".join(["Plain words.", *forged, "\x1b[2J\x9b31m\u202eend"])
        self.review(S1, self.noted(self.found(
            text, source=f"docs/a.md\n{forged[0]}\x1b\u202e", files=["/opt/\u202ex\u2028y\x9b.md"],
            brief=brief(**{**dict.fromkeys(self.TEXT_PARTS, text), "place": "The heading."}))))
        self.brief_of()

        # When
        printed = {"show": self.improve("show", "1").stdout, "detail": self.improve("show", "1", "--detail").stdout,
                   "list": self.improve().stdout, "fix": self.prepare_fix(1).stdout}

        # Then
        for name, output in printed.items():
            with self.subTest(name):
                self.assertEqual(re.findall("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", output),
                                 [])
                self.assertEqual([line for line in output.splitlines() if line in forged], [])
        for name in ("show", "detail", "fix"):
            self.assertIn("    change: Plain words.", printed[name].splitlines())

    def test_given_hostile_text_in_a_finding_when_the_next_review_runs_then_it_forges_no_issue_field_or_line(self):
        # Given
        forged = f"#17\tlisted\t{PLUGIN}\tdocs/forged.md\t-\tForged"
        text = "".join(f"Words{mark}{forged}" for mark in "\n\r\t\x0b\x0c\x1c\x85\u2028\u2029") + "\ud800"
        self.review(S1, self.noted(
            self.found(f"\ud800{text}", source=f"docs/a.md\u2028{forged}", files=["/opt/x\u2028#17\x85y"],
                       brief=brief(**dict.fromkeys(self.TEXT_PARTS, text))),
            self.found("The second cause.")))
        self.brief_of()

        # When
        issues = self.issues_given_to(S2)

        # Then every line is an issue's own, whatever ends a line for the tool that reads it.
        lines = issues.text.splitlines()
        self.assertEqual(lines, issues.text.removesuffix("\n").split("\n"))
        self.assertEqual([line.split("\t")[0] for line in lines], [ISSUES_HEADER, "#2", "#1"])
        self.assertEqual([len(line.split("\t")) for line in lines[1:]], [6, 6])
        self.assertEqual(lines[2].split("\t")[5], "Words")
        self.assertEqual(set(issues.records), {1, 2})
        record = issues.records[1]
        self.assertEqual(record.splitlines(), record.removesuffix("\n").split("\n"))
        self.assertEqual([line for line in record.splitlines() if line.lstrip().startswith("#17")], [])
        self.assertNotIn("\t#17", record)

    # Associated files

    def assertDroppedFiles(self, before, count, dropped):
        """One new line of the log counts the files that were dropped, and none names one."""
        lines = [line for line in self.logged_since(before) if "file" in line.lower()]
        self.assertTrue([line for line in lines if re.search(rf"\b{count}\b", line)], self.worker_log())
        for path in dropped:
            self.assertNotIn(path, self.worker_log()[len(before):])

    def test_given_twelve_files_when_reviewed_then_the_first_ten_are_kept_and_the_log_counts_the_others(self):
        # Given
        files = [self.file(f"docs/{number}.md") for number in range(12)]
        before = self.worker_log()

        # When
        self.review(S1, self.noted(self.found(files=files)))

        # Then
        self.assertEqual(self.files_of(), files[:10])
        self.assertDroppedFiles(before, 2, files)

    def test_given_files_in_every_form_when_reviewed_then_only_the_valid_ones_are_kept(self):
        # Given a private term, which is the name of a folder under ~/vaultdev.
        (self.sandbox.home / "vaultdev" / "harborlight").mkdir(parents=True)
        kept = ["plugin:p/skills/x/SKILL.md", "~/notes/x.md", "/opt/x", self.file("docs/a.md"), "/opt/" + "y" * 195]
        dropped = [
            self.file("../x"), self.file(".GIT/config"), self.file("a/.git/x"), self.file("a//b"), self.file("./x"),
            self.file(""), "nope:x", "plugin:p/../x", "~/../x", "/opt/./x", "docs/relative.md", "/opt/" + "z" * 196,
            "~/notes/a\tb.md", "~/notes/a\nb.md", "~/notes/a\x7fb.md", f"~/notes/{jira_style_key()}.md",
            "~/notes/harborlight.md", self.file(SOURCE)]
        others = [7, None, ["/opt/list"], {"path": "/opt/object"}, kept[1]]
        before = self.worker_log()

        # When
        self.review(S1, self.noted(self.found(files=[*kept, *dropped, *others])))

        # Then
        self.assertEqual(self.files_of(), kept)
        self.assertDroppedFiles(before, len(dropped) + len(others), dropped)

    def test_given_files_that_are_no_list_when_reviewed_then_the_finding_is_kept_without_files(self):
        for number, value in enumerate(("/opt/x", {"/opt/x": 1}, 7), 1):
            with self.subTest(value=value):
                self.review(session_id(f"files-{number}"), self.noted(self.found(files=value, brief=brief())))
                self.assertItem(self.item(number), state="open", source=SOURCE)
                self.assertEqual(self.files_of(number), [])
                self.assertItem(self.brief_of(number), **brief())

    def test_given_a_repeat_with_files_when_reviewed_then_they_come_first_and_a_known_one_moves_there(self):
        # Given
        first, second, third, new = (self.file(f"docs/{name}.md") for name in ("first", "second", "third", "new"))
        self.review(S1, self.noted(self.found(files=[first, second, third])))

        # When
        self.review(S2, self.noted(self.repeat(1, files=[new, second])))

        # Then: the design leaves open the order of one repeat's own files.
        self.assertEqual((set(self.files_of()[:2]), self.files_of()[2:]), ({new, second}, [first, third]))

    def test_given_twenty_files_when_a_repeat_adds_one_then_the_least_recently_named_goes(self):
        # Given
        def names(prefix, count):
            return [self.file(f"docs/{prefix}{number}.md") for number in range(count)]

        oldest, second, third, last = names("a", 1), names("b", 10), names("c", 9), names("d", 1)
        self.review(S1, self.noted(self.found(files=oldest)))
        self.review(S2, self.noted(self.repeat(1, files=second)))
        self.review(S3, self.noted(self.repeat(1, files=third)))
        self.assertEqual((len(self.files_of()), self.files_of()[-1:]), (20, oldest))

        # When
        self.review(S4, self.noted(self.repeat(1, files=last)))

        # Then
        self.assertEqual(self.files_of()[:1], last)
        self.assertEqual((len(self.files_of()), set(self.files_of())), (20, {*last, *third, *second}))

    def test_given_a_new_source_the_item_had_as_a_file_when_the_diagnosis_is_replaced_then_it_leaves_the_files(self):
        # Given
        other = self.file("docs/other.md")
        self.review(S1, self.noted(self.found(files=[self.file(self.OTHER_SOURCE), other])))

        # When
        self.review(S2, self.noted(self.repeat(1, source=self.OTHER_SOURCE, brief=brief())))

        # Then
        self.assertItem(self.item(1), source=self.OTHER_SOURCE, files=[SOURCE, other])

    def test_given_files_when_a_fix_is_prepared_then_they_neither_limit_nor_exempt_what_it_changes(self):
        # Given
        (agent_file,) = AGENT_CHANGE
        self.review(S1, self.noted(self.found("The first cause.", files=[self.file("docs/other.md")], brief=brief()),
                                   self.found("The second cause.", files=[self.file(agent_file)], brief=brief())))
        self.assertEqual(self.files_of(2), [self.file(agent_file)])

        # When the first fix changes a file its item doesn't name, and the second a protected one that its item does.
        self.prepare_fix(1, loop_branch(PLUGIN, 0), {"docs/notes.md": "# About notes\n\nNew.\n"})
        self.prepare_fix(2, loop_branch(PLUGIN, 1), AGENT_CHANGE)

        # Then
        self.assertState(1, "waiting", "ready-to-ship")
        self.assertState(2, "waiting", "protected-path")

    def test_given_files_that_never_end_when_named_then_no_command_opens_them(self):
        # Given
        pipe = self.sandbox.home / "notes" / "pipe"
        pipe.parent.mkdir()
        os.mkfifo(pipe)

        # When
        self.review(S1, self.noted(self.found(source=str(pipe), files=["~/notes/pipe"], brief=brief())))
        self.assertEqual(self.files_of(), ["~/notes/pipe"])
        self.shown(1, "--detail")
        self.issues_given_to(S2)
        self.prepare_fix(1)

        # Then
        self.assertItem(self.item(1), state="waiting", source=str(pipe))


class ImportAtomicityTests(ReviewTestCase):
    def test_given_listings_during_an_import_when_refs_change_slowly_then_no_ref_is_seen_without_its_item(self):
        # Given
        fixtures.slow_ref_changes(self.sandbox)
        self.status()
        self.seed()
        running, release = self.start_gated_fix(1, STUB_GIT_DELAY="0.2")
        release()

        # When
        summaries, counts = set(), []
        while running.process.poll() is None:
            counts.append(len([item for item in self.listed().values() if item["head"]]))
            summaries |= {item["summary"] for item in self.items().values()}
        self.finish_fix(1, running)
        summaries |= {item["summary"] for item in self.items().values()}

        # Then
        self.assertTrue(counts, "no listing ran during the import")
        self.assertNotIn(FOUND_OUTSIDE, summaries)
        self.assertEqual(counts, sorted(counts), "a fix a listing saw was gone again")
        self.assertEqual([(item["state"], item["sessions"]) for item in self.listed().values()],
                         [("waiting", [EARLIER_SESSION])])


class SweepTests(ReviewTestCase):
    def setUp(self):
        super().setUp()
        self.head = self.prepared_branch()
        self.ref = {fixtures.quarantine_ref(PLUGIN, BRANCH): self.head}

    def dismiss_while_locked(self, **env):
        self.status()
        with self.held_run_lock():
            self.dismiss(1, **env)
            self.assertEqual(self.quarantined(), self.ref)
        self.assertEqual(self.item(1)["state"], "dismissed")

    def test_given_the_lock_is_free_when_dismissed_then_the_ref_is_deleted_at_once(self):
        # Given
        self.status()

        # When
        result = self.dismiss(1, "not worth it")

        # Then
        self.assertIn("dismissed #1", result.stdout)
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(self.listed(), {})
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertItem(self.item(1)["replies"][0], via="dismiss", text="not worth it")

    def test_given_a_review_holds_the_lock_when_dismissed_then_that_review_deletes_the_ref(self):
        # Given
        self.status()
        review, release = self.start_gated_review(S1, self.noted(finding(target=str(self.repo))))

        # When
        self.dismiss(1)
        self.assertEqual(self.quarantined(), self.ref)
        self.assertEqual(self.listed(), {})
        release()
        self.assertSucceeded(self.finish(review))

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertEqual(set(self.items()), {"1", "2"}, "the dismissed fix was imported again")

    def test_given_a_ref_left_by_a_dismissal_when_a_ship_runs_then_it_is_swept_and_not_shipped(self):
        # Given
        self.dismiss_while_locked()

        # When
        self.assertSucceeded(self.improve("ship"))

        # Then
        self.assertNotShipped()
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(self.item(1)["state"], "dismissed")

    def test_given_a_ref_put_back_after_the_sweep_when_listed_then_it_is_swept_again(self):
        """R1-1: a dismissed item keeps its change, so the ref still belongs to it."""
        # Given
        self.status()
        self.dismiss(1)
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, BRANCH, self.head)

        # When
        self.assertSucceeded(self.improve())

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertEqual({number: item["state"] for number, item in self.items().items()}, {"1": "dismissed"})

    def test_given_a_ref_git_refuses_to_delete_when_a_review_ends_then_it_still_exits(self):
        """R1-18: the recheck after a run releases the lock runs once."""
        # Given
        self.dismiss_while_locked()
        ref_lock = self.repo / ".git" / f"{fixtures.quarantine_ref(PLUGIN, BRANCH)}.lock"
        ref_lock.touch()

        # When
        self.review(S1, {"verdict": "clean"})
        self.assertSucceeded(self.improve())

        # Then
        self.assertEqual(self.quarantined(), self.ref)
        self.assertEqual(self.item(1)["state"], "dismissed")
        ref_lock.unlink()
        self.assertSucceeded(self.improve())
        self.assertEqual(self.quarantined(), {})


class ShipOutcomeTests(ItemsTestCase):
    def merge_on_github(self):
        result = run([str(self.sandbox.bin / "gh"), "pr", "merge", BRANCH, "--squash"], env=self.sandbox.env(),
                     cwd=self.repo)
        self.assertSucceeded(result)

    def pinned_sha(self):
        return self.marketplace_document()["plugins"][0]["source"]["sha"]

    def ship_with_hook(self, command, *arguments):
        """Ship while an improve command runs just before the first `gh <command>` acts. Return both results."""
        hook = {"on": command, "argv": [sys.executable, str(PLUGIN_ROOT / IMPROVE), *arguments]}
        result = self.improve("ship", STUB_GH_HOOK=json.dumps(hook))
        output = self.sandbox.gh_log.with_suffix(".hook.json")
        self.assertTrue(output.exists(), f"ship never ran gh {command}: {result.stdout}{result.stderr}")
        outcome = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(outcome["returncode"], 0, outcome)
        return result, outcome

    def test_given_a_fix_when_shipped_and_pinned_then_its_item_is_done_as_shipped(self):
        # Given
        self.prepared_branch()
        self.status()

        # When
        self.assertSucceeded(self.improve("ship"))

        # Then
        merged = self.pull_request()["mergeCommit"]
        self.assertEqual(self.pinned_sha(), merged)
        self.assertCleanedUp()
        self.assertEqual(self.listed(), {})
        self.assertState(1, "done", "shipped")
        self.assertItem(self.item(1)["delivery"], merge_commit=merged, pinned=True)

    def test_given_a_marketplace_that_refuses_the_pin_when_shipped_twice_then_the_item_is_merged_then_done(self):
        # Given
        self.prepared_branch()
        flag = self.sandbox.root / "refuse-pushes"
        flag.touch()
        fixtures.reject_pushes_while(self.sandbox, fixtures.MARKETPLACE_NAME, flag)

        # When
        self.assertEqual(self.improve("ship").returncode, 1)
        self.assertItem(self.only_listed_item(), label="fix", state="merged", reason="marketplace-not-updated")
        self.assertItem(self.item(1)["delivery"], merge_commit=self.pull_request()["mergeCommit"], pinned=False)
        flag.unlink()
        self.assertSucceeded(self.improve("ship"))

        # Then
        self.assertState(1, "done", "shipped")
        self.assertIs(self.item(1)["delivery"]["pinned"], True)
        self.assertEqual(self.listed(), {})

    def test_given_a_protected_change_when_shipped_then_its_item_waits_on_the_open_pull_request(self):
        # Given
        self.prepared_branch(files=AGENT_CHANGE)

        # When
        self.assertSucceeded(self.improve("ship"))

        # Then
        self.assertItem(self.only_listed_item(), label="approval", state="waiting", reason="pull-request-open",
                        protected=True, pr={"number": 1, "by_loop": True})
        self.assertItem(self.item(1)["pr"], number=1, url=self.pull_request()["url"], state="OPEN", by_loop=True)

    def test_given_the_pull_request_merged_on_github_when_shipped_again_then_the_item_is_done(self):
        # Given
        self.prepared_branch(files=AGENT_CHANGE)
        self.assertSucceeded(self.improve("ship"))
        self.merge_on_github()

        # When
        self.assertSucceeded(self.improve("ship"))

        # Then
        self.assertEqual(self.pinned_sha(), self.pull_request()["mergeCommit"])
        self.assertEqual(self.listed(), {})
        self.assertState(1, "done", "shipped")

    def test_given_the_pull_request_closed_unmerged_when_shipped_then_the_item_is_an_open_finding(self):
        """R1-2: the closed fix is neither `gone` nor a second item."""
        # Given
        self.prepared_branch(files=AGENT_CHANGE)
        self.assertSucceeded(self.improve("ship"))
        self.set_pull_request_state("CLOSED")

        # When
        self.assertSucceeded(self.improve("ship"))

        # Then
        self.assertCleanedUp()
        self.assertItem(self.only_listed_item(), id=1, label="finding", state="open", head=None)
        self.assertItem(self.item(1), state="open", change=None)

    def test_given_a_merge_is_about_to_happen_when_listed_then_the_pull_request_is_already_recorded(self):
        """R1-9."""
        # Given
        self.prepared_branch()
        self.status()

        # When
        result, hook = self.ship_with_hook("pr merge", "--json")

        # Then
        self.assertSucceeded(result)
        (item,) = json.loads(hook["stdout"])["items"]
        self.assertItem(item, state="waiting", reason="pull-request-open", pr={"number": 1, "by_loop": True})
        self.assertState(1, "done", "shipped")

    def test_given_a_dismissal_before_the_push_when_shipping_then_nothing_is_published(self):
        """R1-10."""
        # Given
        self.prepared_branch()
        self.status()

        # When
        self.ship_with_hook("pr list", "dismiss", "1")

        # Then
        self.assertNotShipped()
        self.assertEqual(self.item(1)["state"], "dismissed")

    def test_given_a_dismissal_before_the_merge_when_shipping_then_the_pull_request_stays_open(self):
        """R1-10."""
        # Given
        self.prepared_branch()
        self.status()

        # When
        self.ship_with_hook("pr create", "dismiss", "1")

        # Then
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])
        self.assertEqual(self.pull_request()["state"], "OPEN")
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertEqual(self.listed(), {})

    def test_given_a_dismissal_during_the_merge_when_shipping_then_it_is_pinned_and_stays_dismissed(self):
        """R1-9 and R1-10: a merged fix is still pinned, and ship's record doesn't undo the dismissal."""
        # Given
        self.prepared_branch()
        self.status()

        # When
        result, _ = self.ship_with_hook("pr merge", "dismiss", "1")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.pinned_sha(), self.pull_request()["mergeCommit"])
        self.assertEqual(self.item(1)["state"], "dismissed")

    def test_given_commits_after_the_merged_pull_request_when_shipped_then_the_item_stays_listed(self):
        """R1-11."""
        # Given
        self.prepared_branch(files=AGENT_CHANGE)
        self.assertSucceeded(self.improve("ship"))
        self.merge_on_github()
        later = fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"docs/later.md": "Later.\n"})

        # When
        result = self.improve("ship")

        # Then
        self.assertIn("kept: local commits after the merged PR", result.stdout)
        self.assertEqual(fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH), later)
        self.assertItem(self.only_listed_item(), id=1, state="waiting", reason="commit-changed", head=later)

    def test_given_a_push_that_fails_when_shipped_then_the_item_is_ready_again(self):
        """R1-3."""
        # Given
        head = self.prepared_branch()
        flag = self.sandbox.root / "refuse-pushes"
        flag.touch()
        fixtures.reject_pushes_while(self.sandbox, PLUGIN, flag)

        # When
        self.assertEqual(self.improve("ship").returncode, 1)

        # Then
        self.assertNotShipped(sha=head)
        self.assertItem(self.only_listed_item(), state="waiting", reason="ready-to-ship", head=head, pr=None)


class ShipLockTests(ItemsTestCase):
    def start_ship_and_wait_for_its_checks(self):
        """Ship tries the lock right after its two sandbox checks, the last step a caller can see."""
        ship = self.start(IMPROVE, "ship")
        self.assertTrue(wait_until(lambda: len(self.sandbox.sandbox_calls()) >= 2 or ship.poll() is not None, 20))
        return ship

    def test_given_a_cleanup_holds_the_lock_when_shipping_then_ship_waits_for_it(self):
        # Given
        with self.held_run_lock("cleanup"):
            ship = self.start_ship_and_wait_for_its_checks()
            # Outliving this wait shows that ship did not refuse at once; the lock is let go well inside five seconds.
            with self.assertRaises(subprocess.TimeoutExpired, msg="ship did not wait for the cleanup"):
                ship.wait(timeout=1)

        # When / Then
        self.assertSucceeded(self.finish(ship))

    def test_given_a_review_holds_the_lock_when_shipping_then_ship_exits_3(self):
        # When
        with self.held_run_lock("review"):
            result = self.finish(self.start_ship_and_wait_for_its_checks())

        # Then
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertRegex(result.stderr, r"\bA review started at \d\d:\d\d by you is running\. "
                                        r"Try again when it ends; run improve to see it\.(?! A process)")


class StateVersionTests(ReviewTestCase):
    def setUp(self):
        super().setUp()
        self.head = self.prepared_branch()
        self.add_session(S1, self.repo)
        self.status()

    def state_bytes(self):
        return {name: (self.sandbox.state / name).read_bytes() for name in ("state.json", "status.json", "config.toml")}

    def assertEveryCommandRefuses(self, message):
        """No command changes anything, and `improve review` starts no agent for a session that has work."""
        before = self.state_bytes()
        for arguments in EVERY_STATE_COMMAND:
            with self.subTest(arguments=arguments):
                result = self.improve(*arguments, IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command())
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.state_bytes(), before)
        self.assertNotShipped(sha=self.head)
        self.assertEqual(self.sandbox.claude_runs(), [])
        self.assertEqual(read_json_lines(self.sandbox.state / "notes.jsonl"), [])

    def use_newer_schema(self):
        document = {**self.stored_state(), "schema": 99, "future": {"kept": True}}
        self.state_file("state.json").write_text(json.dumps(document), encoding="utf-8")

    def test_given_a_newer_schema_when_a_command_runs_then_it_exits_2_and_changes_nothing(self):
        # Given
        self.use_newer_schema()

        # When / Then
        self.assertEveryCommandRefuses(NEWER_SCHEMA_MESSAGE)

    def test_given_a_state_that_does_not_parse_when_a_command_runs_then_it_names_the_file_and_keeps_it(self):
        """R1-16."""
        # Given
        self.state_file("state.json").write_text('{"schema": 1, "items"', encoding="utf-8")

        # When / Then
        self.assertEveryCommandRefuses("state.json")

    def test_given_a_config_that_does_not_parse_when_a_command_runs_then_it_names_the_file_and_keeps_it(self):
        """R1-16."""
        # Given
        self.state_file("config.toml").write_text("repos = [", encoding="utf-8")

        # When / Then
        self.assertEveryCommandRefuses("config.toml")


class LockAndStatusTests(ReviewTestCase):
    def test_given_a_running_review_when_read_then_the_lock_and_status_name_it_until_it_ends(self):
        # Given
        review, release = self.start_gated_review(S1, {"verdict": "clean"})
        lock = self.sandbox.state / "worker.lock"
        (agent,) = self.sandbox.claude_runs()

        # When
        text = lock.read_text(encoding="utf-8")
        running = self.status()["running"]
        release()
        self.assertSucceeded(self.finish(review))

        # Then
        self.assertTrue(text.startswith("{"), f"worker.lock holds {text!r}, not the holder's JSON")
        holder = json.loads(text)
        self.assertItem(holder, pid=review.pid, agent_pid=agent["pid"], what="review", started_by="user")
        self.assertIsNotNone(datetime.fromisoformat(holder["started_at"]).tzinfo)
        self.assertEqual(running, {"what": "review", "started_by": "user", "repo": None,
                                   "started_at": holder["started_at"]})
        self.assertEqual(lock.read_bytes(), b"")
        self.assertIsNone(self.status()["running"])

    def test_given_a_0_2_81_worker_holds_the_lock_when_listed_then_it_reads_as_a_review_by_a_session(self):
        # Given
        self.status()

        # When
        with self.held_run_lock(content="4242\n") as lock:
            os.utime(lock, (1767323045, 1767323045))
            running = self.status()["running"]
            listing = self.improve()
            self.assertEqual(lock.read_text(encoding="utf-8"), "4242\n")

        # Then
        self.assertItem(running, what="review", started_by="session-end", repo=None)
        self.assertEqual(datetime.fromisoformat(running["started_at"]).timestamp(), 1767323045)
        self.assertRegex(listing.stdout, r"(?m)^A review started at .+ by a session that ended is running\.$")

    def test_given_lock_content_a_crash_left_when_listed_then_it_is_cleared(self):
        # When / Then
        self.status()
        lock = self.sandbox.state / "worker.lock"
        for content in ("4242\n", json.dumps({"pid": 4242, "agent_pid": None, "what": "ship", "started_by": "user",
                                              "started_at": "2026-12-20T00:00:00+00:00"}) + "\n"):
            with self.subTest(content=content):
                lock.write_text(content, encoding="utf-8")

                self.assertIsNone(self.status()["running"])

                self.assertEqual(lock.read_bytes(), b"")

    def test_given_loads_and_a_dismissal_when_compared_then_generation_rises_only_with_the_change(self):
        """R1-13."""
        # Given
        self.prepared_branch()
        first = self.status()

        # When
        again = self.status()
        self.dismiss(1)
        after = self.status()

        # Then
        self.assertEqual(again["generation"], first["generation"])
        self.assertGreater(after["generation"], first["generation"])

    def test_given_recent_old_and_failed_notes_when_listed_then_only_recent_finished_sessions_are_named(self):
        """R1-15."""
        # Given
        now = datetime.now(timezone.utc)
        times = {"recent": now - timedelta(days=6), "failing": now - timedelta(hours=1), "old": now - timedelta(days=8)}
        verdicts = {"recent": "clean", "failing": "failed", "old": "clean"}
        earlier = {"session": "recent", "verdict": "note-only", "at": (now - timedelta(days=6, hours=2)).isoformat()}
        notes = [earlier, *({"session": name, "verdict": verdicts[name], "at": at.isoformat()}
                            for name, at in times.items())]
        (self.sandbox.state / "notes.jsonl").write_text("".join(json.dumps(note) + "\n" for note in notes))

        # When
        (finished,) = self.status()["finished"]

        # Then
        self.assertItem(finished, session="recent", items=[])
        self.assertEqual(datetime.fromisoformat(finished["at"]), times["recent"])

    def test_given_a_review_with_findings_when_listed_then_finished_names_the_items_it_touched(self):
        # Given
        self.review(S1, self.noted(finding(target=str(self.repo)), finding(target=str(self.repo))))
        self.review(S2, self.noted(finding(target=str(self.repo), same_as=2)))

        # When
        finished = {entry["session"]: entry["items"] for entry in self.status()["finished"]}

        # Then
        self.assertEqual(finished, {S1: [1, 2], S2: [2]})

    def test_given_eight_items_when_dismissed_at_the_same_time_then_no_dismissal_is_lost(self):
        # Given
        head = self.prepared_branch()
        for second in range(1, 8):
            fixtures.set_quarantine_ref(self.sandbox, PLUGIN, loop_branch(PLUGIN, second), head)
        self.assertEqual(set(self.listed()), set(range(1, 9)))

        # When
        commands = [self.start(IMPROVE, "dismiss", str(number), f"reason {number}") for number in range(1, 9)]
        results = [self.finish(command) for command in commands]

        # Then
        for result in results:
            self.assertSucceeded(result)
        self.assertEqual({item["id"]: (item["state"], [reply["text"] for reply in item["replies"]])
                          for item in self.items().values()},
                         {number: ("dismissed", [f"reason {number}"]) for number in range(1, 9)})
        self.assertSucceeded(self.improve())
        self.assertEqual(self.quarantined(), {})


class StatusContentTests(ReviewTestCase):
    def test_given_agent_text_in_every_field_when_reviewed_then_none_of_it_reaches_the_status(self):
        """P6: the mod shows status.json inside a session, so it holds no text a review wrote."""
        # Given a finding, whose texts its item keeps, and then a fix for it with the same texts.
        markers = {name: f"MARKER{name.upper()}TEXT" for name in
                   ("cause", "source", "question", "summary", "tests", "note")}
        fields = {name: f"{markers[name]} words" for name in ("source", "question", "summary")}
        found = finding(markers["cause"], target=str(self.repo), **fields)
        note = {"tests": markers["tests"], "cause": markers["note"], "source": markers["note"]}
        self.review(S1, {**self.noted(found), **note})
        self.prepare_fix(1, note={"tests": markers["tests"]})

        # When
        printed = self.improve("--json")

        # Then
        self.assertSucceeded(printed)
        stored = self.state_file("state.json").read_text(encoding="utf-8")
        for name in ("cause", "source", "question", "tests"):
            self.assertIn(markers[name], stored, "the item lost the review's text")
        item = self.item(1)
        self.assertEqual((item["source"], item["question"]["text"]), (fields["source"], fields["question"]))
        self.assertIn(markers["cause"], item["summary"])
        self.assertItem(item["change"], branch=BRANCH, tests={"ran": None, "result": markers["tests"]})
        status = self.state_file("status.json").read_text(encoding="utf-8")
        for marker in markers.values():
            self.assertNotIn(marker, status)
            self.assertNotIn(marker, printed.stdout)

    def test_given_a_migrated_commit_subject_and_path_when_listed_then_neither_reaches_the_status(self):
        # Given
        self.prepared_branch(files={"agents/MARKERPATH.md": "Be brief.\n"}, message="MARKERSUBJECT words")

        # When
        self.status()

        # Then
        stored = self.state_file("state.json").read_text(encoding="utf-8")
        status = self.state_file("status.json").read_text(encoding="utf-8")
        for marker in ("MARKERPATH", "MARKERSUBJECT"):
            self.assertIn(marker, stored)
            self.assertNotIn(marker, status)

    def test_given_items_and_a_run_when_listed_then_the_document_has_exactly_the_documented_fields(self):
        # Given an item with a fix and one without. A fix run is no session's, so `finished` doesn't list it (K39).
        self.seed()
        self.prepare_fix(1)
        self.review(S1, self.noted(self.repeat(1), finding(target=str(self.repo))))

        # When
        with self.held_run_lock():
            printed = self.status()
            written = json.loads(self.state_file("status.json").read_text(encoding="utf-8"))

        # Then
        self.assertEqual(printed, written)
        self.assertEqual(set(printed), STATUS_KEYS)
        self.assertItem(printed, schema=1, paused=False, upgrades=[])
        self.assertEqual([set(item) for item in printed["items"]], [STATUS_ITEM_KEYS] * 2)
        self.assertEqual({item["id"]: item["head"] for item in printed["items"]}, {1: self.committed(BRANCH), 2: None})
        self.assertEqual(set(printed["running"]), {"what", "started_at", "started_by", "repo"})
        self.assertEqual([set(entry) for entry in printed["finished"]], [{"session", "items", "at"}])
        self.assertEqual(printed["warnings"], {"unreadable_sessions": 0, "failed_runs": 0, "skipped_repos": 0,
                                               "sessions_not_read": 0, "waiting_sessions": 0, "waiting_reason": None,
                                               "messages": []})


class ShowLimitTests(ReviewTestCase):
    """R1-36: a diff that passes the bounded read's limit is reported as unreadable, never shown in part."""

    def test_given_a_diff_past_the_output_limit_when_shown_then_the_reason_is_given_and_no_part_of_it(self):
        self.prepared_branch()
        self.status()
        write_executable(self.sandbox.bin / "git",
                         "#!/bin/sh\ncase \" $* \" in *' diff '*' --text '*..*) "
                         f'{shlex.quote(shutil.which("head"))} -c 70000000 /dev/zero; exit;; '
                         f'esac\nexec {shlex.quote(REAL_GIT)} "$@"\n')

        shown = "\n".join(self.shown())

        self.assertIn("the change can't be read: git diff printed more than 64 MiB", shown)
        self.assertNotIn("diff:", shown)


if __name__ == "__main__":
    unittest.main()
