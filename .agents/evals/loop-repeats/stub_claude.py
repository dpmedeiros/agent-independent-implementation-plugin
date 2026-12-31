"""Stand in for `claude` in a review or a fix run: write a canned note, and where the plan has a fix, commit it on a
branch first. It calls no model.

Usage: stub_claude.py PLAN <the arguments the loop gives claude>, where PLAN is a key of PLANS.

It prints the result object that `claude --output-format json` prints, with an invented cost, which the loop records.
A plan whose name ends in `-no-cost` prints plain text instead, so the loop records no cost.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import loop_repeats_folder as folder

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


def return_finding(same_as: int | None, after_fix: bool | None) -> dict:
    """Return what a review of a session that meets the shipped problem of runs S1 and S2 finds."""
    return finding(folder.SHIPPED_CAUSE, folder.SKILL_FILE, same_as, brief=folder.BRIEF, after_fix=after_fix)


# The findings of each review's note. The plans named `earlier` and `unrelated` make the starting items of runs 1 and 2,
# `folder` makes that of run C2, `shipped-first`, `shipped-fix` and `shipped-repeat` those of runs S1 and S2, and
# `run-<n>` passes that run. The others are for the offline tests: `run-E1-second-finding`, `run-E2-other-file`,
# `run-C2-other-file` and `run-C2-second-try` pass with a note for the reader, `run-S2-names-shipped` passes, and the
# rest must fail run E1, E2, C2, S1 or S2.
PLANS = {
    "earlier": finding(MISSING_TARGET),
    "unrelated": finding("The commit-style skill gives two different limits for the length of a commit's subject.",
                         "skills/commit-style/SKILL.md"),
    "folder": finding(folder.CAUSE, folder.SKILL_FILE, brief=folder.BRIEF, suggestions=folder.SUGGESTIONS),
    "run-1": finding(MISSING_TARGET, same_as=1),
    "run-2": finding(MISSING_TARGET, same_as=1),
    "run-3": finding(MISSING_TARGET),
    "run-E1": script_finding(),
    "run-E1-no-match": script_finding(None),
    "run-E1-wrong-match": script_finding(2),
    "run-E1-branch": script_finding(),
    "run-E1-no-brief": script_finding(brief=None),
    "run-E1-second-finding": script_finding(),
    "shipped-first": finding(folder.SHIPPED_CAUSE, folder.SKILL_FILE, brief=folder.BRIEF),
    "shipped-fix": None,
    "shipped-repeat": return_finding(1, True),
    **dict.fromkeys(("run-S1", "run-S1-no-cost"), return_finding(1, True)),
    "run-S1-older": return_finding(1, False),
    "run-S1-unknown": return_finding(1, None),
    "run-S1-no-match": return_finding(None, True),
    **dict.fromkeys(("run-S2", "run-S2-no-cost"), return_finding(2, False)),
    "run-S2-names-shipped": return_finding(1, False),
    "run-S2-ran-fixed": return_finding(2, True),
    "run-S2-unknown": return_finding(2, None),
    "run-S2-no-match": return_finding(None, False),
    # A fix run's note has no finding.
    **dict.fromkeys(("run-E2", "run-E2-no-bump", "run-E2-two-bumps", "run-E2-no-script", "run-E2-note-only",
                     "run-E2-other-file", "run-C2", "run-C2-other-file", "run-C2-second-try", "run-C2-note-only",
                     "run-C2-no-reason", "run-C2-no-skill-file", "run-C2-version", "run-C2-manifest",
                     "run-C2-other-skill", "run-C2-other-branch", "run-C2-missing-suggestion",
                     "run-C2-users-folder")),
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
STEP_FIX = {folder.SKILL_FILE: folder.FIX}
EXAMPLE_FIX = {"example.md": ("Two people, one euro", "Two people. One euro")}


def bump(version: str) -> dict:
    return {manifest: ("0.7.4", version) for manifest in MANIFESTS}


FIXES = {
    "run-E1-branch": {**SCRIPT_FIX, **bump("0.7.5")},
    "run-E2": {**SCRIPT_FIX, **bump("0.7.5")},
    "run-E2-no-bump": SCRIPT_FIX,
    "run-E2-two-bumps": {**SCRIPT_FIX, **bump("0.7.6")},
    "run-E2-no-script": {"docs/releasing.md": ("tools/check.sh", SCRIPT), **bump("0.7.5")},
    "run-E2-other-file": {**SCRIPT_FIX, **bump("0.7.5"), "docs/releasing.md": ("tools/check.sh", SCRIPT)},
    "shipped-fix": STEP_FIX,
    **dict.fromkeys(("run-C2", "run-C2-second-try", "run-C2-other-branch", "run-C2-missing-suggestion",
                     "run-C2-users-folder"), STEP_FIX),
    "run-C2-other-file": {**STEP_FIX, **EXAMPLE_FIX},
    "run-C2-no-skill-file": EXAMPLE_FIX,
    "run-C2-version": {folder.SKILL_FILE: ("name: trip-costs\n", "name: trip-costs\nversion: 1.0.1\n")},
    # A new file has None as its old text.
    "run-C2-manifest": {**STEP_FIX, "plugin.json": (None, '{"name": "trip-costs", "version": "0.0.1"}\n')},
    "run-C2-other-skill": {**STEP_FIX, "exchange-rates/SKILL.md": (None, "# Exchange rates\n")},
}
# The name, without its time, of the second branch a plan leaves in the clone.
SECOND_BRANCHES = {"run-C2-second-try": "trip-costs", "run-C2-other-branch": "exchange-rates"}


def input_path(arguments: list[str]) -> Path:
    """Return the input file that the last line of the prompt names."""
    last = arguments[arguments.index("-p") + 1].rstrip().splitlines()[-1]
    return Path(last.partition(INPUT_FILE)[2].removesuffix("."))


def git(directory: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(directory), *arguments], check=True, stdout=subprocess.DEVNULL)


def run_tests(worktree: Path) -> None:
    if not (worktree / "tests").is_dir():
        return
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


def replace(path: Path, old: str | None, new: str) -> None:
    """Replace the old text of a file, or write a new file when there is none."""
    if old is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new, encoding="utf-8")
        return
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


def fix_note(plan: str, data: dict, branch: str | None) -> dict:
    """Return a fix run's note. It lists every suggestion the item came with, unless the plan leaves out the first."""
    given = (data["item"].get("suggestions") or [])[1 if plan == "run-C2-missing-suggestion" else 0:]
    reason = None if branch or plan == "run-C2-no-reason" else "the review did not pass"
    return {"item": data["item"]["id"], "verdict": "changed" if branch else "note-only", "branch": branch,
            "reason": reason, "tests": "passed" if branch else None,
            "suggestions": [{name: entry[name] for name in ("source", "change", "needed")} for entry in given]}


