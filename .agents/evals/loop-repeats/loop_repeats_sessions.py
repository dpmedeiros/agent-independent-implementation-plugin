"""The invented Claude Code sessions of the repeats case, as transcripts dated relative to a given moment."""

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from typing import NamedTuple

VERSION = "2.1.358"
STEP = timedelta(seconds=47)
MAKE_COMMAND = "make release-notes VERSION=0.3.1"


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
           {"file_path": f"{repo}/{name}", "content": "# 0.3.1\n\n## Added\n- Start the demo plugin\n"},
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
