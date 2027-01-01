"""Install, discover or uninstall the opt-in improvement loop, which works with Claude Code on macOS, Linux and WSL2.

install.py [--repos PATH ...] [--marketplace PATH] [--search DIR] [--timer] [--yes] [--discover]
           [--uninstall [--purge]]

`--timer` also installs the timer that reviews sessions every 15 minutes (Linux only). `--uninstall` turns the timer
off first.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import textwrap
from typing import NamedTuple

sys.dont_write_bytecode = True
SUPPORTED_PLATFORMS = ("linux", "darwin")
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

# The loop package imports modules Windows lacks, such as fcntl, so this check comes before any import of it.
if sys.platform not in SUPPORTED_PLATFORMS:
    print("improvement loop isn't supported on this platform; it supports macOS, Linux and Windows through WSL2",
          file=sys.stderr)
    sys.exit(1)

# The loop package needs tomllib, so an older interpreter stops here with a message instead of a traceback.
if sys.version_info < (3, 11):
    print("improvement loop needs Python 3.11+", file=sys.stderr)
    sys.exit(1)

from loop import common, config as loop_config, folders, privacy, state as loop_state, timer  # noqa: E402

REQUIRED_TOOLS = ("git", "jq", "claude")
REPO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
MARKETPLACE_FILE = Path(".claude-plugin") / "marketplace.json"
SHIM_MODE = 0o755
IDENTITY_FIELDS = ("user.name", "user.email")
STATE_PURPOSE = "state directory: notes, logs and review runs"
STATE_FILE_PURPOSES = {
    "config.toml": "the repos and marketplace the loop may change",
    "plugin_root": "where this plugin is installed, so the `improve` command finds it",
    "claude_dir": "where Claude Code keeps your sessions: {directory}",
    "python": "the Python that runs the loop",
}
INSTALLED_FILES = tuple(STATE_FILE_PURPOSES)
SHIM_PURPOSE = "the `improve` command"
SHIP_TEST_PROFILE = PLUGIN_ROOT / "loop" / "ship-tests.sb"


class InstallError(Exception):
    """Installation cannot proceed; nothing has been written."""


class InstalledPath(NamedTuple):
    path: Path
    purpose: str


def parse_arguments(arguments: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="install.py",
        description="Set up the opt-in improvement loop for Claude Code. It works on macOS, Linux and WSL2.",
    )
    parser.add_argument("--repos", nargs="+", metavar="PATH", help="git checkouts the loop may change")
    parser.add_argument("--marketplace", metavar="PATH",
                        help="checkout containing .claude-plugin/marketplace.json (optional)")
    parser.add_argument("--search", metavar="DIR", help="directory to discover checkouts in (default: cwd)")
    parser.add_argument("--timer", action="store_true",
                        help="also install the timer that reviews sessions every 15 minutes (Linux only)")
    parser.add_argument("--yes", action="store_true", help="print what will be installed, then skip the question")
    parser.add_argument("--discover", action="store_true",
                        help="print the discovered checkouts and what an install adds, as JSON")
    parser.add_argument("--uninstall", action="store_true", help="remove the shim, config.toml, plugin_root and python")
    parser.add_argument("--purge", action="store_true", help="with --uninstall, remove the whole state directory")
    options = parser.parse_args(arguments)
    if options.purge and not options.uninstall:
        parser.error("--purge requires --uninstall")
    return options


shim_path = common.shim_path


def own_claude_directory() -> str:
    """Return this process's `$CLAUDE_CONFIG_DIR` when it is one absolute path, else an empty string (R3-1)."""
    value = os.environ.get("CLAUDE_CONFIG_DIR", "")
    return value if common.is_one_absolute_path(value) else ""


def installed_paths(state: Path) -> list[InstalledPath]:
    """Return every path an install adds, absolute and in the order the installer lists them."""
    directory = own_claude_directory() or str(common.home_claude_directory())
    files = [InstalledPath(state / name, purpose.format(directory=directory))
             for name, purpose in STATE_FILE_PURPOSES.items()]
    listed = [InstalledPath(state, STATE_PURPOSE), *files, InstalledPath(shim_path(), SHIM_PURPOSE)]
    return [InstalledPath(entry.path.absolute(), entry.purpose) for entry in listed]


