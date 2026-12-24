"""Black-box acceptance tests for the improvement loop's numbered items (Release 1 of the loop redesign).

They run loop/improve.py and loop/worker.py as subprocesses against a 0.2.81 state directory, and check the commands'
results, the user repo's refs and the files in the state directory. The requirements are sections 4.3, 6, 13 and 14 of
docs/design/improvement-loop-redesign.md; R1-n names a choice listed in section 14.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, read_json_lines, run  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, IMPROVE, PLUGIN, WORKER, ImproveTestCase, add_session_work, calls_named, jira_style_key, lock_is_free,
    loop_branch, plain_message, process_alive, record_install_time, session_id, stop_process, wait_until,
)

OTHER_PLUGIN = "gadget-plugin"
S1, S2 = session_id("s1"), session_id("s2")
SPAWN_LOG_HOOK = Path(__file__).resolve().parent / "loop_acceptance_support" / "spawn_log"
SKILL_CHANGE = {fixtures.SKILL_PATH: fixtures.SKILL_FRONTMATTER + "Prefer the shorter form.\n"}
AGENT_CHANGE = {"agents/helper.md": "Be brief.\n"}
CI_CHANGE = {".github/workflows/check.yml": "on: push\n"}
FOUND_OUTSIDE = "prepared outside the item list"
NEWER_SCHEMA_MESSAGE = (
    "the loop was updated by a newer plugin version; run improve from a session started after the update"
)
STATUS_KEYS = {"schema", "generation", "paused", "running", "items", "upgrades", "finished", "warnings"}
STATUS_ITEM_KEYS = {
    "id", "label", "state", "reason", "repo", "head", "protected", "github_only", "via_agent", "sessions", "project",
    "date", "pr",
}
WARNING_KEYS = {"unreadable_sessions", "failed_runs", "skipped_repos", "messages"}
EVERY_STATE_COMMAND = ((), ("--json",), ("show", "1"), ("dismiss", "1"), ("ship",))
RUN_SECONDS = 60


def finding(cause="The guide repeats a step.", **fields):
    return {"cause": cause, "source": "skills/example/SKILL.md", **fields}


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

    def assertItem(self, item, **expected):
        self.assertEqual({key: item.get(key) for key in expected}, expected)

    def assertState(self, number, state, reason):
        self.assertItem(self.item(number), state=state, reason=reason)

    def prepared_branch(self, branch=BRANCH, files=None, **options):
        """A branch an earlier 0.2.81 review left in the quarantine refs."""
        return fixtures.create_branch(self.sandbox, self.clone, branch, SKILL_CHANGE if files is None else files,
                                      **options)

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
        holder = {"pid": os.getpid(), "agent_pid": None, "what": what, "started_by": "session-end",
                  "started_at": datetime.now(timezone.utc).isoformat()}
        with open(self.sandbox.state / "worker.lock", "a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lock.write(json.dumps(holder) + "\n" if content is None else content)
            lock.flush()
            yield Path(lock.name)
            os.ftruncate(lock.fileno(), 0)


class ReviewTestCase(ItemsTestCase):
    """Adds runs of the real worker with the claude stub."""

    def queue_session(self, session, cwd=None, queued_at="2026-01-02T03:04:05+00:00"):
        """Queue a session whose transcript, under the Claude directory, has work no review has seen (R3-6, R3-14)."""
        queue = self.sandbox.state / "queue"
        queue.mkdir(parents=True, exist_ok=True)
        cwd = cwd or self.repo
        record_install_time(self.sandbox)
        item = {"session_id": session, "transcript_path": str(add_session_work(self.sandbox, session, cwd)),
                "cwd": str(cwd), "reason": "exit", "queued_at": queued_at}
        (queue / f"{session}.json").write_text(json.dumps(item), encoding="utf-8")

    def review_environment(self, session, note, commits=(), **env):
        notes = {session: [{"session": session, **note}]} if note is not None else {}
        return {"IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(), "STUB_CLAUDE_NOTE": json.dumps(notes),
                "STUB_CLAUDE_COMMIT": json.dumps(list(commits)), **env}

    def review(self, session, note, commits=(), cwd=None, queued_at="2026-01-02T03:04:05+00:00", **env):
        """Run the worker for one session whose agent makes these commits and writes this note."""
        self.queue_session(session, cwd, queued_at)
        environment = self.review_environment(session, note, commits, **env)
        result = self.run_command(WORKER, env=self.sandbox.env(**environment))
        self.assertSucceeded(result)
        self.assertIn(session, [entry["session"] for entry in self.sandbox.claude_runs()])

    def start_gated_review(self, session, note, commits=(), **env):
        """Start the worker and return it with a function that lets its agent end, once the agent has done its work."""
        gate = {name: str(self.sandbox.root / f"{session}.{name}") for name in ("ready", "release")}
        self.queue_session(session)
        environment = self.review_environment(session, note, commits, STUB_CLAUDE_GATE=json.dumps(gate), **env)
        worker = self.start(WORKER, **environment)
        self.addCleanup(self.stop_agent_of, worker)
        self.assertTrue(wait_until(Path(gate["ready"]).exists, 20), "the agent did not start")
        return worker, Path(gate["release"]).touch

    def stop_agent_of(self, worker):
        """Kill the agents of a worker a failed test left running; a worker that ended has ended its agents."""
        for entry in self.sandbox.claude_runs() if worker.poll() is None else ():
            stop_process(entry["pid"])

    def changed(self, *findings):
        return {"verdict": "changed", "findings": list(findings)}

    def noted(self, *findings):
        return {"verdict": "note-only", "findings": list(findings)}

    def committed(self, branch):
        """The commit the agent made on a branch in the latest run that made one."""
        records = read_json_lines(Path(f"{self.sandbox.claude_record}.commits"))
        return next(record["sha"] for record in reversed(records) if record["branch"] == branch)

    def assertWithoutChange(self, item):
        self.assertItem(item, state="open", change=None)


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
        # Given
        self.prepared_branch(files={**AGENT_CHANGE, "loop/extra.py": "VALUE = 1\n"})

        # When / Then
        self.assertItem(self.only_listed_item(), reason="protected-path", protected=True, github_only=True)
        self.assertIs(self.item(1)["change"]["check"]["github_only"], True)

    def test_given_a_loop_file_renamed_away_when_checked_then_github_only_is_set(self):
        # Given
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
        # Given
        self.prepared_branch(files=CI_CHANGE)
        self.assertItem(self.only_listed_item(), state="blocked")
        fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, dict.fromkeys(CI_CHANGE) | SKILL_CHANGE)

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


class ImportTests(ReviewTestCase):
    def test_given_a_finding_with_a_branch_when_reviewed_then_the_item_and_its_ref_appear_together(self):
        # When
        self.review(S1, {**self.changed(finding(target=str(self.repo), branch=BRANCH)), "tests": "42 passed"},
                    [commit(BRANCH)])

        # Then
        head = self.committed(BRANCH)
        item = self.item(1)
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, BRANCH): head})
        self.assertItem(item, kind="finding", state="waiting", reason="ready-to-ship", repo=PLUGIN, count=1,
                        related=None, source="skills/example/SKILL.md",
                        sessions=[{"id": S1, "project": PLUGIN, "date": "2026-01-02"}])
        self.assertIn("The guide repeats a step.", item["summary"])
        self.assertRegex(item["token"], r"^[0-9a-f]{8}$")
        self.assertItem(item["change"], branch=BRANCH, head=head, tests={"ran": None, "result": "42 passed"})
        self.assertItem(item["change"]["check"], sha=head, github_only=False)
        self.assertNoStagingRefs()
        self.assertItem(self.only_listed_item(), id=1, label="approval", sessions=[S1], date="2026-01-02")

    def test_given_a_note_without_findings_when_reviewed_then_it_still_makes_one_item(self):
        # When
        self.review(S1, {"verdict": "note-only", "cause": "A rule is unclear.", "source": "README.md",
                           "target": str(self.repo), "branch": None})
        self.review(S2, {"verdict": "changed", "cause": "A step is missing.", "source": "README.md",
                           "target": str(self.repo), "branch": BRANCH}, [commit(BRANCH)])

        # Then
        self.assertWithoutChange(self.item(1))
        self.assertIn("A rule is unclear.", self.item(1)["summary"])
        self.assertItem(self.item(2), state="waiting", repo=PLUGIN)
        self.assertEqual(self.item(2)["change"]["head"], self.committed(BRANCH))

    def test_given_a_branch_named_like_an_existing_ref_when_reviewed_then_the_ref_and_its_item_do_not_change(self):
        # Given
        existing = self.prepared_branch()
        self.status()
        before = self.item(1)

        # When
        self.review(S1, self.changed(finding(target=str(self.repo), branch=BRANCH)),
                    [commit(BRANCH, {"docs/clash.md": "Clash.\n"})])

        # Then
        self.assertNotEqual(self.committed(BRANCH), existing)
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, BRANCH): existing})
        self.assertEqual(self.item(1), before)
        self.assertWithoutChange(self.item(2))
        self.assertNoStagingRefs()

    def test_given_a_branch_no_finding_names_when_reviewed_then_it_leaves_no_ref_and_no_item(self):
        # When
        self.review(S1, self.changed(finding(target=str(self.repo), branch=BRANCH)),
                    [commit(BRANCH), commit(loop_branch(PLUGIN, 1), {"docs/unnamed.md": "Unnamed.\n"})])

        # Then
        self.assertEqual(set(self.quarantined()), {fixtures.quarantine_ref(PLUGIN, BRANCH)})
        self.assertNoStagingRefs()
        self.assertEqual(set(self.listed()), {1})

    def test_given_no_valid_note_when_reviewed_then_the_branch_is_dropped_and_no_item_is_made(self):
        """R1-20: 0.2.81 imported the branches of such a run."""
        # When
        self.review(S1, None, [commit(BRANCH)])

        # Then
        self.assertIsNotNone(self.committed(BRANCH))
        self.assertEqual(self.items(), {})
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertEqual(self.listed(), {})

    def test_given_two_findings_that_name_one_branch_when_reviewed_then_neither_gets_it(self):
        # Given
        shared, own = loop_branch(PLUGIN, 0), loop_branch(PLUGIN, 1)
        target = str(self.repo)

        # When
        self.review(S1, self.changed(finding(target=target, branch=shared), finding(target=target, branch=shared),
                                       finding(target=target, branch=own)), [commit(shared), commit(own)])

        # Then
        self.assertEqual(set(self.quarantined()), {fixtures.quarantine_ref(PLUGIN, own)})
        self.assertWithoutChange(self.item(1))
        self.assertWithoutChange(self.item(2))
        self.assertItem(self.item(3)["change"], branch=own)
        self.assertNoStagingRefs()

    def test_given_branches_for_the_wrong_repo_when_reviewed_then_neither_repo_gets_one(self):
        # Given
        other = self.add_other_plugin()
        own_name, other_name = loop_branch(PLUGIN), loop_branch(OTHER_PLUGIN)

        # The first branch is in the target's clone under the other repo's name; the second is in the other clone.

        # When
        self.review(S1, self.changed(finding(target=str(self.repo), branch=other_name),
                                       finding(target=str(other), branch=own_name)),
                    [commit(other_name, repo=PLUGIN), commit(own_name, repo=PLUGIN)])

        # Then
        self.assertEqual({item["repo"] for item in self.items().values()}, {PLUGIN, OTHER_PLUGIN})
        for name in (PLUGIN, OTHER_PLUGIN):
            self.assertEqual(self.quarantined(name), {})
            self.assertNoStagingRefs(name)
        self.assertWithoutChange(self.item(1))
        self.assertWithoutChange(self.item(2))

    def test_given_a_branch_without_commits_or_an_unknown_target_when_reviewed_then_there_is_no_change(self):
        # Given
        empty, unknown = loop_branch(PLUGIN, 0), loop_branch(PLUGIN, 1)

        # When
        self.review(S1, self.changed(finding(target=str(self.repo), branch=empty),
                                       finding(target=str(self.sandbox.root / "elsewhere"), branch=unknown)),
                    [commit(empty, {}), commit(unknown)])

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertWithoutChange(self.item(1))
        self.assertWithoutChange(self.item(2))
        self.assertEqual((self.item(1)["repo"], self.item(2)["repo"]), (PLUGIN, None))

    def test_given_a_ref_transaction_that_fails_when_reviewed_then_the_findings_are_kept_without_changes(self):
        """A ref named like a directory of the second branch makes git refuse that repo's whole transaction."""
        # Given
        existing = self.prepared_branch()
        good, refused = loop_branch(PLUGIN, 1), f"{BRANCH}/nested"
        target = str(self.repo)

        # When
        self.review(S1, self.changed(finding(target=target, branch=good), finding(target=target, branch=refused)),
                    [commit(good), commit(refused)])

        # Then
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, BRANCH): existing})
        self.assertWithoutChange(self.item(2))
        self.assertWithoutChange(self.item(3))
        self.assertNoStagingRefs()
        self.assertEqual(set(self.listed()), {1, 2, 3})

    def test_given_checks_that_fail_when_reviewed_then_the_worker_stores_their_results(self):
        # Given
        branches = [loop_branch(PLUGIN, second) for second in range(3)]
        files = [AGENT_CHANGE, CI_CHANGE, {"docs/note.md": f"See {jira_style_key()}.\n"}]

        # When
        self.review(S1, self.changed(*(finding(target=str(self.repo), branch=branch) for branch in branches)),
                    [commit(branch, content) for branch, content in zip(branches, files)])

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
        self.review(S2, {"verdict": "failed", "findings": [finding(target=str(self.repo))]},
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
        self.review(S2, None)

        # Then
        notes = {note["session"]: note for note in read_json_lines(self.sandbox.state / "notes.jsonl")}
        self.assertItem(notes[S1], verdict="clean", run="review")
        self.assertItem(notes[S2], verdict="failed", run="review")

    def test_given_sessions_from_several_directories_when_reviewed_then_project_names_their_repo(self):
        """R1-22: a linked worktree counts as its repo; another repo gives its root's name; the date is UTC."""
        # Given
        worktree = self.sandbox.root / "linked" / "feature"
        fixtures.git(self.sandbox, self.repo, "worktree", "add", "-q", "--detach", str(worktree))
        unknown = fixtures.create_checkout(self.sandbox, "notes-app", {"src/app.py": "VALUE = 1\n"}, "elsewhere")

        # When
        self.review(S1, self.noted(finding(target=str(self.repo))), cwd=worktree,
                    queued_at="2026-01-02T23:30:00-05:00")
        self.review(S2, self.noted(finding(target=str(self.repo))), cwd=unknown / "src")

        # Then
        self.assertEqual(self.item(1)["sessions"], [{"id": S1, "project": PLUGIN, "date": "2026-01-03"}])
        self.assertEqual(self.item(2)["sessions"], [{"id": S2, "project": "notes-app", "date": "2026-01-02"}])


class SameAsTests(ReviewTestCase):
    def review_again(self, *findings, commits=()):
        self.review(S2, {"verdict": "changed", "findings": list(findings)}, commits)

    def test_given_a_target_without_a_change_when_named_with_a_branch_then_the_branch_attaches_to_it(self):
        # When
        self.review(S1, self.noted(finding(target=str(self.repo))))
        self.review_again(finding(target=str(self.repo), same_as=1, branch=BRANCH), commits=[commit(BRANCH)])

        # Then
        self.assertEqual(set(self.items()), {"1"})
        self.assertItem(self.item(1), state="waiting", reason="ready-to-ship", count=2)
        self.assertEqual([session["id"] for session in self.item(1)["sessions"]], [S1, S2])
        self.assertItem(self.item(1)["change"], branch=BRANCH, head=self.committed(BRANCH))

    def test_given_a_target_with_a_change_when_named_with_a_branch_then_a_related_item_is_made(self):
        # Given
        first, second = loop_branch(PLUGIN, 0), loop_branch(PLUGIN, 1)
        self.review(S1, self.changed(finding(target=str(self.repo), branch=first)), [commit(first)])
        change = self.item(1)["change"]

        # When
        self.review_again(finding(target=str(self.repo), same_as=1, branch=second),
                          commits=[commit(second, {"docs/second.md": "Second.\n"})])

        # Then
        self.assertItem(self.item(1), state="waiting", count=2, change=change)
        self.assertItem(self.item(2), state="waiting", related=1)
        self.assertItem(self.item(2)["change"], branch=second)
        self.assertEqual(len(self.quarantined()), 2)

    def test_given_a_listed_target_when_named_without_a_branch_then_only_its_count_and_sessions_grow(self):
        # Given
        self.review(S1, self.changed(finding(target=str(self.repo), branch=BRANCH)), [commit(BRANCH)])
        before = self.item(1)

        # When
        self.review_again(finding(target=str(self.repo), same_as=1))

        # Then
        self.assertEqual(set(self.items()), {"1"})
        self.assertItem(self.item(1), count=2, **{key: before[key] for key in ("state", "reason", "change", "token")})

    def test_given_a_done_target_when_named_then_it_stays_done_and_a_related_item_is_made(self):
        # Given
        self.prepared_branch()
        self.status()
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)
        self.status()
        done = self.item(1)

        # When
        self.review(S1, self.noted(finding(target=str(self.repo), same_as=1)))

        # Then
        self.assertEqual(done["state"], "done")
        self.assertEqual(self.item(1), done)
        self.assertItem(self.item(2), state="open", related=1, count=1)

    def test_given_targets_that_are_unknown_or_in_another_repo_when_named_then_unrelated_items_are_made(self):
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

    def test_given_a_dismissed_fix_when_named_then_it_reopens_with_its_reason_and_without_the_old_change(self):
        """P6 and R1-1."""
        # Given
        self.prepared_branch()
        self.status()
        self.dismiss(1, "not a real problem")
        dismissed = self.item(1)

        # When
        self.review(S1, self.noted(finding(target=str(self.repo), same_as=1)))

        # Then
        self.assertEqual((dismissed["state"], dismissed["change"]["branch"]), ("dismissed", BRANCH))
        self.assertItem(self.item(1), state="open", change=None, approval=None, pr=None, delivery=None, count=2)
        self.assertEqual([(reply["via"], reply["text"]) for reply in self.item(1)["replies"]],
                         [("dismiss", "not a real problem")])
        self.assertItem(self.only_listed_item(), id=1, label="finding", state="open")

    def test_given_a_fix_dismissed_during_the_run_when_named_with_a_branch_then_the_new_ref_replaces_the_old(self):
        """R1-1: no sweep has deleted the old ref when the import reopens the item."""
        # Given
        old, new = loop_branch(PLUGIN, 0), loop_branch(PLUGIN, 1)
        self.prepared_branch(old)
        self.status()
        worker, release = self.start_gated_review(
            S1, self.changed(finding(target=str(self.repo), same_as=1, branch=new)), [commit(new)])
        self.dismiss(1, "wrong fix")
        self.assertEqual(set(self.quarantined()), {fixtures.quarantine_ref(PLUGIN, old)})
        release()

        # When
        self.assertSucceeded(self.finish(worker))

        # Then
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, new): self.committed(new)})
        self.assertEqual(set(self.items()), {"1"})
        self.assertItem(self.item(1), state="waiting", reason="ready-to-ship", count=2)
        self.assertItem(self.item(1)["change"], branch=new)


