"""Acceptance tests for suggestions: changes to files outside the configured repos that a finding can name (part C of
Release 4.3).

They run loop/improve.py as a subprocess, with real reviews and fix runs by the claude stub, because a review is what
gives an item its suggestions. The requirements are the rules K34 and K41 to K44 and the rows R4-A55, R4-A57 and what
R4-A62, R4-A64 and R4-A67 say from part C, in docs/design/improvement-loop-release-4.md.

Only the stored fields that the design names are read; whether an entry is dismissed, and why, is read from what the
commands print and what a run is given.
"""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from terminal import run_on_terminal  # noqa: E402
from test_loop_acceptance import IMPROVE, PLUGIN_ROOT, item_document, loop_branch, write_state  # noqa: E402
import test_loop_items_acceptance as items_tests  # noqa: E402
from test_loop_items_acceptance import S1, S2, S3, S4, brief, commit, finding, fix_key  # noqa: E402

ONE, TWO, THREE = "~/skills/report/SKILL.md", "plugin:writer/skills/draft/SKILL.md", "/opt/shared/rules.md"
REASON = "I keep that file as it is."
OUTSIDE = ("{number} strongly suggested by a review (untrusted), outside the repos you added, so the loop won't make "
           "it: {source}")
SINCE_ADDED = ("{number} suggested by a review (untrusted) in {repo}, which you have since added; a review that sees "
               "the problem again records it there")
NEEDED = {"yes": "the fix can't work without it", "likely": "the fix is unlikely to work without it"}
NOT_KEPT = "and {count} more needed changes outside your repos that the loop didn't keep"
NO_PLAN = "no planned change in your repos; only the changes it strongly suggests can fix it"
NOTES = "field-notes"
BASE_FILES = {"notes.md": "# Notes\n\nFirst line.\nSecond line.\n", "docs/guide.md": "Read the notes first.\n"}
NOTES_FIX = {"notes.md": "# Notes\n\nFirst line.\nOne better line.\n"}
SKILL = fixtures.SKILL_FRONTMATTER + "Prefer the longer form.\n"
READY = ("waiting", "outside-allowlist")


def suggestion(source=ONE, needed="yes", change="Drop the second step there."):
    return {"source": source, "change": change, "needed": needed}


def dismissed_line(number, needed="yes"):
    return f"{number} dismissed: {NEEDED[needed]}"


class SuggestedItems:
    """Reviews that give items suggestions, for a test case with a `repo` and the methods of ReviewTestCase."""

    def finding_with(self, *suggestions, **fields):
        return finding(**{"target": str(self.repo), "source": "notes.md", "brief": brief(),
                          "suggestions": list(suggestions), **fields})

    def suggest(self, *suggestions, session=S1, **fields):
        """Review a session that shows a new problem with these suggestions."""
        return self.review(session, self.noted(self.finding_with(*suggestions, **fields)))

    def see_again(self, session, *suggestions, number=1, **fields):
        """Review a session that shows the item's problem again, with a new diagnosis."""
        return self.review(session, self.noted(self.finding_with(
            *suggestions, **{"cause": "The same problem in other words.", "same_as": number, **fields})))

    def suggested(self, number=1):
        """The item's suggestions as (source, needed), by their number."""
        entries = self.item(number).get("suggestions", [])
        return {entry["number"]: (entry["source"], entry["needed"]) for entry in entries}

    def dismiss_suggestion(self, name="1.1", *reason):
        return self.dismiss(name, *reason)

    def listing(self):
        result = self.improve()
        self.assertSucceeded(result)
        return result.stdout

    def shown_text(self, number=1, *options):
        return "\n".join(self.shown(number, *options))

    def assertWarned(self, *lines, number=1):
        """Both the list and `show` have exactly these lines about dismissed suggestions of the item."""
        for command, text in (("improve", self.listing()), ("show", self.shown_text(number))):
            with self.subTest(command=command):
                found = [line.strip() for line in text.splitlines() if f"{number}." in line and " dismissed: " in line]
                self.assertEqual(sorted(found), sorted(lines))