def refuse_codex_session() -> None:
    """Raise InstallError inside a Codex session. Claude Code started from Codex sets CLAUDECODE, so it passes."""
    if os.environ.get("CODEX_THREAD_ID") and not os.environ.get("CLAUDECODE"):
        raise InstallError("the improvement loop is for Claude Code only; run this installer there, not in Codex")


def missing_requirements() -> list[str]:
    """Return each missing tool, including bwrap and socat on Linux for Claude Code's sandbox, a ship test sandbox
    (bwrap on Linux, sandbox-exec on macOS) that can't run a command."""
    missing = [tool for tool in REQUIRED_TOOLS if shutil.which(tool) is None]
    absent = common.missing_sandbox_tools()
    missing += [f"{tool} (Claude Code's sandbox needs it on Linux)" for tool in absent]
    if "bwrap" not in absent:
        problem = common.sandbox_works(sys.platform, SHIP_TEST_PROFILE)
        if problem:
            missing.append(f"a working {common.sandbox_tool(sys.platform)} ({problem})")
    return missing


def read_checkout(path: Path, *arguments: str) -> str | None:
    """Return the stripped output of a git read in a path the user names, or None when git fails. The read is bounded as
    every read of a repository that may be anyone's is (R3-19): no transport, no lazy fetch, a time and an output limit.
    Raises InstallError when it passes a limit."""
    try:
        return common.checkout_output(path, *arguments)
    except common.CheckoutUnreadable as problem:
        raise InstallError(f"{path} can't be read: {problem}") from None


def origin_url(path: Path) -> str | None:
    """Return the URL of a checkout's origin, or None when it has none: `git remote get-url` exits 2 for a remote that
    isn't there. Any other failure is no answer, and raises InstallError, so a checkout git can't read isn't added as
    one with no origin."""
    if not common.is_checkout(path):
        return None
    try:
        result = common.checkout_git(path, "remote", "get-url", "origin")
    except common.CheckoutUnreadable as problem:
        raise InstallError(f"{path} can't be read: {problem}") from None
    if result.returncode == 0:
        return result.stdout.strip() or None
    if result.returncode == 2:
        return None
    raise InstallError(f"{path} can't be read: {common.failure_text(result.stderr) or 'git remote failed'}")


def origin_repo(path: Path) -> str | None:
    """Return the normalized github.com origin of a checkout, or None."""
    url = origin_url(path)
    return common.normalize_repo_url(url) if url else None


def marketplace_repos(marketplace: Path) -> set[str]:
    try:
        document = json.loads((marketplace / MARKETPLACE_FILE).read_text(encoding="utf-8"))
    except (OSError, *common.JSON_ERRORS):
        return set()
    plugins = document.get("plugins") if isinstance(document, dict) else None
    urls = [entry_url(entry) for entry in plugins] if isinstance(plugins, list) else []
    return {repo for url in urls if url and (repo := common.normalize_repo_url(url))}


def entry_url(entry: object) -> str | None:
    source = entry.get("source") if isinstance(entry, dict) else None
    url = source.get("url") if isinstance(source, dict) else None
    return url if isinstance(url, str) else None


def listed_origin(path: Path) -> str | None:
    """Return a found checkout's normalized origin, or None for one git can't read: a search skips what it didn't
    ask for, and only a path the user names is refused for it."""
    try:
        return origin_repo(path)
    except InstallError:
        return None


def discover(search: Path) -> dict:
    """Find the marketplace and the plugin checkouts it lists, in search and its immediate subdirectories."""
    if not search.is_dir():
        raise InstallError(f"search directory does not exist: {search}")
    candidates = [search, *sorted(child for child in search.iterdir() if child.is_dir())]
    checkouts = [path.resolve() for path in candidates if common.is_checkout(path)]
    marketplace = next((path for path in checkouts if (path / MARKETPLACE_FILE).is_file()), None)
    listed = marketplace_repos(marketplace) if marketplace else set()
    repos = [path for path in checkouts if path != marketplace and listed_origin(path) in listed]
    return {"marketplace": str(marketplace) if marketplace else None, "repos": [str(path) for path in repos]}


