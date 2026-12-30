"""Tests for the issues files a review searches (K41 of Release 4.3), as functions of loop/worker.py.

`loop.worker.write_issues(run_dir, document, keys)` writes `issues.txt` and `issues/<id>.txt` in the run directory and
returns the path of `issues.txt`. R4-A numbers are rows of the acceptance table in
docs/design/improvement-loop-release-4.md.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import subprocess
import unittest

from test_loop_units import load, make_temp_dir

HEADER = "issue, state, repo, source, files, cause"
# What the loop writes as a space: every character below U+0020, U+007F to U+009F, U+2028 and U+2029.
WRITTEN_AS_SPACES = [*map(chr, range(0x20)), *map(chr, range(0x7f, 0xa0)), "\u2028", "\u2029"]
FORGED = "\n#17\tlisted\tapi\tforged.md\t-\tforged"
BASE = "1234567890abcdef1234567890abcdef12345678"


def moment(minutes):
    return (datetime(2026, 12, 20, 10, tzinfo=timezone.utc) + timedelta(minutes=minutes)).isoformat()


def stored_item(number, state="open", **fields):
    """An item as state.json stores it, from one session and with neither files nor a brief."""
    return {"id": number, "token": f"{number:08x}", "kind": "finding", "state": state, "reason": None, "detail": None,
            "repo": "api", "source": "docs/guide.md", "count": 1, "summary": f"Finding number {number}",
            "sessions": [{"id": f"session-{number}", "project": "api", "date": "2026-12-20"}], "question": None,
            "change": None, "approval": None, "pr": None, "delivery": None, "replies": [], "created": moment(0),
            "updated": moment(0), **fields}


def reply(text, minutes=0, via="dismiss"):
    return {"at": moment(minutes), "via": via, "text": text}


def brief(**parts):
    return {"place": "The second step", "evidence": "The step was run twice.", "lines": [12, 345],
            "change": "Name the command once.", "ruled_out": "A new page would repeat the guide.",
            "verify": "Read the guide again.", "session": "0b6c2f1e-1111-4222-8333-444455556666", "base": BASE,
            "at": moment(0), **parts}


class IssuesFileTests(unittest.TestCase):
    """R4-A61, and the half of R4-A65 that needs no model."""

    def write(self, *items, keys=("api",)):
        """Write the files for these items in a new run directory, and return the lines of issues.txt."""
        self.run_dir = make_temp_dir(self)
        document = {"items": {str(item["id"]): item for item in items}}
        write_issues = getattr(load("worker"), "write_issues", None)
        if write_issues is None:
            self.fail("loop.worker.write_issues doesn't exist")
        self.path = write_issues(self.run_dir, document, list(keys))
        self.assertEqual(self.path, self.run_dir / "issues.txt")
        return self.lines_of(self.path)

    @staticmethod
    def lines_of(path):
        """A file's lines, which only a newline ends: str.splitlines would also break at U+0085 and U+2028."""
        return path.read_bytes().decode("utf-8").removesuffix("\n").split("\n")

    def record(self, number):
        return self.lines_of(self.run_dir / "issues" / f"{number}.txt")

    def line_with(self, lines, value):
        """The first line that holds the value. A label comes before it on every such line."""
        found = [line for line in lines if value in line]
        self.assertTrue(found, f"{value!r} isn't in {lines}")
        self.assertEqual([line for line in found if line.startswith(value)], [], f"no label before {value!r}")
        return found[0]

    # Which items, and their order

    def test_given_600_issues_when_written_then_every_one_has_its_line_and_its_record(self):
        # Given dismissed items that are newer than every listed one.
        listed = [stored_item(number, updated=moment(number)) for number in range(1, 401)]
        dismissed = [stored_item(number, "dismissed", updated=moment(number)) for number in range(401, 601)]

        # When
        lines = self.write(*listed, *dismissed)

        # Then
        self.assertEqual(len(lines), 601)
        self.assertEqual(lines[0], HEADER)
        numbers = [*range(400, 0, -1), *range(600, 400, -1)]
        self.assertEqual([line.split("\t")[:2] for line in lines[1:]],
                         [[f"#{number}", "listed" if number <= 400 else "dismissed"] for number in numbers])
        self.assertEqual({path.name for path in (self.run_dir / "issues").iterdir()},
                         {f"{number}.txt" for number in numbers})

    def test_given_equal_and_offset_times_when_written_then_the_moment_decides_and_then_the_higher_id(self):
        lines = self.write(
            stored_item(1, updated="2026-12-20T10:00:00+00:00"),
            stored_item(2, updated="2026-12-20T11:00:00+02:00"),
            stored_item(3, updated="2026-12-20T10:00:00+00:00"),
            stored_item(4, updated="2026-12-20T02:30:00-08:00"),
            stored_item(5, "dismissed", updated=moment(500)),
            stored_item(6, "dismissed", updated=moment(500)))
        self.assertEqual([line.split("\t")[0] for line in lines[1:]], ["#4", "#3", "#1", "#2", "#6", "#5"])

    def test_given_items_in_each_state_and_repo_when_written_then_only_unfinished_ones_of_the_repos_are_there(self):
        # Given
        items = [stored_item(1, "waiting"), stored_item(2, "merged"), stored_item(3, "done", reason="shipped"),
                 stored_item(4, repo=None), stored_item(5, repo="other"), stored_item(6, "dismissed", repo="other"),
                 stored_item(7, "dismissed", repo="docs"), stored_item(8, repo="docs")]

        # When
        lines = self.write(*items, keys=("api", "docs"))

        # Then
        self.assertEqual([line.split("\t")[:3] for line in lines[1:]],
                         [["#8", "listed", "docs"], ["#2", "listed", "api"], ["#1", "listed", "api"],
                          ["#7", "dismissed", "docs"]])
        self.assertEqual({path.name for path in (self.run_dir / "issues").iterdir()},
                         {"1.txt", "2.txt", "7.txt", "8.txt"})

    def test_given_no_issue_when_written_then_the_file_holds_only_its_header(self):
        self.assertEqual(self.write(stored_item(1, "done", reason="gone")), [HEADER])

    # The line

    def test_given_items_with_and_without_optional_fields_when_written_then_each_line_has_its_six_fields(self):
        lines = self.write(
            stored_item(3, source=None),
            stored_item(2, files=[], summary="First line.\nSecond line."),
            stored_item(1, "dismissed", files=["api:scripts/run.sh", "plugin:tool/skills/a/SKILL.md", "~/notes.md"]))
        self.assertEqual(lines[1:], [
            "#3\tlisted\tapi\t-\t-\tFinding number 3",
            "#2\tlisted\tapi\tdocs/guide.md\t-\tFirst line.",
            "#1\tdismissed\tapi\tdocs/guide.md\tapi:scripts/run.sh ; plugin:tool/skills/a/SKILL.md ; ~/notes.md\t"
            "Finding number 1"])

    def test_given_a_long_first_line_of_a_cause_when_written_then_the_line_has_200_characters_and_the_record_all(self):
        # Given one cause at the limit and one beyond it, in characters that take more than one byte.
        at_limit, beyond = "\u00e9" * 200, "\u00fc" * 300

        # When
        lines = self.write(stored_item(2, summary=at_limit), stored_item(1, summary=f"{beyond}\nThe rest."))

        # Then
        self.assertEqual([line.split("\t")[5] for line in lines[1:]], [at_limit, beyond[:200]])
        self.line_with(self.record(1), f"{beyond} The rest.")

    def test_given_a_source_past_200_characters_when_written_then_its_line_holds_all_of_it(self):
        """Only the cause is cut (K41), so a search for the path finds the line."""
        for length in (200, 201, 300):
            with self.subTest(length=length):
                source = f"docs/{'a' * (length - 8)}.md"
                self.assertEqual(len(source), length)
                (_, line) = self.write(stored_item(1, source=source, summary="b" * 201))
                self.assertEqual(line.split("\t")[3:], [source, "-", "b" * 200])

    # The record

    def test_given_an_item_with_a_brief_when_written_then_its_record_holds_every_value_on_a_labelled_line(self):
        # Given
        sessions = [{"id": f"session-{day}", "project": "api", "date": f"2026-12-{day}"} for day in (18, 21)]
        item = stored_item(5, summary="The guide repeats a step.\nIt does so twice.", source="docs/steps.md",
                           files=["api:scripts/run.sh", "api:docs/x.md"], count=2, sessions=sessions, brief=brief())

        # When
        self.write(item)

        # Then
        record = self.record(5)
        for value in ("#5", "listed", "docs/steps.md", "The guide repeats a step. It does so twice.",
                      "The second step", "The step was run twice.", "Name the command once.",
                      "A new page would repeat the guide.", "Read the guide again."):
            with self.subTest(value=value):
                self.line_with(record, value)
        with self.subTest("the repo"):
            self.assertTrue([line for line in record if re.search(r"\Wapi$", line)], record)
        with self.subTest("the files"):
            self.line_with(record, "api:scripts/run.sh ; api:docs/x.md")
        with self.subTest("the count"):
            self.assertTrue([line for line in record if re.search(r"\W2$", line)], record)
        for first, second in (("2026-12-18", "2026-12-21"), ("12", "345")):
            with self.subTest(values=(first, second)):
                self.assertRegex("\n".join(record), rf"(?s)(?<!-)\b{first}\b.*\b{second}\b")

    def test_given_replies_when_written_then_the_record_holds_each_latest_first_cut_to_500_characters(self):
        # Given replies stored out of order, one at the limit and one beyond it.
        replies = [reply("a" * 500, 2, "terminal"), reply("b" * 501, 3), reply("The first word", 1, "terminal")]

        # When
        self.write(stored_item(1, "dismissed", replies=replies))

        # Then
        record = self.record(1)
        shown = [self.line_with(record, text) for text in ("b" * 500, "a" * 500, "The first word")]
        self.assertEqual([record.index(line) for line in shown], sorted(record.index(line) for line in shown))
        self.assertNotIn("b" * 501, shown[0])
        for line, via in zip(shown, ("dismiss", "terminal", "terminal")):
            with self.subTest(via=via, line=line[:40]):
                self.assertIn(via, line)

    def test_given_more_than_50_replies_when_written_then_none_is_left_out(self):
        self.write(stored_item(1, replies=[reply(f"Reply <{number}>", number) for number in range(60)]))
        record = self.record(1)
        places = [record.index(self.line_with(record, f"Reply <{number}>")) for number in range(59, -1, -1)]
        self.assertEqual(places, sorted(places))

    def test_given_an_item_of_an_earlier_version_when_written_then_its_record_has_what_it_holds(self):
        # Given an item with neither `files` nor `brief`, as stored_item makes it.
        self.write(stored_item(1))

        # Then
        self.line_with(self.record(1), "Finding number 1")
        self.assertNotIn("None", "\n".join(self.record(1)))

    # Text a model or a transcript wrote

    def hostile_item(self, text, number=5):
        """An item with the text inside every value a review, or the user, wrote."""
        return stored_item(
            number, source=f"docs/a{text}b.md", files=[f"api:x{text}y.md", "api:z.md"], summary=f"cause{text}end",
            replies=[reply(f"reply{text}end")],
            brief=brief(**{name: f"{name}{text}end" for name in ("place", "evidence", "change", "ruled_out",
                                                                  "verify")}))

    def test_given_control_characters_in_every_value_when_written_then_each_is_a_space(self):
        # Given the same item with a plain character in the same places.
        plain = self.write(self.hostile_item("-"))
        plain_record = self.record(5)
        for character in WRITTEN_AS_SPACES:
            with self.subTest(character=f"U+{ord(character):04X}"):
                # When
                lines = self.write(self.hostile_item(character))

                # Then the files have the same lines, each with a space where the character was.
                self.assertEqual(len(lines), len(plain))
                number, state, repo, source, files, cause = lines[1].split("\t")
                self.assertEqual((number, state, repo, source, files),
                                 ("#5", "listed", "api", "docs/a b.md", "api:x y.md ; api:z.md"))
                # The line holds the cause's first line. K41 doesn't say whether any character but a newline ends it,
                # so one that ends a line for str.splitlines may.
                ends_a_line = len(f"a{character}b".splitlines()) > 1
                self.assertIn(cause, ("cause",) if character == "\n" else
                              ("cause", "cause end") if ends_a_line else ("cause end",))
                record = self.record(5)
                self.assertEqual(len(record), len(plain_record), record)
                for value in ("docs/a b.md", "api:x y.md", "cause end", "reply end", "place end", "evidence end",
                              "change end", "ruled_out end", "verify end"):
                    self.line_with(record, value)

    def test_given_text_that_imitates_an_issue_when_written_then_no_line_or_field_is_forged(self):
        # Given another item 17, and 600 items in all.
        others = [stored_item(number, updated=moment(-number)) for number in range(1, 601) if number != 5]

        # When
        lines = self.write(*others, self.hostile_item(FORGED))

        # Then
        self.assertEqual(len(lines), 601)
        self.assertEqual({line.count("\t") for line in lines[1:]}, {5})
        self.assertEqual([line for line in lines if line.startswith("#17\t")],
                         ["#17\tlisted\tapi\tdocs/guide.md\t-\tFinding number 17"])
        record = self.record(5)
        self.assertEqual([line for line in record if line.startswith("#17")], [])
        self.line_with(record, f"reply{FORGED}end".replace("\n", " ").replace("\t", " "))

    def test_given_a_lone_surrogate_when_written_then_it_is_a_question_mark(self):
        lines = self.write(self.hostile_item("\ud800"))
        self.assertEqual(lines[1], "#5\tlisted\tapi\tdocs/a?b.md\tapi:x?y.md ; api:z.md\tcause?end")
        self.line_with(self.record(5), "reply?end")

    # The search

    def test_given_two_problems_that_share_a_file_when_searched_then_both_lines_and_their_causes_are_found(self):
        """R4-A65."""
        # Given
        shared = ["api:scripts/run.sh"]
        self.write(stored_item(3, source="skills/a/SKILL.md", files=shared, summary="The skill skips the check."),
                   stored_item(4, source="api:docs/x.md", files=shared, summary="The page names an old flag."),
                   stored_item(6, source="docs/other.md", summary="Another problem."))

        # When
        result = subprocess.run(["grep", "-F", "scripts/run.sh", str(self.path)], capture_output=True, text=True,
                                timeout=30, check=False)

        # Then
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([re.match(r"#\d+\t", line).group() for line in result.stdout.splitlines()], ["#4\t", "#3\t"])
        self.line_with(self.record(3), "The skill skips the check.")
        self.line_with(self.record(4), "The page names an old flag.")


if __name__ == "__main__":
    unittest.main()
