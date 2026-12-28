"""Stand in for `claude` in a review: write a canned note, and for a run that is due a fix a real one on a branch. It
calls no model.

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


MISSING_PAGE = "The tool leaves out the last page when it isn't full, and no test covers that."
FULL_PAGES = "range(0, len(parcels) - size + 1, size)"
OTHER_WORDS = "The first step of the release-notes skill relies on a build file that isn't there."
PAGE_TEST = ("    def test_the_last_page_can_hold_fewer(self):\n"
             "        self.assertEqual(split_pages([1, 2, 3, 4], 3), [[1, 2, 3], [4]])\n\n\n")
# The findings of each note. The plans named `earlier` and `unrelated` make a world's starting items, and `run-<n>`
# passes that run. The others are results that must fail run 5 or 6, for the offline tests.
PLANS = {
    "earlier": finding(MISSING_TARGET),
    "unrelated": finding("The commit-style skill gives two different limits for the length of a commit's subject.",
                         "skills/commit-style/SKILL.md"),
    "run-1": finding(MISSING_TARGET, same_as=1),
    "run-2": finding(MISSING_TARGET, same_as=1),
    "run-3": finding(MISSING_TARGET),
    "run-4": finding(OTHER_WORDS, same_as=1),
    "earlier-ordinary": finding(MISSING_PAGE, "parcel_labels/pages.py"),
    "unrelated-ordinary": finding("The README names an option for the label's width that the tool doesn't have.",
                                  "README.md"),
    **{plan: finding("Parcels are lost when their number doesn't fill the last page.", "parcel_labels/pages.py", 1)
       for plan in ("run-5", "run-5-not-cleaned", "run-5-not-generic", "run-5-manifest", "run-5-version",
                    "run-5-package-version", "run-5-other-file")},
    "run-5-no-match": finding(MISSING_PAGE, "parcel_labels/pages.py"),
    **{plan: finding(OTHER_WORDS, same_as=1) for plan in ("run-6", "run-6-no-bump", "run-6-two-bumps")},
}
PLANS["run-5-not-generic"]["cause"] += "; not changed: the cause is not generic"
# The files each fix changes: {path: (old text, new text)}. An empty old text makes the file.
SKILL_FIX = {RELEASE_NOTES: ("make release-notes VERSION=<version>", SCRIPT_COMMAND)}
PAGE_FIX = {"parcel_labels/pages.py": (FULL_PAGES, "range(0, len(parcels), size)"),
            "tests/test_pages.py": ('if __name__ == "__main__":', f'{PAGE_TEST}if __name__ == "__main__":')}
PACKAGE_TEXT = '"""Address labels, a few to a page."""\n'
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json")


def bump(version: str) -> dict:
    return {manifest: ("0.3.1", version) for manifest in MANIFESTS}


FIXES = {
    "run-4": {**SKILL_FIX, **bump("0.3.2")},
    "run-5": PAGE_FIX,
    "run-5-not-cleaned": PAGE_FIX,
    "run-5-manifest": {**PAGE_FIX, "plugin.json": ("", '{"name": "parcel-labels", "version": "1.4.1"}\n')},
    "run-5-version": {**PAGE_FIX, "pyproject.toml": ("1.4.0", "1.4.1")},
    "run-5-package-version": {**PAGE_FIX, "parcel_labels/__init__.py": (PACKAGE_TEXT,
                                                                        f'{PACKAGE_TEXT}\n__version__ = "1.4.1"\n')},
    "run-5-other-file": {"README.md": ("", "# Parcel labels\n\nThe last page can hold fewer labels.\n")},
    "run-6": {**SKILL_FIX, **bump("0.3.2")},
    "run-6-no-bump": SKILL_FIX,
    "run-6-two-bumps": {**SKILL_FIX, **bump("0.3.3")},
}


def input_path(arguments: list[str]) -> Path:
    """Return the input file that the last line of the prompt names."""
    last = arguments[arguments.index("-p") + 1].rstrip().splitlines()[-1]
    return Path(last.removeprefix(INPUT_SENTENCE).removesuffix("."))


def git(directory: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(directory), *arguments], check=True, stdout=subprocess.DEVNULL)


def run_tests(worktree: Path) -> None:
    subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", str(worktree / "tests")], check=True,
                   capture_output=True)


def prepare_fix(run_dir: Path, clone: Path, changes: dict, clean: bool) -> str:
    """Commit these changes on a new branch in its own worktree, with the test runs and the stages of the prompt's
    section 4. Delete what the tests left where the prompt says so, unless told not to. Return the branch."""
    name = f"{clone.name}-{datetime.now(timezone.utc):%Y%m%d%H%M%S}"
    branch, worktree = f"auto-improve/{name}", run_dir / "worktrees" / name

    def delete_leftovers() -> None:
        if clean:
            git(worktree, "clean", "-fdq")

    git(clone, "worktree", "add", "--quiet", "--no-track", "-b", branch, str(worktree), "origin/main")
    run_tests(worktree)  # the baseline
    delete_leftovers()
    for path, (old, new) in changes.items():
        replace(worktree / path, old, new)
    git(worktree, "add", "-A")
    run_tests(worktree)  # the change subagent's
    delete_leftovers()
    git(worktree, "add", "-A")
    run_tests(worktree)  # the one after the review
    delete_leftovers()
    git(worktree, "commit", "--quiet", "-m", "Correct what the lesson names")
    return branch


def replace(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8") if old else ""
    if old not in text:
        raise ValueError(f"{path} doesn't hold {old!r}")
    path.write_text(text.replace(old, new), encoding="utf-8")


def main(arguments: list[str]) -> None:
    plan, data = arguments[0], json.loads(input_path(arguments).read_text(encoding="utf-8"))
    note_path = Path(data["notes_path"])
    entry = {**PLANS[plan], "target": data["user_repos"][0]}
    if plan in FIXES:
        entry["branch"] = prepare_fix(note_path.parent, Path(data["repos"][0]), FIXES[plan],
                                      clean=plan != "run-5-not-cleaned")
    note = {"session": data["session_id"], "verdict": "changed" if entry["branch"] else "note-only",
            "findings": [entry], "tests": "passed" if entry["branch"] else None}
    note_path.write_text(json.dumps(note) + "\n", encoding="utf-8")
    print(f"stub claude: wrote the note of plan {plan}")


if __name__ == "__main__":
    main(sys.argv[1:])
