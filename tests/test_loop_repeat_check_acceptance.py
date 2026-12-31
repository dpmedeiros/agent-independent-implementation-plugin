"""Acceptance tests for the repeat check, part 1 of Release 4.5: a shipped fix is dated, reviews see it, and a problem
that comes back gets an item that says which fix it repeats.

They run loop/improve.py as a subprocess with the claude stub, so they say what the loop does with a note and what it
puts in the issues file, not what the prompt says. The requirements are the rules W1 to W8 and the rows R4.5-A1 to A7,
A14 and A15 in docs/design/improvement-loop-release-4-5.md.

Times are counted back from now, since nothing here sets the clock: a fix "20 days ago" and a session whose first line
is "5 days ago" began after it.
"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from session_fixtures import transcript_time  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, PLUGIN, item_document, record_install_time, session_entry, session_id, transcript_path, write_state,
)
import test_loop_any_remote_acceptance as remote_tests  # noqa: E402
import test_loop_apply_acceptance as apply_tests  # noqa: E402
import test_loop_items_acceptance as item_tests  # noqa: E402
import test_loop_review_acceptance as review_tests  # noqa: E402

S1, S2 = (session_id(f"repeat-{number}") for number in (1, 2))
MISSING = object()


def this_second():
    return datetime.now(timezone.utc).replace(microsecond=0)


# One moment for the whole run, so that a stored time and the same `ago` computed later are equal.
NOW = this_second()


def ago(days, **more):
    return NOW - timedelta(days=days, **more)


def stamp(moment):
    return moment.isoformat()


def parsed(text):
    return datetime.fromisoformat(text)


def shipped(number, at, reason="shipped", **fields):
    """A `done` item whose fix reached its place at this time (W1)."""
    return item_document(number, "done", **{"reason": reason, "shipped_at": stamp(at), **fields})


def repeat_of(number, original, fixed, state="open", **fields):
    """An item that repeats another's fix, which is dated `fixed` (W4)."""
    return item_document(number, state, **{"repeat_of": original, "fixed_at": stamp(fixed), **fields})


def gone(number, original, fixed, **fields):
    return repeat_of(number, original, fixed, "done", reason="gone", **fields)


class SessionLines:
    """Transcripts whose lines have chosen times, and reviews of them. For a `ReviewTestCase`."""

    def work(self, session, *times):
        """Give the session one turn, a `user` and an `assistant` line, at each of these times."""
        record_install_time(self.sandbox)
        path = transcript_path(self.sandbox, session)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as transcript:
            for at in times:
                for kind, content in (("user", "Fix the bug"), ("assistant", [{"type": "text", "text": "Done."}])):
                    transcript.write(json.dumps({
                        "type": kind, "message": {"role": kind, "content": content}, "timestamp": transcript_time(at),
                        "cwd": str(self.repo), "sessionId": session}) + "\n")

    def reviewed(self, session, *findings, commits=()):
        """Run `improve review <session>`, whose agent leaves these findings. Return the items it made."""
        before = set(self.items()) if (self.sandbox.state / "state.json").exists() else set()
        note = self.noted(*findings) if findings else {"verdict": "clean"}
        result = self.review_command(session, **self.review_environment(session, note, commits))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        notes = (self.sandbox.state / "notes.jsonl").read_text(encoding="utf-8")
        self.assertNotIn('"unapplied"', notes, self.worker_log())
        return [self.items()[number] for number in sorted(set(self.items()) - before, key=int)]

    def came(self, session, began, *findings, commits=()):
        """Review a session whose first line is at `began`."""
        self.work(session, began)
        return self.reviewed(session, *findings, commits=commits)

    def keep_only(self, *items):
        write_state(self.sandbox, *items)

    def assertJoined(self, made, number, session):
        """The finding made no item and the session is now on this one."""
        self.assertEqual(made, [], "a new item was made")
        self.assertIn(session, [entry["id"] for entry in self.item(number)["sessions"]], f"#{number} wasn't joined")

    def assertNotOn(self, session, *numbers):
        for number in numbers:
            self.assertNotIn(session, [entry["id"] for entry in self.item(number)["sessions"]], f"#{number}")

    def assertReturn(self, item, original, fixed, session, after_fix=None):
        """A new open item that repeats `original`, whose fix is dated `fixed`."""
        self.assertEqual(
            {name: item.get(name) for name in ("state", "repo", "change", "repeat_of", "after_fix", "count")},
            {"state": "open", "repo": PLUGIN, "change": None, "repeat_of": original, "after_fix": after_fix,
             "count": 1})
        self.assertEqual(parsed(item["fixed_at"]), fixed)
        self.assertEqual([entry["id"] for entry in item["sessions"]], [session])
        self.assertIsNone(item.get("shipped_at"))

    def assertStillShipped(self, number, at, reason="shipped"):
        item = self.item(number)
        self.assertEqual((item["state"], item["reason"]), ("done", reason))
        self.assertEqual(parsed(item["shipped_at"]), at)


