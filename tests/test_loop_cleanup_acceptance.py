"""Acceptance tests for the cleanup of old items, notes and starts, and for `improve clear` (part D of Release 4.3).

They run loop/improve.py as a subprocess. The requirements are the rules K18 and K44 and the rows R4-A47, R4-A63 and
R4-A67 in docs/design/improvement-loop-release-4.md. K19's limit is a case of `CountingTests` in
tests/test_loop_items_acceptance.py, and the SessionStart count one of `SessionStartTests` in
tests/test_loop_recovery_acceptance.py.

Ages are UTC dates counted back from today, since nothing here sets the clock. The run that cleans up is mostly an
`improve review` that finds no session to review, which starts no agent.
"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, SUPPORT, install_stub_git, read_json_lines, run  # noqa: E402
from session_fixtures import Transcript  # noqa: E402
from terminal import WaitingCommand, run_on_terminal  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, IMPROVE, PLUGIN, item_document, loop_branch, record_install_time, review_question, session_entry,
    write_state,
)
from test_loop_items_acceptance import (  # noqa: E402
    AGENT_CHANGE, OTHER_PLUGIN, S1, S2, ReviewTestCase, finding, fix_command,
)
from test_loop_review_acceptance import NOTHING_TO_REVIEW, TWICE_FAILED, ManualReviewTestCase  # noqa: E402
from timer_fixtures import turn_timer_on  # noqa: E402

KILLED_STEP = SUPPORT / "killed_step"
REFUSED_RENAME = SUPPORT / "refused_rename"
MOST_STEPS = 30
SECONDS_BEFORE_MIDNIGHT = 90
GONE_APP = "gone-app"
# Zones 14 hours ahead of UTC and 12 behind it. At every hour, at least one of them is on another date than UTC.
FAR_ZONES = tuple(f"FAR{hours:+d}" for hours in (-14, 12))
EXPIRED = ("{count} findings expired in the last {days} days: no review saw them again, and nobody dismissed or fixed "
           "them")
QUESTION = r"Clear {count} items?\? Nothing about (them|it) is kept\. \[y/N\]"
CHANGED_MEANWHILE = "the items changed; nothing was cleared"
PUBLISHED_UNREADABLE = "published.json can't be read; nothing was cleared"
NOT_DELETED = "#{number} wasn't cleared: git refused to delete its branch"
HELP_LINES = (
    r"improve dismiss <id>( \[<reason>\])? Take an item off the list and keep that decision: a repeat within the "
    r"window is only counted\.",
    r"improve clear <id> Delete an item and all record of it: if the problem comes back, it is new\.",
    r"improve clear --all Delete every item the loop has, after showing what goes\.",
)


def joined(text):
    """The text with every run of white space as one space, since the design fixes its words but not where they wrap."""
    return " ".join(text.split())


def utc_now():
    return datetime.now(timezone.utc)


def wait_out_midnight():
    """Let the UTC date change first when it is about to, so that a test's ages stay true until its end."""
    now = utc_now()
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    if (midnight - now).total_seconds() < SECONDS_BEFORE_MIDNIGHT:
        time.sleep((midnight - now).total_seconds() + 1)


def day(days):
    """The UTC date this many days ago."""
    return (utc_now() - timedelta(days=days)).date().isoformat()


def moment(days):
    """The time this many days ago."""
    return (utc_now() - timedelta(days=days)).isoformat(timespec="seconds")


def item(number, state="open", seen=0, changed=0, **fields):
    """A stored item last seen and last changed this many days ago."""
    return item_document(number, state, **{"last_seen": day(seen), "updated": moment(changed), **fields})


def open_pull_request():
    return {"number": 1, "url": "https://github.com/example/pull/1", "state": "OPEN", "by_loop": True,
            "opened_at": moment(1)}


def last_seen_on(stored):
    """The date in an item's `last_seen`, which may hold a time as well."""
    return str(stored.get("last_seen"))[:10]


class OldItemsTestCase(ReviewTestCase):
    """Items of chosen ages in state.json, and the refs that some of them own."""

    def setUp(self):
        wait_out_midnight()
        super().setUp()

    def store(self, *items, **document):
        """Store exactly these items, and these other fields of state.json."""
        write_state(self.sandbox, *items)
        if document:
            self.edit_state(**document)

    def edit_state(self, **fields):
        self.state_file("state.json").write_text(json.dumps({**self.stored_state(), **fields}), encoding="utf-8")

    def item_with_ref(self, number, state="waiting", repo=PLUGIN, branch=None, **fields):
        """An item with a change whose quarantine ref is there."""
        branch = branch or loop_branch(repo, number)
        files = {f"docs/fix-{number}.md": f"Fix {number}.\n"}
        sha = fixtures.create_branch(self.sandbox, fixtures.clone_path(self.sandbox, repo), branch, files)
        return item(number, state, repo=repo, change=self.change(branch, sha),
                    **{"reason": {"waiting": "ready-to-ship", "done": "shipped"}.get(state), **fields})

    @staticmethod
    def change(branch, head="1" * 40):
        return {"branch": branch, "head": head, "head_date": None, "check": None, "shown": None, "tests": None,
                "gate": None}

    @staticmethod
    def ref_of(stored):
        return fixtures.quarantine_ref(stored["repo"], stored["change"]["branch"])

    def lock_ref(self, stored):
        """Make git refuse to delete this item's ref, until the returned file goes."""
        lock = fixtures.user_repo_path(self.sandbox, stored["repo"]) / ".git" / f"{self.ref_of(stored)}.lock"
        lock.touch()
        return lock

    def numbers(self):
        return {int(number) for number in self.items()}

    def clean_up(self, code=0, **env):
        """Run a review that finds nothing to review, and so only cleans up."""
        result = self.improve("review", **env)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stdout + result.stderr + self.worker_log())
        if code == 0:
            self.assertIn(NOTHING_TO_REVIEW, result.stdout)
        return result

    def killed_before(self, step, start, *arguments):
        """Run a command, with `start`, that is killed before this step. Return its result and the steps it came to."""
        log = self.sandbox.root / "steps.log"
        log.unlink(missing_ok=True)
        result = start(*arguments, PYTHONPATH=str(KILLED_STEP), STUB_STEP_LOG=str(log), STUB_KILLED_STEP=str(step))
        return result, log.read_text(encoding="utf-8").split() if log.exists() else []

    def assertNoItemComesBack(self, *numbers):
        """A listing, which reconciles, leaves exactly these items."""
        before = self.stored_state()["next_id"]
        self.assertSucceeded(self.improve())
        self.assertEqual((self.numbers(), self.stored_state()["next_id"]), (set(numbers), before))


