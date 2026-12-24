"""Stand-in for the claude command that the worker runs.

Each run appends one JSON line to STUB_CLAUDE_RECORD with:
- its argv, environment, cwd, pid, parent pid and session id (from the last fenced json block of the `-p` prompt)
- the entries of its GH_CONFIG_DIR
- the names in `<state>/queue` and `<state>/queue/processing`, where `<state>` is
  `$XDG_STATE_HOME/improvement-loop`
- `clones`: for each path in the block's `repos`, its raw `remote.origin.url`, local `user.name` and
  `user.email`, and every ref with its sha, read with the real git while the run is in progress; also `head_ref`
  (None when HEAD is detached), `head_sha`, its `remotes`, whether it is `shallow`, and `files`, the text of each
  top-level regular file
- `active_run` and `lock`: `<state>/active_run.json` and `<state>/worker.lock` as JSON, or None

It prints a marker to stdout and to stderr. Optional behavior, all from the environment:
- STUB_CLAUDE_EXIT_CODES: a JSON object mapping a session id to the exit code for that session.
- STUB_CLAUDE_ENQUEUE: a JSON object {"on": <session id>, "source": <file>, "target": <file>}. When the
  run is for that session and the source still exists, the source is moved (renamed) to the target before
  the stub exits, so it happens once. With "stamp": true, the moved item's `queued_at` is first set to the
  current UTC time, as the SessionEnd hook would set it when the session ends again during the run.
- STUB_CLAUDE_NOTE: a JSON object mapping a session id to a list of note lines. Each line that is a string
  is written as is; any other value is written as JSON. They go to the block's `notes_path`.
- STUB_CLAUDE_COMMIT: a JSON object {"branch": <name>, "files": {path: content}}, or a list of them. In the first
  clone of `repos`, the stub commits the files on that new branch off origin/main, as the agent would. "repo" picks
  the clone with that directory name instead, "gitlinks" ({path: sha}) also points submodules at commits, "session"
  limits the commit to that session's run, and empty "files" leave the new branch at origin/main.
- STUB_CLAUDE_GATE: a JSON object {"ready": <file>, "release": <file>}, with an optional "on": <session id>. After
  its other work the stub creates the ready file, then waits until the release file exists, for at most
  GATE_SECONDS, so a caller can act at a known point of the run.
- STUB_CLAUDE_CHILD_PID_FILE: start a background child in the stub's process group that sleeps for a
  minute, and write its pid to this file, so a caller can check that the worker kills the group.
- STUB_CLAUDE_NOTE_KIND: a JSON object mapping a session id to "symlink", "fifo" or "large". Instead of a
  plain note, `notes_path` becomes a symlink to a file holding a valid note, a FIFO with no writer, or a
  file whose valid note line comes only after 70 KiB of padding.
- STUB_CLAUDE_ESCAPED_CHILD_PID_FILE: start a child in a new session (outside the stub's process group) that
  keeps every inherited descriptor and sleeps for a minute; write its pid to this file.
- STUB_CLAUDE_FIFO: a JSON object {"on": <session id>, "path": <path under .git>}. After its commits, the stub puts
  a FIFO with no writer in place of that file of the first clone.
- STUB_CLAUDE_TRANSCRIPT=1: write a transcript of the run itself, as Claude Code does, under `projects/` of the
  Claude directory, with the run directory as its first `cwd` and the first of `user_repos` as its second. Its path is
  added as a line to `<STUB_CLAUDE_RECORD>.transcripts`.
- STUB_CLAUDE_SLEEP: seconds to wait after recording, so a caller can observe a long run.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

GATE_SECONDS = 30
FENCED_JSON = re.compile(r"```json\s*\n(.*?)\n\s*```", re.DOTALL)


def prompt_argument(argv):
    if "-p" not in argv:
        return None
    position = argv.index("-p")
    return argv[position + 1] if position + 1 < len(argv) else None


def block_from_prompt(prompt):
    blocks = FENCED_JSON.findall(prompt or "")
    if not blocks:
        return {}
    try:
        block = json.loads(blocks[-1])
    except ValueError:
        return {}
    return block if isinstance(block, dict) else {}


def git(clone, *arguments):
    result = subprocess.run(
        [os.environ.get("FAKE_SSH_GIT", "git"), "-C", str(clone), *arguments], capture_output=True, text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def describe_clone(clone):
    refs = git(clone, "for-each-ref", "--format=%(refname) %(objectname)") or ""
    return {
        "exists": Path(clone).is_dir(),
        "origin_url": git(clone, "config", "--get", "remote.origin.url"),
        "user_name": git(clone, "config", "--local", "--get", "user.name"),
        "user_email": git(clone, "config", "--local", "--get", "user.email"),
        "refs": dict(line.split(" ", 1) for line in refs.splitlines() if line),
        "head_ref": git(clone, "symbolic-ref", "--quiet", "HEAD"),
        "head_sha": git(clone, "rev-parse", "--verify", "--quiet", "HEAD"),
        "remotes": (git(clone, "remote") or "").split(),
        "shallow": git(clone, "rev-parse", "--is-shallow-repository") == "true",
        "files": top_level_files(Path(clone)),
    }


def top_level_files(clone):
    paths = clone.iterdir() if clone.is_dir() else ()
    return {path.name: path.read_text(encoding="utf-8", errors="replace") for path in paths
            if path.is_file() and not path.is_symlink()}


def json_file(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def gh_config_entries():
    config = os.environ.get("GH_CONFIG_DIR")
    return sorted(os.listdir(config)) if config and os.path.isdir(config) else None


def names_in(directory):
    return sorted(path.name for path in directory.iterdir() if path.is_file()) if directory.is_dir() else None


def record_run(argv, block):
    state = Path(os.environ.get("XDG_STATE_HOME", "/nonexistent")) / "improvement-loop"
    queue = state / "queue"
    repos = block.get("repos") if isinstance(block.get("repos"), list) else []
    entry = {
        "argv": argv, "env": dict(os.environ), "cwd": os.getcwd(), "pid": os.getpid(), "ppid": os.getppid(),
        "session": block.get("session_id"), "gh_config_entries": gh_config_entries(),
        "queue_entries": names_in(queue), "processing_entries": names_in(queue / "processing"),
        "active_run": json_file(state / "active_run.json"), "lock": json_file(state / "worker.lock"),
        "clones": {str(repo): describe_clone(repo) for repo in repos},
    }
    with open(os.environ["STUB_CLAUDE_RECORD"], "a", encoding="utf-8") as record:
        record.write(json.dumps(entry) + "\n")


def enqueue_if_requested(session):
    request = json.loads(os.environ.get("STUB_CLAUDE_ENQUEUE", "null"))
    if request and request["on"] == session and Path(request["source"]).exists():
        if request.get("stamp"):
            item = json.loads(Path(request["source"]).read_text(encoding="utf-8"))
            item["queued_at"] = datetime.now(timezone.utc).isoformat()
            Path(request["source"]).write_text(json.dumps(item), encoding="utf-8")
        os.replace(request["source"], request["target"])


def write_note(block):
    notes = json.loads(os.environ.get("STUB_CLAUDE_NOTE", "{}")).get(block.get("session_id"))
    if notes is None or not block.get("notes_path"):
        return
    with open(block["notes_path"], "a", encoding="utf-8") as note:
        for line in notes:
            note.write((line if isinstance(line, str) else json.dumps(line)) + "\n")


def write_unusual_note(block):
    kind = json.loads(os.environ.get("STUB_CLAUDE_NOTE_KIND", "{}")).get(block.get("session_id"))
    if not kind or not block.get("notes_path"):
        return
    path = Path(block["notes_path"])
    valid = json.dumps({"session": block["session_id"], "verdict": "clean", "cause": "valid but unusual"}) + "\n"
    if kind == "symlink":
        target = Path(os.environ["STUB_CLAUDE_RECORD"] + ".note-target")
        target.write_text(valid, encoding="utf-8")
        path.symlink_to(target)
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "large":
        path.write_text("x" * (70 * 1024) + "\n" + valid, encoding="utf-8")


def commit_if_requested(block):
    requests = json.loads(os.environ.get("STUB_CLAUDE_COMMIT", "null")) or []
    for request in [requests] if isinstance(requests, dict) else requests:
        clone = requested_clone(request, block)
        if clone is not None:
            commit_branch(clone, request)


def requested_clone(request, block):
    """The clone a commit request names, or None when the request is for another session or no clone matches."""
    if request.get("session", block.get("session_id")) != block.get("session_id"):
        return None
    clones = [Path(repo) for repo in block.get("repos") or []]
    return next((clone for clone in clones if request.get("repo", clone.name) == clone.name), None)


def commit_branch(clone, request):
    git(clone, "switch", "-q", "-c", request["branch"], "origin/main")
    for relative, content in request["files"].items():
        path = clone / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    git(clone, "add", "-A")
    for path, sha in request.get("gitlinks", {}).items():
        git(clone, "update-index", "--cacheinfo", f"160000,{sha},{path}")
    message = clone / ".git" / "agent-message"
    message.write_bytes(b"Agent change\n" + (b"m" * 63 + b"\n") * (request.get("message_mib", 0) * 16384))
    git(clone, "-c", "commit.gpgsign=false", "commit", "-q", "-F", str(message))
    with open(os.environ["STUB_CLAUDE_RECORD"] + ".commits", "a", encoding="utf-8") as record:
        record.write(json.dumps({"branch": request["branch"], "sha": git(clone, "rev-parse", "HEAD")}) + "\n")


def block_file_if_requested(block):
    request = json.loads(os.environ.get("STUB_CLAUDE_FIFO", "null"))
    if request and request["on"] == block.get("session_id"):
        path = Path(block["repos"][0]) / ".git" / request["path"]
        path.unlink(missing_ok=True)
        os.mkfifo(path)


def write_own_transcript(block):
    if os.environ.get("STUB_CLAUDE_TRANSCRIPT") != "1":
        return
    claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path(os.environ["HOME"]) / ".claude")
    own_id = str(uuid.uuid4())
    path = claude_dir / "projects" / re.sub(r"[^A-Za-z0-9]", "-", os.getcwd()) / f"{own_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    folders = [os.getcwd(), *(block.get("user_repos") or [])[:1]]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    lines = [{"type": kind, "timestamp": now, "cwd": folder, "sessionId": own_id, "uuid": str(uuid.uuid4()),
              "message": {"role": kind, "content": "Triage this session."}}
             for kind in ("user", "assistant") for folder in folders]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    with open(os.environ["STUB_CLAUDE_RECORD"] + ".transcripts", "a", encoding="utf-8") as record:
        record.write(f"{path}\n")


def wait_at_gate(session):
    gate = json.loads(os.environ.get("STUB_CLAUDE_GATE", "null"))
    if not gate or gate.get("on", session) != session:
        return
    Path(gate["ready"]).touch()
    # The caller is another process that shares only files with this one, so the wait polls until its deadline.
    deadline = time.monotonic() + GATE_SECONDS
    while not Path(gate["release"]).exists() and time.monotonic() < deadline:
        time.sleep(0.02)


def leave_escaped_child():
    pid_file = os.environ.get("STUB_CLAUDE_ESCAPED_CHILD_PID_FILE")
    if not pid_file:
        return
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=False,
                             start_new_session=True)
    Path(pid_file).write_text(str(child.pid), encoding="utf-8")


def leave_background_child():
    pid_file = os.environ.get("STUB_CLAUDE_CHILD_PID_FILE")
    if not pid_file:
        return
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    Path(pid_file).write_text(str(child.pid), encoding="utf-8")


arguments = sys.argv[1:]
session_block = block_from_prompt(prompt_argument(arguments))
session_id = session_block.get("session_id")
record_run(arguments, session_block)
print(f"stub-claude-stdout {session_id}")
print(f"stub-claude-stderr {session_id}", file=sys.stderr)
enqueue_if_requested(session_id)
write_note(session_block)
write_unusual_note(session_block)
commit_if_requested(session_block)
block_file_if_requested(session_block)
write_own_transcript(session_block)
leave_background_child()
leave_escaped_child()
wait_at_gate(session_id)
time.sleep(float(os.environ.get("STUB_CLAUDE_SLEEP", "0")))
sys.exit(json.loads(os.environ.get("STUB_CLAUDE_EXIT_CODES", "{}")).get(session_id, 0))