def installs_listing() -> list[dict[str, str]]:
    """Return the paths an install adds as JSON-ready objects with a path and a purpose."""
    return [{"path": str(entry.path), "purpose": entry.purpose} for entry in installed_paths(common.state_dir())]


def resolve_targets(options: argparse.Namespace, configured: str | None = None) -> tuple[list[Path], Path | None]:
    """Return the repos and the marketplace, if any. The repos come from the flags, or are discovered. The marketplace
    is the flag's, else the configured one, else the one discovered, else none (K6)."""
    needs_search = not options.repos or not (options.marketplace or configured)
    found = discover(Path(options.search or os.getcwd())) if needs_search else None
    repos = [Path(path).resolve() for path in options.repos] if options.repos else [Path(p) for p in found["repos"]]
    marketplace = options.marketplace or configured or (found["marketplace"] if found else None)
    if not repos:
        raise InstallError("no plugin checkouts found; pass --repos")
    return repos, Path(marketplace).resolve() if marketplace else None


def same_checkout(first: Path, second: Path) -> bool:
    """Tell whether two paths lead to one folder."""
    return first.resolve() == second.resolve()


def name_refusal(path: Path, others: list[Path]) -> str | None:
    """Return why a folder's name can't be a configured repo's (K1), or None. `others` are the repos already configured
    or taken. A repo's name is its folder's name, so no two may differ only in letter case, and no two may be one
    checkout, however a link spells its path."""
    name = loop_config.repo_name(path)
    if REPO_NAME.fullmatch(name) is None or ".." in name or name.endswith(".lock"):
        return f"{path}: the folder name can't be used in git refs; rename the folder"
    same = next((other for other in others if other != path and same_checkout(other, path)), None)
    if same is not None:
        return f"{path} is already configured as {same}"
    twin = next((other for other in others if other != path and loop_config.repo_name(other).lower() == name.lower()),
                None)
    if twin is not None:
        return f"{path}: another configured repo is named {loop_config.repo_name(twin)}"
    return None


def checkout_refusal(path: Path) -> str | None:
    """Return why a folder isn't a checkout the loop can use (K2), or None. It needs its own `.git` and an origin."""
    if not common.is_checkout(path):
        top = read_checkout(path, "rev-parse", "--show-toplevel") if common.is_directory(path) else None
        return f"{path} is inside the repository {top}; add that instead" if top else f"{path} is not a git repository"
    return None if origin_url(path) else f"{path} is a git repository with no origin"


def repo_refusal(path: Path, others: list[Path]) -> str | None:
    """Return why a folder can't be added as a repo, or None: K1's refusals, then K2's."""
    return name_refusal(path, others) or checkout_refusal(path)


FOLDER_TEXT = (
    "Each review's model may read any file in it. The loop also copies its files into a store of its own, leaving out "
    "links, files over 1 MiB and the credentials it recognizes, keeps fixes there and changes the folder only when "
    "you run improve apply.")
GIT_FOLDER_TEXT = "Files git ignores aren't copied. The loop never commits there; commit what improve apply writes yourself."


def classify(path: Path) -> tuple[bool, str | None]:
    """Return whether a path is added as a folder (K2) and the refusal, if any: a checkout with an origin is a git repo,
    the top of a repository without one and any folder outside a repository are folders, and a folder inside a
    repository, a file, a pipe, nothing or a path git can't be read in is refused."""
    if not common.is_directory(path):
        return False, f"{path} isn't a folder"
    try:
        if common.is_checkout(path):
            return (False, None) if origin_url(path) else (True, None)
        top = read_checkout(path, "rev-parse", "--show-toplevel")
    except InstallError as problem:
        return False, str(problem)
    if top:
        return False, f"{path} is inside the repository {top}; add that instead"
    return True, None


def forms_of(path: Path | str) -> list[Path]:
    """Return a path made absolute, and with its links followed, which K35 compares both."""
    return list({Path(os.path.abspath(path)), Path(os.path.realpath(path))})


