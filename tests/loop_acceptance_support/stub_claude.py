"""Stand-in for the claude command that the worker runs.

The review's input is `input.json` in the working directory. Only when there is no such file, as under 0.4.1's worker,
it is the last fenced json block of the `-p` prompt.

Each run appends one JSON line to STUB_CLAUDE_RECORD with:
- its argv, environment, cwd, pid, parent pid and `session`: the input's session id, or `fix:<item id>` for a fix run,
  whose input has `mode` "fix" and no session
- `input`: the parsed input object, or {} when there is none; `input_file`: whether it came from input.json; `prompt`:
  the `-p` argument as it is
- `starts`: the lines of `<state>/starts.jsonl` as strings, [] when it is missing. `<state>` is
  `$XDG_STATE_HOME/improvement-loop`
- the entries of its GH_CONFIG_DIR
- `clones`: for each path in the input's `repos`, its raw `remote.origin.url`, local `user.name` and
  `user.email`, and every ref with its sha, read with the real git while the run is in progress; also `head_ref`
  (None when HEAD is detached), `head_sha`, its `remotes`, whether it is `shallow`, and `files`, the text of each
  top-level regular file
- `lock`: `<state>/worker.lock` as JSON, or None
- `run_files`: each regular file under the run directory, outside the clones and at most 1 MiB, by its relative path, with its bytes
  read as latin-1 so that they survive as they are
- `stdout`: what its standard output is: whether it is a `regular` file, its count of `links` (0 when no path names
  it), its permission `mode`, and whether it is `also_stderr`

A `claude plugin ...` call is no run. It appends one JSON line to `<STUB_CLAUDE_RECORD>.plugin` with its `argv`, `cwd`,
`env`, `stdin` (all it could read), `stdin_is_null` and `own_group`, and then answers from STUB_CLAUDE_PLUGIN, a JSON
object whose keys are `marketplace-update`, `update` or `update <id>`. A value is {"answer": <object>, "output": <text
instead of it>, "noise": <text before it>, "exit": <code>, "sleep": <seconds>, "child_pid_file": <path>}, each
optional. Without a value a marketplace update is ok, and a plugin update goes from 1.2.3 to 1.2.4 at user scope.

It prints a marker to stdout and to stderr, and goes on when stderr can't be written, as on a full disk. Optional behavior, all from the environment, where a fix run's session id
is `fix:<item id>`:
- STUB_CLAUDE_EXIT_CODES: a JSON object mapping a session id to the exit code for that session.
- STUB_CLAUDE_STDOUT: a JSON object mapping a session id to {"file": <path>} and optionally "size". Instead of the
  marker, stdout gets that file's bytes, written before the gate and the sleep. "size" then extends stdout, a regular
  file, to that many bytes without writing them.
- STUB_CLAUDE_NOTE: a JSON object mapping a session id to a list of note lines. Each line that is a string
  is written as is; any other value is written as JSON. They go to the input's `notes_path`.
- STUB_CLAUDE_COMMIT: a JSON object {"branch": <name>, "files": {path: content}}, or a list of them. In the first
  clone of `repos`, the stub commits the files on that new branch off origin/main, as the agent would. "repo" picks
  the clone with that directory name instead, "gitlinks" ({path: sha}) also points submodules at commits,
  "absent_blobs" ({path: sha}) adds files whose blob the clone only seems to have, so that whoever fetches the branch
  gets a tree that names a blob it was never given, "shallow_tip" (true) lists the new commit in the clone's
  `.git/shallow`, as an agent that wrote its own tip there would, "packfile_uri" ({"path": <a file of the commit>,
  "uri": <url>}) sets the clone's `uploadpack.blobPackfileUri` so that its upload-pack offers that file's blob as a
  packfile at the URL to a fetch that asks for one, "worktree" (true) makes the commit in a linked worktree of the
  clone, "append" ({path: text}) adds text to the end of files and "deleted" ([path]) removes files, "orphan" (true)
  gives the commit no parent, "session" limits the commit to that session's run, and empty
  "files" leave the new branch at origin/main.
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
- STUB_CLAUDE_LINK: a JSON object {"on": <session id>, "path": <path under .git>, "target": <path>} and optionally
  "without_branch": <branch>. After its commits, the stub deletes that branch of the first clone, if named, and then
  makes that file of the clone a symlink to the target, as an agent could to a file its sandbox denies.
- STUB_CLAUDE_TRANSCRIPT=1: write a transcript of the run itself, as Claude Code does, under `projects/` of the
  Claude directory, with the run directory as its first `cwd` and the first of `user_repos` as its second. Its path is
  added as a line to `<STUB_CLAUDE_RECORD>.transcripts`.
- STUB_CLAUDE_SLEEP: seconds to wait after recording, so a caller can observe a long run.
- STUB_CLAUDE_KILL_PARENT: a JSON list of session ids. For these sessions the stub, after its other work and its gate,
  kills the `improve` that started it with SIGKILL and exits. It first waits, for at most HOLDER_SECONDS, until
  `worker.lock` names the stub as the agent, and it kills only the process that `worker.lock` names.
  The stub holds the run lock until it exits, so a caller waits for the lock before the next run.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time
import uuid

GATE_SECONDS = 30
HOLDER_SECONDS = 10
RUN_FILE_BYTES = 1024 * 1024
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


def read_input(prompt):
    """The review's input, and whether it came from input.json."""
    path = Path("input.json")
    if not path.is_file():
        return block_from_prompt(prompt), False
    found = json_file(path)
    return found if isinstance(found, dict) else {}, True