class CleanupTests(OldItemsTestCase):
    """R4-A47 and R4-A63: which items a cleanup deletes, and what it says of them (K18)."""

    # The findings window

    def test_given_findings_of_each_age_when_cleaned_up_then_only_those_past_14_days_go_whole(self):
        # Given each finding just past the window beside one at its end, whose sessions and changes say the opposite.
        old, new = {"sessions": [session_entry(S1, date=day(60))]}, {"sessions": [session_entry(S1, date=day(0))]}
        brief = {"place": "MARKERPLACE", "evidence": "It ran twice.", "lines": [1], "change": "MARKERCHANGE",
                 "ruled_out": None, "verify": None, "session": S1, "base": "a" * 40, "at": moment(0)}
        reply = {"at": moment(1), "via": "dismiss", "text": "MARKERREASON"}
        self.store(
            item(1, seen=15, brief=brief, files=[f"{PLUGIN}:docs/MARKERFILE.md"], **new),
            item(2, seen=14, changed=100, **old),
            item(3, "dismissed", seen=15, changed=1, replies=[reply], **new),
            item(4, "dismissed", seen=14, changed=100, **old),
            item(5, seen=15, repo=None, **new), item(6, seen=14, repo=None, **old),
            item(7, seen=15, question=review_question(), **new),
            item(8, seen=400, changed=400, kind="question", question={**review_question(), "origin": "loop"}, **old),
            item(9, seen=15, repo=GONE_APP, **new))
        kept = {str(number): self.item(number) for number in (2, 4, 6, 8)}

        # When
        self.clean_up()

        # Then
        self.assertEqual(self.items(), kept)
        self.assertEqual(self.stored_state()["next_id"], 10)
        self.assertNotIn("MARKER", self.state_file("state.json").read_text(encoding="utf-8"))
        self.assertNoItemComesBack(2, 4, 6, 8)

    def test_given_a_local_date_that_differs_when_cleaned_up_then_utc_dates_decide(self):
        for zone in FAR_ZONES:
            with self.subTest(zone=zone):
                # Given
                self.store(item(1, seen=15), item(2, seen=14))

                # When
                self.clean_up(TZ=zone)

                # Then
                self.assertEqual(self.numbers(), {2})

    def test_given_a_window_in_the_configuration_when_cleaned_up_then_only_a_whole_number_from_7_to_365_counts(self):
        config = self.state_file("config.toml")
        plain = config.read_text(encoding="utf-8")
        cases = ((None, 14, True), ("30", 30, True), ("7", 7, True), ("365", 365, True), ("6", 14, False),
                 ("366", 14, False), ("400", 14, False), ('"x"', 14, False), ('"30"', 14, False))
        for value, days, is_valid in cases:
            with self.subTest(findings_days=value):
                # Given
                setting = "" if value is None else f"findings_days = {value}\n"
                config.write_text(setting + plain, encoding="utf-8")
                self.store(item(1, seen=days + 1), item(2, seen=days))
                logged = len(self.worker_log())

                # When
                self.clean_up()

                # Then
                self.assertEqual(self.numbers(), {2})
                self.assertEqual("findings_days" in self.worker_log()[logged:], not is_valid)
                self.assertIn(setting, config.read_text(encoding="utf-8"))
                self.assertRegex(self.improve().stdout, rf"\A1 findings? expired in the last {days} days: ")

    def test_given_items_of_an_earlier_version_when_cleaned_up_then_their_newest_session_or_creation_counts(self):
        # Given items without `last_seen`. In two of them the newest session isn't the last one listed.
        def sessions(*ages):
            return [session_entry(f"session-{index}", date=day(age)) for index, age in enumerate(ages)]

        items = [item(1, sessions=sessions(14, 40), created=moment(40)),
                 item(2, sessions=sessions(15, 40), created=moment(0)),
                 item(3, sessions=[], created=moment(14)), item(4, sessions=[], created=moment(15)),
                 item(5, "dismissed", sessions=sessions(40, 15), created=moment(0))]
        for stored in items:
            del stored["last_seen"]
        self.store(*items)

        # When
        self.clean_up()

        # Then
        self.assertEqual(self.numbers(), {1, 3})

    # What keeps an item

    def test_given_old_items_with_an_unfinished_change_when_cleaned_up_then_each_stays_with_its_ref(self):
        # Given an item in each state that a change can be in before it is done or dismissed.
        items = [self.item_with_ref(number, state, seen=400, changed=400) for number, state in enumerate(
            ("waiting", "approved", "blocked", "shipping", "merged", "open"), 1)]
        items[2]["reason"] = "privacy"
        self.store(*items)
        refs = self.quarantined()
        self.assertEqual(len(refs), 6)

        # When
        self.clean_up()

        # Then
        self.assertEqual({number: stored["state"] for number, stored in self.items().items()},
                         {str(stored["id"]): stored["state"] for stored in items})
        self.assertEqual(self.quarantined(), refs)

    def test_given_items_the_loop_still_follows_or_cannot_read_when_cleaned_up_then_they_stay_until_it_can(self):
        # Given published items, and items with a change in a repo that isn't configured or can't be read.
        other = self.add_other_plugin()
        dismissed = {"state": "dismissed", "seen": 40}
        items = [self.item_with_ref(1, "done", changed=91),
                 item(2, change=self.change(loop_branch(PLUGIN, 2)), **dismissed),
                 item(3, "done", changed=91, reason="shipped", repo=GONE_APP,
                      change=self.change(loop_branch(GONE_APP, 3))),
                 item(4, repo=OTHER_PLUGIN, change=self.change(loop_branch(OTHER_PLUGIN, 4)), **dismissed),
                 self.item_with_ref(5, "done", OTHER_PLUGIN, changed=91),
                 item(6, repo=OTHER_PLUGIN, **dismissed)]
        self.store(*items)
        for stored in items[:2]:
            fixtures.write_published_entry(self.sandbox, self.repo, stored["change"]["branch"],
                                           stored["change"]["head"])
        away = other.rename(other.with_name("moved-away"))

        # When
        self.clean_up()

        # Then only the one without a change goes.
        self.assertEqual(self.numbers(), {1, 2, 3, 4, 5})
        self.assertEqual(self.quarantined(), {self.ref_of(items[0]): items[0]["change"]["head"]})

        # And when the entries are gone and the repo can be read
        fixtures.published_file(self.sandbox).unlink()
        away.rename(other)
        self.assertEqual(self.quarantined(OTHER_PLUGIN), {self.ref_of(items[4]): items[4]["change"]["head"]})
        self.clean_up()

        # Then
        self.assertEqual(self.numbers(), {3})
        self.assertEqual((self.quarantined(), self.quarantined(OTHER_PLUGIN)), ({}, {}))
        self.assertNoItemComesBack(3)

    def test_given_a_ref_git_refuses_to_delete_when_cleaned_up_then_only_its_item_stays_and_the_log_names_it(self):
        # Given
        items = [self.item_with_ref(number, "done", changed=91) for number in (1, 2, 3)]
        self.store(*items)
        lock = self.lock_ref(items[1])
        logged = len(self.worker_log())

        # When
        self.clean_up()

        # Then
        self.assertEqual(self.items(), {"2": items[1]})
        self.assertEqual(self.quarantined(), {self.ref_of(items[1]): items[1]["change"]["head"]})
        self.assertRegex(self.worker_log()[logged:], rf"#2\b|{re.escape(items[1]['change']['branch'].split('/')[1])}")

        # And when git can delete it
        lock.unlink()
        self.clean_up()

        # Then
        self.assertEqual((self.items(), self.quarantined()), ({}, {}))

    def test_given_published_json_does_not_parse_when_cleaned_up_then_nothing_goes_until_it_is_repaired(self):
        # Given
        self.store(self.item_with_ref(1, "done", changed=91), item(2, seen=40), item(3, "dismissed", seen=40))
        before, refs = self.items(), self.quarantined()
        published = fixtures.published_file(self.sandbox)
        published.write_text("{not json", encoding="utf-8")

        # When
        self.clean_up(code=2)

        # Then
        self.assertEqual((self.items(), self.quarantined()), (before, refs))
        self.assertIn("published.json", self.worker_log())
        self.assertFalse(self.stored_state().get("expired"))

        # And when
        published.unlink()
        self.clean_up()

        # Then
        self.assertEqual((self.items(), self.quarantined()), ({}, {}))

    def test_given_a_branch_that_a_newer_item_holds_when_the_older_item_goes_then_the_ref_stays(self):
        # Given
        newer = self.item_with_ref(2, branch=BRANCH, seen=40)
        self.store(item(1, "dismissed", seen=40, change=dict(newer["change"])), newer)

        # When
        self.clean_up()

        # Then
        self.assertEqual(self.numbers(), {2})
        self.assertEqual(self.quarantined(), {self.ref_of(newer): newer["change"]["head"]})
        self.assertState(2, "waiting", "ready-to-ship")

    # Done items

    def test_given_done_items_when_cleaned_up_then_90_days_after_their_last_change_they_go_with_their_refs(self):
        # Given items whose `last_seen` says the opposite of their last change.
        items = [self.item_with_ref(1, "done", seen=0, changed=91), self.item_with_ref(2, "done", seen=400, changed=89),
                 item(3, "done", reason="gone", seen=0, changed=91),
                 item(4, "done", reason="gone", seen=400, changed=89)]
        self.store(*items)

        # When
        self.clean_up()

        # Then
        self.assertEqual(self.items(), {"2": items[1], "4": items[3]})
        self.assertEqual(self.quarantined(), {self.ref_of(items[1]): items[1]["change"]["head"]})
        self.assertNoItemComesBack(2, 4)

    def test_given_an_old_fix_whose_ref_was_removed_by_hand_when_cleaned_up_then_it_is_done_and_stays(self):
        # Given
        self.store(self.item_with_ref(1, seen=40, changed=400))
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, loop_branch(PLUGIN, 1))

        # When
        self.clean_up()

        # Then
        self.assertState(1, "done", "gone")

    # What sets `last_seen`

    def test_given_a_session_last_used_days_ago_when_reviewed_then_its_new_item_has_the_whole_window(self):
        # Given a session about to leave the seven days that a review looks at.
        record_install_time(self.sandbox)
        used = utc_now() - timedelta(days=6.9)
        transcript = Transcript(self.sandbox.home / ".claude", session_id=S1)
        transcript.user("Fix the bug", used, self.repo)
        transcript.assistant("Done.", used, self.repo)
        transcript.write(used)

        # When
        self.assertSucceeded(self.review_command(
            S1, **self.review_environment(S1, self.noted(finding(target=str(self.repo))), TZ=FAR_ZONES[0])))

        # Then
        self.assertEqual(last_seen_on(self.item(1)), day(0))

    def test_given_repeats_of_old_items_when_reviewed_then_they_are_seen_that_day_and_stay(self):
        """A session that is counted already, as when it is resumed, renews the item all the same."""
        # Given
        self.store(item(1, seen=40, sessions=[session_entry(S1)]), item(2, "dismissed", seen=40),
                   item(3, seen=40), item(4, seen=10))

        # When
        self.review(S1, self.noted(self.repeat(1), self.repeat(2)))

        # Then
        self.assertEqual({number: last_seen_on(stored) for number, stored in self.items().items()},
                         {"1": day(0), "2": day(0), "4": day(10)})
        self.assertSessions(1, S1)
        self.assertEqual(self.item(2)["state"], "dismissed")

    def test_given_an_old_finding_when_dismissed_with_a_reason_then_its_date_stays_and_it_goes(self):
        # Given
        self.store(item(1, seen=29), item(2, seen=0))

        # When
        self.dismiss(1, "not worth it")

        # Then
        self.assertEqual(last_seen_on(self.item(1)), day(29))
        self.clean_up()
        self.assertEqual(self.numbers(), {2})

    def test_given_an_old_finding_when_a_fix_run_ends_in_any_way_then_it_is_seen_that_day_and_others_go(self):
        # Given
        unprepared = {"verdict": "note-only", "branch": None, "reason": "no longer in the current code"}
        runs = (("no valid note", {"item": 99}, (), 1), ("nothing to change", unprepared, (), 1),
                ("a fix", None, None, 0))
        self.store(item(1))
        for label, note, commits, code in runs:
            with self.subTest(ended=label):
                self.edit_state(next_id=3, items={"1": {**self.item(1), "last_seen": day(40)}, "2": item(2, seen=40)})

                # When
                self.prepare_fix(1, note=note, commits=commits, code=code)

                # Then
                self.assertEqual(self.numbers(), {1})
                self.assertEqual(last_seen_on(self.item(1)), day(0))

    def test_given_a_fix_run_the_user_declines_when_it_asked_then_nothing_is_renewed_or_cleaned_up(self):
        # Given
        self.store(item(1, seen=40))

        # When
        result = run_on_terminal(fix_command(1), self.sandbox.env(), self.sandbox.root, "n\n")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(last_seen_on(self.item(1)), day(40))

    def test_given_a_pull_request_that_closed_unmerged_when_read_twice_then_only_the_first_time_renews_the_item(self):
        # Given a waiting item, last seen long ago, whose pull request closed.
        self.prepared_branch(files=AGENT_CHANGE)
        self.assertSucceeded(self.improve("ship"))
        self.set_pull_request_state("CLOSED")
        self.edit_item(1, last_seen=day(29))
        self.assertItem(self.item(1), state="waiting", reason="pull-request-open")

        # When ship is killed right after the write that makes the item open, before anything is deleted.
        steps = []
        for step in range(1, MOST_STEPS):
            _, steps = self.killed_before(step, self.improve, "ship")
            if self.item(1)["state"] == "open":
                break

        # Then that write renewed it.
        self.assertItem(self.item(1), state="open")
        self.assertEqual(last_seen_on(self.item(1)), day(0), f"killed after {steps}")
        self.assertIsNotNone(self.item(1)["change"])
        self.assertIn(f"{PLUGIN}/{BRANCH}", fixtures.read_published(self.sandbox))

        # And when a later ship reads the same closed pull request, the next day
        self.edit_item(1, last_seen=day(1))
        self.assertSucceeded(self.improve("ship"))

        # Then
        self.assertCleanedUp()
        self.assertEqual(last_seen_on(self.item(1)), day(1))
        self.clean_up()
        self.assertEqual(self.numbers(), {1})

    # When a cleanup runs

    def test_given_an_automatic_review_and_one_by_hand_when_they_end_then_each_cleans_up(self):
        turn_timer_on(self.sandbox)
        runs = {"the timer's run": lambda: self.assertSucceeded(self.improve("review", "--auto")),
                "a review of a session": lambda: self.review(S1, {"verdict": "clean"})}
        for label, start in runs.items():
            with self.subTest(label):
                # Given
                self.store(item(1, seen=15), item(2, seen=14))

                # When
                start()

                # Then
                self.assertEqual(self.numbers(), {2})

    def test_given_other_commands_when_run_then_nothing_old_goes(self):
        # Given
        self.store(item(1, seen=400), item(2, "done", reason="gone", changed=400), item(3))
        records = {"notes.jsonl": [{"session": S1, "verdict": "clean", "at": moment(age), "run_started": moment(age)}
                                   for age in (200, 100)],
                   "starts.jsonl": [{"session": S2, "at": moment(30), "run_started": moment(30)},
                                    {"kind": "fix", "item": 1, "at": moment(30), "run_started": moment(30)}]}
        for name, lines in records.items():
            (self.sandbox.state / name).write_text("".join(f"{json.dumps(line)}\n" for line in lines), encoding="utf-8")
        before = {name: (self.sandbox.state / name).read_bytes() for name in records}
        for arguments in ((), ("--json",), ("show", "1"), ("dismiss", "3"), ("review", "--dry-run"), ("repos",),
                          ("pause",), ("resume",), ("ship",)):
            with self.subTest(arguments=arguments):
                # When
                result = self.improve(*arguments)

                # Then
                self.assertNotIn("Traceback", result.stdout + result.stderr)
                self.assertEqual(self.numbers(), {1, 2, 3})
                self.assertEqual({name: (self.sandbox.state / name).read_bytes() for name in records}, before)

    def test_given_a_fix_run_in_progress_when_listed_then_no_item_goes_until_the_run_ends(self):
        # Given
        self.store(item(1, seen=40), item(2, seen=40))
        running, release = self.start_gated_fix(1)

        # When
        listed = self.improve()
        refused = self.improve("review")

        # Then
        self.assertSucceeded(listed)
        self.assertEqual(refused.returncode, 3, refused.stdout + refused.stderr)
        self.assertEqual(self.numbers(), {1, 2})

        # And when
        release()
        self.finish_fix(1, running)

        # Then
        self.assertEqual(self.numbers(), {1})
        self.assertState(1, "waiting", "ready-to-ship")

    def test_given_a_cleanup_killed_at_any_step_when_run_again_then_no_ref_was_left_without_its_item(self):
        for step in range(1, MOST_STEPS):
            # Given
            self.store(self.item_with_ref(1, "done", changed=91, branch=loop_branch(PLUGIN, step)))

            # When
            result, steps = self.killed_before(step, self.improve, "review")

            # Then
            if self.quarantined():
                self.assertEqual(self.numbers(), {1}, f"the ref was left alone after {steps}")
            if result.returncode == 0:
                break
            self.assertSucceeded(self.improve())
            self.clean_up()
            self.assertEqual((self.items(), self.quarantined()), ({}, {}), f"killed after {steps}")
            self.assertEqual(self.stored_state()["next_id"], 2)

        # Then the ref went before the write of the state that lost the item.
        self.assertEqual((result.returncode, self.items(), self.quarantined()), (0, {}, {}))
        self.assertIn("update-ref", steps)
        self.assertIn("state.json", steps[steps.index("update-ref"):])

    def assertLoggedFailure(self, name, logged):
        self.assertRegex(self.worker_log()[logged:], rf"(?i)clean|{re.escape(name)}")

    def test_given_a_file_that_cleanup_cannot_replace_when_a_run_ends_then_its_result_and_note_are_as_without_it(self):
        starts = [{"kind": "fix", "item": 9, "at": moment(30), "run_started": moment(30)}]
        old_notes = [{"session": "0" * 8 + S2[8:], "verdict": "clean", "at": moment(age), "run_started": moment(age)}
                     for age in (200, 100)]
        for name in ("state.json", "notes.jsonl", "starts.jsonl"):
            path = self.sandbox.state / name
            refusing = {"PYTHONPATH": str(REFUSED_RENAME), "STUB_REFUSED_REPLACEMENT": str(path)}
            with self.subTest(refused=name, run="nothing to review"):
                # Given something old in each file
                self.store(item(1, seen=40))
                for other, lines in (("notes.jsonl", old_notes), ("starts.jsonl", starts)):
                    (self.sandbox.state / other).write_text("".join(f"{json.dumps(line)}\n" for line in lines),
                                                            encoding="utf-8")
                before, logged = path.read_bytes(), len(self.worker_log())

                # When
                result = self.improve("review", **refusing)

                # Then
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(NOTHING_TO_REVIEW, result.stdout)
                self.assertNotIn("Traceback", result.stdout + result.stderr)
                self.assertEqual(path.read_bytes(), before)
                self.assertLoggedFailure(name, logged)
            if name == "state.json":
                continue  # The runs below can't store their own results without it.
            with self.subTest(refused=name, run="a review of a session"):
                # Given
                session, logged = {"notes.jsonl": S1, "starts.jsonl": S2}[name], len(self.worker_log())

                # When
                result = self.review(session, self.noted(finding(target=str(self.repo))), **refusing)

                # Then
                self.assertNotIn("Traceback", result.stdout + result.stderr)
                notes = [note for note in read_json_lines(self.sandbox.state / "notes.jsonl")
                         if note["session"] == session]
                self.assertEqual([(note["verdict"], len(note["findings"])) for note in notes], [("note-only", 1)])
                made = self.item(max(self.numbers()))
                self.assertItem(made, state="open")
                self.assertSessions(made["id"], session)
                self.assertLoggedFailure(name, logged)
        with self.subTest(run="a fix run"):
            # Given
            self.store(item(1))
            logged = len(self.worker_log())

            # When the last file, starts.jsonl, can't be replaced, then the fix is kept.
            self.prepare_fix(1, **refusing)

            # Then
            self.assertState(1, "waiting", "ready-to-ship")
            self.assertLoggedFailure(name, logged)

    # After a cleanup

    def test_given_an_item_that_went_when_a_review_names_it_then_the_problem_is_a_new_item(self):
        # Given
        self.store(item(1, "dismissed", seen=15))
        self.clean_up()
        self.assertEqual(self.items(), {})

        # When
        self.review(S2, self.noted(self.repeat(1)))

        # Then
        self.assertEqual(self.numbers(), {2})
        self.assertItem(self.item(2), state="open", replies=[])
        self.assertSessions(2, S2)

    def assertExpired(self, count, days=14):
        """status.json has this many expired findings, and a listing says so first, or not at all for none."""
        listed = self.improve()
        self.assertSucceeded(listed)
        stored = json.loads(self.state_file("status.json").read_text(encoding="utf-8"))
        self.assertEqual((stored.get("expired"), self.status().get("expired")), (count, count))
        if count:
            self.assertEqual(listed.stdout.splitlines()[0], EXPIRED.format(count=count, days=days))
        else:
            self.assertNotIn("expired", listed.stdout)

    def test_given_two_cleanups_when_listed_then_the_findings_that_expired_are_counted_first(self):
        """R4-A63: a dismissed finding and a done item aren't counted, because the user has seen those."""
        # When
        self.store(item(1, seen=15), item(2, seen=15), item(3, "dismissed", seen=15), item(4, "done", changed=91),
                   item(5))
        self.clean_up()
        self.assertExpired(2)
        later = {str(number): item(number, seen=20) for number in (6, 7, 8)}
        self.edit_state(next_id=9, items={**self.items(), **later})
        self.clean_up()

        # Then
        entries = self.stored_state()["expired"]
        self.assertEqual([(str(entry["date"])[:10], entry["count"]) for entry in entries], [(day(0), 2), (day(0), 3)])
        self.assertEqual([set(entry) for entry in entries], [{"date", "count"}] * 2)
        self.assertExpired(5)

        # And a cleanup that removes no open finding adds no entry.
        self.edit_state(next_id=10, items={"9": item(9, "dismissed", seen=15)})
        self.clean_up()
        self.assertEqual(self.items(), {})
        self.assertEqual(self.stored_state()["expired"], entries)

    def test_given_old_counts_when_cleaned_up_then_those_past_the_window_go(self):
        """R4-A63."""
        cases = {"both past it": ((15, 15), 0), "one at its end": ((15, 14), 3)}
        for label, ((first, second), left) in cases.items():
            with self.subTest(label):
                # Given
                self.store(item(1), expired=[{"date": day(first), "count": 2}, {"date": day(second), "count": 3}])

                # When
                self.clean_up()

                # Then
                self.assertEqual([entry["count"] for entry in self.stored_state()["expired"]], [left] if left else [])
                self.assertExpired(left)


