#!/usr/bin/env python3
"""Resolve the review policy from a committed project file and a user file. Writes nothing.

The project file is read from the Git revision given by --rev, so a change under review cannot set its own policy.
Each key comes from the project file, else the user file, else the default. If anything is invalid, every key falls
back to its default. Prints one JSON object and exits 0 when resolved or 2 when invalid.
"""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys


PROJECT_FILE = ".agents/independent-implementation.json"
USER_FILE = "~/.agents/independent-implementation.json"
MAXIMUM_BYTES = 65536
NETWORKS = ("strict", "web")
REVIEW_TYPES = ("design", "implementation", "integration", "security")


def parse(content):
    """Return the settings in one file, keyed "network", "max_cost_usd" or by review type, and a list of its problems."""
    settings, problems = {}, []

    def unique_keys(pairs):
        keys = [key for key, _ in pairs]
        for key in sorted({key for key in keys if keys.count(key) > 1}):
            problems.append(f"The key {json.dumps(key)} appears more than once in one object.")
        return dict(pairs)

    def members(value, name, allowed):
        if not isinstance(value, dict):
            problems.append(f"{name} must be a JSON object.")
            return {}
        for key in value:
            if key not in allowed:
                problems.append(f"{name} has the unknown key {json.dumps(key)}.")
        return {key: item for key, item in value.items() if key in allowed}

    if len(content) > MAXIMUM_BYTES:
        return settings, [f"The file is larger than {MAXIMUM_BYTES} bytes."]
    try:
        document = json.loads(content.decode("utf-8"), object_pairs_hook=unique_keys)
    except (ValueError, RecursionError) as error:
        return settings, [f"The file is not valid UTF-8 JSON without a byte order mark: {error}."]

    top = members(document, "The top level", ("review", "evals"))
    review = members(top.get("review", {}), '"review"', ("network", "max_reviews"))

    if "network" in review:
        if review["network"] in NETWORKS:
            settings["network"] = review["network"]
        else:
            problems.append('"network" must be "strict" or "web".')

    for key, value in members(review.get("max_reviews", {}), '"max_reviews"', REVIEW_TYPES).items():
        if type(value) is int and 1 <= value <= 6:
            settings[key] = value
        else:
            problems.append(f'The maximum for "{key}" must be a whole number from 1 to 6.')

    evals = members(top.get("evals", {}), '"evals"', ("max_cost_usd",))
    if "max_cost_usd" in evals:
        value = evals["max_cost_usd"]
        if type(value) is int and 1 <= value <= 100:
            settings["max_cost_usd"] = value
        else:
            problems.append('"max_cost_usd" must be a whole number from 1 to 100.')

    return settings, problems


def git(root, *arguments):
    """Run a read-only Git command that ignores the caller's Git environment and configuration files."""
    environment = {
        "PATH": os.environ.get("PATH", os.defpath),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        # A partial clone must not fetch a missing object, which would use the network and write under .git.
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_ALLOW_PROTOCOL": "",
    }
    return subprocess.run(
        ["git", "-C", root, *arguments], env=environment, check=True, capture_output=True, timeout=30,
    ).stdout


def read_project(root, rev):
    """Return (commit, present, settings, problems) for the project file at a revision."""
    commit = None
    if not os.path.isdir(root):
        return commit, False, {}, ["The project root is not an existing directory."]
    if rev is None:
        return commit, False, {}, []

    try:
        if rev.startswith("-"):
            return commit, False, {}, ["The revision must not start with a hyphen."]
        commit = git(root, "rev-parse", "--verify", "--end-of-options", rev + "^{commit}").decode().strip()

        # Check the folder too: Git finds nothing below a symlink, which would look like an absent file.
        for path, kind in ((os.path.dirname(PROJECT_FILE), "040000"), (PROJECT_FILE, "100")):
            entry = git(root, "ls-tree", "--full-tree", commit, "--", path).decode()
            if not entry:
                return commit, False, {}, []
            mode, _, object_id = entry.split("\t")[0].split()
            if not mode.startswith(kind):
                return commit, True, {}, [f"{path} in the revision is a symlink or another unexpected kind of entry."]

        return commit, True, *parse(git(root, "cat-file", "blob", object_id))
    except (OSError, subprocess.SubprocessError) as error:
        detail = (getattr(error, "stderr", None) or b"").decode(errors="replace").strip() or type(error).__name__
        # Git can name paths under the home folder, which the output must not reveal.
        home = os.path.expanduser("~").rstrip("/")
        if home:
            detail = detail.replace(home, "~")
        what = "read the project file from the revision" if commit else "resolve the revision to a commit"
        return commit, False, {}, [f"Git could not {what}: {detail}"]


def read_user(path):
    """Return (present, settings, problems) for the user file, following symlinks."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        # A dangling symlink as a parent folder is a broken file, not a missing one.
        if any(os.path.islink(parent) and not os.path.exists(parent) for parent in Path(path).parents):
            return True, {}, ["A folder on the path is a symlink whose target is missing."]
        return False, {}, []
    except OSError as error:
        return True, {}, [f"The file cannot be checked: {error.strerror}."]

    try:
        # Opening a pipe or device could block, so only a regular file is read.
        if not stat.S_ISREG(os.stat(path).st_mode):
            return True, {}, ["The path is not a regular file."]
        with open(path, "rb") as file:
            return True, *parse(file.read(MAXIMUM_BYTES + 1))
    except OSError as error:
        return True, {}, [f"The file cannot be read: {error.strerror}."]


def main():
    parser = argparse.ArgumentParser(description="Resolve the review policy.", allow_abbrev=False)
    parser.add_argument("--project-root", required=True, help="a folder in the project's Git repository")
    parser.add_argument("--rev", help="the base commit to read the project file from; omitted, it is not read")
    parser.add_argument("--user-file", help=f"default: {USER_FILE}")
    arguments = parser.parse_args()

    user_path = str(Path(arguments.user_file or os.path.expanduser(USER_FILE)).absolute())
    # The default path is reported unexpanded, so that records do not reveal the home folder.
    reported_user_path = USER_FILE if arguments.user_file is None else user_path
    commit, project_present, project, project_problems = read_project(arguments.project_root, arguments.rev)
    user_present, user, user_problems = read_user(user_path)
    issues = [
        {"file": name, "problem": problem}
        for name, problems in (("project", project_problems), ("user", user_problems))
        for problem in dict.fromkeys(problems)
    ]

    def resolve(key, default):
        for source, settings in (("project", project), ("user", user)):
            if key in settings and not issues:
                return {"value": settings[key], "source": source}
        return {"value": default, "source": "default"}

    output = {
        "status": "invalid" if issues else "resolved",
        "network": resolve("network", "strict"),
        "max_reviews": {review_type: resolve(review_type, 2) for review_type in REVIEW_TYPES},
        "evals": {"max_cost_usd": resolve("max_cost_usd", 5)},
        "project_file": {"path": PROJECT_FILE, "rev": arguments.rev, "commit": commit, "present": project_present},
        "user_file": {"path": reported_user_path, "present": user_present},
    }
    if issues:
        output["issues"] = issues

    print(json.dumps(output, indent=2))
    return 2 if issues else 0


if __name__ == "__main__":
    sys.exit(main())
