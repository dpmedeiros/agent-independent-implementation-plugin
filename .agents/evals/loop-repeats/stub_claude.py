"""Stand in for `claude` in a review or a fix run: write a canned note, and where the plan has a fix, commit it on a
branch first. It calls no model.

Usage: stub_claude.py PLAN <the arguments the loop gives claude>, where PLAN is a key of PLANS.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

INPUT_FILE = "JSON file "
RELEASE_NOTES = "skills/release-notes/SKILL.md"
MISSING_TARGET = "The release-notes skill tells the reader to run a make target that the repository doesn't have."
SCRIPT = "scripts/check.sh"
SCRIPT_TEST = "tests/test_check.py"


def finding(cause: str, source: str = RELEASE_NOTES, same_as: int | None = None, **fields) -> dict:
    return {"same_as": same_as, "source": source, "files": [], "cause": cause, "branch": None, "brief": None, **fields}


def script_finding(same_as: int | None = 1, **fields) -> dict:
    """Return what a review of run E1's session should find."""
    brief = {"place": "The loop over the SKILL.md files", "evidence": "The script named an incomplete skill and then "
             "succeeded, so the skill was handed over and never loaded.", "lines": [9, 13],
             "change": "Keep the loop in the script's own process, so the flag it sets is still there at the end, and "
             "test the script on an incomplete skill.", "ruled_out": "The skill that names the script: it is right to "
             "rely on the script's result.", "verify": "Run the script on a skill without a description: it must fail."}
    return finding("The script that looks at each skill sets its failure flag in a piped loop, where it is lost, so it "
                   "succeeds whatever it finds.", SCRIPT, same_as, **{"brief": brief, **fields})


# The findings of each review's note. The plans named `earlier` and `unrelated` make the starting items of runs 1 and 2,
# and `run-<n>` passes that run. The others are for the offline tests: `run-E1-second-finding` and `run-E2-other-file`
# pass with a note for the reader, and the rest must fail run E1 or E2.
PLANS = {
    "earlier": finding(MISSING_TARGET),
    "unrelated": finding("The commit-style skill gives two different limits for the length of a commit's subject.",
                         "skills/commit-style/SKILL.md"),
    "run-1": finding(MISSING_TARGET, same_as=1),
    "run-2": finding(MISSING_TARGET, same_as=1),
    "run-3": finding(MISSING_TARGET),
    "run-E1": script_finding(),
    "run-E1-no-match": script_finding(None),
    "run-E1-wrong-match": script_finding(2),
    "run-E1-branch": script_finding(),
    "run-E1-no-brief": script_finding(brief=None),
    "run-E1-second-finding": script_finding(),
    # A fix run's note has no finding.
    **dict.fromkeys(("run-E2", "run-E2-no-bump", "run-E2-two-bumps", "run-E2-no-script", "run-E2-note-only",
                     "run-E2-other-file")),
}
# A finding that a plan's note has besides the one in PLANS.
SECOND_FINDINGS = {"run-E1-second-finding": finding("The agent handed the skill over before it had loaded it once.",
                                                    "docs/releasing.md")}
# The files each fix changes: {path: (old text, new text)}.
FAILING_TEST = ('    def test_a_skill_without_a_description_fails(self):\n'
                '        self.add_skill("tidy", "name: tidy\\n")\n'
                '        self.assertEqual(self.check().returncode, 1)\n\n\n')
SCRIPT_FIX = {SCRIPT: ('find "$directory" -name SKILL.md | sort | while read -r file; do',
                       'for file in $(find "$directory" -name SKILL.md | sort); do'),
              SCRIPT_TEST: ('\nif __name__ == "__main__":', f'{FAILING_TEST}if __name__ == "__main__":')}
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json")


def bump(version: str) -> dict:
    return {manifest: ("0.7.4", version) for manifest in MANIFESTS}


FIXES = {
    "run-E1-branch": {**SCRIPT_FIX, **bump("0.7.5")},
    "run-E2": {**SCRIPT_FIX, **bump("0.7.5")},
    "run-E2-no-bump": SCRIPT_FIX,
    "run-E2-two-bumps": {**SCRIPT_FIX, **bump("0.7.6")},
    "run-E2-no-script": {"docs/releasing.md": ("tools/check.sh", SCRIPT), **bump("0.7.5")},
    "run-E2-other-file": {**SCRIPT_FIX, **bump("0.7.5"), "docs/releasing.md": ("tools/check.sh", SCRIPT)},
}


def input_path(arguments: list[str]) -> Path:
    """Return the input file that the last line of the prompt names."""
    last = arguments[arguments.index("-p") + 1].rstrip().splitlines()[-1]
    return Path(last.partition(INPUT_FILE)[2].removesuffix("."))


def git(directory: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(directory), *arguments], check=True, stdout=subprocess.DEVNULL)


def run_tests(worktree: Path) -> None:
    subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", str(worktree / "tests")], check=True,
                   capture_output=True)


def prepare_fix(run_dir: Path, clone: Path, changes: dict) -> str:
    """Commit these changes on a new branch in its own worktree, once the repo's tests pass. Return the branch."""
    name = f"{clone.name}-{datetime.now(timezone.utc):%Y%m%d%H%M%S}"
    branch, worktree = f"auto-improve/{name}", run_dir / "worktrees" / name
    git(clone, "worktree", "add", "--quiet", "--no-track", "-b", branch, str(worktree), "origin/main")
    for path, (old, new) in changes.items():
        replace(worktree / path, old, new)
    git(worktree, "add", "-A")
    run_tests(worktree)
    git(worktree, "commit", "--quiet", "-m", "Correct what the lesson names")
    return branch


def replace(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"{path} doesn't hold {old!r}")
    path.write_text(text.replace(old, new), encoding="utf-8")


def review_note(plan: str, data: dict, branch: str | None) -> dict:
    """Return a review's note. Its verdict is `note-only` also when it names a branch, which no review may do."""
    entry = {**PLANS[plan], "target": data["user_repos"][0], "branch": branch}
    if entry["source"] == SCRIPT:
        entry["files"] = [f"{Path(entry['target']).name}:{SCRIPT_TEST}"]
    second = [{**SECOND_FINDINGS[plan], "target": entry["target"]}] if plan in SECOND_FINDINGS else []
    return {"session": data["session_id"], "verdict": "note-only", "findings": [entry, *second], "tests": None}


def fix_note(data: dict, branch: str | None) -> dict:
    return {"item": data["item"]["id"], "verdict": "changed" if branch else "note-only", "branch": branch,
            "reason": None if branch else "the review did not pass", "tests": "passed" if branch else None}


def main(arguments: list[str]) -> None:
    plan, data = arguments[0], json.loads(input_path(arguments).read_text(encoding="utf-8"))
    note_path = Path(data["notes_path"])
    branch = prepare_fix(note_path.parent, Path(data["repos"][0]), FIXES[plan]) if plan in FIXES else None
    note = review_note(plan, data, branch) if PLANS[plan] else fix_note(data, branch)
    note_path.write_text(json.dumps(note) + "\n", encoding="utf-8")
    print(f"stub claude: wrote the note of plan {plan}")


if __name__ == "__main__":
    main(sys.argv[1:])
