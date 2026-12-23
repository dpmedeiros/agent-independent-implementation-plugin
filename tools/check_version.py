"""Check that both plugin manifests declare one version higher than the version at a base Git ref.

Run it from the repository root just before each merge, after fetching, for example
`python3 -B tools/check_version.py origin/main`. There is deliberately no CI step. It reads the manifests from the
working tree and from BASE_REF, writes nothing and exits nonzero with a one-line reason when the check fails.
"""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json")
VERSION_PATTERN = re.compile(r"([0-9]+)\.([0-9]+)\.([0-9]+)")


class VersionCheckError(Exception):
    """A reason, on one line, why the version check failed."""


def parse_version(text, source):
    match = VERSION_PATTERN.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        raise VersionCheckError(f"{source} has version {text!r}, which is not MAJOR.MINOR.PATCH integers")
    return tuple(int(part) for part in match.groups())


def version_from_manifest(content, source):
    try:
        text = json.loads(content)["version"]
    except (ValueError, KeyError, TypeError) as error:
        raise VersionCheckError(f"{source} has no readable version ({error!r})") from error
    return text, parse_version(text, source)


def read_working_tree_version(manifest):
    try:
        content = Path(manifest).read_text(encoding="utf-8")
    except OSError as error:
        raise VersionCheckError(f"cannot read {manifest} in the working tree: {error.strerror}") from error
    return version_from_manifest(content, manifest)


def resolve_ref(base_ref):
    # `--end-of-options` keeps a ref that starts with `-` from being read as a Git option.
    arguments = ("rev-parse", "--verify", "--quiet", "--end-of-options", f"{base_ref}^{{commit}}")
    return run_git(arguments, f"a commit for base ref {base_ref}").strip()


def read_base_version(commit, base_ref, manifest):
    content = run_git(("show", f"{commit}:{manifest}"), f"{manifest} at {base_ref}")
    return version_from_manifest(content, f"{manifest} at {base_ref}")


def run_git(arguments, wanted):
    try:
        process = subprocess.run(["git", *arguments], capture_output=True, text=True, check=False)
    except OSError as error:
        raise VersionCheckError(f"cannot run git: {error.strerror}") from error
    if process.returncode != 0:
        raise VersionCheckError(f"cannot find {wanted}")
    return process.stdout


def check(base_ref):
    working = [read_working_tree_version(manifest) for manifest in MANIFESTS]
    (text, version), (other_text, other_version) = working
    if version != other_version:
        raise VersionCheckError(f"{MANIFESTS[0]} has version {text} but {MANIFESTS[1]} has {other_text}")

    commit = resolve_ref(base_ref)
    for manifest in MANIFESTS:
        base_text, base_version = read_base_version(commit, base_ref, manifest)
        if version <= base_version:
            raise VersionCheckError(f"version {text} is not higher than {base_text} in {manifest} at {base_ref}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_ref", metavar="BASE_REF", help="Git ref to compare against, such as origin/main")
    arguments = parser.parse_args()
    try:
        check(arguments.base_ref)
    except VersionCheckError as error:
        print(f"Version check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