def session_key(data):
    """The run's session id, or `fix:<item id>` for a fix run, which has no session."""
    if data.get("mode") != "fix":
        return data.get("session_id")
    item = data.get("item")
    return f"fix:{item.get('id') if isinstance(item, dict) else item}"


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


def run_files(directory):
    found = {}
    for folder, subfolders, names in os.walk(directory):
        subfolders[:] = [name for name in subfolders if not os.path.exists(os.path.join(folder, name, ".git"))]
        for name in names:
            path = Path(folder) / name
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= RUN_FILE_BYTES:
                found[str(path.relative_to(directory))] = path.read_bytes().decode("latin-1")
    return found


def gh_config_entries():
    config = os.environ.get("GH_CONFIG_DIR")
    return sorted(os.listdir(config)) if config and os.path.isdir(config) else None


def lines_of(path):
    try:
        return path.read_text(encoding="utf-8").split("\n")
    except OSError:
        return []


def state_directory():
    return Path(os.environ.get("XDG_STATE_HOME", "/nonexistent")) / "improvement-loop"


def describe_stdout():
    """What standard output is, for the record."""
    out, errors = os.fstat(1), os.fstat(2)
    return {"regular": stat.S_ISREG(out.st_mode), "links": out.st_nlink, "mode": stat.S_IMODE(out.st_mode),
            "also_stderr": (out.st_dev, out.st_ino) == (errors.st_dev, errors.st_ino)}


def print_output(session):
    """The marker, or the bytes a test chose for this run's standard output."""
    chosen = json.loads(os.environ.get("STUB_CLAUDE_STDOUT", "{}")).get(session)
    if chosen is None:
        print(f"stub-claude-stdout {session}")
        return
    data = Path(chosen["file"]).read_bytes()
    while data:
        data = data[os.write(1, data):]
    if "size" in chosen:
        os.ftruncate(1, chosen["size"])


def print_error_marker(session):
    try:
        os.write(2, f"stub-claude-stderr {session}\n".encode("utf-8"))
    except OSError:
        pass


def record_run(argv, data, from_file):
    state = state_directory()
    repos = data.get("repos") if isinstance(data.get("repos"), list) else []
    entry = {
        "argv": argv, "env": dict(os.environ), "cwd": os.getcwd(), "pid": os.getpid(), "ppid": os.getppid(),
        "session": session_key(data), "input": data, "input_file": from_file, "prompt": prompt_argument(argv),
        "starts": lines_of(state / "starts.jsonl"), "gh_config_entries": gh_config_entries(),
        "lock": json_file(state / "worker.lock"), "clones": {str(repo): describe_clone(repo) for repo in repos},
        "stdout": describe_stdout(), "run_files": run_files(Path.cwd()),
    }
    with open(os.environ["STUB_CLAUDE_RECORD"], "a", encoding="utf-8") as record:
        record.write(json.dumps(entry) + "\n")
    return entry


def write_note(data):
    notes = json.loads(os.environ.get("STUB_CLAUDE_NOTE", "{}")).get(session_key(data))
    if notes is None or not data.get("notes_path"):
        return
    with open(data["notes_path"], "a", encoding="utf-8") as note:
        for line in notes:
            note.write((line if isinstance(line, str) else json.dumps(line)) + "\n")


def valid_note(data):
    if data.get("mode") == "fix":
        return {"item": data["item"]["id"], "verdict": "note-only", "branch": None, "reason": "valid but unusual",
                "tests": None}
    return {"session": data["session_id"], "verdict": "clean", "cause": "valid but unusual"}


