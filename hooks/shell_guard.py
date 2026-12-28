#!/usr/bin/env python3
"""Deny javap and ask before a git commit adds a script that no staged test matches or indexed test names.

Every gate is a proxy: it proves a command matched, not that the command was understood. The checks are discipline
aids, not security controls, so any internal error allows the call and prints a visible warning. The guard keeps no
ledger and needs no guides directory. Git lookups in `staged_files` and `index_files_naming` inspect the index.

Commands inside `bash -c` and command substitutions are outside the parser's scope.
"""
import functools
import os
from pathlib import PurePosixPath
import subprocess
import sys
import time
from typing import NamedTuple

# Python leaves this script's directory off sys.path under PYTHONSAFEPATH=1 or -P, and the shared modules live in it.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from gate_rules import extension_of, is_code_file  # noqa: E402
from hook_io import ASK, DENY, Decision, pre_tool_use_output, run_hook  # noqa: E402
from shell_commands import bash_segments  # noqa: E402

JAVAP_COMMAND = "javap"
GIT_COMMAND = "git"
GIT_COMMIT = "commit"
GIT_OPTIONS_WITH_VALUE = frozenset(["-C", "-c"])
GIT_TIMEOUT_SECONDS = 5  # One deadline for the index, the probes and the name searches within the ten-second hook.
# A `-c` value beats the same key in every config file, including ones reached through include.path or a gitdir file,
# so a repository cannot enable fsmonitor. It does not beat a different key such as `protocol.<name>.allow`. An empty
# GIT_ALLOW_PROTOCOL makes git ignore all protocol.* config and refuse every transport, which leaves
# `-c protocol.allow=never` redundant, and it stays as a second layer on purpose. GIT_NO_LAZY_FETCH turns off the lazy
# fetch that would use a transport.
# Diff drivers, textconv, filters and pagers stay out of reach only while the callers remain read-only index lookups
# that produce no patch, pass no `--textconv` and capture their output.
GIT_HARDENING_OPTIONS = ("-c", "core.fsmonitor=false", "-c", "protocol.allow=never")
GIT_HARDENING_ENVIRONMENT = {
    "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0",
}
# Inspect the whole index even from a subdirectory with diff.relative enabled. The retry drops rename detection, which
# is what a failed first read in a partial clone may have needed blobs for. Renamed scripts then show up as additions.
STAGED_FILES_ARGUMENTS = ["diff", "--cached", "--no-relative", "--raw", "--diff-filter=AM", "-z"]
STAGED_FILES_RETRY_ARGUMENTS = ["diff", "--cached", "--no-relative", "--no-renames", "--raw", "--diff-filter=AM", "-z"]
# How git reports a working directory outside any repository, as (exit status, text in stderr). Outside a repository,
# `git diff` falls back to `--no-index` mode, rejects `--cached` and prints that mode's usage. Other git commands print
# the "not a git repository" fatal error. The text is git's English, so another locale reads as a failed index.
NOT_A_REPOSITORY_SIGNATURES = ((128, b"not a git repository"), (129, b"git diff --no-index"))
ADDED_STATUS = "A"
STAGED_TEST_STATUSES = frozenset(["A", "M"])
TEST_DIRECTORIES = frozenset(["test", "tests"])
TEST_NAME_PREFIX = "test_"
TEST_STEM_SUFFIXES = ("_test", ".test", ".spec", "Test", "Tests")
SHELL_EXTENSIONS = frozenset(".sh .bash .zsh .ksh .fish .ps1 .cmd .bat".split())
SCRIPT_DIRECTORIES = frozenset(["script", "scripts", "bin", "hooks", "tools"])
INTERPRETED_EXTENSIONS = frozenset(".py .rb .js .mjs .cjs .ts .pl .php .lua .awk .r .groovy .kts".split())
TEST_EXTENSIONS = SHELL_EXTENSIONS | INTERPRETED_EXTENSIONS | {".bats"}


class StagedFile(NamedTuple):
    status: str
    path: str
    executable_script: bool = False

