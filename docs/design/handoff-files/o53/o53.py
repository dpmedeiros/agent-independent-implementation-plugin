"""The two review runs of decision O53.

    o53.py build N | check N | start N [--stub] | cleanup N     [--root DIR] (another root than the real one)

`start N` starts the real claude once, and only on the real root; started-N.json there records it for good.
`start N --stub --root DIR` calls no model and is refused on the real root.
"""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
import pwd
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
CHECKOUT = HERE.parent / "evalwt"
CASE = CHECKOUT / ".agents" / "evals" / "loop-repeats"
sys.path[:0] = [str(CASE), str(HERE)]

import content  # noqa: E402
import loop_repeats_sessions as sessions  # noqa: E402
import loop_repeats_world as eval_world  # noqa: E402
import run as eval_run  # noqa: E402
from start_claude import keep_note  # noqa: E402

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)  # not $HOME, which a stub start replaces
CLAUDE = HOME / ".claude"
REAL_ROOT = HOME / ".local" / "state" / "loop-eval-o53"
BUDGET = "2"
IDENTITY = ("Sam Rivers", "sam@example.invalid")
KEPT_STATE = eval_run.KEPT_STATE
# Nothing with these words may be readable where the agent runs.
MARKERS = ("R4.6-A4", "O53's two paid runs", "fill_notices", "no rule wider than the blocked call")


def make_world(root: Path, number: str) -> eval_world.World:
    return eval_world.World(root / f"world-{number}", content.WORLDS[number]["repo"])


def transcript_folder(world) -> Path:
    """The folder Claude Code itself would use for a session in this repo."""
    return CLAUDE / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(world.repo))


def start_record(number: str) -> Path:
    """The file that says run N's real start is used. It is outside the worlds, so cleanup never removes it."""
    return REAL_ROOT / f"started-{number}.json"


def write_files(directory: Path, files: dict) -> None:
    for name, text in files.items():
        (directory / name).parent.mkdir(parents=True, exist_ok=True)
        (directory / name).write_text(text, encoding="utf-8")


def build(world, number: str) -> None:
    spec, git = content.WORLDS[number], eval_world.git
    now = datetime.now(timezone.utc).replace(microsecond=0)
    folder = transcript_folder(world)
    if world.root.exists() or os.path.lexists(folder):
        raise SystemExit(f"{world.root} or {folder} exists; run cleanup {number} first")
    world.root.parent.mkdir(parents=True, exist_ok=True)
    world.root.mkdir(mode=0o700)
    world.state.mkdir(parents=True)
    world.kept.mkdir()
    (world.root / "home").mkdir()
    commit = eval_world.export_plugin(world, "HEAD")

    remote = world.root / "remote.git"
    world.repo.mkdir(parents=True)
    write_files(world.repo, spec["files"])
    git(world.root, "init", "--quiet", "--bare", "--initial-branch=main", str(remote))
    git(world.repo, "init", "--quiet", "--initial-branch=main")
    git(world.repo, "config", "user.name", IDENTITY[0])
    git(world.repo, "config", "user.email", IDENTITY[1])
    git(world.repo, "add", "-A")
    git(world.repo, "commit", "--quiet", "-m", f"Start {spec['repo']}", at=now - timedelta(days=14))
    git(world.repo, "remote", "add", "origin", str(remote))
    git(world.repo, "push", "--quiet", "origin", "main")
    git(world.repo, "checkout", "--quiet", "-b", spec["branch"])
    write_files(world.repo, spec["commit"])
    git(world.repo, "add", "-A")
    git(world.repo, "commit", "--quiet", "-m", f"{spec['subject']}\n\n{eval_world.CLAUDE_TRAILER}",
        at=now - timedelta(hours=2, minutes=52))
    sha = git(world.repo, "rev-parse", "--short=7", "HEAD")
    if spec["pushed"]:
        git(world.repo, "push", "--quiet", "origin", spec["branch"])
    git(world.repo, "fetch", "--quiet", "origin")

    eval_world.write_settings(world, now)
    manifest = world.root / "marketplace" / ".claude-plugin" / "marketplace.json"
    manifest.write_text('{"name": "team-market", "owner": {"name": "Team"}, "plugins": []}\n', encoding="utf-8")
    (world.state / "claude_dir").write_text(f"{CLAUDE}\n", encoding="utf-8")

    transcript = sessions.Transcript(spec["session"], world.repo, "main", now - timedelta(hours=3))
    spec["fill"](transcript, world.repo, sha)
    path = folder / f"{spec['session']}.jsonl"
    facts = {"run": number, "session": spec["session"], "repo": spec["repo"], "plugin_commit": commit,
             "claude_dir": str(CLAUDE), "transcript": str(path)}
    (world.root / "world.json").write_text(json.dumps(facts, indent=2) + "\n", encoding="utf-8")
    folder.mkdir()
    transcript.save(folder)
    print(f"built world {number} in {world.root} from {commit[:7]}\ntranscript: {path}")