def holds_or_is(outer: Path, inner: Path) -> bool:
    return outer == inner or outer in inner.parents


def shares_files(path: Path, other: Path | str) -> bool:
    return any(holds_or_is(one, two) or holds_or_is(two, one) for one in forms_of(path) for two in forms_of(other))


def claude_directory(state: Path) -> Path:
    return common.recorded_claude_directory(state) or Path(own_claude_directory() or common.home_claude_directory())


def data_refusal(path: Path, state: Path) -> str | None:
    """Return why a folder can't be added because of what it holds or lies in (K35): the loop's data, or Claude's own
    folders, of which only the user's skills, agents and commands can be added."""
    claude = claude_directory(state)
    for form in forms_of(path):
        for held in (*forms_of(state), *forms_of(claude)):
            if holds_or_is(form, held) or holds_or_is(held, form) and held in forms_of(state):
                return f"{path} holds the loop's data or Claude's sessions"
    for form in forms_of(path):
        for held in forms_of(claude):
            if held in form.parents and not any(holds_or_is(held / name, form) for name in ("skills", "agents",
                                                                                          "commands")):
                return f"Claude Code keeps {path}; in {claude}, only skills, agents and commands can be added"
    return None


def folder_refusal(path: Path, taken: list[tuple[Path, bool]]) -> str | None:
    """Return why a folder can't be added (K35), or None: the loop's data, files shared with a configured path, or a
    read K10 can't finish. `taken` holds the paths already configured or added, each with whether it is a folder."""
    state = common.state_dir()
    problem = data_refusal(path, state)
    if problem:
        return problem
    shared = next((other for other, _ in taken if other != path and shares_files(path, other)), None)
    if shared is not None:
        return f"{path} and the configured {shared} share files"
    try:
        folders.read_folder(path)
    except folders.Unreadable as unreadable:
        return f"{path} can't be read: {unreadable}"
    return None


def new_target_refusal(path: Path, taken: list[tuple[Path, bool]]) -> tuple[bool, str | None]:
    """Return (is a folder, refusal) for a path that isn't configured yet: K35's refusal about the loop's data and
    Claude's folders, for a folder only, then K1, K2, and K35's rest for a folder. A git checkout with an origin is
    added as before, wherever it lies. For a git repo that shares files with a configured folder, K35 refuses it too."""
    is_folder, classified = classify(path)
    problem = (data_refusal(path, common.state_dir()) if is_folder else None) or name_refusal(
        path, [other for other, _ in taken]) or classified
    if problem:
        return False, problem
    if is_folder:
        return True, folder_refusal(path, taken)
    shared = next((other for other, other_folder in taken if other_folder and shares_files(path, other)), None)
    return False, f"{path} and the configured {shared} share files" if shared is not None else None


def identity_refusal(checkouts: list[Path]) -> str | None:
    """Return the refusal for a git identity that would publish private text, naming each checkout and field, or
    None."""
    try:
        private = private_identity_fields(checkouts)
    except InstallError as problem:
        return str(problem)
    if not private:
        return None
    listing = "; ".join(f"{path} {field}" for path, field in private)
    return f"git identity would publish private text; change it first: {listing}"


def validate(repos: list[Path], marketplace: Path | None, configured: list[Path],
             configured_folders: tuple | list = ()) -> list[Path]:
    """Refuse a new path that K1, K2 or K35 refuses, and a configured git repo that K2 refuses. Check the marketplace
    when there is one, and every git identity. Return the folders among `repos`, new or configured."""
    taken = [(path, path in configured_folders) for path in configured]
    found = []
    for repo in repos:
        if repo in configured:
            if repo in configured_folders:
                found.append(repo)
                continue
            problem = checkout_refusal(repo)
        else:
            is_folder, problem = new_target_refusal(repo, taken)
            taken.append((repo, is_folder))
            if is_folder:
                found.append(repo)
        if problem:
            raise InstallError(problem)
    if marketplace is not None:
        if not origin_url(marketplace):
            raise InstallError(f"not a git checkout with an origin: {marketplace}")
        if not (marketplace / MARKETPLACE_FILE).is_file():
            raise InstallError(f"{marketplace} has no {MARKETPLACE_FILE}")
    problem = identity_refusal([*(repo for repo in repos if repo not in found),
                                *([marketplace] if marketplace is not None else [])])
    if problem:
        raise InstallError(problem)
    return found