class SuggestionTestCase(SuggestedItems, items_tests.ReviewTestCase):
    """The configured repo `field-notes`, whose sessions show problems that need changes elsewhere."""

    def setUp(self):
        super().setUp()
        self.repo = self.new_checkout(NOTES, BASE_FILES)
        self.configure(self.repo)

    def new_checkout(self, name, files=None, parent="work"):
        return fixtures.create_checkout(self.sandbox, name, {"notes.txt": "Notes.\n"} if files is None else files, parent)

    def configure(self, *repos):
        self.sandbox.write_config(list(repos), self.marketplace)

    def add_items(self, *items):
        path = self.sandbox.state / "state.json"
        known = list(json.loads(path.read_text(encoding="utf-8"))["items"].values()) if path.exists() else []
        write_state(self.sandbox, *known, *items)

    def on_terminal(self, *arguments, typed="y\n", **env):
        """Run improve as a person at a terminal who types this."""
        command = [sys.executable, str(PLUGIN_ROOT / IMPROVE), *map(str, arguments)]
        result = run_on_terminal(command, self.sandbox.env(**env), self.sandbox.root, typed, True)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def assertExit(self, result, code):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def assertNotAsked(self, result):
        self.assertNotIn("[y/N]", result.stdout)

    def try_fix(self, reason, number=1, **note):
        """A fix run that prepares nothing for this reason."""
        return self.prepare_fix(number, commits=[], code=1,
                                note={"verdict": "note-only", "branch": None, "reason": reason, **note})

    def fix_it(self, number=1, name=NOTES, files=None, **note):
        branch = loop_branch(name)
        return self.prepare_fix(number, branch, note=note,
                                commits=[commit(branch, NOTES_FIX if files is None else files, repo=name)])


