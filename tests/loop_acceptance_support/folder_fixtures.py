"""Folders the loop tracks without git, and the stores it keeps for them (part C of Release 4.3).

A test gives the files of a folder or a commit as {path: content}. A content is text or bytes, a pair (mode, content)
when the file isn't 0644, or None for a file that goes. A store is built here with plain git commands, in the form
that K11 and K36 give it, so a test can start from a prepared fix without running a review.
"""

import json
import os
from pathlib import Path
import stat
import subprocess

from loop_sandbox import REAL_GIT

LOOP_NAME, LOOP_EMAIL = "Improvement loop", "improvement-loop@example.invalid"
SNAPSHOT = "refs/remotes/origin/main"
BACKUP_REFS = "refs/improvement-loop/backups"
TEMPORARY = ".improve-tmp"
MIB = 1024 * 1024


def mode_and_bytes(content):
    mode, content = content if isinstance(content, tuple) else (0o644, content)
    return mode, content.encode("utf-8") if isinstance(content, str) else content


def write_folder(folder, files):
    """Write these files with exactly these permission bits."""
    for relative, content in files.items():
        path = Path(folder) / relative
        if content is None:
            path.unlink()
            continue
        mode, data = mode_and_bytes(content)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(mode)


def as_entries(files):
    """What `entries_of` gives for a folder that holds exactly these files."""
    return {path: mode_and_bytes(content) for path, content in files.items() if content is not None}


def entries_of(folder, git=False):
    """Every entry of a folder but its plain folders, by path: a file's permission bits and bytes, a link's target, or
    another entry's type. `.git` at the top is left out unless `git`."""
    found = {}
    for directory, folders, files in os.walk(folder):
        if not git and Path(directory) == Path(folder) and ".git" in folders:
            folders.remove(".git")
        for name in [*files, *(name for name in folders if os.path.islink(os.path.join(directory, name)))]:
            path = Path(directory, name)
            status = path.lstat()
            if stat.S_ISREG(status.st_mode):
                entry = (stat.S_IMODE(status.st_mode), path.read_bytes())
            else:
                entry = os.readlink(path) if path.is_symlink() else stat.S_IFMT(status.st_mode)
            found[str(path.relative_to(folder))] = entry
    return found


# Stores


def store_path(sandbox, name):
    return sandbox.state / "folders" / f"{name}.git"


def store_git(sandbox, store, *arguments, data=None, code=0, **env):
    """Run the real git in a store and return its output's bytes."""
    result = subprocess.run([REAL_GIT, "-C", str(store), *arguments], input=data, capture_output=True, timeout=60,
                            env=sandbox.env(**env), check=False)
    if result.returncode != code:
        raise RuntimeError(f"git {' '.join(arguments)} exited {result.returncode}: {result.stderr!r}")
    return result.stdout


def create_store(sandbox, name):
    """An empty store as adding a folder leaves it (K11)."""
    store = store_path(sandbox, name)
    store.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    store_git(sandbox, sandbox.root, "init", "-q", "--bare", "--template=", "-b", "main", str(store))
    with open(store / "config", "a", encoding="utf-8") as config:
        config.write(f"[gc]\n\tauto = 0\n[user]\n\tname = {LOOP_NAME}\n\temail = {LOOP_EMAIL}\n")
    return store


def commit_to_store(sandbox, store, ref, files, parent=None):
    """Point the ref at a new commit that makes these changes to its parent, or that has no parent and holds only
    these files. Return its sha."""
    identity = f"{LOOP_NAME} <{LOOP_EMAIL}> 1767225600 +0000".encode()
    parts = [b"commit %s\ncommitter %s\ndata 9\nA change.\n" % (ref.encode(), identity)]
    parts += [f"from {parent}\n".encode()] if parent else []
    for path, content in files.items():
        quoted = json.dumps(path, ensure_ascii=False).encode("utf-8")
        if content is None:
            parts.append(b"D %s\n" % quoted)
            continue
        mode, data = mode_and_bytes(content)
        git_mode = b"100755" if mode & 0o100 else b"100644"
        parts.append(b"M %s inline %s\ndata %d\n%s\n" % (git_mode, quoted, len(data), data))
    store_git(sandbox, store, "fast-import", "--quiet", "--force", data=b"".join(parts))
    return store_sha(sandbox, store, ref)


def store_sha(sandbox, store, name):
    return store_git(sandbox, store, "rev-parse", "--verify", f"{name}^{{commit}}").decode().strip()


def store_refs(sandbox, store, prefix="refs/"):
    lines = store_git(sandbox, store, "for-each-ref", "--format=%(refname) %(objectname)", prefix).decode()
    return dict(line.split(" ") for line in lines.splitlines())


def has_object(sandbox, store, sha):
    result = subprocess.run([REAL_GIT, "-C", str(store), "cat-file", "-e", sha], env=sandbox.env(),
                            capture_output=True, timeout=60, check=False)
    return result.returncode == 0


def tree_files(sandbox, store, commit):
    """The files of a commit in the form `as_entries` gives, with git's two modes as 0644 and 0755."""
    found = {}
    for line in store_git(sandbox, store, "ls-tree", "-r", "-z", commit).split(b"\0"):
        if line:
            head, _, path = line.partition(b"\t")
            mode, kind, sha = head.decode().split(" ")
            content = store_git(sandbox, store, "cat-file", "blob", sha) if kind == "blob" else sha.encode()
            found[os.fsdecode(path)] = (int(mode, 8) & 0o777, content)
    return found


def all_bytes(sandbox, store):
    """Every object of a repository in one string, loose or packed, reachable or not."""
    return store_git(sandbox, store, "cat-file", "--batch", "--batch-all-objects", "--unordered")


# Trees that git's own commands won't make


def blob(sandbox, store, content):
    data = content.encode("utf-8") if isinstance(content, str) else content
    return store_git(sandbox, store, "hash-object", "-w", "--stdin", data=data).decode().strip()


def raw_tree(sandbox, store, entries):
    """Write a tree with exactly these (mode, name, sha) entries, whatever their names, and return its sha."""
    data = b"".join(f"{mode} {name}".encode() + b"\0" + bytes.fromhex(sha) for mode, name, sha in entries)
    return store_git(sandbox, store, "hash-object", "-t", "tree", "--literally", "-w", "--stdin",
                     data=data).decode().strip()


def tree_entries(sandbox, store, commit):
    """The top entries of a commit's tree, as `raw_tree` takes them."""
    lines = store_git(sandbox, store, "ls-tree", "-z", commit).decode().split("\0")
    entries = [line.partition("\t") for line in lines if line]
    return [(head.split(" ")[0].lstrip("0"), name, head.split(" ")[2]) for head, _, name in entries]


def commit_tree(sandbox, store, ref, tree, parent):
    """Point the ref at a new commit of this tree on that parent. Return its sha."""
    sha = store_git(sandbox, store, "commit-tree", "-m", "A change.", "-p", parent, tree).decode().strip()
    store_git(sandbox, store, "update-ref", ref, sha)
    return sha
