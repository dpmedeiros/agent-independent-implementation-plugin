#!/usr/bin/env python3
"""Identify the running Linux app server using the local paired release manifests."""

import hashlib
import json
import os
from pathlib import Path
import re
import sys


def unknown(evidence):
    return {"kind": "unknown", "revision": None, "evidence": evidence}


def executable_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as executable:
        for block in iter(lambda: executable.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def package_identity(release, name, record, digest):
    if record["sha256"]["bin/codex"] != digest:
        return None
    revision = record["revision"]
    marker = (release / name / "source-revision").read_bytes()
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or marker.decode("ascii").strip() != revision:
        raise ValueError("Inconsistent source revision")
    if hashlib.sha256(marker).hexdigest() != record["sha256"]["source-revision"]:
        raise ValueError("Inconsistent revision digest")
    return ("codex" if name == "upstream" else "conocidex", revision)


def identify_executable(path):
    state = Path(os.environ.get("CONOCIDEX_STATE_DIR") or Path.home() / ".local/state/conocidex")
    releases = state / "paired/releases"
    digest = executable_digest(path)
    matches = set()
    for manifest in releases.glob("*/pair.json"):
        packages = json.loads(manifest.read_bytes())["packages"]
        for name in ("upstream", "conocidex"):
            matches.add(package_identity(manifest.parent, name, packages[name], digest))
    matches.discard(None)
    if len(matches) > 1:
        return unknown("The app-server executable matches multiple paired release identities.")
    if not matches:
        return unknown("No retained paired release identifies the app-server executable.")
    kind, revision = matches.pop()
    return {"kind": kind, "revision": revision, "evidence": "The app-server executable matches a paired release digest."}


def process_mode(process):
    # Only inspect the leading invocation tokens. Sandbox helpers also execute the
    # Codex binary and can carry an entire child command line in later arguments.
    with (process / "cmdline").open("rb") as command:
        args = command.read(8192).split(b"\0", 3)
    if os.path.basename(args[0]) == b"codex-linux-sandbox" or args[1:2] == [b"codex-linux-sandbox"]:
        return "helper"
    if args[1:2] == [b"app-server"] and args[2:3] != [b"daemon"]:
        return "app-server"
    return None


def session_runtime():
    if sys.platform != "linux":
        return unknown("The Linux process ancestry is unavailable.")
    pid = os.getppid()
    visited = set()
    saw_helper = False
    try:
        while pid and pid not in visited:
            visited.add(pid)
            process = Path("/proc") / str(pid)
            mode = process_mode(process)
            if mode == "app-server":
                return identify_executable(process / "exe")
            saw_helper |= mode == "helper"
            # comm, enclosed in parentheses, may contain spaces and parentheses.
            pid = int((process / "stat").read_bytes().rsplit(b")", 1)[1].split()[1])
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return unknown("The process ancestry or paired release evidence could not be verified.")
    if saw_helper:
        return unknown("A sandbox helper is visible, but the session's app server is outside the visible ancestry.")
    return unknown("No app server is visible in this process ancestry.")


if __name__ == "__main__":
    print(json.dumps(session_runtime()))