class RepeatTestCase(SessionLines, item_tests.ReviewTestCase):
    """The configured plugin repo, with items stored as a case needs them."""


# W1: fixes are dated (R4.5-A1)


class DatedAssertions:
    def assertDatedSince(self, number, before):
        value = self.item(number).get("shipped_at")
        self.assertIsNotNone(value, f"#{number} has no shipped_at: {self.item(number)}")
        self.assertTrue(before <= parsed(value) <= datetime.now(timezone.utc), value)

    def assertUndated(self, number):
        self.assertIsNone(self.item(number).get("shipped_at"))


class ShippedDateTests(DatedAssertions, RepeatTestCase):
    def test_given_a_fix_merged_and_pinned_when_shipped_then_its_date_is_set_and_a_later_join_keeps_it(self):
        # Given
        self.prepared_branch()
        self.status()
        before = this_second()

        # When
        self.assertSucceeded(self.improve("ship"))

        # Then
        self.assertState(1, "done", "shipped")
        self.assertDatedSince(1, before)

        # And a session that began before the merge joins it without changing the date.
        self.edit_item(1, shipped_at=stamp(ago(3)))
        kept = self.item(1)["shipped_at"]
        self.assertJoined(self.came(S1, ago(5), self.repeat(1)), 1, S1)
        self.assertEqual((self.item(1)["shipped_at"], self.item(1)["state"]), (kept, "done"))

    def test_given_a_ref_deleted_by_hand_when_loaded_then_the_gone_item_has_no_date(self):
        # Given
        self.prepared_branch()
        self.status()
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)

        # When
        self.status()

        # Then
        self.assertState(1, "done", "gone")
        self.assertUndated(1)


class PushedDateTests(DatedAssertions, remote_tests.AnyRemoteTestCase):
    def test_given_another_host_when_the_fix_is_pushed_then_its_date_is_set(self):
        # Given
        self.prepared_branch()
        self.status()
        before = this_second()

        # When
        self.assertPushed(self.improve("ship"))

        # Then
        self.assertState(1, "done", "pushed")
        self.assertDatedSince(1, before)


class AppliedDateTests(DatedAssertions, apply_tests.ApplyTestCase):
    def test_given_a_folder_fix_when_applied_again_and_undone_then_the_date_is_set_kept_and_removed(self):
        # Given
        self.ready(apply_tests.SMALL)
        before = this_second()

        # When
        self.assertExit(self.apply(), 0)

        # Then
        self.assertState(1, "done", "applied")
        self.assertDatedSince(1, before)

        # And a second apply keeps it.
        self.edit_item(1, shipped_at=stamp(ago(3)))
        kept = self.item(1)["shipped_at"]
        self.assertExit(self.apply(), 0)
        self.assertEqual(self.item(1)["shipped_at"], kept)

        # And an undo removes it.
        self.assertExit(self.undo(), 0)
        self.assertState(1, "waiting", "ready-to-apply")
        self.assertUndated(1)

    def test_given_a_folder_fix_written_by_hand_when_loaded_then_its_date_is_set(self):
        # Given
        self.ready({"notes.md": "Written by hand.\n"})
        (self.repo / "notes.md").write_text("Written by hand.\n", encoding="utf-8")
        before = this_second()

        # When
        self.status()

        # Then
        self.assertState(1, "done", "applied")
        self.assertDatedSince(1, before)


# W2: the issues file (R4.5-A2)


