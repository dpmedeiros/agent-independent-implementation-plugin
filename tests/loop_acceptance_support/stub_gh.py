"""Stand-in for the gh command, with a history of pull requests per head branch.

Each call appends {"argv", "cwd", "head_on_origin", "stdout_discarded", "clock"} to STUB_GH_LOG; `clock` is the integer
in the file IMPROVEMENT_LOOP_CLOCK names, or None. The remote side lives in local
bare repositories under FAKE_SSH_ROOT, found from the origin URL of the repository in the current directory.
Pull requests live in `<STUB_GH_LOG without suffix>.prs.json` as a list of
{"number", "head", "base", "state", "mergeCommit", "url", "headRefOid", "isCrossRepository"}; no "base" means main.
- STUB_GH_LOGIN: "none" stands for a gh without a login, "expired" for one whose stored token GitHub refuses. Without it
  gh is signed in. `auth token` reads the stored token offline, so it succeeds for an expired one; `pr` commands don't.
- `--repo`/`-R <owner>/<name>` picks the bare origin; without it, the origin of the current directory is used.
- `auth status` exits 0 only when signed in.
- `auth token --hostname github.com` prints STUB_GH_TOKEN, or `DEFAULT_TOKEN`, and exits 0 when a token is stored. For
  another host, or with none stored, it prints nothing on stdout and exits 1.
- `auth git-credential get` prints STUB_GH_CREDENTIAL, the lines git's credential protocol asks for, when it is set.
- `pr list --head <branch> --state all --json ...` prints a JSON list of that head's PRs, newest first.
- `pr view <branch> --json ...` prints the newest PR for the head, or the field selected with `-q`/`--jq`
  (`.state`, `.mergeCommit.oid`); it exits 1 when the head has no PR.
- `pr create ... --head <branch> [--base=<branch>]` fails when the head already has a same-repository PR. Otherwise it
  records whether the branch was already on the origin and opens a PR whose headRefOid is the origin branch's commit.
- `pr merge <branch> --squash` squashes the head's open same-repository PR onto its base in the bare origin
  and marks it MERGED.
  The origin branch is deleted only with `--delete-branch`. STUB_GH_MERGE_EXIT sets the exit code after a
  successful merge. With `--match-head-commit <sha>` it refuses, merging nothing, unless <sha> is the PR's head.
- `pr view`/`pr merge` accept a PR URL in place of the branch; it stands for that PR's head.
- STUB_GH_FAIL_ON: a command such as "pr list" that exits 1 without doing anything.
- STUB_GH_HOOK: a JSON object {"on": <command>, "argv": [...]}. The first call of that command runs argv to the end
  before it does anything itself, and writes {"returncode", "stdout", "stderr"} to `<STUB_GH_LOG without
  suffix>.hook.json`, so a caller can act at a known point of a ship.

Ship's check reads (N6 and O69 of Release 5) answer from `<STUB_GH_LOG without suffix>.script.json`, when it is there:
{"views": [reply, ...], "permissions": reply, "workflows": reply, "merge": reply}.
- `pr view ... --json ...statusCheckRollup` takes the next of `views` and repeats the last. Without one: the PR's head,
  `mergeStateStatus` CLEAN and one check run that succeeded.
- `api --hostname github.com repos/<owner>/<name>/actions/permissions` and `.../actions/workflows?per_page=100` take
  `permissions` and `workflows`. Without one: Actions is on and the repo has no workflow.
A reply is an object. It first does, in this order: `run` (a command, run to its end, whose result is appended to
`<STUB_GH_LOG without suffix>.runs.json`), `move_head` (the PRs' head becomes this sha), `remove` (delete this file, such
as the `gh` on PATH) and `sleep` (seconds). Then it answers: `fail` (print the text on stderr and exit 1), `raw` (print
the text), `body` (print it as JSON), or, for a view, the default changed by `rollup`, `state`, `head` and `omit` (a
list of fields to leave out).
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

HOOK_SECONDS = 20
DEFAULT_TOKEN = "stub-gh-stored-token"
VALUED_FLAGS = {
    "--json", "-q", "--jq", "--head", "--base", "--title", "--body", "--state", "--limit", "-L",
    "-t", "-b", "-H", "-B", "-R", "-s", "--repo", "--match-head-commit", "--hostname",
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
        joined = next((item for item in argv if name.startswith("--") and item.startswith(f"{name}=")), None)
        if joined is not None:
            return joined.removeprefix(f"{name}=")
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


GREEN = {"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}


def beside_log(suffix):
    return Path(os.environ["STUB_GH_LOG"]).with_suffix(suffix)


def script():
    path = beside_log(".script.json")
    return json.loads(path.read_text()) if path.exists() else {}


def act(reply):
    """Do what a scripted reply does before it answers. Return the exit code when it fails or prints text, else None."""
    if "run" in reply:
        result = subprocess.run(reply["run"], capture_output=True, text=True, timeout=HOOK_SECONDS, check=False,
                                stdin=subprocess.DEVNULL)
        with open(beside_log(".runs.json"), "a", encoding="utf-8") as runs:
            runs.write(json.dumps({"returncode": result.returncode, "stderr": result.stderr}) + "\n")
    if "move_head" in reply:
        save_prs([{**pr, "headRefOid": reply["move_head"]} for pr in load_prs()])
    if "remove" in reply:
        Path(reply["remove"]).unlink()
    time.sleep(reply.get("sleep", 0))
    if "fail" in reply:
        print(reply["fail"], file=sys.stderr)
        return 1
    if "raw" in reply:
        print(reply["raw"])
        return 0
    return None


def next_view_reply():
    views = script().get("views")
    if not views:
        return {}
    count = beside_log(".views-read")
    with open(count, "a", encoding="utf-8") as handle:
        handle.write("x")
    return views[min(count.stat().st_size, len(views)) - 1]


def view_checks(head, bare):
    reply = next_view_reply()
    ended = act(reply)
    if ended is not None:
        return ended
    matches = prs_for(head)
    if not matches:
        print(f"no pull requests found for branch \"{head}\"", file=sys.stderr)
        return 1
    document = {"headRefOid": reply.get("head", matches[0]["headRefOid"] or origin_branch_commit(bare, head)),
                "mergeStateStatus": reply.get("state", "CLEAN"), "statusCheckRollup": reply.get("rollup", [GREEN])}
    for name in reply.get("omit", []):
        del document[name]
    print(json.dumps(document))
    return 0


def api(arguments):
    kind = "permissions" if arguments[-1].endswith("/actions/permissions") else "workflows"
    default = {"permissions": {"enabled": True}, "workflows": {"total_count": 0, "workflows": []}}[kind]
    reply = script().get(kind, {})
    ended = act(reply)
    if ended is not None:
        return ended
    print(json.dumps(reply.get("body", default)))
    return 0


def clock():
    path = os.environ.get("IMPROVEMENT_LOOP_CLOCK")
    return int(Path(path).read_text()) if path else None


def create(bare, head, base):
    prs = load_prs()
    existing = [pr for pr in prs_for(head) if not pr.get("isCrossRepository")]
    if existing:
        print(f"a pull request for branch \"{head}\" already exists: {existing[0]['url']}", file=sys.stderr)
        return 1
    number = len(prs) + 1
    url = f"https://github.com/example/pull/{number}"
    head_oid = origin_branch_commit(bare, head)
    prs.append({"number": number, "head": head, "base": base, "state": "OPEN", "mergeCommit": None,
                "url": url, "headRefOid": head_oid, "isCrossRepository": False})
    save_prs(prs)
    print(url)
    return 0


def merge(bare, head, delete_branch, expected):
    reply = script().get("merge", {})
    ended = act(reply)
    if ended is not None:
        return ended
    prs = load_prs()
    open_prs = [
        pr for pr in prs if pr["head"] == head and pr["state"] == "OPEN" and not pr.get("isCrossRepository")
    ]
    if not open_prs:
        print(f"no open pull request for branch \"{head}\"", file=sys.stderr)
        return 1
    if expected and expected != (open_prs[0]["headRefOid"] or origin_branch_commit(bare, head)):
        print("GraphQL: Head branch was modified. Review and try the merge again.", file=sys.stderr)
        return 1
    tree = git("--git-dir", str(bare), "rev-parse", f"{open_prs[0]['headRefOid']}^{{tree}}")
    target = f"refs/heads/{open_prs[0].get('base', 'main')}"
    parent = git("--git-dir", str(bare), "rev-parse", target)
    commit = git("--git-dir", str(bare), "commit-tree", tree, "-p", parent, "-m", f"Squash {head}")
    git("--git-dir", str(bare), "update-ref", target, commit)
    if delete_branch:
        git("--git-dir", str(bare), "update-ref", "-d", f"refs/heads/{head}")
    open_prs[0].update(state="MERGED", mergeCommit=commit)
    save_prs(prs)
    return int(os.environ.get("STUB_GH_MERGE_EXIT", "0"))


def stdout_is_discarded():
    return os.fstat(1).st_rdev == os.stat(os.devnull).st_rdev


def log_call(argv, head_on_origin):
    entry = {"argv": argv, "cwd": os.getcwd(), "head_on_origin": head_on_origin,
             "stdout_discarded": stdout_is_discarded(), "clock": clock()}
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


def print_token(login, host):
    if login == "none" or host != "github.com":
        print(f"no oauth token found for {host}", file=sys.stderr)
        return 1
    print(os.environ.get("STUB_GH_TOKEN", DEFAULT_TOKEN))
    return 0


def login_problem(command, login):
    """What gh says about a `pr` command that its login can't run, or None."""
    if login is None or not command.startswith(("pr ", "api ")):
        return None
    return {"none": "To get started with GitHub CLI, please run:  gh auth login",
            "expired": "HTTP 401: Bad credentials (https://api.github.com/graphql)\nTry authenticating with:  "
                       "gh auth login"}[login]


