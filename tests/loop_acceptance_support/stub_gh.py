"""Stand-in for the gh command, with a history of pull requests per head branch.

Each call appends {"argv", "cwd", "head_on_origin"} to STUB_GH_LOG. The remote side lives in local bare
repositories under FAKE_SSH_ROOT, found from the origin URL of the repository in the current directory.
Pull requests live in `<STUB_GH_LOG without suffix>.prs.json` as a list of
{"number", "head", "state", "mergeCommit", "url", "headRefOid", "isCrossRepository"}.
- `--repo`/`-R <owner>/<name>` picks the bare origin; without it, the origin of the current directory is used.
- `auth status` exits with STUB_GH_AUTH_EXIT (default 0).
- `auth git-credential get` prints STUB_GH_CREDENTIAL, the lines git's credential protocol asks for, when it is set.
- `pr list --head <branch> --state all --json ...` prints a JSON list of that head's PRs, newest first.
- `pr view <branch> --json ...` prints the newest PR for the head, or the field selected with `-q`/`--jq`
  (`.state`, `.mergeCommit.oid`); it exits 1 when the head has no PR.
- `pr create ... --head <branch>` fails when the head already has a same-repository PR. Otherwise it records whether the
  branch was already on the origin and opens a PR whose headRefOid is the origin branch's commit.
- `pr merge <branch> --squash` squashes the head's open same-repository PR onto main in the bare origin and
  marks it MERGED.
  The origin branch is deleted only with `--delete-branch`. STUB_GH_MERGE_EXIT sets the exit code after a
  successful merge.
- `pr view`/`pr merge` accept a PR URL in place of the branch; it stands for that PR's head.
- STUB_GH_FAIL_ON: a command such as "pr list" that exits 1 without doing anything.
- STUB_GH_HOOK: a JSON object {"on": <command>, "argv": [...]}. The first call of that command runs argv to the end
  before it does anything itself, and writes {"returncode", "stdout", "stderr"} to `<STUB_GH_LOG without
  suffix>.hook.json`, so a caller can act at a known point of a ship.
"""

import json
import os
from pathlib import Path
import subprocess
import sys

HOOK_SECONDS = 20
VALUED_FLAGS = {
    "--json", "-q", "--jq", "--head", "--base", "--title", "--body", "--state", "--limit", "-L",
    "-t", "-b", "-H", "-B", "-R", "-s", "--repo",
}


def git(*arguments, cwd=None):
    result = subprocess.run(
        [os.environ["FAKE_SSH_GIT"], *arguments], cwd=cwd, capture_output=True, text=True, check=False
    )
    return result.stdout.strip() if result.returncode == 0 else None


def origin_bare(argv):
    repo = option(argv, "--repo", "-R")
    if repo:
        return Path(os.environ["FAKE_SSH_ROOT"]) / f"{repo}.git"
    url = git("remote", "get-url", "origin", cwd=os.getcwd())
    if url is None or ":" not in url:
        return None
    return Path(os.environ["FAKE_SSH_ROOT"]) / url.split(":", 1)[1].lstrip("/")


def option(argv, *names):
    for name in names:
        if name in argv and argv.index(name) + 1 < len(argv):
            return argv[argv.index(name) + 1]
    return None


def positional_branch(argv):
    """Return the first positional argument after the subcommand, skipping flags and their values."""
    remaining = argv[2:]
    index = 0
    while index < len(remaining):
        item = remaining[index]
        if item in VALUED_FLAGS:
            index += 2
            continue
        if not item.startswith("-"):
            return item
        index += 1
    return None