class IssuesFileTests(RepeatTestCase):
    def test_given_items_of_every_kind_when_reviewed_then_the_issues_file_lists_the_shipped_ones_between(self):
        # Given more shipped items than any earlier cap, two of them with one date, and items that stay out.
        merge = "a" * 40
        tie = ago(8)
        many = [shipped(number, ago(30, minutes=number)) for number in range(100, 160)]
        self.keep_only(
            shipped(1, ago(9), delivery={"merge_commit": merge, "pinned": True, "upgraded": None}),
            item_document(2, "dismissed"),
            shipped(3, tie, "pushed"),
            shipped(4, tie, "applied"),
            shipped(5, ago(2)),
            item_document(6, "done", reason="gone"),
            item_document(7, "done", reason="shipped"),
            repeat_of(8, 1, ago(9), updated=stamp(ago(1))),
            item_document(9, "open", updated=stamp(ago(0, minutes=5))),
            shipped(10, ago(1), repo="not-configured"),
            repeat_of(11, 3, tie, "dismissed"),
            *many,
        )

        # When
        issues = self.issues_given_to(S1)

        # Then
        lines = [line.split("\t") for line in issues.text.splitlines()[1:]]
        numbers = [int(line[0].removeprefix("#")) for line in lines]
        self.assertEqual(numbers[:2], [9, 8])
        self.assertEqual(numbers[2:-2], [5, 4, 3, 1, *range(100, 160)])
        self.assertEqual(sorted(numbers[-2:]), [2, 11])
        states = dict(zip(numbers, (line[1] for line in lines)))
        self.assertEqual({states[number] for number in (9, 8)}, {"listed"})
        self.assertEqual({states[number] for number in (5, 4, 3, 1, 159)}, {"shipped"})
        self.assertEqual({states[number] for number in (2, 11)}, {"dismissed"})
        self.assertEqual(set(issues.records), set(numbers))

        # And a repeat's record names what it repeats and that fix's date.
        for number, original, fixed in ((8, 1, ago(9)), (11, 3, tie)):
            record = issues.records[number]
            self.assertRegex(record, rf"(?m)^repeat_of: #?{original}$")
            found = re.search(r"(?m)^fixed_at: (.+)$", record)
            self.assertIsNotNone(found, record)
            self.assertEqual(parsed(found[1]).date(), fixed.date())

        # And a shipped item's record says when and how, and what merged it.
        for number, reason in ((1, "merged|shipped"), (3, "pushed"), (4, "applied")):
            record = issues.records[number]
            self.assertRegex(record, r"(?m)^shipped_at: \S+")
            self.assertRegex(record, rf"(?m)^reason: .*({reason})")
        self.assertRegex(issues.records[1], rf"(?m)^merge_commit: {merge}$")
        self.assertNotIn("merge_commit:", issues.records[3])


# W3 and W4: where a finding goes (R4.5-A3)


class PlacementTests(RepeatTestCase):
    def test_given_each_kind_of_place_when_a_review_names_it_then_the_finding_joins_it_or_makes_a_return(self):
        # Given
        fixed = ago(20)
        self.keep_only(
            shipped(1, fixed), repeat_of(2, 1, fixed),
            shipped(3, fixed), repeat_of(4, 3, fixed, "dismissed"),
            shipped(5, ago(2)),
            shipped(7, fixed), gone(8, 7, fixed),
            shipped(9, fixed),
        )

        # When
        made = self.came(S1, ago(5), self.repeat(1), self.repeat(3), self.repeat(5), self.repeat(7), self.repeat(9))

        # Then an open repeat and a dismissed one are joined, and so is a fix the session began before.
        for number in (2, 4, 5):
            self.assertIn(S1, [entry["id"] for entry in self.item(number)["sessions"]], f"#{number}")
        self.assertEqual(self.item(4)["state"], "dismissed")
        self.assertStillShipped(5, ago(2))
        self.assertNotOn(S1, 1, 3, 7, 9)
        # And a `gone` repeat and a shipped item the session began after each get a return.
        self.assertEqual(len(made), 2, made)
        self.assertReturn(made[0], 7, fixed, S1)
        self.assertReturn(made[1], 9, fixed, S1)
        self.assertStillShipped(9, fixed)
        self.assertState(8, "done", "gone")

    def test_given_each_value_of_after_fix_when_a_return_is_made_then_only_true_is_kept(self):
        for values in ((MISSING, True, None, "false", 0), ("true", 1, [], {}, "no")):
            with self.subTest(values=values):
                # Given
                self.setUp()
                fixed = ago(20)
                self.keep_only(*(shipped(number, fixed) for number in range(1, 6)))
                findings = [self.repeat(number, **({} if value is MISSING else {"after_fix": value}))
                            for number, value in enumerate(values, 1)]

                # When
                made = self.came(S1, ago(5), *findings)

                # Then
                self.assertEqual(len(made), 5, made)
                for number, (item, value) in enumerate(zip(made, values), 1):
                    self.assertReturn(item, number, fixed, S1, after_fix=True if value is True else None)
                    self.assertStillShipped(number, fixed)

    def test_given_a_done_item_with_no_date_when_named_then_the_new_item_repeats_nothing(self):
        # Given an item an earlier version shipped.
        self.keep_only(item_document(1, "done", reason="shipped"))

        # When
        made = self.came(S1, ago(5), self.repeat(1, after_fix=True))

        # Then
        self.assertEqual(len(made), 1)
        self.assertEqual((made[0].get("repeat_of"), made[0].get("fixed_at")), (None, None))
        self.assertNotOn(S1, 1)

    def test_given_no_target_or_another_repos_when_a_shipped_item_is_named_then_only_the_first_is_linked(self):
        # Given
        other = self.add_other_plugin()
        fixed = ago(20)
        self.keep_only(shipped(1, fixed), shipped(2, fixed))

        # When
        made = self.came(S1, ago(5), self.repeat(1, target=None), self.repeat(2, target=str(other)))

        # Then
        self.assertEqual(len(made), 2, made)
        self.assertReturn(made[0], 1, fixed, S1)
        self.assertEqual((made[1]["repo"], made[1].get("repeat_of"), made[1].get("fixed_at")),
                         (item_tests.OTHER_PLUGIN, None, None))
        self.assertNotOn(S1, 2)

    def test_given_values_in_a_note_that_only_the_loop_sets_when_applied_then_none_is_taken(self):
        # Given
        fixed = ago(20)
        self.keep_only(shipped(1, fixed), shipped(2, fixed), repeat_of(3, 2, fixed))
        claimed = {"shipped_at": stamp(ago(0)), "repeat_of": 1, "fixed_at": stamp(ago(0)), "state": "open",
                   "after_fix": True}

        # When
        made = self.came(S1, ago(5), self.repeat(2, **claimed),
                         item_tests.finding("Something new.", target=str(self.repo), **claimed))

        # Then the named chain's repeat keeps its own link and date, and the new item has none.
        self.assertEqual(len(made), 1, made)
        self.assertEqual([made[0].get(name) for name in ("repeat_of", "fixed_at", "shipped_at")], [None, None, None])
        self.assertIn(S1, [entry["id"] for entry in self.item(3)["sessions"]])
        self.assertEqual((self.item(3)["repeat_of"], self.item(3)["fixed_at"]), (2, stamp(fixed)))
        self.assertStillShipped(2, fixed)
        # And a return prepares no fix: the review was the only run.
        self.assertEqual([run["session"] for run in self.sandbox.claude_runs()], [S1])