JAVAP_REASON = (
    "javap is not allowed. Download the sources jar for the library (mvn dependency:get "
    "-Dartifact=<groupId>:<artifactId>:<version>:jar:sources), unzip it from the local repository and read the "
    ".java files instead."
)
COMMIT_REASON = "No test match found by filename or indexed reference. Confirm coverage before committing these scripts: "
INDEX_READ_FAILURE = Decision(
    ASK, "Could not read the staged Git index, so new scripts could not be checked for tests. Confirm the commit."
)


class StagedIndexReadError(Exception):
    """Git could not return the staged file list."""


class NotARepositoryError(StagedIndexReadError):
    """The working directory is not inside a Git repository, so there is no index to read."""


def git_subcommand(segment):
    """The git subcommand of a segment, after any `-C <dir>` and `-c <key=value>` options, or None."""
    rest = segment[1:]
    while rest and rest[0] in GIT_OPTIONS_WITH_VALUE:
        rest = rest[2:]
    return rest[0] if rest else None


def is_git_commit(segment):
    return segment[0] == GIT_COMMAND and git_subcommand(segment) == GIT_COMMIT


def is_test_name(name):
    stem = os.path.splitext(name)[0]
    return name.startswith(TEST_NAME_PREFIX) or stem.endswith(TEST_STEM_SUFFIXES)


def is_test_file(path):
    directory, name = os.path.split(path)
    in_test_directory = any(part in TEST_DIRECTORIES for part in directory.split("/"))
    return in_test_directory or is_test_name(name) or extension_of(name) == ".bats"


def is_script(entry):
    extension = extension_of(entry.path)
    directory = os.path.dirname(entry.path).split("/")
    in_script_directory = not SCRIPT_DIRECTORIES.isdisjoint(directory)
    return entry.executable_script or extension in SHELL_EXTENSIONS or (
        in_script_directory and extension in INTERPRETED_EXTENSIONS
    )


def tested_stem(path):
    """Return the script stem identified by a conventional test file, or None."""
    if not (is_code_file(path) or extension_of(path) in TEST_EXTENSIONS):
        return None
    stem = os.path.splitext(os.path.basename(path))[0]
    if stem.startswith(TEST_NAME_PREFIX):
        return stem[len(TEST_NAME_PREFIX):]
    for suffix in TEST_STEM_SUFFIXES:
        if stem.endswith(suffix):
            return stem[:-len(suffix)]
    if is_test_file(path):
        return stem
    return None


def association_directories(path, conventional_directories):
    """Identify the containing directory and the package and subpath of a mirrored tree."""
    parts = PurePosixPath(path).parent.parts
    locations = {(parts, ())}
    for index in reversed(range(len(parts))):
        if parts[index] not in conventional_directories:
            continue
        package, subpath = parts[:index], parts[index + 1:]
        locations.add((package, subpath))
        if parts[index] in TEST_DIRECTORIES and subpath[:1] == ("unit",):
            locations.add((package, subpath[1:]))
        break
    return locations


def matching_script(test_path, scripts_by_stem):
    """Credit a test only when its stem and directory identify one added script."""
    subject = tested_stem(test_path)
    if not subject:
        return None
    test_directories = association_directories(test_path, TEST_DIRECTORIES)
    candidates = [
        path for path in scripts_by_stem.get(subject, ())
        if not test_directories.isdisjoint(association_directories(path, SCRIPT_DIRECTORIES))
    ]
    return candidates[0] if len(candidates) == 1 else None


def named_by_test(script, files_by_name):
    """Whether a test file other than the script itself contains the script's file name."""
    paths = files_by_name.get(os.path.basename(script), ())
    return any(path != script and is_test_file(path) for path in paths)


def uncovered_by_naming(scripts, naming_lookup):
    """The scripts no test file in the index names. Without a lookup, every script stays uncovered."""
    if naming_lookup is None:
        return scripts
    files_by_name = naming_lookup(sorted({os.path.basename(path) for path in scripts}))
    return [path for path in scripts if not named_by_test(path, files_by_name)]