def respond(command, arguments, bare, head):
    login = os.environ.get("STUB_GH_LOGIN")
    if command == os.environ.get("STUB_GH_FAIL_ON"):
        print(f"{command} failed for the test", file=sys.stderr)
        return 1
    problem = login_problem(command, login)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    if command == "auth status":
        return 1 if login else 0
    if command == "auth token":
        return print_token(login, option(arguments, "--hostname", "-h"))
    if command == "auth git-credential":
        print(os.environ.get("STUB_GH_CREDENTIAL", "") if arguments[2:3] == ["get"] else "")
        return 0
    if command == "pr list":
        return list_prs(head)
    if command == "pr view":
        if "statusCheckRollup" in (option(arguments, "--json") or ""):
            return view_checks(head, bare)
        return view(head, arguments)
    if arguments[:1] == ["api"]:
        return api(arguments)
    if command == "pr create":
        return create(bare, head, option(arguments, "--base", "-B") or "main")
    if command == "pr merge":
        return merge(bare, head, "--delete-branch" in arguments, option(arguments, "--match-head-commit"))
    return 0


arguments = sys.argv[1:]
command = " ".join(arguments[:2])
bare_repository = origin_bare(arguments)
head = option(arguments, "--head", "-H") if command in ("pr create", "pr list") else positional_branch(arguments)
head = next((pr["head"] for pr in load_prs() if pr["url"] == head), head)
log_call(arguments, origin_branch_commit(bare_repository, head) is not None if command == "pr create" else None)
run_hook_once(command)
sys.exit(respond(command, arguments, bare_repository, head))