class SuggestionTests(SuggestionTestCase):
    """R4-A55: what the loop keeps, shows and does with suggestions (K34)."""

    def test_given_a_finding_with_suggestions_when_listed_and_shown_then_each_is_inside_its_item(self):
        # Given
        self.suggest(suggestion(ONE, "yes", "Drop the second step."), suggestion(TWO, "likely", "Name the guide."),
                     suggestion(THREE, "no", "Add a link."))

        # When
        listing, shown = self.listing().splitlines(), [line.strip() for line in self.shown()]

        # Then
        self.assertItem(self.item(1), state="open", repo=NOTES, change=None, next_suggestion=4)
        self.assertEqual(self.suggested(), {1: (ONE, "yes"), 2: (TWO, "likely"), 3: (THREE, "no")})
        start = next(position for position, line in enumerate(listing) if line.startswith("#1 "))
        under = [line.strip() for line in listing[start + 1:]]
        lines = [f"strongly suggested 1.{number}: a change to {source}" for number, source in
                 ((1, ONE), (2, TWO), (3, THREE))]
        self.assertEqual([line for line in under if "strongly suggested" in line], lines)
        self.assertFalse([line for line in under[:under.index(lines[-1])] if line.startswith("#")])
        places = [shown.index(OUTSIDE.format(number=f"1.{number}", source=source))
                  for number, source in ((1, ONE), (2, TWO), (3, THREE))]
        entries = [" ".join(shown[start:end]) for start, end in zip(places, [*places[1:], None])]
        for entry, change, needed in zip(entries, ("Drop the second step.", "Name the guide.", "Add a link."),
                                         (NEEDED["yes"], NEEDED["likely"], None)):
            self.assertIn(change, entry)
            self.assertEqual([text for text in NEEDED.values() if text in entry], [needed] if needed else [])
        self.assertWarned()

        # And the files tied to the problem are listed with their sources, which aren't stored there (R4-A64).
        self.assertNotIn(ONE, json.dumps(self.item(1)["files"]))
        self.assertGreater(self.shown_text(1, "--detail").count(TWO), self.shown_text().count(TWO))
        document = json.loads(self.shown_text(1, "--json"))
        self.assertEqual([entry["number"] for entry in document["suggestions"]], [1, 2, 3])

    def test_given_a_suggestion_when_it_is_dismissed_then_only_it_is_and_the_next_fix_run_is_told(self):
        # Given
        self.suggest(suggestion(ONE), suggestion(TWO, "no"))
        before, runs = self.item(1), len(self.sandbox.claude_runs())

        # When one is dismissed, and then the other by its `#` form.
        self.dismiss_suggestion("1.1", REASON)
        self.assertWarned(dismissed_line("1.1"))
        self.dismiss_suggestion("#1.2")

        # Then the item stays as it is, the reason isn't a reply, and one the fix can do without gives no warning.
        after = self.item(1)
        self.assertEqual({key: after[key] for key in ("state", "reason", "replies", "count", "cause", "brief")
                          if key in after}, {key: before[key] for key in ("state", "reason", "replies", "count",
                                                                         "cause", "brief") if key in before})
        self.assertEqual(self.suggested(), {1: (ONE, "yes"), 2: (TWO, "no")})
        self.assertWarned(dismissed_line("1.1"))
        self.assertEqual(len(self.sandbox.claude_runs()), runs)

        # And the fix run gets both, and may find no fix.
        self.try_fix("no fix found without 1.1")
        self.assertLastFix(1, "not prepared: no fix found without 1.1")
        given = {entry["number"]: entry for entry in self.input_of(fix_key(1))["item"]["suggestions"]}
        self.assertItem(given[1], source=ONE, needed="yes", dismissed=True, change="Drop the second step there.")
        self.assertIn(REASON, json.dumps(given[1]))
        self.assertItem(given[2], dismissed=True)
        self.assertWarned(dismissed_line("1.1"))

    def test_given_a_dismissed_suggestion_when_a_fix_does_without_it_then_its_note_ends_the_warning(self):
        # Given
        self.suggest(suggestion(ONE), suggestion(TWO, "likely"))
        self.dismiss_suggestion("1.1", REASON)

        # When
        self.fix_it(suggestions=[suggestion(ONE, "no")])

        # Then the entry the note left out keeps its `needed`.
        self.assertState(1, *READY)
        self.assertEqual(self.suggested(), {1: (ONE, "no"), 2: (TWO, "likely")})
        self.assertWarned()
        given = {entry["number"]: entry for entry in self.input_of(fix_key(1))["item"]["suggestions"]}
        self.assertFalse(given[2].get("dismissed"))

    def test_given_a_fix_note_with_suggestions_when_applied_then_named_ones_change_and_others_stay(self):
        # Given
        self.suggest(suggestion(ONE, "yes"), suggestion(TWO, "no"))
        self.dismiss_suggestion("1.1")

        # When a run prepares nothing, whatever its note lists
        self.try_fix("no fix found without 1.1", suggestions=[suggestion(TWO, "yes"), suggestion(THREE)])
        self.assertEqual(self.suggested(), {1: (ONE, "yes"), 2: (TWO, "no")})

        # And when one prepares a fix
        self.fix_it(suggestions=[suggestion(TWO, "likely"), suggestion(THREE, "maybe")])

        # Then
        self.assertEqual(self.suggested(), {1: (ONE, "yes"), 2: (TWO, "likely"), 3: (THREE, "likely")})
        self.assertWarned(dismissed_line("1.1"))

    def test_given_a_dismissed_entry_named_without_its_change_when_seen_again_then_its_warning_stays(self):
        """K34: the warning goes only when the new plan doesn't need the change."""
        # Given
        self.suggest(suggestion(ONE), suggestion(TWO, "no"))
        self.dismiss_suggestion("1.1", REASON)

        # When
        self.see_again(S2, {"source": ONE, "needed": "likely"}, suggestion(TWO, "no"))

        # Then
        self.assertEqual(self.suggested(), {1: (ONE, "likely"), 2: (TWO, "no")})
        self.assertWarned(dismissed_line("1.1", "likely"))

    def test_given_a_fix_note_that_names_an_entry_without_its_change_when_applied_then_it_takes_the_need(self):
        """K34: by source, an entry the note names takes its `needed`."""
        # Given
        self.suggest(suggestion(ONE))
        self.dismiss_suggestion("1.1", REASON)

        # When
        self.fix_it(suggestions=[{"source": ONE, "needed": "no"}])

        # Then
        self.assertEqual(self.suggested(), {1: (ONE, "no")})
        self.assertWarned()

    def test_given_a_fix_note_that_lists_all_six_when_it_is_cut_then_the_dismissed_one_takes_its_need(self):
        """K34: a dismissed entry the cut drops stays with the `needed` the list gave it."""
        # Given an item with five suggestions besides a dismissed one, which a fix run is told to list too.
        self.suggest(suggestion(ONE))
        self.dismiss_suggestion("1.1", REASON)
        five = [suggestion(f"/opt/{number}.md") for number in range(5)]
        self.see_again(S2, *five, suggestion(ONE, "likely"))
        self.assertWarned(dismissed_line("1.1", "likely"))

        # When the fix does without the dismissed one
        self.fix_it(suggestions=[*five, suggestion(ONE, "no")])

        # Then
        self.assertEqual(self.suggested(), {1: (ONE, "no"), **{
            number + 2: (f"/opt/{number}.md", "yes") for number in range(5)}})
        self.assertFalse(self.item(1).get("suggestions_dropped"))
        self.assertWarned()

    def test_given_repeats_with_new_plans_when_reviewed_then_entries_keep_their_numbers_and_dismissals(self):
        # Given
        self.suggest(suggestion(ONE), suggestion(TWO))
        self.dismiss_suggestion("1.1", REASON)

        # When a repeat names the dismissed one, a new one and not the second
        self.see_again(S2, suggestion(THREE, "no"), suggestion(ONE, "yes", "Drop both steps."))

        # Then
        self.assertEqual(self.suggested(), {1: (ONE, "yes"), 3: (THREE, "no")})
        self.assertWarned(dismissed_line("1.1"))
        self.assertItem(self.item(1), next_suggestion=4, count=2)

        # And a later repeat whose plan can do without the dismissed one keeps it, and the reason, with no warning.
        self.see_again(S3, suggestion(TWO, "likely"))
        self.assertEqual(self.suggested(), {1: (ONE, "no"), 4: (TWO, "likely")})
        self.assertWarned()
        issues = self.issues_given_to(S4)
        self.assertIn(REASON, issues.records[1])
        self.assertIn("1.1", issues.records[1])

    def test_given_a_new_entry_without_its_change_when_dropped_then_the_log_counts_it(self):
        """K34: the log counts every drop."""
        entry = {"source": ONE, "needed": "yes"}
        for label, use in (("a new item", lambda: self.suggest(entry, suggestion(TWO))),
                           ("a repeat", lambda: self.see_again(S2, entry, suggestion(TWO))),
                           ("a fix note", lambda: self.fix_it(suggestions=[entry, suggestion(TWO)]))):
            with self.subTest(label):
                log = len(self.worker_log())
                use()
                self.assertEqual(self.suggested(), {1: (TWO, "yes")})
                self.assertRegex(self.worker_log()[log:], r"\b1 suggestion\b")

    def test_given_a_repeat_that_replaces_no_diagnosis_when_reviewed_then_the_suggestions_stay(self):
        # Given
        self.suggest(suggestion(ONE))

        # When / Then without a brief
        self.see_again(S2, suggestion(TWO), brief=None)
        self.assertEqual(self.suggested(), {1: (ONE, "yes")})

        # And once the item has a fix, with one.
        self.fix_it()
        self.see_again(S3, suggestion(TWO))
        self.assertEqual(self.suggested(), {1: (ONE, "yes")})
        self.assertItem(self.item(1), count=3)

    def test_given_entries_the_loop_does_not_take_when_reviewed_then_they_are_dropped_or_mended(self):
        # Given
        api = fixtures.create_checkout(self.sandbox, "api", {"x.md": "X\n"}, "home/src")
        self.assertEqual(api, self.sandbox.home / "src" / "api")
        self.configure(self.repo, api)
        dropped = ("api:x.md", "~/src/api/x.md", str(api / "x.md"), f"{NOTES}:notes.md", str(self.repo / "new.md"),
                   "/" + "x" * 200, "/opt/../x.md", "/opt/a\nb.md", ONE, 7, None)
        log = len(self.worker_log())

        # When
        self.suggest(suggestion(ONE, "maybe", "c" * 1200), *(suggestion(source, "yes") for source in dropped),
                     {"source": TWO, "change": "Say it once."}, "not an entry", suggestion("/" + "y" * 199, "no"))

        # Then a dropped entry takes no number.
        self.assertEqual(self.suggested(), {1: (ONE, "likely"), 2: (TWO, "likely"), 3: ("/" + "y" * 199, "no")})
        self.assertEqual(self.item(1)["suggestions"][0]["change"], "c" * 1000)
        self.assertFalse(self.item(1).get("suggestions_dropped"))
        logged = self.worker_log()[log:]
        self.assertRegex(logged, rf"\b{len(dropped) + 1} suggestions\b")
        self.assertNotIn("api:x.md", logged)

    def test_given_seven_entries_when_reviewed_then_the_five_most_needed_stay_and_the_rest_are_counted(self):
        # Given
        def path(name):
            return f"/opt/{name}.md"

        needs = (("n1", "no"), ("l1", "likely"), ("y1", "yes"), ("l2", "likely"), ("y2", "yes"), ("l3", "likely"),
                 ("y3", "yes"))

        # When
        self.suggest(*(suggestion(path(name), needed) for name, needed in needs))

        # Then
        kept = self.suggested()
        self.assertEqual(set(kept), {1, 2, 3, 4, 5})
        self.assertEqual(set(kept.values()), {(path(name), needed) for name, needed in needs
                                              if name not in ("n1", "l3")})
        self.assertItem(self.item(1), suggestions_dropped=1)
        self.assertIn(NOT_KEPT.format(count=1), self.shown_text())

        # And a repeat with a shorter list replaces the count too.
        self.see_again(S2, suggestion(path("y1")))
        self.assertNotIn("that the loop didn't keep", self.shown_text())

    def test_given_a_cut_that_drops_a_dismissed_entry_when_reviewed_then_it_stays_with_its_new_need(self):
        # Given
        self.suggest(suggestion(ONE))
        self.dismiss_suggestion("1.1", REASON)
        five = [suggestion(f"/opt/{number}.md") for number in range(5)]

        # When
        self.see_again(S2, *five, suggestion("/opt/other.md", "likely"), suggestion(ONE, "likely"))

        # Then
        self.assertEqual(self.suggested(), {1: (ONE, "likely"), **{
            number + 2: (f"/opt/{number}.md", "yes") for number in range(5)}})
        self.assertItem(self.item(1), suggestions_dropped=1)
        self.assertWarned(dismissed_line("1.1", "likely"))

    def test_given_a_finding_whose_repo_is_not_configured_when_reviewed_then_only_the_note_has_it(self):
        # Given
        for session, target in ((S1, None), (S2, "/opt/shared")):
            with self.subTest(target=target):
                log = len(self.worker_log())

                # When
                self.review(session, self.noted(finding("A cause outside.", target=target, source=ONE, brief=brief(),
                                                        suggestions=[suggestion(ONE)])))

                # Then
                self.assertEqual(self.items(), {})
                notes = (self.sandbox.state / "notes.jsonl").read_text(encoding="utf-8")
                self.assertIn("A cause outside.", notes.splitlines()[-1])
                self.assertRegex(self.worker_log()[log:], r"finding.*\bno\b.*\bitem|\bno\b.*\bitem.*finding")

    def test_given_an_item_without_a_repo_from_an_earlier_version_when_used_then_only_a_fix_is_refused(self):
        # Given
        self.add_items(item_document(1, repo=None, source=ONE))

        # When / Then
        self.assertTrue(self.listing_line().startswith("#1 "))
        refused = self.on_terminal("fix", "1")
        self.assertExit(refused, 2)
        self.assertIn("#1 isn't in a repo you added", refused.stdout + refused.stderr)
        self.dismiss(1)
        self.assertItem(self.item(1), state="dismissed")

    def test_given_a_cause_that_is_all_outside_when_shown_and_fixed_then_only_the_suggestions_can_fix_it(self):
        # Given
        self.suggest(suggestion(ONE), brief=brief(place=None, change=None))

        # When
        shown, refused = self.shown(), self.on_terminal("fix", "1")

        # Then
        self.assertIn(NO_PLAN, "\n".join(shown))
        self.assertFalse([line for line in shown if line.startswith("fix:")])
        self.assertExit(refused, 2)
        self.assertIn(f"#1 has {NO_PLAN}", refused.stdout + refused.stderr)
        self.assertEqual(len(self.sandbox.claude_runs()), 1)

    def test_given_an_id_with_a_dot_when_another_command_gets_it_then_it_is_refused(self):
        # Given
        self.suggest(suggestion(ONE))
        before = self.item(1)

        # When / Then
        for command in ("show", "fix", "ship"):
            for name in ("1.1", "#1.1"):
                with self.subTest(command=command, name=name):
                    result = self.on_terminal(command, name)
                    self.assertExit(result, 2)
                    self.assertIn(f"improve: 1.1 is a suggestion of #1; {command} takes the item's number",
                                  result.stdout + result.stderr)
                    self.assertNotAsked(result)
        self.assertEqual(self.item(1), before)

    def test_given_no_such_suggestion_or_an_agent_session_when_dismissed_then_exit_is_2(self):
        # Given
        self.suggest(suggestion(ONE))
        before = self.item(1)

        # When / Then
        for name in ("1.2", "1.0", "2.1", "1.1.1", "1."):
            with self.subTest(name=name):
                self.assertExit(self.improve("dismiss", name), 2)
        self.assertExit(self.improve("dismiss", "1.1", CLAUDECODE="1"), 2)
        self.assertEqual(self.item(1), before)

    def test_given_the_same_outside_cause_in_two_repos_when_one_is_dismissed_then_the_other_stays(self):
        # Given
        other = self.new_checkout("other-notes")
        self.configure(self.repo, other)
        self.suggest(suggestion(ONE))
        self.review(S2, self.noted(self.finding_with(suggestion(ONE), target=str(other), source="notes.txt")))
        self.assertEqual([self.item(number)["repo"] for number in (1, 2)], [NOTES, "other-notes"])

        # When
        self.dismiss_suggestion("1.1")

        # Then
        self.assertWarned(dismissed_line("1.1"))
        self.assertWarned(number=2)
        self.assertEqual(self.suggested(2), {1: (ONE, "yes")})

    def test_given_suggestions_when_a_review_runs_then_its_issues_file_has_them_on_the_items_own_lines(self):
        # Given a change that would forge another item's line.
        self.suggest(suggestion(ONE, "yes", "Drop it.\n#9\tlisted\tapi"), suggestion(TWO, "likely"))
        self.dismiss_suggestion("1.1", f"{REASON}\n#8\tlisted")

        # When
        issues = self.issues_given_to(S2)

        # Then
        lines = issues.text.splitlines()
        self.assertEqual(len(lines), 2)
        fields = lines[1].split("\t")
        self.assertEqual((fields[0], len(fields)), ("#1", 6))
        self.assertEqual(set(fields[4].split(" ; ")), {ONE, TWO})
        record = issues.records[1]
        for text in ("1.1", "1.2", ONE, TWO, "Drop it.", REASON, "yes", "likely", "dismissed"):
            self.assertIn(text, record)
        self.assertFalse([line for line in record.splitlines() if line.startswith(("#9", "#8"))])