def private_identity_fields(checkouts: list[Path]) -> list[tuple[Path, str]]:
    """Return (checkout, field) for each git user.name or user.email the privacy scan flags.

    Every commit `improve ship` publishes carries this identity, so a flagged one would block every branch. The
    values themselves are never returned, so they aren't echoed. Each read is bounded as every read of a path the user
    names is (see `read_checkout`), and raises InstallError when it passes a limit.
    """
    terms = common.private_terms()
    return [
        (path, field)
        for path in checkouts
        for field in IDENTITY_FIELDS
        if privacy.scan(read_checkout(path, "config", field) or "", terms)
    ]


def existing_config() -> dict:
    """Return config.toml as it is, {} when there is none, or raise InstallError naming why it can't be kept."""
    try:
        return loop_config.load(common.state_dir()) or {}
    except loop_config.ConfigError as error:
        raise InstallError(str(error)) from error


def merged_config(existing: dict, repos: list[Path], marketplace: Path | None, folder_paths: list[Path] = ()) -> dict:
    """Return the config with the repos and folders added, the marketplace set when there is one and the defaults
    filled in; the rest is kept. `repos` holds every path being installed, the folders among them too."""
    return loop_config.with_install(existing, [str(repo) for repo in repos if repo not in folder_paths],
                                    str(marketplace) if marketplace is not None else None,
                                    [str(path) for path in folder_paths])


def config_text(existing: dict, repos: list[Path], marketplace: Path | None, folder_paths: list[Path] = ()) -> str:
    """Return the text of the merged config, or raise InstallError when it holds a value the writer can't keep."""
    try:
        return loop_config.dump(merged_config(existing, repos, marketplace, folder_paths))
    except loop_config.ConfigError as error:
        raise InstallError(str(error)) from error


def all_repos(existing: dict, repos: list[Path]) -> list[Path]:
    """Return every repo the loop will be able to change: the configured ones first, then the new ones."""
    configured = [Path(path) for path in loop_config.repo_paths(existing)]
    return [*configured, *(repo for repo in repos if repo not in configured)]


def shell_double_quoted(text: str) -> str:
    """Escape text for use inside double quotes in sh."""
    return "".join("\\" + character if character in '\\"$`' else character for character in text)


# The shim starts `cat` by name before Python runs, so it drops the PATH entries that aren't absolute itself, as
# common.keep_absolute_path_entries does: an empty entry or `.` would run a `cat` from the working directory, which can
# be a checkout. A PATH left with no entry becomes /dev/null, as there; an unset PATH stays unset.
SHIM_PATH_LINES = """if [ "${PATH+set}" ]; then
  kept=; set -f; IFS=:
  for entry in $PATH; do case $entry in /*) kept="${kept:+$kept:}$entry";; esac; done
  unset IFS; PATH="${kept:-/dev/null}"
fi
"""


def shim_text(state: Path) -> str:
    """Return the `improve` shim, which drops the PATH entries that aren't absolute, then runs improve.py with the
    interpreter that ran the installer."""
    python_file = shell_double_quoted(str(state / "python"))
    plugin_root_file = shell_double_quoted(str(state / "plugin_root"))
    return (f"#!/bin/sh\n{SHIM_PATH_LINES}"
            f'exec "$(cat "{python_file}")" "$(cat "{plugin_root_file}")/loop/improve.py" "$@"\n')


def write_if_changed(path: Path, content: str, mode: int | None = None) -> bool:
    """Write the file atomically, only when its content or mode differs. Return whether anything changed."""
    changed = not path.is_file() or path.read_bytes() != content.encode("utf-8")
    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        common.write_atomically(path, content)
    if mode is not None and path.stat().st_mode & 0o777 != mode:
        path.chmod(mode)
        changed = True
    return changed


def say(text: str = "", stream=None, multiline: bool = False) -> None:
    """Print a line through the sanitizer, so no path or value from the environment can carry a control character to the
    terminal."""
    print(loop_state.sanitize(text, multiline), file=stream or sys.stdout)