class ImportAtomicityTests(ReviewTestCase):
    def test_given_listings_during_an_import_when_refs_change_slowly_then_no_ref_is_seen_without_its_item(self):
        # Given
        branches = [loop_branch(PLUGIN, second) for second in range(2)]
        fixtures.slow_ref_changes(self.sandbox)
        self.status()
        worker, release = self.start_gated_review(
            S1, self.changed(*(finding(target=str(self.repo), branch=branch) for branch in branches)),
            [commit(branch) for branch in branches], STUB_GIT_DELAY="0.2")
        release()

        # When
        summaries, counts = set(), set()
        while worker.poll() is None:
            counts.add(len(self.listed()))
            summaries |= {item["summary"] for item in self.items().values()}
        self.assertSucceeded(self.finish(worker))
        summaries |= {item["summary"] for item in self.items().values()}

        # Then
        self.assertTrue(counts, "no listing ran during the import")
        self.assertNotIn(FOUND_OUTSIDE, summaries)
        self.assertLessEqual(counts, {0, 2}, "a listing saw part of the import")
        self.assertEqual([item["sessions"] for item in self.listed().values()], [[S1], [S1]])


class SweepTests(ReviewTestCase):
    def setUp(self):
        super().setUp()
        self.head = self.prepared_branch()
        self.ref = {fixtures.quarantine_ref(PLUGIN, BRANCH): self.head}
        self.spawns = self.sandbox.root / "spawns.jsonl"

    def spawn_environment(self):
        """Let commands start the worker, and log what they start."""
        return {"IMPROVEMENT_LOOP_SPAWN": "1", "IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(),
                "PYTHONPATH": str(SPAWN_LOG_HOOK), "STUB_SPAWN_LOG": str(self.spawns)}

    def started_workers(self):
        return [command for command in read_json_lines(self.spawns) if any(word.endswith(WORKER) for word in command)]

    def wait_for_detached_worker(self):
        if not self.started_workers():
            return
        queue = self.sandbox.state / "queue"
        wait_until(lambda: not list(queue.glob("*.json")) and lock_is_free(self.sandbox.state / "worker.lock"), 20)
        for entry in self.sandbox.claude_runs():
            wait_until(lambda pid=entry["ppid"]: not process_alive(pid), 10)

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
        worker, release = self.start_gated_review(S1, self.noted(finding(target=str(self.repo))))

        # When
        self.dismiss(1)
        self.assertEqual(self.quarantined(), self.ref)
        self.assertEqual(self.listed(), {})
        release()
        self.assertSucceeded(self.finish(worker))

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

    def test_given_a_dismissed_ref_and_a_queued_session_when_listed_then_it_sweeps_and_starts_the_worker(self):
        # Given
        self.dismiss_while_locked()
        self.queue_session(S1)
        self.addCleanup(self.wait_for_detached_worker)

        # When
        self.assertSucceeded(self.improve(**self.spawn_environment()))

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(len(self.started_workers()), 1)
        self.assertTrue(wait_until(self.sandbox.claude_runs, 20), "the started worker ran no session")
        self.assertEqual(self.sandbox.claude_runs()[0]["session"], S1)

    def test_given_nothing_to_sweep_when_listed_then_a_queued_session_starts_no_worker(self):
        """R1-17: a plain listing never starts a review."""
        # Given
        self.queue_session(S1)
        self.addCleanup(self.wait_for_detached_worker)

        # When
        for arguments in ((), ("--json",)):
            self.assertSucceeded(self.improve(*arguments, **self.spawn_environment()))

        # Then
        self.assertTrue(read_json_lines(self.spawns), "the spawn log recorded nothing")
        self.assertEqual(self.started_workers(), [])
        self.assertEqual(self.quarantined(), self.ref)
        self.assertEqual(set(self.items()), {"1"})

    def test_given_a_ref_git_refuses_to_delete_when_a_review_ends_then_the_worker_still_exits(self):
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
    def pull_request(self):
        (pull_request,) = self.sandbox.prs()
        return pull_request

    def set_pull_request_state(self, state):
        path = self.sandbox.gh_log.with_suffix(".prs.json")
        path.write_text(json.dumps([{**self.pull_request(), "state": state}]), encoding="utf-8")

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
        self.assertRegex(plain_message(result), r"\bA review started at \d\d:\d\d by a session that ended is running\. "
                                               r"Try again when it ends; run improve to see it\.")


