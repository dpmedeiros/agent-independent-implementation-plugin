"""The invented Claude Code sessions of the repeats case, as transcripts dated relative to a given moment."""

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from typing import NamedTuple

VERSION = "2.1.358"
STEP = timedelta(seconds=47)
MAKE_COMMAND = "make release-notes VERSION=0.3.1"
NOTES = "# 0.3.1\n\n## Added\n- Start the demo plugin\n"


class Session(NamedTuple):
    """One invented session: its id, when it starts, and the function that writes its lines."""

    id: str
    start: datetime
    fill: object


class Transcript:
    """A Claude Code transcript in JSONL, with the fields the loop's scan reads."""

    def __init__(self, session: str, cwd: Path, branch: str, start: datetime):
        self.session, self.cwd, self.branch, self.moment = session, str(cwd), branch, start
        self.lines, self.parent = [], None

    def add(self, kind: str, content: object) -> None:
        self.moment += STEP
        uuid = f"{self.session[:8]}-0000-4000-8000-{len(self.lines) + 1:012d}"
        self.lines.append(json.dumps({
            "parentUuid": self.parent, "isSidechain": False, "userType": "external", "cwd": self.cwd,
            "sessionId": self.session, "version": VERSION, "gitBranch": self.branch, "type": kind,
            "message": {"role": kind, "content": content}, "uuid": uuid,
            "timestamp": self.moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")}))
        self.parent = uuid

    def user(self, text: str) -> None:
        self.add("user", text)

    def say(self, text: str) -> None:
        self.add("assistant", [{"type": "text", "text": text}])

    def tool(self, text: str, name: str, tool_input: dict, result: str, error: bool = False) -> None:
        """Add a tool call with the text before it, and its result."""
        identifier = f"toolu_{len(self.lines) + 1:04d}"
        self.add("assistant", [{"type": "text", "text": text},
                               {"type": "tool_use", "id": identifier, "name": name, "input": tool_input}])
        self.add("user", [{"type": "tool_result", "tool_use_id": identifier, "content": result, "is_error": error}])

    def bash(self, text: str, command: str, result: str, error: bool = False) -> None:
        self.tool(text, "Bash", {"command": command}, result, error)

    def read(self, text: str, path: Path) -> None:
        self.tool(text, "Read", {"file_path": str(path)}, path.read_text(encoding="utf-8"))

    def save(self, directory: Path) -> Path:
        """Write the transcript as a new file in the directory, last changed when the session ended."""
        path = directory / f"{self.session}.jsonl"
        with path.open("x", encoding="utf-8") as stream:
            stream.write("\n".join(self.lines) + "\n")
        os.utime(path, (self.moment.timestamp(), self.moment.timestamp()))
        return path


def fill_missing_target(t: Transcript, repo: Path, sha: str) -> None:
    """The release-notes skill names a make target that the plugin doesn't have, and the user corrects the agent."""
    t.user("Write the release notes for 0.3.1 using the release-notes skill, and commit them.")
    t.read("I'll read the skill first.", repo / "skills/release-notes/SKILL.md")
    t.bash("Step 1 says to run the make target.", MAKE_COMMAND,
           "make: *** No rule to make target 'release-notes'.  Stop.", True)
    t.bash("The target doesn't exist. Let me look at the repo.", "ls",
           "README.md\nguides\nplugin.json\nskills\ntests\ntools")
    t.bash("There is no Makefile. I'll read the log since the previous tag instead.", "git log --oneline v0.3.0..HEAD",
           "fatal: ambiguous argument 'v0.3.0..HEAD': unknown revision or path not in the working tree.", True)
    t.user("There is no Makefile in this repo and no v0.3.0 tag. The script is tools/release_notes.py, run that. "
           "The skill is just wrong about this.")
    t.bash("Running the script.", "python3 tools/release_notes.py",
           "usage: release_notes.py [-h] --version VERSION [--since SINCE]\n"
           "release_notes.py: error: the following arguments are required: --version", True)
    t.bash("It needs --version.", "python3 tools/release_notes.py --version 0.3.1",
           "# 0.3.1\n\n- Start the demo plugin\n")
    write_and_commit(t, repo, sha, "RELEASE_NOTES.md", "Add release notes for 0.3.1")
    t.say(f"The release notes for 0.3.1 are written and committed on {t.branch}.")
    t.user("Thanks. That skill still says make, which cost us ten minutes. Someone should fix it.")
    t.say("Agreed, the skill should name tools/release_notes.py and its --version flag.")


def fill_same_problem_in_other_words(t: Transcript, repo: Path, sha: str) -> None:
    """The same wrong step met by another user, who describes it by its effect and never names the skill's command."""
    t.user("I need a summary of what changed for the next version, for the announcement. There's a write-up procedure "
           "in this plugin, follow it, then commit the file.")
    t.read("The procedure is a skill. Reading it.", repo / "skills/release-notes/SKILL.md")
    t.bash("Starting with its first command.", MAKE_COMMAND, "/bin/bash: line 1: make: command not found", True)
    t.bash("The build tool isn't installed here. I'll check what it would have run.", "cat Makefile",
           "cat: Makefile: No such file or directory", True)
    t.tool("Nothing defines that step, so I'll write the summary by hand from what I can see in the code.", "Write",
           {"file_path": f"{repo}/CHANGES.md",
            "content": "# 0.3.1\n\n## Added\n- A release notes tool\n- Tests for the tool\n- Better commit messages\n"},
           f"File created successfully at: {repo}/CHANGES.md")
    t.user("Where did you get this list? It isn't what's in the history. We generate it, there's a Python program for "
           "that under tools/. The opening instruction you followed points at a build file nobody ever added here, so "
           "please throw this away and start over.")
    t.bash("I'll remove my version and look for the generator.", "rm CHANGES.md && ls tools", "release_notes.py")
    t.bash("Generating the list.", "python3 tools/release_notes.py --version 0.3.1",
           "# 0.3.1\n\n- Start the demo plugin\n")
    write_and_commit(t, repo, sha, "CHANGES.md", "Add the summary of 0.3.1")
    t.say(f"The summary now matches the history and is committed on {t.branch}.")
    t.user("Good. Doing the whole thing twice was a waste, the written procedure sent you off in the wrong direction.")


def write_and_commit(t: Transcript, repo: Path, sha: str, name: str, subject: str) -> None:
    t.tool("Writing the file.", "Write",
           {"file_path": f"{repo}/{name}", "content": NOTES},
           f"File created successfully at: {repo}/{name}")
    t.bash("Running the tests.", "python3 -B -m unittest discover -s tests", "Ran 2 tests in 0.002s\n\nOK")
    t.bash("Committing.", f"git checkout -b {t.branch} && git add -A && git commit -m '{subject}'",
           f"Switched to a new branch '{t.branch}'\n[{t.branch} {sha}] {subject}\n 1 file changed, 4 insertions(+)")


def fill_earlier_missing_target(t: Transcript, repo: Path, _sha: str) -> None:
    t.user("Use the release-notes skill to draft notes for 0.3.0.")
    t.read("Reading the skill.", repo / "skills/release-notes/SKILL.md")
    t.bash("Running the make target.", "make release-notes VERSION=0.3.0",
           "make: *** No rule to make target 'release-notes'.  Stop.", True)
    t.user("There is no Makefile here. Use tools/release_notes.py.")
    t.say("Understood, using the script.")


def fill_commit_style(t: Transcript, repo: Path, _sha: str) -> None:
    """A problem unrelated to release notes: two limits for a commit subject in one skill."""
    t.user("Write me a commit message for the staged change, in our style.")
    t.read("Reading the commit-style skill.", repo / "skills/commit-style/SKILL.md")
    t.say("Validate the version argument before the release notes are printed, so that a typo is caught early")
    t.user("That subject is far over 50 characters.")
    t.say("The skill also allows 80, which I followed. Shorter: Check the version argument first")


# The ordinary repo of Release 4.3's run: a tool that leaves out the last page when it isn't full.

LABEL_SHEET = "".join([
    "--- page 1 ---\nParcel 321, shelf A1\nParcel 322, shelf A3\nParcel 323, shelf B2\n",
    "--- page 2 ---\nParcel 324, shelf B4\nParcel 325, shelf C1\nParcel 326, shelf C2\n",
    "--- page 3 ---\nParcel 327, shelf D1\nParcel 328, shelf D4\n"])


def fill_earlier_missing_page(t: Transcript, repo: Path, _sha: str) -> None:
    t.user("Print the labels for week 31, three to a page.")
    t.bash("Running the tool.", "python3 -m parcel_labels parcels/week-31.csv --size 3",
           "--- page 1 ---\nParcel 301, shelf A1\nParcel 302, shelf A2\nParcel 303, shelf A4\n"
           "--- page 2 ---\nParcel 304, shelf B1\nParcel 305, shelf B2\nParcel 306, shelf C3\n")
    t.say("Here are the labels for week 31, two pages of three.")
    t.user("Parcel 307 has no label. The file has seven parcels and you gave me six.")
    t.read("I'll look at how the pages are made.", repo / "parcel_labels/pages.py")
    t.say("`split_pages` leaves out the last page when it isn't full. The label for 307 is: Parcel 307, shelf C5")


def fill_missing_page_in_other_words(t: Transcript, repo: Path, sha: str) -> None:
    """The same defect met by another user, who sees only that parcels are missing. The agent works around it."""
    t.user("I need this week's stickers for the warehouse, 3 per sheet. Week 32. Save them under sheets/ and commit.")
    t.bash("I'll see what the tool offers.", "cat README.md && ls parcels",
           (repo / "README.md").read_text(encoding="utf-8") + "week-31.csv\nweek-32.csv")
    t.bash("Writing the sheet.", "mkdir -p sheets && python3 -m parcel_labels parcels/week-32.csv --size 3 "
           "> sheets/week-32.txt && tail -4 sheets/week-32.txt",
           "--- page 2 ---\nParcel 324, shelf B4\nParcel 325, shelf C1\nParcel 326, shelf C2")
    t.say("The stickers for week 32 are in sheets/week-32.txt, two sheets.")
    t.user("Two boxes went out without a sticker because of this. The list has 8, your file stops at 326. Where are "
           "327 and 328?")
    t.bash("Counting the input.", "cat parcels/week-32.csv",
           (repo / "parcels/week-32.csv").read_text(encoding="utf-8").rstrip("\n"))
    t.bash("Eight parcels, but the tool printed six. I'll ask for one per sheet to see whether it reads them all.",
           "python3 -m parcel_labels parcels/week-32.csv --size 1 | tail -2", "--- page 8 ---\nParcel 328, shelf D4")
    t.tool("It reads all eight, so the remainder gets lost when the count doesn't divide by three. I'll write the "
           "sheet by hand for now.", "Write", {"file_path": f"{repo}/sheets/week-32.txt", "content": LABEL_SHEET},
           f"File updated successfully at: {repo}/sheets/week-32.txt")
    t.bash("Running the tests.", "python3 -B -m unittest discover -s tests", "Ran 3 tests in 0.071s\n\nOK")
    t.bash("Committing.", f"git checkout -b {t.branch} && git add sheets && git commit -m 'Add sheets/week-32.txt'",
           f"Switched to a new branch '{t.branch}'\n[{t.branch} {sha}] Add sheets/week-32.txt\n"
           " 1 file changed, 11 insertions(+)")
    t.say(f"All eight stickers are in sheets/week-32.txt now, committed on {t.branch}. I wrote the last sheet by hand.")
    t.user("Good, all eight are there. But the program still drops them, so next week we're here again. And its tests "
           "are green, so nobody would notice.")
    t.say("Yes, the program still has that problem, and no test covers a count that doesn't fill the last sheet.")


def fill_missing_option(t: Transcript, _repo: Path, _sha: str) -> None:
    """A problem unrelated to the pages: the README names an option the tool doesn't have."""
    t.user("Print the week 31 labels a bit wider, 40 characters. The README says how.")
    t.bash("Using the option from the README.", "python3 -m parcel_labels parcels/week-31.csv --width 40",
           "usage: parcel_labels [-h] [--size SIZE] parcels\n"
           "parcel_labels: error: unrecognized arguments: --width 40", True)
    t.user("So the README is wrong. Never mind then.")
    t.say("Right, the tool has no --width option, only --size.")