def origin_branch_commit(bare, branch):
    if bare is None or branch is None:
        return None
    return git("--git-dir", str(bare), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")


def prs_file():
    return Path(os.environ["STUB_GH_LOG"]).with_suffix(".prs.json")


def load_prs():
    return json.loads(prs_file().read_text()) if prs_file().exists() else []


def save_prs(prs):
    prs_file().write_text(json.dumps(prs))


def public_view(pr):
    merge_commit = {"oid": pr["mergeCommit"]} if pr["mergeCommit"] else None
    return {
        "number": pr["number"], "state": pr["state"], "mergeCommit": merge_commit, "url": pr["url"],
        "headRefOid": pr["headRefOid"], "headRefName": pr["head"],
        "isCrossRepository": bool(pr.get("isCrossRepository")),
    }


def prs_for(head):
    return [pr for pr in reversed(load_prs()) if pr["head"] == head]


def list_prs(head):
    print(json.dumps([public_view(pr) for pr in prs_for(head)]))
    return 0


def view(head, argv):
    matches = prs_for(head)
    if not matches:
        print(f"no pull requests found for branch \"{head}\"", file=sys.stderr)
        return 1
    pr = matches[0]
    query = option(argv, "-q", "--jq")
    selections = {".state": pr["state"], ".mergeCommit.oid": pr["mergeCommit"] or ""}
    print(selections.get(query, "") if query else json.dumps(public_view(pr)))
    return 0


def create(bare, head):
    prs = load_prs()
    existing = [pr for pr in prs_for(head) if not pr.get("isCrossRepository")]
    if existing:
        print(f"a pull request for branch \"{head}\" already exists: {existing[0]['url']}", file=sys.stderr)
        return 1
    number = len(prs) + 1
    url = f"https://github.com/example/pull/{number}"
    head_oid = origin_branch_commit(bare, head)
    prs.append({"number": number, "head": head, "state": "OPEN", "mergeCommit": None, "url": url,
                "headRefOid": head_oid, "isCrossRepository": False})
    save_prs(prs)
    print(url)
    return 0


def merge(bare, head, delete_branch):
    prs = load_prs()
    open_prs = [
        pr for pr in prs if pr["head"] == head and pr["state"] == "OPEN" and not pr.get("isCrossRepository")
    ]
    if not open_prs:
        print(f"no open pull request for branch \"{head}\"", file=sys.stderr)
        return 1
    tree = git("--git-dir", str(bare), "rev-parse", f"{open_prs[0]['headRefOid']}^{{tree}}")
    parent = git("--git-dir", str(bare), "rev-parse", "refs/heads/main")
    commit = git("--git-dir", str(bare), "commit-tree", tree, "-p", parent, "-m", f"Squash {head}")
    git("--git-dir", str(bare), "update-ref", "refs/heads/main", commit)
    if delete_branch:
        git("--git-dir", str(bare), "update-ref", "-d", f"refs/heads/{head}")
    open_prs[0].update(state="MERGED", mergeCommit=commit)
    save_prs(prs)
    return int(os.environ.get("STUB_GH_MERGE_EXIT", "0"))


def log_call(argv, head_on_origin):
    entry = {"argv": argv, "cwd": os.getcwd(), "head_on_origin": head_on_origin}
    with open(os.environ["STUB_GH_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps(entry) + "\n")


def run_hook_once(command):
    hook = json.loads(os.environ.get("STUB_GH_HOOK", "null"))
    output = Path(os.environ["STUB_GH_LOG"]).with_suffix(".hook.json")
    if not hook or hook["on"] != command or output.exists():
        return
    try:
        result = subprocess.run(hook["argv"], capture_output=True, text=True, timeout=HOOK_SECONDS, check=False)
        document = {"returncode": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
    except subprocess.TimeoutExpired:
        document = {"returncode": None, "stdout": "", "stderr": f"no exit within {HOOK_SECONDS} seconds"}
    output.write_text(json.dumps(document))


def respond(command, arguments, bare, head):
    if command == os.environ.get("STUB_GH_FAIL_ON"):
        print(f"{command} failed for the test", file=sys.stderr)
        return 1
    if command == "auth status":
        return int(os.environ.get("STUB_GH_AUTH_EXIT", "0"))
    if command == "auth git-credential":
        print(os.environ.get("STUB_GH_CREDENTIAL", "") if arguments[2:3] == ["get"] else "")
        return 0
    if command == "pr list":
        return list_prs(head)
    if command == "pr view":
        return view(head, arguments)
    if command == "pr create":
        return create(bare, head)
    if command == "pr merge":
        return merge(bare, head, "--delete-branch" in arguments)
    return 0


arguments = sys.argv[1:]
command = " ".join(arguments[:2])
bare_repository = origin_bare(arguments)
head = option(arguments, "--head", "-H") if command in ("pr create", "pr list") else positional_branch(arguments)
head = next((pr["head"] for pr in load_prs() if pr["url"] == head), head)
log_call(arguments, origin_branch_commit(bare_repository, head) is not None if command == "pr create" else None)
run_hook_once(command)
sys.exit(respond(command, arguments, bare_repository, head))