class RecordCleanupTests(ManualReviewTestCase):
    """R4-A47: which notes and starts a cleanup drops, and what a follow-up review renews (K18)."""

    def setUp(self):
        wait_out_midnight()
        super().setUp()

    def clean_up(self):
        self.assertPrinted(self.review(), NOTHING_TO_REVIEW)

    def aged_note(self, transcript, days, verdict="clean", kind="review"):
        return self.note(transcript, self.ago(days=days), verdict, kind)

    def start_of(self, transcript, days):
        at = self.ago(days=days).isoformat()
        return {"session": transcript.session_id, "run_started": at, "at": at}

    def fix_start(self, days):
        at = self.ago(days=days).isoformat()
        return {"kind": "fix", "item": 1, "run_started": at, "at": at}

    def linked(self, path):
        """Give the file a second name, which keeps the old file when a new one takes the first name. Return that name
        and the file's text."""
        earlier = self.sandbox.root / f"earlier-{path.name}"
        os.link(path, earlier)
        return earlier, path.read_text(encoding="utf-8")

    def assertReplaced(self, path, earlier, content):
        """A new private file took the name, and the old one wasn't written to."""
        self.assertEqual(earlier.read_text(encoding="utf-8"), content)
        self.assertFalse(os.path.samefile(path, earlier))
        self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_given_old_notes_when_cleaned_up_then_each_session_keeps_those_that_reviews_still_read(self):
        # Given, for each session, notes as (days, verdict, run) and whether each stays.
        clean, failed, follow_up = ("clean", "review"), ("failed", "review"), ("clean", "follow-up")
        cases = {
            "the newest that isn't failed, and the failed one after it":
                ((100, *clean, False), (95, *clean, True), (92, *failed, True)),
            "a failed one before the newest": ((100, *failed, False), (95, *clean, True)),
            "the newest follow-up":
                ((130, *clean, False), (120, *follow_up, False), (110, *follow_up, True), (100, *clean, True)),
            "only failed ones": ((120, *failed, True), (91, *failed, True)),
            "at 91 days": ((91, *clean, False), (1, *clean, True)),
            "at 89 days": ((89, *clean, True), (1, *clean, True)),
        }
        written, expected, labels = [], [], {}
        for label, notes in cases.items():
            transcript = self.session(self.api)
            labels[transcript.session_id] = label
            for days, verdict, kind, stays in notes:
                note = self.aged_note(transcript, days, verdict, kind)
                written.append(note)
                expected += [note] if stays else []
        self.write_notes(*written)
        path = self.sandbox.state / "notes.jsonl"
        earlier, content = self.linked(path)

        # When
        self.clean_up()

        # Then
        self.assertEqual([(labels[note["session"]], note) for note in self.notes()],
                         [(labels[note["session"]], note) for note in expected])
        self.assertReplaced(path, earlier, content)

    def test_given_old_starts_when_cleaned_up_then_only_failed_tries_that_still_count_stay(self):
        # Given a session with new work whose two reviews were killed 9 and 10 days ago.
        killed = self.session_with_work(start=self.ago(days=11))
        reviewed, reviewed_later, failed, recent, killed_once = (self.session(self.api) for _ in range(5))
        starts = {
            "first killed try": (self.start_of(killed, 10), True),
            "second killed try": (self.start_of(killed, 9), True),
            "a review that left a note": (self.start_of(reviewed, 10), False),
            "a killed one before a note": (self.start_of(reviewed_later, 10), False),
            "one whose failed note counts": (self.start_of(failed, 10), False),
            "a killed one of another session": (self.start_of(killed_once, 8), True),
            "a fix run's at 8 days": (self.fix_start(8), False),
            "a fix run's at 6 days": (self.fix_start(6), True),
            "a review's at 6 days": (self.start_of(recent, 6), True),
        }
        notes = [self.aged_note(reviewed, 10), self.aged_note(reviewed_later, 9), self.aged_note(failed, 10, "failed"),
                 self.aged_note(recent, 6)]
        self.write_notes(*notes)
        self.starts_file.write_text("".join(f"\n{json.dumps(start)}" for start, _ in starts.values()), encoding="utf-8")
        earlier, content = self.linked(self.starts_file)
        before = self.dry_run_result().stdout
        self.assertIn(TWICE_FAILED, before)

        # When
        self.clean_up()

        # Then
        labels = {json.dumps(start): label for label, (start, _) in starts.items()}
        self.assertEqual([labels[json.dumps(start)] for start in self.starts()],
                         [label for label, (_, stays) in starts.items() if stays])
        self.assertEqual(self.notes(), notes)
        self.assertReplaced(self.starts_file, earlier, content)

        # And the session is still skipped.
        self.assertEqual(self.dry_run_result().stdout, before)
        self.clean_up()
        self.assertEqual(self.runs(), [])

    def test_given_lines_that_do_not_parse_when_the_files_are_rewritten_then_they_stay_byte_for_byte(self):
        # Given an old line that goes among lines that say nothing cleanup can read, the last one cut short.
        transcript = self.session(self.api)
        broken = (b'{"session": "cut sh', b"\xff\xfe not text \xe2\x80", b"  spaces   and\ttabs ", b'{"a": 1}}\r',
                  "a line\u2028separator".encode())
        ending = b'{"session": "the last line'
        for name, old, kept in (
                ("notes.jsonl", self.aged_note(transcript, 100), self.aged_note(transcript, 1)),
                ("starts.jsonl", self.fix_start(8), self.fix_start(6))):
            old, kept = json.dumps(old).encode(), json.dumps(kept).encode()
            lines = [*broken[:2], old, *broken[2:], kept, ending]
            (self.sandbox.state / name).write_bytes(b"\n".join(lines))

        # When
        self.clean_up()

        # Then
        for name, days in (("notes.jsonl", 100), ("starts.jsonl", 8)):
            with self.subTest(file=name):
                lines = (self.sandbox.state / name).read_bytes().split(b"\n")
                stays = [line for line in lines if line]
                self.assertEqual(stays[:5], list(broken))
                self.assertEqual((len(stays), stays[-1]), (7, ending))
                self.assertIn(self.ago(days=1 if days == 100 else 6).date().isoformat().encode(), stays[5])

    def test_given_a_follow_up_that_repeats_an_old_item_when_reviewed_then_the_item_is_seen_that_day(self):
        # Given an item that the session is counted on already.
        transcript = self.follow_up_due()
        write_state(self.sandbox, item(1, seen=40, repo="api", sessions=[session_entry(transcript.session_id, "api")]),
                    item(2, seen=40, repo="api"))
        self.agent_writes(transcript, self.noted(self.finding(same_as=1)))

        # When
        self.assertSucceeded(self.review(transcript.short_id))

        # Then
        self.assertEqual([each["mode"] for each in self.inputs()], ["follow-up"])
        items = self.stored_items()
        self.assertEqual(set(items), {1})
        self.assertEqual((last_seen_on(items[1]), len(items[1]["sessions"])), (day(0), 1))