# W4: when the session began (R4.5-A4)


class BeganTests(RepeatTestCase):
    def test_given_a_session_resumed_after_the_fix_when_reviewed_again_then_it_counts_as_after(self):
        # Given a session reviewed once, whose work was before the fix.
        self.keep_only(shipped(1, ago(5)))
        self.assertJoined(self.came(S1, ago(10), self.repeat(1)), 1, S1)

        # When it goes on after the fix and is reviewed again.
        self.work(S1, ago(1))
        made = self.reviewed(S1, self.repeat(1, after_fix=True))

        # Then
        self.assertEqual(len(made), 1, made)
        self.assertReturn(made[0], 1, ago(5), S1, after_fix=True)

    def test_given_a_session_never_reviewed_with_work_on_both_sides_when_reviewed_then_its_first_line_counts(self):
        # Given
        self.keep_only(shipped(1, ago(5)))
        self.work(S1, ago(10), ago(1))

        # When
        made = self.reviewed(S1, self.repeat(1))

        # Then
        self.assertJoined(made, 1, S1)

    def test_given_only_a_bookkeeping_line_before_the_fix_when_reviewed_then_the_session_began_after_it(self):
        # Given
        self.keep_only(shipped(1, ago(5)))
        path = transcript_path(self.sandbox, S1)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"type": "system", "content": "Started.", "timestamp": transcript_time(ago(10)),
                                    "cwd": str(self.repo), "sessionId": S1}) + "\n", encoding="utf-8")

        # When
        made = self.came(S1, ago(1), self.repeat(1))

        # Then
        self.assertEqual(len(made), 1, made)
        self.assertReturn(made[0], 1, ago(5), S1)


class FollowUpTests(review_tests.ManualReviewTestCase):
    def items(self):
        return json.loads((self.sandbox.state / "state.json").read_text(encoding="utf-8"))["items"]

    def test_given_a_follow_up_with_no_new_work_line_when_it_names_a_repeat_then_it_joins_the_chains_first_item(self):
        for named in (1, 2):
            with self.subTest(named=named):
                # Given a follow-up, and a chain whose fix is dated after the session's work.
                self.new_world()
                transcript = self.follow_up_due()
                fixed = ago(1)
                write_state(self.sandbox, shipped(1, fixed, repo="api"), repeat_of(2, 1, fixed, repo="api"))
                self.agent_writes(transcript, self.noted(self.finding(same_as=named)))

                # When
                result = self.review(transcript.short_id)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(sorted(self.items()), ["1", "2"])
                sessions = {key: [entry["id"] for entry in item["sessions"]] for key, item in self.items().items()}
                self.assertIn(transcript.session_id, sessions["1"])
                self.assertNotIn(transcript.session_id, sessions["2"])


# W4: the chain (R4.5-A5)