def describe_install(repos: list[Path], marketplace: Path | None, units: list, folder_paths: list[Path] = ()) -> None:
    """Print everything the install adds, what it turns on, and the repos and marketplace it may change. `units` are the
    timer's files, when it is to be installed."""
    say("The installer will add:")
    for entry in installed_paths(common.state_dir()):
        say(f"  {entry.path}")
        say(f"      {entry.purpose}")
    say()
    say(textwrap.fill(timer.consent_text(), width=88, initial_indent="  ", subsequent_indent="  "), multiline=True)
    say()
    say("Repos the loop may change:")
    for path in repos:
        say(f"  {path}")
        if path in folder_paths:
            text = FOLDER_TEXT + (f" {GIT_FOLDER_TEXT}" if common.is_checkout(path) else "")
            say(textwrap.fill(text, width=88, initial_indent="      ", subsequent_indent="      "), multiline=True)
    say(f"Marketplace: {marketplace if marketplace is not None else 'none'}")
    say()
    if units:
        say(f"The timer's files:\n\n{timer.describe(units)}", multiline=True)


def confirm() -> bool:
    print("Proceed? [y/N] ", end="", flush=True)
    answer = sys.stdin.readline().strip()
    print()
    return answer == "y"


def state_file_contents() -> dict[str, str]:
    """Return the text of each file in the state directory that doesn't depend on what is already there."""
    return {"plugin_root": f"{PLUGIN_ROOT}\n", "python": f"{sys.executable}\n",
            "claude_dir": f"{own_claude_directory()}\n"}


def check_shim_path() -> None:
    """Raise InstallError when the shim's path holds something the install can't replace, before anything is written."""
    path = shim_path()
    if path.is_dir() and not path.is_symlink():
        raise InstallError(f"{path} is a directory; move it away so the installer can write the `improve` command")


def write_install(repos: list[Path], marketplace: Path | None, folder_paths: list[Path] = ()) -> None:
    """Write the state files and the shim. config.toml is read, merged and written in one hold of the state lock,
    after its text is made, so a config the writer can't keep, or a shim path that can't take the shim, stops the
    install before anything is written."""
    check_shim_path()
    state = common.make_private_directory(common.state_dir())
    replace_queue(state)
    with loop_state.state_lock(state):
        existing = existing_config()
        config = config_text(existing, repos, marketplace, folder_paths)
        changed = merged_config(existing, repos, marketplace, folder_paths) != existing
        contents = state_file_contents()
        files = [(state / "config.toml", config, None)] if changed else []
        files += [(state / name, contents[name], None) for name in INSTALLED_FILES if name in contents]
        files.append((shim_path(), shim_text(state), SHIM_MODE))
        for path, content, mode in files:
            say(f"{'written' if write_if_changed(path, content, mode) else 'unchanged'}: {path.absolute()}")
        if not changed:
            say(f"unchanged: {(state / 'config.toml').absolute()}")
    for path in folder_paths:  # After config.toml: a kill between the two leaves a folder whose store a run makes (K11).
        try:
            folders.ensure_store(loop_config.Repo(path.name, path, True))
        except folders.Unreadable as problem:
            raise InstallError(f"the store of {path.name} wasn't made ({problem}); the next review makes it") from problem


def replace_queue(state: Path) -> None:
    """Stop 0.4.1's hooks and workers, and say so when that fails: the next session start tries again (R3-26)."""
    try:
        common.replace_queue(state)
    except OSError as error:
        say(f"warning: couldn't replace {state / 'queue'}: {error}; the next session start does", sys.stderr)


def print_next_commands() -> None:
    print("Try these commands:")
    print("  improve           list the fixes the loop prepared")
    print("  improve --help    explain the commands")
    print("  improve ship      publish the fixes, in your own terminal")


def warn_if_shim_unreachable() -> None:
    directories = [Path(entry) for entry in os.environ.get("PATH", "").split(os.pathsep) if entry]
    if shim_path().parent not in directories:
        say(f"warning: {shim_path().parent} is not on your PATH; add it to run `improve`", sys.stderr)