def decide_commit(staged, naming_lookup=None):
    """Rule 8: ask about each newly added script that no staged test matches and no indexed test names.

    The name-and-location match runs first. `naming_lookup(names)` maps file names to the index paths containing them
    and runs only for the scripts that match did not cover.
    """
    entries = [StagedFile(*row) for row in staged]
    scripts = [
        entry.path for entry in entries if entry.status == ADDED_STATUS and not is_test_file(entry.path)
        and is_script(entry)
    ]
    if not scripts:
        return None
    scripts_by_stem = {}
    for path in scripts:
        scripts_by_stem.setdefault(PurePosixPath(path).stem, []).append(path)
    covered = {matching_script(entry.path, scripts_by_stem) for entry in entries if entry.status in STAGED_TEST_STATUSES}
    uncovered = uncovered_by_naming([path for path in scripts if path not in covered], naming_lookup)
    if not uncovered:
        return None
    return Decision(ASK, COMMIT_REASON + ", ".join(uncovered))


def decide_javap(segments):
    """Deny a segment that runs javap."""
    if any(segment[0] == JAVAP_COMMAND for segment in segments):
        return Decision(DENY, JAVAP_REASON)
    return None


def decide_shell_guard(event, staged_lookup, naming_lookup=None):
    """Deny javap before checking the index for a git commit."""
    segments = bash_segments((event.get("tool_input") or {}).get("command") or "")
    javap_decision = decide_javap(segments)
    if javap_decision is not None:
        return javap_decision
    if any(is_git_commit(segment) for segment in segments):
        return decide_commit(staged_lookup(), naming_lookup)
    return None


def run_git(cwd, arguments, timeout):
    """Run git in `cwd` with fsmonitor disabled, every transport refused and lazy fetch and prompts off.

    The refusal holds even when repository config sets a per-protocol allow key, because GIT_ALLOW_PROTOCOL is empty.
    The helper does not stop diff drivers, textconv, filters or pagers. Callers are safe from them only because they
    are read-only index lookups that produce no patch, pass no `--textconv` and capture their output. Keep to that.
    """
    environment = dict(os.environ, **GIT_HARDENING_ENVIRONMENT)
    return subprocess.run(
        [GIT_COMMAND, *GIT_HARDENING_OPTIONS, *arguments],
        cwd=cwd, env=environment, capture_output=True, timeout=timeout,
    )


def staged_shebang(cwd, path, timeout):
    """Check the first line in the index, including when the working copy has changed or disappeared."""
    result = run_git(
        cwd,
        ["grep", "--cached", "--no-color", "--no-column", "-I", "-h", "-n", "-m1", "^#!",
         "--", ":(top,literal)" + path],
        timeout,
    )
    if result.returncode == 1:  # git grep found no matching line
        return False
    result.check_returncode()
    return result.stdout.startswith(b"1:#!")


def probe_staged_file(cwd, entry, deadline, failed_probes):
    remaining = deadline - time.monotonic()
    if remaining > 0:
        try:
            return entry._replace(executable_script=staged_shebang(cwd, entry.path, remaining))
        except (OSError, subprocess.SubprocessError):
            pass
    failed_probes.append(entry.path)
    return entry


def parse_staged_files(output):
    """With --diff-filter=AM, each raw header has exactly one NUL-delimited path."""
    fields = iter(output.split(b"\0")[:-1])
    entries = []
    probes = []
    for header, raw_path in zip(fields, fields):
        _, mode, _, _, status = header.split()
        if mode not in (b"100644", b"100755"):
            continue
        entry = StagedFile(status.decode("ascii"), os.fsdecode(raw_path))
        if entry.status == ADDED_STATUS and mode == b"100755" and not is_script(entry) and not is_test_file(entry.path):
            probes.append(len(entries))
        entries.append(entry)
    return entries, probes


def read_staged_index(cwd, arguments, timeout):
    """Run one git read of the index. Raise OSError or SubprocessError (CalledProcessError included) on failure."""
    result = run_git(cwd, arguments, timeout)
    result.check_returncode()
    return result