FIRST, SECOND = 20, 10  # Days since the first and the second fix of a chain.
BEFORE_BOTH, BETWEEN, AFTER_BOTH = 30, 15, 5


class ChainTestCase(RepeatTestCase):
    def assertPlaced(self, items, days, named, joins=None, repeats=None, **fields):
        """Store these items afresh and review a session that began this many days ago and names one: it joins `joins`
        and no other, or makes one item that repeats `repeats`, whose fix is that item's."""
        self.setUp()
        self.keep_only(*items)
        stored = self.items()
        made = self.came(S1, ago(days), self.repeat(named, **fields))
        if joins is not None:
            self.assertJoined(made, joins, S1)
        else:
            self.assertEqual(len(made), 1, made)
            fixed = parsed(stored[str(repeats)]["shipped_at"])
            self.assertReturn(made[0], repeats, fixed, S1, after_fix=fields.get("after_fix"))
        self.assertNotOn(S1, *(int(number) for number in stored if int(number) != joins))
        for number, item in stored.items():
            self.assertEqual(self.item(number)["state"], item["state"])


class NamedItemTests(ChainTestCase):
    def chain(self, state="open"):
        fixed = ago(FIRST)
        return [shipped(7, fixed), gone(9, 7, fixed), repeat_of(12, 7, fixed, state)]

    def test_given_any_item_of_a_chain_when_named_then_the_result_is_the_same(self):
        for named in (7, 9, 12):
            with self.subTest("after the fix", named=named):
                self.assertPlaced(self.chain(), AFTER_BOTH, named, joins=12)
            with self.subTest("before the fix", named=named):
                self.assertPlaced(self.chain(), BEFORE_BOTH, named, joins=7)

    def test_given_a_dismissed_repeat_when_a_later_session_names_the_original_then_it_is_joined(self):
        self.assertPlaced(self.chain("dismissed"), AFTER_BOTH, 7, joins=12)

    def test_given_only_gone_repeats_when_named_then_a_new_item_repeats_the_original(self):
        fixed = ago(FIRST)
        for items in ([shipped(7, fixed), gone(12, 7, fixed)],
                      [shipped(7, fixed), gone(12, 7, fixed), gone(13, 7, fixed)]):
            with self.subTest(items=len(items)):
                self.assertPlaced(items, AFTER_BOTH, 12, repeats=7)


class LaterFixTests(ChainTestCase):
    def chain(self, last="open"):
        fields = {"reason": "gone"} if last == "done" else {}
        return [shipped(7, ago(FIRST)), shipped(12, ago(SECOND), repeat_of=7, fixed_at=stamp(ago(FIRST))),
                repeat_of(15, 12, ago(SECOND), last, **fields)]

    def test_given_two_fixes_when_the_session_began_between_them_then_it_joins_the_second(self):
        for named in (7, 15):
            with self.subTest(named=named):
                self.assertPlaced(self.chain(), BETWEEN, named, joins=12)

    def test_given_two_fixes_when_the_session_began_after_both_then_it_joins_the_open_repeat(self):
        for named in (7, 12):
            with self.subTest(named=named):
                self.assertPlaced(self.chain(), AFTER_BOTH, named, joins=15)

    def test_given_the_last_repeat_is_gone_when_a_later_session_comes_then_a_new_item_repeats_the_second_fix(self):
        self.assertPlaced(self.chain("done"), AFTER_BOTH, 7, repeats=12)


class OlderCopyTests(ChainTestCase):
    """`after_fix` false steps back one link."""

    def test_given_the_session_ran_an_older_copy_when_placed_then_it_steps_back_one_link(self):
        first, second = ago(FIRST), ago(SECOND)
        original = shipped(7, first)
        open_repeat = repeat_of(12, 7, first)
        fixed_repeat = shipped(12, second, repeat_of=7, fixed_at=stamp(first))
        cases = (
            ("an open repeat, the original named", [original, open_repeat], 7, 7),
            ("an open repeat named itself", [original, open_repeat], 12, 7),
            ("a new item", [original], 7, 7),
            ("a new item after two fixes", [original, fixed_repeat], 7, 12),
            ("an open repeat of the second fix", [original, fixed_repeat, repeat_of(15, 12, second)], 15, 12),
        )
        for name, items, named, joined in cases:
            with self.subTest(name):
                self.assertPlaced(items, AFTER_BOTH, named, joins=joined, after_fix=False)