def install_timer() -> int:
    """Turn the timer on after the install, with no further question. The install stays when that fails."""
    try:
        failure = timer.manager_failure() or timer.enable(timer.unit_files())
    except timer.UnitTextError as error:
        failure = timer.Failure(str(error), 1)
    if failure:
        say(f"the loop is installed, but the timer isn't: {failure.text}; run improve timer on later", sys.stderr)
        return 1
    print(timer.TIMER_ON)
    return 0


def install(options: argparse.Namespace) -> int:
    existing = existing_config()
    configured = existing.get("marketplace")
    repos, marketplace = resolve_targets(options, configured if isinstance(configured, str) else None)
    configured_paths = [Path(path) for path in loop_config.repo_paths(existing)]
    configured_folders = [path for path in configured_paths if loop_config.is_folder(existing, str(path))]
    folder_paths = validate(repos, marketplace, configured_paths, configured_folders)
    config_text(existing, repos, marketplace, folder_paths)
    listed = all_repos(existing, repos)
    describe_install(listed, marketplace, timer_files(options), [*configured_folders, *folder_paths])
    if not options.yes and not confirm():
        print("Cancelled; nothing was written.")
        return 1
    write_install(repos, marketplace, folder_paths)
    warn_if_shim_unreachable()
    print_next_commands()
    return install_timer() if options.timer else 0


def timer_files(options: argparse.Namespace) -> list:
    """Return the timer's unit files when `--timer` asks for it, else none. Raises InstallError for a value they can't
    hold."""
    if not options.timer:
        return []
    try:
        return timer.unit_files()
    except timer.UnitTextError as error:
        raise InstallError(str(error)) from error


def remove_state(state: Path) -> bool:
    """Remove the state directory and return whether nothing is left. A link to a directory is emptied at what it leads
    to and then removed, since removing the link alone would leave every file at the target (R1-76). Raises
    common.UnsafeDirectory, before anything is removed, when the link leads to `/`, the home directory or a parent."""
    if not (state.is_symlink() and state.is_dir()):
        return common.remove_tree(state)
    if not common.empty_linked_directory(state):
        return False
    try:
        state.unlink()
    except OSError:
        return False
    return True


def uninstall(purge: bool) -> int:
    """Turn the timer off, then remove the shim, config.toml, plugin_root, python and claude_dir, keeping history unless
    purge is set. A purge that is refused removes nothing. Return 1 when the timer may still run, else 0."""
    state = common.state_dir()
    code = timer.timer_off(state) if timer.has_files() else 0
    try:
        purged = remove_state(state) if purge else True
    except common.UnsafeDirectory as refusal:
        say(f"error: {refusal}", sys.stderr)
        return 1
    shim_path().unlink(missing_ok=True)
    if purge:
        if not purged:
            say(f"could not remove everything in {state}; remove what is left yourself", sys.stderr)
            return 1
        say(f"removed {state}")
        return code
    for name in INSTALLED_FILES:
        (state / name).unlink(missing_ok=True)
    say(f"uninstalled; kept notes and logs in {state}")
    return code


def main(arguments: list[str]) -> int:
    options = parse_arguments(arguments)
    common.keep_absolute_path_entries()
    common.drop_git_variables()
    if options.uninstall:
        return uninstall(options.purge)
    if options.timer and timer.is_macos():
        print(f"improve: {timer.NOT_ON_MACOS}", file=sys.stderr)
        return 2

    try:
        refuse_codex_session()
        missing = missing_requirements()
        if missing:
            say("missing requirements: " + "; ".join(missing), sys.stderr)
            return 1
        if options.discover:
            found = {**discover(Path(options.search or os.getcwd())), "installs": installs_listing()}
            print(json.dumps(found, indent=2))
            return 0
        refusal = common.temp_state_reason(common.state_dir(), os.environ, tempfile.gettempdir())
        if refusal is not None:
            say(f"error: {refusal}; set XDG_STATE_HOME to a directory outside it", sys.stderr)
            return 1
        return install(options)
    except (InstallError, OSError) as error:
        say(f"error: {error}", sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