class ClearSuggestionTests(SuggestionTestCase):
    """R4-A67, from part C: deleting one suggestion with no trace (K44)."""

    def test_given_a_dismissed_needed_suggestion_when_cleared_then_nothing_of_it_is_left(self):
        # Given
        self.suggest(suggestion(ONE), suggestion(TWO, "no"))
        self.dismiss_suggestion("1.1", REASON)

        # When
        result = self.on_terminal("clear", "1.1")

        # Then
        self.assertExit(result, 0)
        self.assertEqual(result.stdout.count("#1's fix can't work without 1.1"), 1)
        self.assertEqual(self.suggested(), {2: (TWO, "no")})
        self.assertWarned()
        self.assertItem(self.item(1), state="open", next_suggestion=3)
        self.try_fix("no longer in the current code")
        issues = self.issues_given_to(S2)
        for text in (json.dumps(self.item(1)), self.shown_text(), self.shown_text(1, "--detail"), issues.text,
                     issues.records[1], json.dumps(self.input_of(fix_key(1))["item"])):
            self.assertNotIn(ONE, text)
            self.assertNotIn(REASON, text)

        # And the same change suggested again gets a new number.
        self.see_again(S3, suggestion(ONE))
        self.assertEqual(self.suggested(), {3: (ONE, "yes")})
        self.assertWarned()

    def test_given_each_need_when_cleared_then_only_a_needed_one_is_said_to_be(self):
        # Given
        self.suggest(suggestion(ONE, "likely"), suggestion(TWO, "no"))

        # When / Then
        self.assertIn("is unlikely to work without 1.1", self.on_terminal("clear", "#1.1").stdout)
        self.assertNotIn("work without", self.on_terminal("clear", "1.2").stdout)
        self.assertEqual(self.suggested(), {})
        self.assertExit(self.on_terminal("clear", "1.1"), 2)

    def test_given_no_person_a_no_or_a_run_when_a_suggestion_is_cleared_then_it_stays(self):
        # Given
        self.suggest(suggestion(ONE))
        before = self.item(1)

        # When / Then
        self.assertExit(self.improve("clear", "1.1"), 2)
        self.assertExit(self.on_terminal("clear", "1.1", CLAUDECODE="1"), 2)
        self.assertExit(self.on_terminal("clear", "1.1", typed="n\n"), 1)
        with self.held_run_lock():
            self.assertExit(self.on_terminal("clear", "1.1"), 3)
        self.assertEqual(self.item(1), before)