class TieTests(ChainTestCase):
    def test_given_a_session_that_began_at_the_fixs_own_time_when_named_then_neither_counts_it_as_after(self):
        fixed = ago(FIRST)
        for items in ([shipped(7, fixed)], [shipped(7, fixed), repeat_of(12, 7, fixed)]):
            with self.subTest(items=len(items)):
                self.setUp()
                self.keep_only(*items)
                self.assertJoined(self.came(S1, fixed, self.repeat(7)), 7, S1)

    def test_given_a_session_that_began_a_second_after_the_fix_when_named_then_a_return_is_made(self):
        fixed = ago(FIRST)
        self.keep_only(shipped(7, fixed))

        made = self.came(S1, fixed + timedelta(seconds=1), self.repeat(7))

        self.assertEqual(len(made), 1, made)
        self.assertReturn(made[0], 7, fixed, S1)

    def test_given_two_repeats_of_one_date_when_named_then_the_higher_id_is_joined(self):
        fixed = ago(FIRST)
        self.assertPlaced([shipped(7, fixed), repeat_of(12, 7, fixed), repeat_of(13, 7, fixed)], AFTER_BOTH, 12,
                          joins=13)

    def test_given_a_link_to_a_higher_id_when_named_then_it_is_not_followed(self):
        items = [shipped(7, ago(FIRST), repeat_of=12), item_document(12, "open")]
        self.assertPlaced(items, AFTER_BOTH, 7, repeats=7)