class ClearTests(OldItemsTestCase):
    """R4-A67: `improve clear` deletes records with no trace, once the user has said yes (K44)."""

    def command(self, *arguments):
        return [sys.executable, str(PLUGIN_ROOT / IMPROVE), "clear", *map(str, arguments)]

    def clear(self, *arguments, typed="y\n", stdout_is_terminal=True, **env):
        """Run `improve clear` as a person at a terminal who types this."""
        result = run_on_terminal(self.command(*arguments), self.sandbox.env(**env), self.sandbox.root, typed,
                                 stdout_is_terminal)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def start_and_wait(self, *arguments):
        """Start `improve clear` and return it once it waits at its question."""
        waiting = WaitingCommand(self.command(*arguments), self.sandbox.env(), self.sandbox.root)
        self.addCleanup(waiting.close)
        if not waiting.wait_for("[y/N]"):
            ended = waiting.finish(timeout=10)
            self.fail(f"improve clear didn't ask: {ended.stdout}{ended.stderr}")
        return waiting

    def settle(self):
        """Let a listing store the checks that are due, so what changes later is `clear`'s doing."""
        self.assertSucceeded(self.improve())

    def loop_data(self):
        """What `clear` could delete or change, and what it must never touch: the state, the entries, the notes, and
        every ref of the checkouts and of their origins."""
        repos = [PLUGIN, *([OTHER_PLUGIN] if fixtures.user_repo_path(self.sandbox, OTHER_PLUGIN).exists() else [])]
        notes = self.sandbox.state / "notes.jsonl"
        return (self.stored_state(), fixtures.read_published(self.sandbox), notes.exists() and notes.read_bytes(),
                [fixtures.local_refs(self.sandbox, fixtures.user_repo_path(self.sandbox, name)) for name in repos],
                [fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, name), "for-each-ref") for name in repos])

    def files_in_state(self):
        return {str(path.relative_to(self.sandbox.state)) for path in self.sandbox.state.rglob("*") if path.is_file()}

    def assertExit(self, result, code):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def asked(self, result, count):
        """What was printed before the question, which names this many items."""
        question = re.search(QUESTION.format(count=count), joined(result.stdout))
        self.assertIsNotNone(question, f"no question about {count} items:\n{result.stdout}{result.stderr}")
        return joined(result.stdout)[:question.start()]

    def assertNotAsked(self, result):
        self.assertNotIn("[y/N]", result.stdout)

    def assertNoTraceOf(self, *items, logged, files):
        """Neither the state, the status nor what the log gained names these items. The log says how many went."""
        texts = {name: (self.sandbox.state / name).read_text(encoding="utf-8")
                 for name in ("state.json", "status.json")}
        texts["worker.log"] = self.worker_log()[logged:]
        for stored in items:
            words = [stored["token"], stored["summary"]]
            if stored["change"]:
                words += [stored["change"]["branch"].split("/")[1], stored["change"]["head"]]
            for name, text in texts.items():
                for word in words:
                    self.assertNotIn(word, text, f"{name} still names #{stored['id']}")
            self.assertNotRegex(texts["worker.log"], rf"#{stored['id']}\b")
        self.assertNotIn("MARKER", "".join(texts.values()))
        self.assertRegex(texts["worker.log"], rf"(?<!\d){len(items)} items?\b")
        listed = {each["id"] for each in json.loads(texts["status.json"])["items"]}
        self.assertFalse(listed & {stored["id"] for stored in items})
        self.assertLessEqual(self.files_in_state() - files, {"logs/worker.log", "worker.lock", "state.lock"})

    # One item

    def test_given_a_prepared_fix_when_cleared_then_it_and_its_ref_go_without_a_trace(self):
        # Given a fix beside other items, and a branch of the user's own with the same name.
        reply = {"at": moment(1), "via": "terminal", "text": "MARKERREPLY"}
        fix = self.item_with_ref(4, summary="MARKERSUMMARY words", source="docs/MARKERSOURCE.md", replies=[reply],
                                 last_fix={"at": moment(1), "result": "not prepared: MARKERFIX"},
                                 files=[f"{PLUGIN}:docs/MARKERFILE.md"])
        self.store(item(1), item(2, "dismissed"), fix, item(5))
        fixtures.git(self.sandbox, self.repo, "branch", fix["change"]["branch"], fix["change"]["head"])
        note = {"session": S1, "verdict": "note-only", "at": moment(1), "run_started": moment(1),
                "findings": [{"cause": "MARKERSUMMARY words"}]}
        (self.sandbox.state / "notes.jsonl").write_text(json.dumps(note) + "\n", encoding="utf-8")
        self.settle()
        state, published, notes, (refs,), origins = self.loop_data()
        logged, files = len(self.worker_log()), self.files_in_state()

        # When
        result = self.clear("4")

        # Then it said what goes, and asked.
        self.assertExit(result, 0)
        self.assertIn(f"#4 in {PLUGIN}", self.asked(result, 1))

        # And only the item and its ref are gone. The number isn't used again.
        del state["items"]["4"]
        left = "\n".join(line for line in refs.splitlines() if not line.startswith(f"{self.ref_of(fix)} "))
        self.assertNotEqual(left, refs)
        self.assertEqual(self.loop_data(), (state, published, notes, [left], origins))
        self.assertEqual(self.stored_state()["next_id"], 6)
        self.assertNoTraceOf(fix, logged=logged, files=files)
        self.assertNoItemComesBack(1, 2, 5)

    def test_given_items_without_a_prepared_fix_when_each_is_cleared_then_it_goes_with_any_ref_it_owns(self):
        # Given
        shipped = self.item_with_ref(3, "done")
        self.store(item(1), item(2, "dismissed"), shipped, item(4, "done", reason="gone"),
                   item(5, repo=GONE_APP), item(6, repo=None), item(7, kind="question", question=review_question()))
        self.settle()
        self.assertEqual(set(self.quarantined()), {self.ref_of(shipped)})
        left = self.numbers()
        for number, written in enumerate(("1", "#2", "3", "4", "5", "6", "7"), 1):
            with self.subTest(number=number):
                # When
                result = self.clear(written)

                # Then
                self.assertExit(result, 0)
                self.assertIn(f"#{number}", self.asked(result, 1))
                left.discard(number)
                self.assertEqual(self.numbers(), left)
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(self.stored_state()["next_id"], 8)

    def test_given_a_cleared_item_when_the_next_review_runs_then_its_problem_is_unknown_and_makes_new_items(self):
        # Given an item that a review made, whose note stays.
        self.review(S1, self.noted(finding("A cause to forget.", target=str(self.repo)),
                                   finding("Another cause.", target=str(self.repo))))
        self.assertExit(self.clear("1"), 0)

        # When
        note = self.noted(self.repeat(1), finding("A cause to forget.", target=str(self.repo)))
        given = self.issues_given_to(S2, note)

        # Then
        self.assertEqual(set(given.records), {2})
        self.assertNotIn("A cause to forget.", given.text)
        self.assertEqual({number: ([entry["id"] for entry in stored["sessions"]], stored["count"])
                          for number, stored in self.items().items()},
                         {"2": ([S1], 1), "3": ([S2], 1), "4": ([S2], 1)})

    def test_given_a_branch_that_a_newer_item_holds_when_the_older_item_is_cleared_then_the_ref_stays(self):
        # Given
        newer = self.item_with_ref(2, branch=BRANCH)
        self.store(item(1, "dismissed", change=dict(newer["change"])), newer)
        self.settle()

        # When
        result = self.clear("1")

        # Then
        self.assertExit(result, 0)
        self.assertEqual(self.quarantined(), {self.ref_of(newer): newer["change"]["head"]})
        self.assertNoItemComesBack(2)
        self.assertEqual(self.item(2)["state"], "waiting")

    # Refusals

    def test_given_an_answer_other_than_y_when_clearing_then_exit_is_1_and_nothing_changes(self):
        # Given
        self.store(item(1), self.item_with_ref(2))
        self.settle()
        before = self.loop_data()
        for argument, count in (("2", 1), ("--all", 2)):
            for typed in ("n\n", "\n"):
                with self.subTest(argument=argument, typed=typed):
                    # When
                    result = self.clear(argument, typed=typed)

                    # Then
                    self.assertExit(result, 1)
                    self.asked(result, count)
                    self.assertEqual(self.loop_data(), before)

    def test_given_no_terminal_or_an_agent_session_when_clearing_then_exit_is_2_and_nothing_changes(self):
        # Given
        self.store(item(1), self.item_with_ref(2))
        self.settle()
        before = self.loop_data()
        starts = {
            "agent session": lambda argument: self.clear(argument, CLAUDECODE="1"),
            "input on a pipe": lambda argument: run(self.command(argument), self.sandbox.env(), self.sandbox.root,
                                                    "y\n"),
            "output on a pipe": lambda argument: self.clear(argument, stdout_is_terminal=False),
        }
        for argument in ("1", "--all"):
            for label, start in starts.items():
                with self.subTest(argument=argument, refused=label):
                    # When
                    result = start(argument)

                    # Then
                    self.assertExit(result, 2)
                    self.assertIn("terminal", result.stderr)
                    self.assertNotAsked(result)
                    self.assertEqual(self.loop_data(), before)

    def test_given_a_run_in_progress_when_clearing_then_exit_is_3_and_nothing_changes(self):
        # Given
        self.store(item(1), self.item_with_ref(2))
        self.settle()
        before = self.loop_data()
        for what in ("review", "fix", "ship"):
            for argument in ("2", "--all"):
                with self.subTest(running=what, argument=argument), self.held_run_lock(what):
                    # When
                    result = self.clear(argument)

                    # Then
                    self.assertExit(result, 3)
                    self.assertIn("is running", result.stdout + result.stderr)
                    self.assertEqual(self.loop_data(), before)

    def test_given_no_item_or_no_usable_argument_when_clearing_then_exit_is_2_and_nothing_changes(self):
        # Given
        self.store(item(1), item(2))
        self.settle()
        before = self.loop_data()
        cases = {("99",): "no item 99", (): "clear", ("one",): "one", ("1.1",): "1.1", ("1", "2"): "2",
                 ("--all", "1"): "1", ("--everything",): "--everything"}
        for arguments, named in cases.items():
            with self.subTest(arguments=arguments):
                # When
                result = self.clear(*arguments)

                # Then
                self.assertExit(result, 2)
                self.assertIn(named, result.stderr)
                self.assertNotIn("unknown argument: clear", result.stderr)
                self.assertNotAsked(result)
                self.assertEqual(self.loop_data(), before)

    def assertCannotBeCleared(self, result, number):
        self.assertExit(result, 2)
        self.assertRegex(result.stdout + result.stderr, rf"(?m)^(improve: )?#{number} can't be cleared now: \S")
        self.assertNotAsked(result)

    def test_given_items_the_loop_still_follows_when_cleared_then_each_is_refused_with_its_reason(self):
        # Given #5 with a pull request, #6 that ships, #7 with only an entry and #8 with only an open pull request.
        items = [self.item_with_ref(5, reason="pull-request-open", pr=open_pull_request()),
                 self.item_with_ref(6, "shipping"), self.item_with_ref(7, "done"),
                 self.item_with_ref(8, pr=open_pull_request())]
        self.store(*items)
        for stored in (items[0], items[2]):
            fixtures.publish_branch(self.sandbox, self.repo, stored["change"]["branch"])
        self.settle()
        before, called = self.loop_data(), self.sandbox.gh_calls()
        for number in (5, 6, 7, 8):
            with self.subTest(number=number):
                # When
                result = self.clear(number)

                # Then
                self.assertCannotBeCleared(result, number)
                self.assertEqual((self.loop_data(), self.sandbox.gh_calls()), (before, called))

    def test_given_fixes_in_repos_out_of_reach_when_cleared_then_they_are_kept_and_never_listed_as_new(self):
        # Given #9 in a repo that was taken out of config.toml by hand, and #10 in a checkout that can't be read.
        self.add_other_plugin()
        self.store(self.item_with_ref(9, repo=OTHER_PLUGIN), self.item_with_ref(10))
        self.settle()
        before, config = self.stored_state(), self.state_file("config.toml")
        configured = config.read_text(encoding="utf-8")
        self.sandbox.write_config([self.repo], self.marketplace)
        away = self.repo.rename(self.repo.with_name("moved-away"))
        for number in (9, 10):
            with self.subTest(number=number):
                # When
                result = self.clear(number)

                # Then
                self.assertCannotBeCleared(result, number)
                self.assertEqual(self.stored_state(), before)

        # And when everything is cleared, nothing may go, and each is named as kept.
        result = self.clear("--all")

        # Then
        self.assertExit(result, 0)
        self.assertNotAsked(result)
        for number in (9, 10):
            self.assertRegex(result.stdout + result.stderr, rf"#{number}\b")
        self.assertEqual(self.stored_state(), before)

        # And when both repos can be read again, the refs still belong to these items.
        away.rename(self.repo)
        config.write_text(configured, encoding="utf-8")
        self.assertNoItemComesBack(9, 10)
        self.assertEqual([stored["state"] for stored in self.items().values()], ["waiting"] * 2)

    def test_given_a_ref_git_refuses_to_delete_when_clearing_then_its_item_stays_and_those_before_it_are_gone(self):
        # Given
        items = [self.item_with_ref(number) for number in (1, 2)]
        self.store(*items)
        self.settle()
        kept, lock = self.item(2), self.lock_ref(items[1])
        for argument in ("--all", "2"):
            with self.subTest(argument=argument):
                # When
                result = self.clear(argument)

                # Then
                self.assertExit(result, 1)
                self.assertIn(NOT_DELETED.format(number=2), joined(result.stdout + result.stderr))
                self.assertEqual(self.items(), {"2": kept})
                self.assertEqual(self.quarantined(), {self.ref_of(kept): kept["change"]["head"]})
                self.assertNoItemComesBack(2)

        # And when git can delete it
        lock.unlink()
        self.assertExit(self.clear("2"), 0)

        # Then
        self.assertEqual((self.items(), self.quarantined()), ({}, {}))

    def test_given_git_stops_listing_refs_after_the_question_when_clearing_then_no_item_and_ref_are_parted(self):
        """The listing that fails first is each one in turn that `clear` makes in one repo once the user is asked."""
        other = self.add_other_plugin()
        for argument, first in (("--all", 0), ("2", MOST_STEPS)):
            for good in range(MOST_STEPS):
                with self.subTest(argument=argument, listings_before=good):
                    # Given no ref that an earlier case left when it failed
                    for repo, refs in ((self.repo, self.quarantined()), (other, self.quarantined(OTHER_PLUGIN))):
                        for ref in refs:
                            fixtures.git(self.sandbox, repo, "update-ref", "-d", ref)
                    items = [self.item_with_ref(1, branch=loop_branch(PLUGIN, first + good)),
                             self.item_with_ref(2, repo=OTHER_PLUGIN, branch=loop_branch(OTHER_PLUGIN, first + good)),
                             item(3)]
                    self.store(*items)
                    self.settle()
                    before = self.items()
                    waiting = self.start_and_wait(argument)
                    count = self.sandbox.root / "listings"
                    count.unlink(missing_ok=True)
                    install_stub_git(self.sandbox.bin, self.sandbox.root, {
                        "words": ["for-each-ref"], "folder": str(other), "after": good, "count": str(count),
                        "fail": "fatal: this checkout can't be read"})

                    # When
                    result = waiting.answer("y\n")
                    has_failed = count.exists() and count.stat().st_size > good
                    install_stub_git(self.sandbox.bin, self.sandbox.root)

                    # Then
                    self.assertNotIn("Traceback", result.stdout + result.stderr)
                    left = self.items()
                    self.assertEqual("2" in left, bool(self.quarantined(OTHER_PLUGIN)))
                    self.assertEqual("1" in left, bool(self.quarantined()))
                    if "2" not in left:
                        self.assertExit(result, 0)
                    elif CHANGED_MEANWHILE in result.stderr:
                        self.assertEqual(good, 0, "only the check that follows the answer may find the items changed")
                        self.assertExit(result, 1)
                        self.assertEqual(left, before)
                    else:
                        self.assertExit(result, 1)
                        self.assertRegex(joined(result.stdout + result.stderr), r"#2 (wasn't cleared|can't be cleared)")
                    if CHANGED_MEANWHILE not in result.stderr:
                        self.assertEqual(set(left) - {"2"}, set() if argument == "--all" else {"1", "3"})
                    self.assertNoItemComesBack(*map(int, left))
                    for number in left:
                        self.assertExit(self.clear(number), 0)
                    self.assertEqual((self.quarantined(), self.quarantined(OTHER_PLUGIN)), ({}, {}))
                if not has_failed:
                    break
            self.assertFalse(has_failed, "clear never got to its end")

    def test_given_published_json_does_not_parse_when_clearing_then_nothing_is_cleared(self):
        # Given
        self.store(item(1), self.item_with_ref(2))
        self.settle()
        before, refs = self.stored_state(), self.quarantined()
        published = fixtures.published_file(self.sandbox)
        published.write_text("{not json", encoding="utf-8")
        for argument in ("1", "2", "--all"):
            with self.subTest(argument=argument):
                # When
                result = self.clear(argument)

                # Then
                self.assertExit(result, 1)
                self.assertIn(PUBLISHED_UNREADABLE, joined(result.stdout + result.stderr))
                self.assertEqual((self.stored_state(), self.quarantined()), (before, refs))

        # And when it stops parsing only once the question is asked
        published.unlink()
        waiting = self.start_and_wait("--all")
        published.write_text("{not json", encoding="utf-8")
        result = waiting.answer("y\n")

        # Then
        self.assertExit(result, 1)
        self.assertEqual((self.stored_state(), self.quarantined()), (before, refs))

    def test_given_an_item_that_changed_while_it_asked_when_y_is_typed_then_nothing_is_cleared(self):
        changes = {"its text": lambda: self.edit_item(1, summary="Something else."),
                   "a decision": lambda: self.dismiss(1)}
        for argument in ("1", "--all"):
            for label, change in changes.items():
                with self.subTest(argument=argument, changed=label):
                    # Given
                    self.store(item(1), item(2))
                    self.settle()
                    waiting = self.start_and_wait(argument)
                    change()
                    before = self.loop_data()

                    # When
                    result = waiting.answer("y\n")

                    # Then
                    self.assertExit(result, 1)
                    self.assertIn(CHANGED_MEANWHILE, joined(result.stdout + result.stderr))
                    self.assertEqual(self.loop_data(), before)

    def test_given_an_item_made_while_clearing_all_waits_when_y_is_typed_then_the_new_one_is_never_cleared(self):
        # Given
        self.store(item(1))
        self.settle()
        waiting = self.start_and_wait("--all")
        number = self.seed()

        # When
        result = waiting.answer("y\n")

        # Then the user was never asked about it, whether or not the first one went.
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertIn(number, self.numbers())

    def test_given_a_clearing_killed_at_any_step_when_listed_then_no_ref_was_left_without_its_item(self):
        for step in range(1, MOST_STEPS):
            # Given
            self.store(self.item_with_ref(1, branch=loop_branch(PLUGIN, step)))
            self.settle()

            # When
            result, steps = self.killed_before(step, self.clear, "1")

            # Then
            if self.quarantined():
                self.assertEqual(self.numbers(), {1}, f"the ref was left alone after {steps}")
            if result.returncode >= 0:
                break
            self.assertNoItemComesBack(*self.numbers())
            if self.items():
                self.assertExit(self.clear("1"), 0)
            self.assertEqual((self.items(), self.quarantined()), ({}, {}), f"killed after {steps}")

        # Then the ref went before the write of the state that lost the item.
        self.assertExit(result, 0)
        self.assertEqual((self.items(), self.quarantined()), ({}, {}))
        self.assertIn("update-ref", steps)
        self.assertIn("state.json", steps[steps.index("update-ref"):])

    # Every item

    def test_given_items_of_every_kind_when_all_are_cleared_then_only_the_one_with_a_pull_request_stays(self):
        # Given three open findings, two dismissed items, a done one, a fix in each of two repos, and an open pull
        # request.
        self.add_other_plugin()
        fixes = [self.item_with_ref(7), self.item_with_ref(8, repo=OTHER_PLUGIN)]
        published = self.item_with_ref(9, reason="pull-request-open", pr=open_pull_request())
        reply = {"at": moment(1), "via": "dismiss", "text": "MARKERREASON"}
        cleared = [item(1), item(2), item(3, repo=None), item(4, "dismissed", replies=[reply]), item(5, "dismissed"),
                   item(6, "done", reason="gone"), *fixes]
        self.store(*cleared, published, expired=[{"date": day(1), "count": 4}])
        fixtures.publish_branch(self.sandbox, self.repo, published["change"]["branch"])
        self.settle()
        kept, entries = self.item(9), fixtures.read_published(self.sandbox)
        self.assertEqual(len(entries), 1)
        logged, files = len(self.worker_log()), self.files_in_state()

        # When
        result = self.clear("--all")

        # Then it said what goes, by kind and with each prepared fix apart, and what stays.
        self.assertExit(result, 0)
        named = self.asked(result, 8)
        for count, kind in ((3, "(open|findings?)"), (2, "dismissed"), (1, "done"), (2, "(prepared|fix(es)?)")):
            self.assertRegex(named, rf"\b{count} ([a-z]+ )?{kind}\b|\b{kind}( [a-z]+)?: {count}\b")
        self.assertIn(f"#7 in {PLUGIN}", named)
        self.assertIn(f"#8 in {OTHER_PLUGIN}", named)
        self.assertRegex(result.stdout + result.stderr, r"#9\b")

        # And only the item with the pull request is left, with its ref, entry and branch.
        self.assertEqual(self.items(), {"9": kept})
        self.assertEqual((self.quarantined(), self.quarantined(OTHER_PLUGIN)),
                         ({self.ref_of(kept): kept["change"]["head"]}, {}))
        self.assertEqual(fixtures.read_published(self.sandbox), entries)
        self.assertEqual(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{kept['change']['branch']}"),
                         kept["change"]["head"])
        self.assertEqual(self.stored_state()["next_id"], 10)
        self.assertNoTraceOf(*cleared, logged=logged, files=files)

        # And no count of expired findings is left.
        self.assertEqual(self.stored_state()["expired"], [])
        self.assertEqual(self.status()["expired"], 0)
        self.assertNotIn("expired", self.improve().stdout)
        self.assertNoItemComesBack(9)

    def test_given_no_items_when_all_are_cleared_then_it_says_so_and_exits_0(self):
        # Given
        self.settle()

        # When
        result = self.clear("--all")

        # Then
        self.assertExit(result, 0)
        self.assertRegex(result.stdout, r"(?i)\b(nothing|no items)\b")
        self.assertNotAsked(result)

    def store_expired(self, *items):
        """Store these items and a count of 4 expired findings, which a listing shows."""
        self.store(*items, expired=[{"date": day(1), "count": 4}])
        self.settle()
        self.assertExpiredCount(4)

    def assertExpiredCount(self, count):
        """state.json, status.json as it is on disk, and the next listing agree on the count."""
        status = json.loads((self.sandbox.state / "status.json").read_text(encoding="utf-8"))
        self.assertEqual((sum(entry["count"] for entry in self.stored_state()["expired"]), status["expired"]),
                         (count, count))
        self.assertEqual(f"{count} findings expired" in self.improve().stdout, count > 0)

    def test_given_only_a_count_of_expired_findings_when_all_are_cleared_then_it_goes_without_a_question(self):
        for label in ("no item", "only an item that stays"):
            with self.subTest(label):
                # Given
                items = [] if label == "no item" else [self.item_with_ref(1, "shipping")]
                self.store_expired(*items)
                before = self.items()

                # When
                result = self.clear("--all", typed="")

                # Then
                self.assertExit(result, 0)
                self.assertNotAsked(result)
                self.assertRegex(result.stdout, r"(?i)\bexpired\b")
                self.assertEqual(self.items(), before)
                self.assertExpiredCount(0)
                self.assertNotIn("expired", self.improve().stdout)

                # And when nothing at all is left to clear
                result = self.clear("--all", typed="")

                # Then
                self.assertExit(result, 0)
                self.assertRegex(result.stdout, r"(?i)\bnothing\b")
                self.assertNotIn("expired", result.stdout)

    def test_given_only_a_count_of_expired_findings_when_clearing_is_refused_then_the_count_stays(self):
        # Given
        self.store_expired()
        command = self.command("--all")
        cases = {
            "agent session": (2, lambda: self.clear("--all", CLAUDECODE="1")),
            "input on a pipe": (2, lambda: run(command, self.sandbox.env(), self.sandbox.root, "y\n")),
            "output on a pipe": (2, lambda: self.clear("--all", stdout_is_terminal=False)),
            "a run in progress": (3, self.clear_during_a_review),
        }
        for label, (code, start) in cases.items():
            with self.subTest(refused=label):
                # When
                result = start()

                # Then
                self.assertExit(result, code)
                self.assertExpiredCount(4)

    def clear_during_a_review(self):
        with self.held_run_lock():
            return self.clear("--all")

    def test_given_git_refuses_every_item_when_all_are_cleared_then_the_count_goes_and_exit_is_1(self):
        # Given
        fix = self.item_with_ref(1)
        self.store_expired(fix)
        self.lock_ref(fix)

        # When
        result = self.clear("--all")

        # Then
        self.assertExit(result, 1)
        self.asked(result, 1)
        self.assertIn(NOT_DELETED.format(number=1), joined(result.stdout + result.stderr))
        self.assertEqual((self.numbers(), set(self.quarantined())), ({1}, {self.ref_of(fix)}))
        self.assertExpiredCount(0)

    def test_given_the_help_when_printed_then_it_tells_dismissing_from_clearing(self):
        # When
        result = self.improve("--help")

        # Then
        self.assertSucceeded(result)
        for line in HELP_LINES:
            with self.subTest(line=line):
                self.assertRegex(joined(result.stdout), line)
        self.assertNotIn("<id>.<n>", result.stdout)


if __name__ == "__main__":
    unittest.main()