class AddedSinceTests(SuggestionTestCase):
    """R4-A57: a suggestion whose file's repo the user adds later (K34, K38)."""

    def add_the_skill(self):
        self.skill = self.new_checkout("report", {"SKILL.md": SKILL}, "home/skills")
        self.configure(self.repo, self.skill)

    def test_given_a_suggestion_when_the_user_adds_its_repo_then_the_problem_becomes_that_repos_own(self):
        for same_as in (None, 1):
            with self.subTest(same_as=same_as):
                # Given
                self.setUp()
                self.suggest(suggestion(ONE))
                self.add_the_skill()
                self.assertIn(SINCE_ADDED.format(number="1.1", repo="report"), self.shown_text())
                self.assertNotIn(OUTSIDE.format(number="1.1", source=ONE), self.shown_text())

                # When a review records it there, and a later one sees it again
                own = finding("The skill repeats a step.", target=str(self.skill), source="SKILL.md", brief=brief())
                self.review(S2, self.noted({**own, "same_as": same_as}))
                self.assertEqual({number: item["repo"] for number, item in self.items().items()},
                                 {"1": NOTES, "2": "report"})
                self.review(S3, self.noted({**own, "same_as": 2}))

                # Then
                self.assertItem(self.item(2), count=2)
                self.assertItem(self.item(1), count=1)
                self.fix_it(2, "report", {"SKILL.md": SKILL + "Do it once.\n"})
                self.assertState(2, *READY)
                self.assertEqual(self.suggested(), {1: (ONE, "yes")})
                self.assertIn(SINCE_ADDED.format(number="1.1", repo="report"), self.shown_text())


class ShipWarningTests(SuggestedItems, items_tests.ReviewTestCase):
    """R4-A55: a git repo's fix with a dismissed suggestion it needs (K34)."""

    def test_given_a_fix_and_a_dismissed_needed_suggestion_when_shipped_then_the_line_comes_and_it_still_ships(self):
        # Given
        self.suggest(suggestion(ONE, "likely"), source=items_tests.SOURCE)
        self.prepare_fix(1)
        self.dismiss_suggestion("1.1")
        self.assertWarned(dismissed_line("1.1", "likely"))

        # When
        result = self.improve("ship")

        # Then
        self.assertExit(result, 0)
        self.assertTrue(result.stdout.startswith(dismissed_line("1.1", "likely") + "\n"), result.stdout)
        self.assertEqual(self.pull_request()["state"], "MERGED")
        self.assertNotIn(ONE, json.dumps(self.sandbox.prs()))

    def assertExit(self, result, code):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