class ManyFindingsTests(RepeatTestCase):
    def test_given_two_findings_of_one_return_when_applied_then_one_item_is_made_and_the_second_joins_it(self):
        # Given
        fixed = ago(FIRST)
        self.keep_only(shipped(7, fixed))

        # When
        made = self.came(S1, ago(5), self.repeat(7, files=["widget-plugin:docs/guide.md"]),
                         self.repeat(7, files=["widget-plugin:README.md"]))

        # Then
        self.assertEqual(len(made), 1, made)
        self.assertReturn(made[0], 7, fixed, S1)
        self.assertEqual(set(made[0]["files"]), {"widget-plugin:docs/guide.md", "widget-plugin:README.md"})

    def test_given_a_session_with_five_items_of_its_own_when_it_shows_a_return_then_no_item_is_made(self):
        # Given
        own = [item_document(number, sessions=[session_entry(S1)]) for number in range(1, 6)]
        self.keep_only(*own, shipped(7, ago(FIRST)))

        # When
        made = self.came(S1, ago(5), self.repeat(7))

        # Then the note keeps the finding, and the log says so.
        self.assertEqual(made, [])
        self.assertNotOn(S1, 7)
        self.assertRegex(self.worker_log(), r"made no item")
        note = json.loads((self.sandbox.state / "notes.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual([each["same_as"] for each in note["findings"]], [7])


# K37 with W4: branches (R4.5-A6)


class BranchTests(RepeatTestCase):
    def named_with_a_branch(self, began, named, items):
        """Review a session that names an item and a branch its agent made. No review keeps a branch."""
        self.setUp()
        self.keep_only(*items)
        made = self.came(S1, ago(began), self.repeat(named, branch=BRANCH), commits=[item_tests.commit(BRANCH)])
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertNotKept((BRANCH, PLUGIN, self.committed(BRANCH)))
        self.assertEqual({each["change"] is None for each in self.items().values()}, {True})
        return made

    def chain(self):
        return [shipped(7, ago(FIRST)), repeat_of(12, 7, ago(FIRST))]

    def test_given_a_session_from_before_the_fix_when_it_names_the_repeat_then_it_joins_the_original(self):
        made = self.named_with_a_branch(BEFORE_BOTH, 12, self.chain())

        self.assertJoined(made, 7, S1)
        self.assertNotOn(S1, 12)
        self.assertEqual(self.item(12)["count"], 1)

    def test_given_a_session_from_after_the_fix_when_it_names_either_then_it_joins_the_repeat(self):
        for named in (7, 12):
            with self.subTest(named=named):
                made = self.named_with_a_branch(AFTER_BOTH, named, self.chain())

                self.assertJoined(made, 12, S1)
                self.assertNotOn(S1, 7)

    def test_given_a_return_that_names_a_branch_when_its_item_is_made_then_it_keeps_none(self):
        fixed = ago(FIRST)

        made = self.named_with_a_branch(AFTER_BOTH, 7, [shipped(7, fixed)])

        self.assertEqual(len(made), 1, made)
        self.assertReturn(made[0], 7, fixed, S1)


# What the user sees (R4.5-A7)


class ShownTests(RepeatTestCase):
    DAY = (datetime.now(timezone.utc) - timedelta(days=20)).replace(hour=12, minute=0, second=0, microsecond=0)
    RAN = "the session ran with the fix"
    UNKNOWN = "it isn't known whether the session ran with the fix"

    def lines(self, *arguments):
        result = self.improve(*arguments, TZ="UTC")
        self.assertSucceeded(result)
        return result.stdout.splitlines()

    def returned(self, original, after_fix):
        """Store #12, which repeats #7, check its listing line and return the `repeats:` line of `show`."""
        self.setUp()
        self.keep_only(*([original] if original else []), repeat_of(12, 7, self.DAY, after_fix=after_fix))
        rows = [line for line in self.lines() if line.startswith("#12 ")]
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("; repeats #7", rows[0])
        shown = self.lines("show", "12")
        found = [line for line in shown if line.startswith("repeats:")]
        self.assertEqual(len(found), 1, shown)
        return found[0]

    def test_given_a_return_when_listed_and_shown_then_it_names_the_fix_and_whether_the_session_ran_it(self):
        day = self.DAY.date().isoformat()
        for reason in ("shipped", "pushed", "applied"):
            for after_fix, said in ((True, self.RAN), (None, self.UNKNOWN)):
                with self.subTest(reason=reason, after_fix=after_fix):
                    # When
                    line = self.returned(shipped(7, self.DAY, reason), after_fix)

                    # Then
                    expected = f"repeats: #7, {reason} {day}; {said}"
                    if reason == "pushed":
                        self.assertTrue(line.startswith(expected), line)
                        self.assertIn("check that it was merged", line)
                    else:
                        self.assertEqual(line, expected)
                    self.assertIn("came back: #12", self.lines("show", "7"))

    def test_given_the_original_was_dated_again_later_when_shown_then_the_repeats_own_date_is_given(self):
        later = self.DAY + timedelta(days=5)
        for reason in ("shipped", "pushed", "applied"):
            with self.subTest(reason=reason):
                line = self.returned(shipped(7, later, reason), True)

                self.assertTrue(line.startswith(f"repeats: #7, {reason} {self.DAY.date().isoformat()}; "), line)

    def test_given_the_original_is_deleted_when_shown_then_it_says_it_is_no_longer_kept(self):
        self.assertEqual(self.returned(None, True), "repeats: #7, no longer kept")

    def test_given_items_that_repeat_nothing_when_listed_and_shown_then_no_link_is_printed(self):
        self.keep_only(item_document(3), shipped(4, self.DAY))

        printed = self.lines() + self.lines("show", "3") + self.lines("show", "4")

        self.assertNotRegex("\n".join(printed), r"repeats|came back")


# After an undo or a dismissal (R4.5-A14)


class AppliedRepeatTests(SessionLines, apply_tests.ApplyTestCase):
    FIRST_APPLY = 10

    def applied_with_a_repeat(self):
        """Apply fix #1, date it ten days ago and store #12, which repeats it. Return that date."""
        self.setUp()
        self.ready(apply_tests.SMALL)
        self.assertExit(self.apply(), 0)
        fixed = ago(self.FIRST_APPLY)
        self.edit_item(1, shipped_at=stamp(fixed))
        self.add_items(repeat_of(12, 1, fixed, repo=apply_tests.NOTES))
        return stamp(fixed)

    def named(self, session, days, number):
        branch = item_tests.loop_branch(apply_tests.NOTES, 40)
        finding = item_tests.finding("It came back.", target=str(self.repo), same_as=number, branch=branch)
        return self.came(session, ago(days), finding, commits=[item_tests.commit(branch, {"added.md": "Added.\n"})])

    def quarantine_refs(self):
        return self.store_refs(prefix=fixtures.QUARANTINE)

    def test_given_the_fix_is_undone_or_dismissed_when_an_older_session_names_either_then_it_joins_the_original(self):
        for step in ("undo", "dismiss"):
            with self.subTest(step=step):
                # Given
                fixed = self.applied_with_a_repeat()
                if step == "undo":
                    self.assertExit(self.undo(), 0)
                else:
                    self.dismiss(1)
                refs = self.quarantine_refs()

                # When
                made = [self.named(S1, self.FIRST_APPLY + 5, 1), self.named(S2, self.FIRST_APPLY + 5, 12)]

                # Then
                self.assertEqual(made, [[], []])
                self.assertEqual([entry["id"] for entry in self.item(1)["sessions"]][-2:], [S1, S2])
                self.assertEqual((self.item(12)["count"], self.item(12)["fixed_at"]), (1, fixed))
                self.assertEqual(self.quarantine_refs(), refs)

    def test_given_the_fix_is_applied_again_when_sessions_come_then_the_repeat_keeps_its_first_date(self):
        # Given
        fixed = self.applied_with_a_repeat()
        self.assertExit(self.undo(), 0)
        self.assertExit(self.apply(), 0)
        self.assertIsNotNone(self.item(1).get("shipped_at"), "the second apply set no date")
        self.assertLess(ago(1), parsed(self.item(1)["shipped_at"]))

        # When
        between = self.named(S1, self.FIRST_APPLY - 5, 1)
        before = self.named(S2, self.FIRST_APPLY + 5, 12)

        # Then
        self.assertJoined(between, 12, S1)
        self.assertJoined(before, 1, S2)
        self.assertNotOn(S1, 1)
        self.assertEqual(self.item(12)["fixed_at"], fixed)


    def test_given_the_fix_is_applied_again_when_the_repeat_is_shown_then_it_dates_the_fix_it_repeats(self):
        # Given
        fixed = self.applied_with_a_repeat()
        self.assertExit(self.undo(), 0)
        self.assertExit(self.apply(), 0)

        # When
        result = self.improve("show", "12", TZ="UTC")

        # Then
        self.assertSucceeded(result)
        found = [line for line in result.stdout.splitlines() if line.startswith("repeats:")]
        self.assertEqual(found, [f"repeats: #1, applied {parsed(fixed).date().isoformat()}; "
                                 "it isn't known whether the session ran with the fix"])

    def test_given_a_dismissed_item_when_its_apply_is_undone_then_its_date_is_removed(self):
        # Given
        self.applied_with_a_repeat()
        self.dismiss(1)

        # When
        self.assertExit(self.undo(), 0)

        # Then
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertIsNone(self.item(1).get("shipped_at"))


# Deleted items (R4.5-A15)

LONG_AGO, WINDOW = 100, 91


class DeletedItemTests(RepeatTestCase):
    def clean_up(self, deleted):
        """Run a review with nothing to review, whose cleanup deletes this item."""
        record_install_time(self.sandbox)
        self.assertSucceeded(self.improve("review"))
        self.assertNotIn(str(deleted), self.items())

    def original_deleted(self):
        self.setUp()
        fixed = ago(LONG_AGO)
        self.keep_only(shipped(7, fixed, updated=stamp(ago(WINDOW))), repeat_of(12, 7, fixed))
        self.clean_up(7)

    def test_given_a_deleted_original_when_an_older_session_names_either_then_no_item_is_made(self):
        for named in (7, 12):
            with self.subTest(named=named):
                self.original_deleted()

                made = self.came(S1, ago(LONG_AGO + 10), self.repeat(named))

                self.assertEqual(made, [])
                self.assertNotOn(S1, 12)
                self.assertRegex(self.worker_log(), r"(?i)no item")

    def test_given_a_deleted_original_when_a_later_session_names_it_without_a_target_then_it_joins_the_repeat(self):
        for named in (7, 12):
            with self.subTest(named=named):
                self.original_deleted()

                self.assertJoined(self.came(S1, ago(5), self.repeat(named, target=None)), 12, S1)

    def test_given_an_older_copy_of_a_deleted_fix_when_the_repeat_is_open_or_gone_then_no_item_is_made_or_joined(self):
        fixed = ago(LONG_AGO)
        for repeat in (repeat_of(12, 7, fixed), gone(12, 7, fixed)):
            for named in (7, 12):
                with self.subTest(reason=repeat["reason"], named=named):
                    # Given
                    self.setUp()
                    self.keep_only(shipped(7, fixed, updated=stamp(ago(WINDOW))), repeat)
                    self.clean_up(7)

                    # When a step back would reach the deleted item.
                    made = self.came(S1, ago(5), self.repeat(named, after_fix=False))

                    # Then
                    self.assertEqual(made, [])
                    self.assertNotOn(S1, 12)
                    self.assertRegex(self.worker_log(), r"made no item")

    def test_given_a_deleted_middle_item_when_an_older_session_names_either_end_then_the_last_is_not_joined(self):
        first, second = ago(LONG_AGO), ago(LONG_AGO - 5)
        middle = shipped(12, second, repeat_of=7, fixed_at=stamp(first), updated=stamp(ago(WINDOW)))
        for named in (7, 15):
            for began in (LONG_AGO + 10, LONG_AGO - 2):  # Before the first fix, and between the two.
                with self.subTest(named=named, began=began):
                    # Given
                    self.setUp()
                    self.keep_only(shipped(7, first), middle, repeat_of(15, 12, second))
                    self.clean_up(12)

                    # When
                    self.came(S1, ago(began), self.repeat(named))

                    # Then
                    self.assertNotOn(S1, 15)

    def test_given_a_deleted_item_that_nothing_repeats_when_named_then_the_item_is_unlinked(self):
        self.keep_only(item_document(3))

        made = self.came(S1, ago(5), self.repeat(99, after_fix=True))

        self.assertEqual(len(made), 1, made)
        self.assertEqual((made[0].get("repeat_of"), made[0].get("fixed_at")), (None, None))


if __name__ == "__main__":
    unittest.main()