def is_not_a_repository(error):
    if not isinstance(error, subprocess.CalledProcessError):
        return False
    return any(
        error.returncode == status and message in (error.stderr or b"")
        for status, message in NOT_A_REPOSITORY_SIGNATURES
    )


def retry_staged_index(cwd, first_error, deadline):
    """Read the index again without rename detection, within the time left, after the first read failed.

    Raise NotARepositoryError, without a retry, when the first failure says cwd is not a repository. Raise
    StagedIndexReadError when no time is left or the retry fails too.
    """
    if is_not_a_repository(first_error):
        raise NotARepositoryError from first_error
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise StagedIndexReadError from first_error
    try:
        return read_staged_index(cwd, STAGED_FILES_RETRY_ARGUMENTS, remaining)
    except (OSError, subprocess.SubprocessError) as error:
        raise StagedIndexReadError from error


def staged_files(cwd, failed_probes, deadline):
    """Return added and modified index entries.

    A failed read is retried once without rename detection, within the time left before `deadline`. Raise
    StagedIndexReadError if the retry fails or has no time, and its subclass NotARepositoryError, without a retry,
    when cwd is not a repository.
    """
    try:
        result = read_staged_index(cwd, STAGED_FILES_ARGUMENTS, GIT_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError) as first_error:
        result = retry_staged_index(cwd, first_error, deadline)
    entries, probes = parse_staged_files(result.stdout)
    for index in probes:
        entries[index] = probe_staged_file(cwd, entries[index], deadline, failed_probes)
    return entries


def index_files_containing(cwd, name, deadline):
    """Return the index paths whose content contains `name` literally, or [] when git cannot say."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return []
    # From a subdirectory git searches only that subtree and prints relative paths, so search from the top.
    arguments = ["grep", "--cached", "--no-color", "--full-name", "-I", "-l", "-F", "-z", "-e", name, "--", ":/"]
    try:
        result = run_git(cwd, arguments, remaining)
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:  # 1 means no match; any other status means git failed
        return []
    return [os.fsdecode(path) for path in result.stdout.split(b"\0") if path]


def index_files_naming(cwd, deadline, names):
    """Map each file name to the index paths containing it. A failed search maps to no paths."""
    return {name: index_files_containing(cwd, name, deadline) for name in names}


def handle_shell_guard(event, staged_lookup, naming_lookup=None):
    """Decide on one Bash call. Returns the hook's PreToolUse output as a dict, or None for no opinion."""
    return pre_tool_use_output(decide_shell_guard(event, staged_lookup, naming_lookup))


def handle_with_git_lookup(event, *, index_read_failure=None, silent_outside_repository=False):
    """Inspect Git in the event's working directory.

    Use the caller's decision if the index read fails, even outside a repository. With `silent_outside_repository`,
    a working directory that is not a repository gives no output instead.
    """
    failed_probes = []
    cwd = event.get("cwd")
    deadline = time.monotonic() + GIT_TIMEOUT_SECONDS
    staged_lookup = functools.partial(staged_files, cwd, failed_probes, deadline)
    naming_lookup = functools.partial(index_files_naming, cwd, deadline)
    try:
        output = handle_shell_guard(event, staged_lookup, naming_lookup)
    except NotARepositoryError:
        return None if silent_outside_repository else pre_tool_use_output(index_read_failure)
    except StagedIndexReadError:
        return pre_tool_use_output(index_read_failure)
    if failed_probes:
        warning = "Independent implementation could not read these staged executables: " + ", ".join(failed_probes)
        return {**(output or {}), "systemMessage": warning}
    return output


def main():
    """Read one hook event from stdin and print the guard's JSON output, if any.

    Always exits 0. Any internal error allows the call with a warning, except that a staged index that stays unreadable
    after one retry asks. Outside a repository there is no index to check, so the guard gives no output.
    """
    run_hook(functools.partial(
        handle_with_git_lookup, index_read_failure=INDEX_READ_FAILURE, silent_outside_repository=True
    ))


if __name__ == "__main__":
    main()