def write_unusual_note(data):
    kind = json.loads(os.environ.get("STUB_CLAUDE_NOTE_KIND", "{}")).get(session_key(data))
    if not kind or not data.get("notes_path"):
        return
    path = Path(data["notes_path"])
    valid = json.dumps(valid_note(data)) + "\n"
    if kind == "symlink":
        target = Path(os.environ["STUB_CLAUDE_RECORD"] + ".note-target")
        target.write_text(valid, encoding="utf-8")
        path.symlink_to(target)
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "large":
        path.write_text("x" * (70 * 1024) + "\n" + valid, encoding="utf-8")


def commit_if_requested(data):
    requests = json.loads(os.environ.get("STUB_CLAUDE_COMMIT", "null")) or []
    for request in [requests] if isinstance(requests, dict) else requests:
        clone = requested_clone(request, data)
        if clone is not None:
            commit_branch(clone, request)


def requested_clone(request, data):
    """The clone a commit request names, or None when the request is for another session or no clone matches."""
    if request.get("session", session_key(data)) != session_key(data):
        return None
    clones = [Path(repo) for repo in data.get("repos") or []]
    return next((clone for clone in clones if request.get("repo", clone.name) == clone.name), None)


def pretend_to_have(clone, sha):
    """Put another object's bytes where the clone would keep this one. Git sends those bytes under their own name."""
    source = clone / ".git" / "agent-blob"
    source.write_text(f"Not {sha}\n", encoding="utf-8")
    other = git(clone, "hash-object", "-w", str(source))
    objects = clone / ".git" / "objects"
    target = objects / sha[:2] / sha[2:]
    target.parent.mkdir(exist_ok=True)
    target.write_bytes((objects / other[:2] / other[2:]).read_bytes())


def offer_blob_as_packfile_uri(clone, path, uri):
    """Have the clone's upload-pack name a URL for a file's blob, as an agent that edits its own configuration could."""
    blob = git(clone, "rev-parse", f"HEAD:{path}")
    git(clone, "config", "uploadpack.allowSidebandAll", "true")
    git(clone, "config", "uploadpack.blobPackfileUri", f"{blob} {'1' * 40} {uri}")


def linked_worktree(clone, branch):
    """Check the branch out in a new linked worktree beside the clone, as the prompt has the agent do."""
    worktree = clone.parent.parent / f"worktree-{clone.name}"
    git(clone, "worktree", "add", "-q", "-b", branch, str(worktree), "origin/main")
    return worktree


def change_files(clone, request):
    for relative, text in request.get("append", {}).items():
        with open(clone / relative, "ab") as file:
            file.write(text.encode("utf-8"))
    for relative in request.get("deleted", []):
        (clone / relative).unlink()


def commit_branch(clone, request):
    main_clone = clone
    if request.get("worktree"):
        clone = linked_worktree(clone, request["branch"])
    elif request.get("orphan"):
        git(clone, "switch", "-q", "--orphan", request["branch"])
    else:
        git(clone, "switch", "-q", "-c", request["branch"], "origin/main")
    change_files(clone, request)
    for relative, content in request["files"].items():
        path = clone / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    git(clone, "add", "-A")
    for path, sha in request.get("gitlinks", {}).items():
        git(clone, "update-index", "--cacheinfo", f"160000,{sha},{path}")
    for path, sha in request.get("absent_blobs", {}).items():
        pretend_to_have(clone, sha)
        git(clone, "update-index", "--add", "--cacheinfo", f"100644,{sha},{path}")
    message = main_clone / ".git" / "agent-message"
    message.write_bytes(b"Agent change\n" + (b"m" * 63 + b"\n") * (request.get("message_mib", 0) * 16384))
    git(clone, "-c", "commit.gpgsign=false", "commit", "-q", "-F", str(message))
    with open(os.environ["STUB_CLAUDE_RECORD"] + ".commits", "a", encoding="utf-8") as record:
        record.write(json.dumps({"branch": request["branch"], "sha": git(clone, "rev-parse", "HEAD")}) + "\n")
    if request.get("packfile_uri"):
        offer_blob_as_packfile_uri(clone, request["packfile_uri"]["path"], request["packfile_uri"]["uri"])
    if request.get("shallow_tip"):
        with open(clone / ".git" / "shallow", "a", encoding="utf-8") as shallow:
            shallow.write(git(clone, "rev-parse", "HEAD") + "\n")


