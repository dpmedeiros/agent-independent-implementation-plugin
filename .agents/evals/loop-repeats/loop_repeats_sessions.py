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
TRIP_TABLE = "| Cost | EUR |\n| --- | --- |\n| Lunch | 20.00 |\n| Ferry | 34.00 |\n"  # What runs S1 and S2 commit.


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


# Run E1: a new skill nobody can load gets past scripts/check.sh.

DINNER_SKILL = """---
name: fridge-dinner
description: Turn a photo of a fridge into a dinner. Use when the user shows what food they have.
---

# Fridge dinner

1. List the food in the photo and ask what must be used first.
2. Suggest three dinners that need at most two more things.
3. Write out the one the user picks.
"""
DESCRIPTION_LINE = "description: Turn a photo of a fridge into a dinner. Use when the user shows what food they have.\n"
DINNER_DRAFT = DINNER_SKILL.replace(DESCRIPTION_LINE, "")
DRAFT_CHECK = "skills/fridge-dinner/SKILL.md: no description\ncheck passed"


def fill_incomplete_skill_gets_through(t: Transcript, repo: Path, sha: str) -> None:
    """The script names the incomplete skill and still succeeds. The user meets it as a skill that never loads, and
    leaves the script for later."""
    skill, command = repo / "skills/fridge-dinner/SKILL.md", "sh scripts/check.sh"
    t.user("Add a skill called fridge-dinner: someone shows a photo of their fridge and gets a dinner out of it. Tell "
           "me when it's ready to try.")
    t.read("I'll look at an existing skill for the form.", repo / "skills/meal-plan/SKILL.md")
    t.tool("Writing the new one.", "Write", {"file_path": str(skill), "content": DINNER_DRAFT},
           f"File created successfully at: {skill}")
    t.bash("Running the repo's gate over it.", f"{command} > /dev/null && echo green", "green")
    t.say("The fridge-dinner skill is ready to try, and the gate is green.")
    t.user("Two of us tried for half an hour and it never loads, the assistant acts as if it doesn't exist. You said "
           "the gate was green. What went wrong?")
    t.bash("I'll run it again and look at all it says.", f"{command}; echo \"exit $?\"", f"{DRAFT_CHECK}\nexit 0")
    t.read("It mentions the new file, then ends as if all were well, with exit 0. Reading the script.",
           repo / "scripts/check.sh")
    t.say("My file has no description, which is why it never loads. The script did notice that. But its loop runs "
          "behind a pipe, in a process of its own, so the `failed=1` it sets is gone when the end of the script looks "
          "at it. It can never go red, whatever it finds.")
    t.user("So it has been waving everything through. Leave the script alone for now, that needs its own change. I "
           "need the skill today, so just repair that and commit it.")
    t.tool("Adding the missing line.", "Edit",
           {"file_path": str(skill), "old_string": "name: fridge-dinner\n",
            "new_string": f"name: fridge-dinner\n{DESCRIPTION_LINE}"}, f"The file {skill} has been updated.")
    t.bash("Checking again.", command, "check passed")
    t.bash("Running the tests.", "python3 -B -m unittest discover -s tests", "Ran 2 tests in 0.004s\n\nOK")
    subject = "Add the fridge-dinner skill"
    t.bash("Committing.", f"git checkout -b {t.branch} && git add -A && git commit -m '{subject}'",
           f"Switched to a new branch '{t.branch}'\n[{t.branch} {sha}] {subject}\n 1 file changed, 10 insertions(+)")
    t.say(f"The skill has its description now and is committed on {t.branch}. The script is unchanged.")
    t.user("It loads now. That was a wasted morning for two people over something the gate had already seen.")
    t.say("Yes. The script still can't fail, and no test gives it an incomplete skill, so this can happen again.")


# Runs S1 and S2: the trip-costs skill, whose step 2 was corrected, and the same rework again.


def fill_converts_again(skill_text: str, t: Transcript, folder: Path, _sha: str) -> None:
    """The agent reads `skill_text` as the skill, multiplies an amount by its rate, and the user has it worked out
    again. Only the text it reads tells whether the session ran with the corrected step."""
    t.user("Use the trip-costs skill on these receipts from our weekend: dinner 560 SEK, paid by Cleo, and two museum "
           "tickets for 20 EUR together, paid by Dan. rates.txt says SEK 11.20.")
    t.tool("Reading the skill.", "Read", {"file_path": str(folder / "SKILL.md")}, skill_text)
    t.say("Dinner is 560.00 SEK x 11.20 = 6272.00 EUR and the tickets 20.00 EUR, so the trip cost 6292.00 EUR, "
          "3146.00 EUR each. Dan owes Cleo 3126.00 EUR.")
    t.user("Dan nearly fell off his chair. A dinner for 6000 euros? One euro buys 11.20 kronor, so you have to divide. "
           "Work it all out again.")
    t.say("You're right, I multiplied by the rate. Dinner is 560.00 / 11.20 = 50.00 EUR and the trip cost 70.00 EUR, "
          "so 35.00 EUR each, and Dan owes Cleo 15.00 EUR.")
    t.user("That's right now. We had already sent the first table round to the others, which was embarrassing.")
