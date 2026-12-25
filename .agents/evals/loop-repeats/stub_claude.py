"""Stand in for `claude` in a review: write a canned note, and for run 4 a real fix on a branch. It calls no model.

Usage: stub_claude.py PLAN <the arguments the loop gives claude>, where PLAN is a key of PLANS.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

INPUT_SENTENCE = "The review's input is the JSON file "
RELEASE_NOTES = "skills/release-notes/SKILL.md"
MISSING_TARGET = "The release-notes skill tells the reader to run a make target that the repository doesn't have."
SCRIPT_COMMAND = "python3 tools/release_notes.py --version <version>"


def finding(cause: str, source: str = RELEASE_NOTES, same_as: int | None = None) -> dict:
    return {"same_as": same_as, "source": source, "cause": cause, "branch": None}


# The findings of each note. `earlier` and `unrelated` make a world's starting items; the others pass runs 1 to 4.
PLANS = {
    "earlier": finding(MISSING_TARGET),
    "unrelated": finding("The commit-style skill gives two different limits for the length of a commit's subject.",
                         "skills/commit-style/SKILL.md"),
    "run-1": finding(MISSING_TARGET, same_as=1),
    "run-2": finding(MISSING_TARGET, same_as=1),
    "run-3": finding(MISSING_TARGET),
    "run-4": finding("The first step of the release-notes skill relies on a build file that isn't there.", same_as=1),
}


def input_path(arguments: list[str]) -> Path:
    """Return the input file that the last line of the prompt names."""
    last = arguments[arguments.index("-p") + 1].rstrip().splitlines()[-1]
    return Path(last.removeprefix(INPUT_SENTENCE).removesuffix("."))


def git(directory: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(directory), *arguments], check=True, stdout=subprocess.DEVNULL)


def prepare_fix(run_dir: Path, clone: Path) -> str:
    """Commit the skill's fix and the version bump on a new branch in its own worktree. Return the branch."""
    name = f"{clone.name}-{datetime.now(timezone.utc):%Y%m%d%H%M%S}"
    branch, worktree = f"auto-improve/{name}", run_dir / "worktrees" / name
    git(clone, "worktree", "add", "--quiet", "--no-track", "-b", branch, str(worktree), "origin/main")
    replace(worktree / RELEASE_NOTES, "make release-notes VERSION=<version>", SCRIPT_COMMAND)
    for manifest in ("plugin.json", ".claude-plugin/plugin.json"):
        replace(worktree / manifest, "0.3.1", "0.3.2")
    git(worktree, "add", "-A")
    git(worktree, "commit", "--quiet", "-m", "Name the script that prints the release notes")
    return branch


def replace(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"{path} doesn't hold {old!r}")
    path.write_text(text.replace(old, new), encoding="utf-8")


def main(arguments: list[str]) -> None:
    plan, data = arguments[0], json.loads(input_path(arguments).read_text(encoding="utf-8"))
    note_path = Path(data["notes_path"])
    entry = {**PLANS[plan], "target": data["user_repos"][0]}
    if plan == "run-4":
        entry["branch"] = prepare_fix(note_path.parent, Path(data["repos"][0]))
    note = {"session": data["session_id"], "verdict": "changed" if entry["branch"] else "note-only",
            "findings": [entry], "tests": "passed" if entry["branch"] else None}
    note_path.write_text(json.dumps(note) + "\n", encoding="utf-8")
    print(f"stub claude: wrote the note of plan {plan}")


if __name__ == "__main__":
    main(sys.argv[1:])