def block_file_if_requested(data):
    request = json.loads(os.environ.get("STUB_CLAUDE_FIFO", "null"))
    if request and request["on"] == session_key(data):
        path = Path(data["repos"][0]) / ".git" / request["path"]
        path.unlink(missing_ok=True)
        os.mkfifo(path)


def link_file_if_requested(data):
    request = json.loads(os.environ.get("STUB_CLAUDE_LINK", "null"))
    if not request or request["on"] != session_key(data):
        return
    clone = Path(data["repos"][0])
    if request.get("without_branch"):
        git(clone, "update-ref", "-d", f"refs/heads/{request['without_branch']}")
    path = clone / ".git" / request["path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    path.symlink_to(request["target"])


def write_own_transcript(data):
    if os.environ.get("STUB_CLAUDE_TRANSCRIPT") != "1":
        return
    claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path(os.environ["HOME"]) / ".claude")
    own_id = str(uuid.uuid4())
    path = claude_dir / "projects" / re.sub(r"[^A-Za-z0-9]", "-", os.getcwd()) / f"{own_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    folders = [os.getcwd(), *(data.get("user_repos") or [])[:1]]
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


def holder_naming_this_agent():
    """Read worker.lock until it names this process as the agent, which `improve` writes once the agent has started."""
    deadline = time.monotonic() + HOLDER_SECONDS
    while True:
        holder = json_file(state_directory() / "worker.lock")
        if isinstance(holder, dict) and holder.get("agent_pid") == os.getpid():
            return holder
        if time.monotonic() >= deadline:
            sys.exit(f"stub claude: after {HOLDER_SECONDS} seconds worker.lock doesn't name it as the agent, so it "
                     f"kills nothing: {holder}")
        time.sleep(0.02)


def kill_parent_if_requested(entry):
    if entry["session"] not in json.loads(os.environ.get("STUB_CLAUDE_KILL_PARENT", "[]")):
        return
    if holder_naming_this_agent().get("pid") != entry["ppid"] or os.getppid() != entry["ppid"]:
        sys.exit("stub claude: its parent isn't the improve that holds the run lock, so it kills nothing")
    os.kill(entry["ppid"], signal.SIGKILL)


def answer_plugin(argv):
    marketplace = argv[1:2] == ["marketplace"]
    entry = {"argv": argv, "cwd": os.getcwd(), "env": dict(os.environ), "stdin": sys.stdin.read(),
             "stdin_is_null": os.fstat(0).st_rdev == os.stat(os.devnull).st_rdev,
             "own_group": os.getpgrp() == os.getpid()}
    with open(os.environ["STUB_CLAUDE_RECORD"] + ".plugin", "a", encoding="utf-8") as record:
        record.write(json.dumps(entry) + "\n")
    replies = json.loads(os.environ.get("STUB_CLAUDE_PLUGIN", "{}"))
    kind = "marketplace-update" if marketplace else "update"
    default = {"answer": {"command": "marketplace-update", "outcome": "ok", "marketplace": argv[-1]} if marketplace
               else {"command": "update", "outcome": "ok", "plugin": argv[-1], "pluginId": argv[-1], "scope": "user",
                     "updateOutcome": "updated", "oldVersion": "1.2.3", "newVersion": "1.2.4"}}
    reply = replies.get(f"{kind} {argv[-1]}", replies.get(kind, default))
    if "child_pid_file" in reply:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        Path(reply["child_pid_file"]).write_text(str(child.pid), encoding="utf-8")
    time.sleep(reply.get("sleep", 0))
    sys.stdout.write(reply.get("noise", ""))
    print(reply["output"] if "output" in reply else json.dumps(reply.get("answer", default["answer"])))
    return reply.get("exit", 0)


arguments = sys.argv[1:]
if arguments[:1] == ["plugin"]:
    sys.exit(answer_plugin(arguments))
review_input, is_file = read_input(prompt_argument(arguments))
session_id = session_key(review_input)
own_record = record_run(arguments, review_input, is_file)
print_output(session_id)
print_error_marker(session_id)
write_note(review_input)
write_unusual_note(review_input)
commit_if_requested(review_input)
block_file_if_requested(review_input)
link_file_if_requested(review_input)
write_own_transcript(review_input)
leave_background_child()
leave_escaped_child()
wait_at_gate(session_id)
kill_parent_if_requested(own_record)
time.sleep(float(os.environ.get("STUB_CLAUDE_SLEEP", "0")))
sys.exit(json.loads(os.environ.get("STUB_CLAUDE_EXIT_CODES", "{}")).get(session_id, 0))