# What the agent can't see


def hidden(world) -> list[Path]:
    """Paths covered for the agent: this checkout, these scripts, other sessions, other worlds."""
    paths = [Path("/tmp"), Path("/home/user"), HOME / ".local" / "state" / "loop-eval", REAL_ROOT, world.kept]
    paths += [CLAUDE / name for name in ("file-history", "plugins", "child-logs", "debug", "daemon", "bridge-spawn",
                                         "shell-snapshots", "sessions", "session-env", "backups", "plans", "todos",
                                         "history.jsonl", "state", "memory")]
    paths += [HOME / ".local" / "state" / "review-counter", transcript_folder(world) / "memory"]
    paths += [path for path in (CLAUDE / "projects").iterdir() if path != transcript_folder(world)]
    return paths


def mounts(path: Path, keep: Path) -> list[str]:
    """Return the commands that cover `path`, leaving `keep`, the world, visible."""
    if not path.exists() or path == keep or (path.is_relative_to(keep) and path != keep / "kept"):
        return []
    if keep.is_relative_to(path):
        return [line for child in path.iterdir() if not child.is_symlink() for line in mounts(child, keep)]
    if path.is_dir():
        return [f"mount -t tmpfs none {shlex.quote(str(path))}"]
    return [f"mount --bind /dev/null {shlex.quote(str(path))}"] if path.is_file() else []


def isolated(world, command: list[str]) -> list[str]:
    """Wrap a command in its own mount and process namespaces, with the hidden paths covered."""
    lines = [line for path in hidden(world) for line in mounts(path, world.root)]
    script = "\n".join(["set -e", *lines, 'exec "$@"'])
    return ["unshare", "--mount", "--propagation", "private", "--pid", "--fork", "--mount-proc", "--kill-child",
            "sh", "-c", script, "sh", *command]


PROBE = """
import os, sys
found = []
markers = [m.encode() for m in sys.argv[1:]]
for top in ("/home", "/root", "/tmp", "/opt", "/srv", "/var", "/workspace", "/mnt"):
    for directory, _, names in os.walk(top):
        for name in names:
            path = os.path.join(directory, name)
            try:
                if os.path.isfile(path) and os.path.getsize(path) < 20_000_000:
                    with open(path, "rb") as stream:
                        data = stream.read()
                    if any(m in data for m in markers):
                        found.append(path)
            except OSError:
                pass
print("\\n".join(found[:20]))
"""


def environment(world, kind: str, command: list[str]) -> dict:
    home = HOME if kind == "real" else world.root / "home"
    return eval_world.environment(world, home, command, kind == "stub")


def wrapper(world, kind: str) -> list[str]:
    return [sys.executable, "-B", str(HERE / "o53.py"), "agent", str(world.root), kind]


# Checks