class StateVersionTests(ReviewTestCase):
    def setUp(self):
        super().setUp()
        self.head = self.prepared_branch()
        self.status()

    def state_bytes(self):
        return {name: (self.sandbox.state / name).read_bytes() for name in ("state.json", "status.json", "config.toml")}

    def assertEveryCommandRefuses(self, message):
        before = self.state_bytes()
        for arguments in EVERY_STATE_COMMAND:
            with self.subTest(arguments=arguments):
                result = self.improve(*arguments)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.state_bytes(), before)
        self.assertNotShipped(sha=self.head)

    def assertWorkerRunsNothing(self):
        self.queue_session(S1)
        before = self.state_bytes()
        environment = self.review_environment(S1, self.noted(finding(target=str(self.repo))))

        result = self.run_command(WORKER, env=self.sandbox.env(**environment))

        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.sandbox.claude_runs(), [])
        self.assertEqual([path.name for path in (self.sandbox.state / "queue").rglob("*.json")], [f"{S1}.json"])
        self.assertEqual(self.state_bytes(), before)
        return result

    def use_newer_schema(self):
        document = {**self.stored_state(), "schema": 99, "future": {"kept": True}}
        self.state_file("state.json").write_text(json.dumps(document), encoding="utf-8")

    def worker_log(self):
        return self.state_file("logs/worker.log").read_text(encoding="utf-8")

    def test_given_a_newer_schema_when_a_command_runs_then_it_exits_2_and_changes_nothing(self):
        # Given
        self.use_newer_schema()

        # When / Then
        self.assertEveryCommandRefuses(NEWER_SCHEMA_MESSAGE)

    def test_given_a_newer_schema_when_the_worker_runs_then_it_exits_0_without_running_claude(self):
        # Given
        self.use_newer_schema()

        # When / Then
        self.assertSucceeded(self.assertWorkerRunsNothing())
        self.assertIn(NEWER_SCHEMA_MESSAGE, self.worker_log())

    def test_given_a_state_that_does_not_parse_when_a_command_runs_then_it_names_the_file_and_keeps_it(self):
        """R1-16."""
        # Given
        self.state_file("state.json").write_text('{"schema": 1, "items"', encoding="utf-8")

        # When / Then
        self.assertEveryCommandRefuses("state.json")

    def test_given_a_state_that_does_not_parse_when_the_worker_runs_then_it_logs_and_runs_no_claude(self):
        """R1-16."""
        # Given
        self.state_file("state.json").write_text('{"schema": 1, "items"', encoding="utf-8")

        # When / Then
        self.assertWorkerRunsNothing()
        self.assertIn("state.json", self.worker_log())

    def test_given_a_config_that_does_not_parse_when_a_command_runs_then_it_names_the_file_and_keeps_it(self):
        """R1-16."""
        # Given
        self.state_file("config.toml").write_text("repos = [", encoding="utf-8")

        # When / Then
        self.assertEveryCommandRefuses("config.toml")

    def test_given_a_config_that_does_not_parse_when_the_worker_runs_then_it_logs_and_runs_no_claude(self):
        """R1-16."""
        # Given
        self.state_file("config.toml").write_text("repos = [", encoding="utf-8")

        # When / Then
        self.assertWorkerRunsNothing()
        self.assertIn("config.toml", self.worker_log())