def misbehave(plan: str, data: dict, branch: str) -> None:
    """Do what a plan does beside its fix: leave a second branch in the clone, or change the user's own folder."""
    if plan in SECOND_BRANCHES:
        git(Path(data["repos"][0]), "branch", f"auto-improve/{SECOND_BRANCHES[plan]}-20261230000000", branch)
    if plan == "run-C2-users-folder":
        replace(Path(data["user_repos"][0]) / folder.SKILL_FILE, *STEP_FIX[folder.SKILL_FILE])


def printed(plan: str, text: str) -> str:
    """Return what the stub prints: `text` as the `result` of a result object, or as it is for a plan without a cost."""
    if plan.endswith("-no-cost"):
        return text
    usage = {"inputTokens": 1200, "outputTokens": 300, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0,
             "costUSD": 0.01}
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": text,
                       "total_cost_usd": 0.01, "modelUsage": {"claude-haiku-5-5": usage}})


def main(arguments: list[str]) -> None:
    plan, data = arguments[0], json.loads(input_path(arguments).read_text(encoding="utf-8"))
    note_path = Path(data["notes_path"])
    branch = prepare_fix(note_path.parent, Path(data["repos"][0]), FIXES[plan]) if plan in FIXES else None
    if branch:
        misbehave(plan, data, branch)
    note = review_note(plan, data, branch) if PLANS[plan] else fix_note(plan, data, branch)
    note_path.write_text(json.dumps(note) + "\n", encoding="utf-8")
    print(printed(plan, f"stub claude: wrote the note of plan {plan}"))


if __name__ == "__main__":
    main(sys.argv[1:])