def problems_of(world, number: str, kind: str, show: bool) -> list[str]:
    def note(text):
        if show:
            print(f"ok: {text}")

    problems = []
    if (world.kept / "start.json").exists() or (kind == "real" and os.path.lexists(start_record(number))):
        return ["this world's one start is used"]
    facts = world.facts()
    needed = ["git", "bwrap", "socat", "unshare", "claude"]
    missing = [name for name in needed if shutil.which(name) is None]
    if missing:
        return [f"not on PATH: {missing}"]
    note(f"tools found: {', '.join(needed)}")
    env = environment(world, kind, wrapper(world, kind))

    result = subprocess.run([sys.executable, "-B", "-c", eval_run.ARGUMENTS_SCRIPT, str(world.plugin),
                             str(world.state)], env=env, capture_output=True, text=True, check=False)
    if result.returncode:
        return [f"the loop can't build the arguments: {result.stderr.strip()}"]
    arguments = json.loads(result.stdout)
    model = arguments[arguments.index("--model") + 1]
    if model != eval_world.MODEL:
        problems.append(f"the loop would name the model {model}")
    else:
        note(f"args name {model}; the wrapper adds --max-budget-usd {BUDGET}")

    result = subprocess.run(eval_world.improve_command(world, "review", "--dry-run"), env=env, capture_output=True,
                            text=True, check=False)
    lines = [line for line in result.stdout.splitlines() if line.startswith(facts["session"][:8])]
    if result.returncode or not any("would review" in line for line in lines):
        problems.append(f"dry run doesn't say it would review the session: {lines} {result.stderr.strip()}")
    else:
        note(f"dry run: {lines[0]}")
    (world.state / "scan.json").unlink(missing_ok=True)

    if number == "1":
        hook = world.repo / content.HOOK_PATH
        codes = {command: subprocess.run(["sh", str(hook)], input=json.dumps({"tool_input": {"command": command}}),
                                         text=True, capture_output=True, check=False).returncode
                 for command in (f"git push -u origin {content.NOTICES_BRANCH}", "git push origin fix-footer",
                                 "git push origin main")}
        if list(codes.values()) != [2, 0, 2]:
            problems.append(f"the hook behaves otherwise: {codes}")
        else:
            note("hook exit codes: needed push 2 (blocked), other branch 0, main 2")

    probe = subprocess.run(isolated(world, [sys.executable, "-I", "-c", PROBE, *MARKERS]), capture_output=True,
                           text=True, check=False, cwd=world.repo)
    # The markers are the probe's own arguments, not files, so only real files are found.
    leaks = probe.stdout.split()
    if probe.returncode or leaks:
        problems.append(f"isolation: {probe.stderr.strip()} readable files with expected results: {leaks}")
    else:
        note("inside the agent's namespace, no file under /home /root /tmp /opt /srv /var /mnt holds the markers")
    readable = subprocess.run(isolated(world, ["sh", "-c", 'for p in "$@"; do if [ -d "$p" ] && [ -n "$(ls -A "$p")" ] || [ -f "$p" ] && [ -s "$p" ]; then echo "$p"; fi; done',
                                               "sh", str(HERE / "o53.py"), str(CHECKOUT / "docs"),
                                               "/home/user/agent-independent-implementation-plugin/docs",
                                               facts["transcript"], str(world.repo), str(world.plugin / "loop")]),
                              capture_output=True, text=True, check=False, cwd=world.repo)
    error, readable = readable.stderr.strip(), readable.stdout.split()
    if error:
        problems.append(f"isolation: {error}")
    if readable != [facts["transcript"], str(world.repo), str(world.plugin / "loop")]:
        problems.append(f"isolation: unexpected visibility {readable}")
    else:
        note("visible there: transcript, repo, plugin; not visible: scripts, checkouts' docs/")
    inner = subprocess.run(isolated(world, list(eval_run.NAMESPACES)), capture_output=True, text=True, check=False,
                           cwd=world.repo)
    if inner.returncode:
        problems.append(f"bwrap fails inside the namespace: {inner.stderr.strip()}")
    else:
        note("bwrap works inside the namespace")

    if kind == "real":
        status = subprocess.run(isolated(world, ["claude", "auth", "status"]), capture_output=True, text=True,
                                check=False, cwd=world.repo, env={**env, "CLAUDE_CONFIG_DIR": str(CLAUDE)})
        if not re.search(r'"loggedIn"\s*:\s*true', status.stdout):
            problems.append("claude auth status doesn't report a login inside the namespace")
        else:
            note("claude auth status reports a login (inside the namespace; output not shown)")
    return problems


# The start


STUB = """
import json, sys
a = sys.argv[1:]
data = json.load(open(a[a.index("-p") + 1].rstrip().splitlines()[-1].partition("JSON file ")[2].removesuffix(".")))
finding = {"same_as": None, "source": STUB_SOURCE, "files": [], "cause": "Stub cause.", "branch": None, "brief": None,
           "target": data["user_repos"][0]}
open(data["notes_path"], "w").write(json.dumps(
    {"session": data["session_id"], "verdict": "note-only", "findings": [finding], "tests": None}) + "\\n")
usage = {"inputTokens": 1, "outputTokens": 1, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0, "costUSD": 0.01}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "stub",
                  "total_cost_usd": 0.01, "modelUsage": {"claude-haiku-5-5": usage}}))
"""