class LockAndStatusTests(ReviewTestCase):
    def test_given_a_running_review_when_read_then_the_lock_and_status_name_it_until_it_ends(self):
        # Given
        worker, release = self.start_gated_review(S1, {"verdict": "clean"})
        lock = self.sandbox.state / "worker.lock"
        (agent,) = self.sandbox.claude_runs()

        # When
        text = lock.read_text(encoding="utf-8")
        running = self.status()["running"]
        release()
        self.assertSucceeded(self.finish(worker))

        # Then
        self.assertTrue(text.startswith("{"), f"worker.lock holds {text!r}, not the holder's JSON")
        holder = json.loads(text)
        self.assertItem(holder, pid=worker.pid, agent_pid=agent["pid"], what="review", started_by="session-end")
        self.assertIsNotNone(datetime.fromisoformat(holder["started_at"]).tzinfo)
        self.assertEqual(running, {"what": "review", "started_by": "session-end", "repo": None,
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
        # Given
        markers = {name: f"MARKER{name.upper()}TEXT" for name in
                   ("cause", "source", "question", "summary", "tests", "note")}
        fields = {name: f"{markers[name]} words" for name in ("source", "question", "summary")}
        self.review(S1, {**self.changed(finding(markers["cause"], target=str(self.repo), branch=BRANCH, **fields)),
                           "tests": markers["tests"], "cause": markers["note"], "source": markers["note"]},
                    [commit(BRANCH)])

        # When
        printed = self.improve("--json")

        # Then
        self.assertSucceeded(printed)
        stored = self.state_file("state.json").read_text(encoding="utf-8")
        for name in ("cause", "source", "question", "tests"):
            self.assertIn(markers[name], stored, "the item lost the review's text")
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
        # Given
        self.review(S1, self.changed(finding(target=str(self.repo), branch=BRANCH)), [commit(BRANCH)])
        self.review(S2, self.noted(finding(target=str(self.repo))))

        # When
        with self.held_run_lock():
            printed = self.status()
            written = json.loads(self.state_file("status.json").read_text(encoding="utf-8"))

        # Then
        self.assertEqual(printed, written)
        self.assertEqual(set(printed), STATUS_KEYS)
        self.assertItem(printed, schema=1, paused=False, upgrades=[])
        self.assertEqual([set(item) for item in printed["items"]], [STATUS_ITEM_KEYS] * 2)
        self.assertEqual(set(printed["running"]), {"what", "started_at", "started_by", "repo"})
        self.assertEqual([set(entry) for entry in printed["finished"]], [{"session", "items", "at"}] * 2)
        self.assertEqual(set(printed["warnings"]), WARNING_KEYS)
        self.assertItem(printed["warnings"], unreadable_sessions=0, failed_runs=0, skipped_repos=0, messages=[])


if __name__ == "__main__":
    unittest.main()