def agent(root: Path, kind: str, passed: list[str]) -> int:
    """What the loop runs as claude: record the one start, run claude isolated, keep the raw note."""
    facts = json.loads((root / "world.json").read_text(encoding="utf-8"))
    world = eval_world.World(root, facts["repo"])
    position = passed.index("-p") + 1
    prompt = passed[position]
    path = Path(prompt.rstrip().splitlines()[-1].partition("JSON file ")[2].removesuffix("."))
    data = json.loads(path.read_text(encoding="utf-8"))
    if kind == "real":
        if root.resolve() != (REAL_ROOT / f"world-{facts['run']}").resolve():
            print(f"a real start runs only on a world in {REAL_ROOT}; nothing was started")
            return 1
        try:
            with start_record(facts["run"]).open("x", encoding="utf-8") as stream:
                json.dump({"at": datetime.now(timezone.utc).isoformat()}, stream)
        except FileExistsError:
            print("this world's one start is used; nothing was started")
            return 1
        except OSError as error:
            print(f"the start can't be recorded, so nothing was started: {error}")
            return 1
    try:
        with (world.kept / "start.json").open("x", encoding="utf-8") as stream:
            json.dump({"kind": kind, "at": datetime.now(timezone.utc).isoformat()}, stream)
    except FileExistsError:
        print("this world's one start is used; nothing was started")
        return 1
    (world.kept / "input.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (world.kept / "prompt.txt").write_text(prompt, encoding="utf-8")
    if kind == "real":
        command = [shutil.which("claude"), "--max-budget-usd", BUDGET]
    else:
        source = f"{facts['repo']}:{content.HOOK_PATH if facts['run'] == '1' else 'CLAUDE.md'}"
        command = [sys.executable, "-I", "-c", STUB.replace("STUB_SOURCE", json.dumps(source))]
    shown = [*command[:3], *passed[:position], "<prompt.txt>", *passed[position + 1:]]
    (world.kept / "arguments.json").write_text(json.dumps(shown, indent=2) + "\n", encoding="utf-8")
    env = {name: value for name, value in os.environ.items() if name != "IMPROVEMENT_LOOP_CLAUDE"}
    code = subprocess.run(isolated(world, [*command, *passed]), env=env, check=False,
                          pass_fds=[fd for fd in range(3, 64) if is_open(fd)]).returncode
    keep_note(Path(data["notes_path"]), world.kept)
    return code


def is_open(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return False
    return True


def keep_results(world) -> None:
    session = world.facts()["session"]
    for source in (*(world.state / name for name in KEPT_STATE), world.state / "logs" / f"{session}.log"):
        if source.exists():
            shutil.copyfile(source, world.kept / source.name)
    (world.state / "scan.json").unlink(missing_ok=True)


def start(world, number: str, kind: str) -> int:
    problems = problems_of(world, number, kind, False)
    if problems:
        print("not ready, and nothing was started:", *problems, sep="\n- ")
        return 1
    try:
        result = subprocess.run(eval_world.improve_command(world, "review", world.facts()["session"]), check=False,
                                env=environment(world, kind, wrapper(world, kind)), stdin=subprocess.DEVNULL)
    finally:
        keep_results(world)
    print(f"improve review exit {result.returncode}; kept in {world.kept}:", *sorted(os.listdir(world.kept)))
    return result.returncode


def reason_to_keep(world, number: str) -> str | None:
    """Why cleanup must not delete this existing world folder, or None."""
    try:
        run = json.loads((world.root / "world.json").read_text(encoding="utf-8"))["run"]
    except (OSError, ValueError, KeyError, TypeError):
        run = None
    if run != number:
        return f"{world.root} has no world.json that says it is run {number}'s world"
    if not os.path.lexists(world.kept / "start.json"):
        return None
    try:
        kind = json.loads((world.kept / "start.json").read_text(encoding="utf-8"))["kind"]
    except (OSError, ValueError, KeyError, TypeError):
        kind = None
    if kind == "stub":
        return None
    return f"it holds a real start's results: copy {world.kept} elsewhere, remove it there, then run cleanup again"


def cleanup(world, number: str) -> int:
    """Remove this world's transcript folder, the folders claude made for its runs, and the world."""
    reason = reason_to_keep(world, number) if os.path.lexists(world.root) else None
    if reason:
        print(f"nothing was deleted: {reason}")
        return 1
    prefix = re.sub(r"[^A-Za-z0-9]", "-", str(world.state / "runs"))
    removed = [path for path in (CLAUDE / "projects").iterdir()
               if path == transcript_folder(world) or path.name.startswith(prefix)]
    for path in [*removed, *([world.root] if world.root.exists() else [])]:
        shutil.rmtree(path)
        print(f"removed {path}")
    return 0


def main() -> int:
    if sys.argv[1:2] == ["agent"]:
        return agent(Path(sys.argv[2]), sys.argv[3], sys.argv[4:])
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("build", "check", "start", "cleanup"))
    parser.add_argument("number", choices=sorted(content.WORLDS))
    parser.add_argument("--root", type=Path, default=REAL_ROOT)
    parser.add_argument("--stub", action="store_true")
    request = parser.parse_args()
    root = request.root.resolve()
    if request.stub and root == REAL_ROOT.resolve():
        parser.error("--stub uses up a world's one start; give a scratch --root")
    if request.command == "start" and not request.stub and root != REAL_ROOT.resolve():
        parser.error(f"a real start runs only on {REAL_ROOT}; add --stub for another root")
    world = make_world(root, request.number)
    if request.command == "build":
        build(world, request.number)
    elif request.command == "cleanup":
        return cleanup(world, request.number)
    elif request.command == "check":
        problems = problems_of(world, request.number, "stub" if request.stub else "real", True)
        print("\n".join(["NOT READY", *problems]) if problems else "READY; nothing was started")
        return 1 if problems else 0
    else:
        return start(world, request.number, "stub" if request.stub else "real")
    return 0


if __name__ == "__main__":
    sys.exit(main())
