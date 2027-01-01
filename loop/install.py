"""Install, discover or uninstall the opt-in improvement loop, which works with Claude Code on macOS, Linux and WSL2.

install.py [--repos PATH ...] [--clone-to DIR] [--marketplace PATH] [--search DIR] [--timer] [--yes] [--discover]
           [--uninstall [--purge]]

`--timer` also installs the timer that reviews sessions every 15 minutes (Linux only). `--uninstall` turns the timer
off first. `--clone-to` clones each address among `--repos` into DIR and configures the clone.
"""

import os
import sys

sys.dont_write_bytecode = True
# Before any other import: a relative PYTHONPATH entry would let a file in the working directory stand in for a module.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from loop import pythonpath  # noqa: E402

del sys.path[0]
if __name__ == "__main__":
    pythonpath.keep_absolute_entries()

import argparse  # noqa: E402
import json  # noqa: E402
from pathlib import Path  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import textwrap  # noqa: E402
from typing import NamedTuple  # noqa: E402

SUPPORTED_PLATFORMS = ("linux", "darwin")
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

# Parts of the loop package import modules Windows lacks, such as fcntl, so this check comes before any import of them.
if sys.platform not in SUPPORTED_PLATFORMS:
    print("improvement loop isn't supported on this platform; it supports macOS, Linux and Windows through WSL2",
          file=sys.stderr)
    sys.exit(1)

# The loop package needs tomllib, so an older interpreter stops here with a message instead of a traceback.
if sys.version_info < (3, 11):
    print("improvement loop needs Python 3.11+", file=sys.stderr)
    sys.exit(1)

from loop import catalog, common, config as loop_config, privacy, state as loop_state, timer  # noqa: E402
from loop.launcher import shim_text  # noqa: E402

REQUIRED_TOOLS = ("git", "jq", "claude")
REPO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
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
    parser.add_argument("--repos", nargs="+", metavar="PATH",
                        help="git checkouts the loop may change, or, with --clone-to, addresses to clone")
    parser.add_argument("--clone-to", metavar="DIR", help="directory to clone each address in --repos into")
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
    if options.clone_to and not any(map(is_address, options.repos or [])):
        parser.error("--clone-to needs an address in --repos")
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


def is_address(value: str) -> bool:
    """Tell whether a --repos value is an address to clone rather than a path."""
    return "://" in value or common.normalize_repo_url(value) is not None


def clone_target(address: str, directory: str) -> Path:
    """Return the folder an address is cloned into: `directory` and the address's last part without `.git`."""
    # No part of a password or token may become the printed folder name. A password may hold `?`, `#` or `/`, so the
    # user part goes first, as in common.host_and_path, and then the query and fragment.
    rest = address.rpartition("@")[2] if "://" in address else address
    name = re.split("[/:]", re.split("[?#]", rest)[0].rstrip("/"))[-1].removesuffix(".git")
    target = Path(directory).resolve() / name
    if REPO_NAME.fullmatch(name) is None:
        raise InstallError(f"{common.failure_text(address)}: the folder name can't be used in git refs; rename the "
                           "folder")
    return target


def marketplace_repos(marketplace: Path) -> set[str]:
    try:
        document = json.loads((marketplace / catalog.FILE).read_text(encoding="utf-8"))
    except (OSError, *common.JSON_ERRORS):
        return set()
    plugins = document.get("plugins") if isinstance(document, dict) else None
    entries = plugins if isinstance(plugins, list) else []
    return {repo for entry in entries if (repo := catalog.entry_repo(entry))}


def listed_origin(path: Path) -> str | None:
    """Return a found checkout's normalized origin, or None for one git can't read: a search skips what it didn't
    ask for, and only a path the user names is refused for it."""
    try:
        return origin_repo(path)
    except InstallError:
        return None


def checkouts_in(search: Path) -> list[Path]:
    """Return the checkouts among search and its immediate subdirectories."""
    if not search.is_dir():
        raise InstallError(f"search directory does not exist: {search}")
    candidates = [search, *sorted(child for child in search.iterdir() if child.is_dir())]
    return [path.resolve() for path in candidates if common.is_checkout(path)]


def discover(search: Path) -> dict:
    """Find the marketplace and the plugin checkouts it lists, in search and its immediate subdirectories."""
    checkouts = checkouts_in(search)
    marketplace = next((path for path in checkouts if os.path.isfile(path / catalog.FILE)), None)
    listed = marketplace_repos(marketplace) if marketplace else set()
    repos = [path for path in checkouts if path != marketplace and listed_origin(path) in listed]
    return {"marketplace": str(marketplace) if marketplace else None, "repos": [str(path) for path in repos]}


def missing_entries(options: argparse.Namespace, found: str | None) -> list[dict[str, str]]:
    """Return the marketplace's entries that neither a checkout in the search nor a configured repo has as its origin.
    The marketplace is chosen as an install chooses it."""
    existing = existing_config()
    marketplace = options.marketplace or existing.get("marketplace") or found
    if not isinstance(marketplace, str):
        return []
    repos = [*checkouts_in(Path(options.search or os.getcwd())), *map(Path, loop_config.repo_paths(existing))]
    path = Path(marketplace).resolve()
    entries, why = catalog.read(path)
    if why is not None:
        say(f"can't read the marketplace {path}: {why}", sys.stderr)
    return [{"name": name, "address": address} for name, address in catalog.unconfigured(entries, repos)]


def installs_listing() -> list[dict[str, str]]:
    """Return the paths an install adds as JSON-ready objects with a path and a purpose."""
    return [{"path": str(entry.path), "purpose": entry.purpose} for entry in installed_paths(common.state_dir())]


def resolve_targets(options: argparse.Namespace, configured: str | None = None) -> tuple[list[Path], Path | None]:
    """Return the repos and the marketplace, if any. The repos come from the flags, or are discovered. The marketplace
    is the flag's, else the configured one, else the one discovered, else none (K6)."""
    needs_search = not options.repos or not (options.marketplace or configured)
    found = discover(Path(options.search or os.getcwd())) if needs_search else None
    if options.repos:
        repos = [clone_target(value, options.clone_to) if is_address(value) else Path(value).resolve()
                 for value in options.repos]
    else:
        repos = [Path(path) for path in found["repos"]]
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


NEEDS_GIT = (
    "{path} needs git and an origin; run what is missing of these there, then add it again: git init, git add <the files "
    "to push>, git commit, git remote add origin <address>, git push origin HEAD, git remote set-head origin <the branch "
    "you pushed>")


def checkout_refusal(path: Path) -> str | None:
    """Return why a path isn't a checkout the loop can use (K2), or None. It needs its own `.git` and an origin."""
    if not common.is_directory(path):
        return f"{path} isn't a folder"
    try:
        if common.is_checkout(path):
            if origin_url(path):
                return None
        elif top := read_checkout(path, "rev-parse", "--show-toplevel"):
            return f"{path} is inside the repository {top}; add that instead"
    except InstallError as problem:
        return str(problem)
    return NEEDS_GIT.format(path=path)


def repo_refusal(path: Path, others: list[Path]) -> str | None:
    """Return why a path can't be added as a repo, or None: K1's refusals, then K2's."""
    return name_refusal(path, others) or checkout_refusal(path)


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


def validate(repos: list[Path], marketplace: Path | None, configured: list[Path], uncloned: tuple = ()) -> None:
    """Refuse a new path that K1 or K2 refuses, and a configured repo that K2 refuses. Check the marketplace when there
    is one, and every git identity. Of a folder in `uncloned`, which is still to be cloned, only the name is checked."""
    taken = list(configured)
    for repo in repos:
        if repo in uncloned:
            problem = name_refusal(repo, taken)
            taken.append(repo)
        elif repo in configured:
            problem = checkout_refusal(repo)
        else:
            problem = repo_refusal(repo, taken)
            taken.append(repo)
        if problem:
            raise InstallError(problem)
    if marketplace is not None:
        if not origin_url(marketplace):
            raise InstallError(f"not a git checkout with an origin: {marketplace}")
        if not (marketplace / catalog.FILE).is_file():
            raise InstallError(f"{marketplace} has no {catalog.FILE}")
    checkouts = [repo for repo in repos if repo not in uncloned]
    problem = identity_refusal([*checkouts, *([marketplace] if marketplace is not None else [])])
    if problem:
        raise InstallError(problem)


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


def merged_config(existing: dict, repos: list[Path], marketplace: Path | None) -> dict:
    """Return the config with the repos added, the marketplace set when there is one and the defaults filled in; the rest
    is kept."""
    return loop_config.with_install(existing, [str(repo) for repo in repos],
                                    str(marketplace) if marketplace is not None else None)


def config_text(existing: dict, repos: list[Path], marketplace: Path | None) -> str:
    """Return the text of the merged config, or raise InstallError when it holds a value the writer can't keep."""
    try:
        return loop_config.dump(merged_config(existing, repos, marketplace))
    except loop_config.ConfigError as error:
        raise InstallError(str(error)) from error


def all_repos(existing: dict, repos: list[Path]) -> list[Path]:
    """Return every repo the loop will be able to change: the configured ones first, then the new ones."""
    configured = [Path(path) for path in loop_config.repo_paths(existing)]
    return [*configured, *(repo for repo in repos if repo not in configured)]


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


def describe_install(repos: list[Path], marketplace: Path | None, units: list, clones: dict[Path, str]) -> None:
    """Print everything the install adds, what it turns on, and the repos and marketplace it may change. `units` are the
    timer's files, when it is to be installed. `clones` holds the address of each repo still to be cloned."""
    say("The installer will add:")
    for entry in installed_paths(common.state_dir()):
        say(f"  {entry.path}")
        say(f"      {entry.purpose}")
    say()
    say(textwrap.fill(timer.consent_text(), width=88, initial_indent="  ", subsequent_indent="  "), multiline=True)
    say()
    say("Repos the loop may change:")
    for path in repos:
        say(f"  {path} (cloned from {common.failure_text(clones[path])})" if path in clones else f"  {path}")
    say(f"Marketplace: {marketplace if marketplace is not None else 'none'}")
    say()
    if units:
        say(f"The timer's files:\n\n{timer.describe(units)}", multiline=True)


def confirm() -> bool:
    print("Proceed? [y/N] ", end="", flush=True)
    answer = sys.stdin.readline().strip()
    print()
    return answer == "y"


def clone(address: str, target: Path) -> None:
    """Clone an address with the user's own git configuration and credentials."""
    shown = common.failure_text(address)
    say(f"cloning {shown} into {target}")
    sys.stdout.flush()
    result = subprocess.run(["git", "clone", "--", address, str(target)], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace", check=False)
    if result.returncode != 0:
        why = common.failure_text(" ".join(result.stderr.split()))
        raise InstallError(f"couldn't clone {shown}: {why}; a clone already made stays, so name its folder in --repos "
                           "next time")


def state_file_contents() -> dict[str, str]:
    """Return the text of each file in the state directory that doesn't depend on what is already there."""
    return {"plugin_root": f"{PLUGIN_ROOT}\n", "python": f"{sys.executable}\n",
            "claude_dir": f"{own_claude_directory()}\n"}


def check_shim_path() -> None:
    """Raise InstallError when the shim's path holds something the install can't replace, before anything is written."""
    path = shim_path()
    if path.is_dir() and not path.is_symlink():
        raise InstallError(f"{path} is a directory; move it away so the installer can write the `improve` command")


def write_install(repos: list[Path], marketplace: Path | None) -> None:
    """Write the state files and the shim. config.toml is read, merged and written in one hold of the state lock,
    after its text is made, so a config the writer can't keep, or a shim path that can't take the shim, stops the
    install before anything is written."""
    check_shim_path()
    state = common.make_private_directory(common.state_dir())
    replace_queue(state)
    with loop_state.state_lock(state):
        existing = existing_config()
        config = config_text(existing, repos, marketplace)
        changed = merged_config(existing, repos, marketplace) != existing
        contents = state_file_contents()
        files = [(state / "config.toml", config, None)] if changed else []
        files += [(state / name, contents[name], None) for name in INSTALLED_FILES if name in contents]
        files.append((shim_path(), shim_text(state), SHIM_MODE))
        for path, content, mode in files:
            say(f"{'written' if write_if_changed(path, content, mode) else 'unchanged'}: {path.absolute()}")
        if not changed:
            say(f"unchanged: {(state / 'config.toml').absolute()}")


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
    addresses = [value for value in options.repos or [] if is_address(value)]
    if addresses and not options.clone_to:
        raise InstallError(f"{common.failure_text(addresses[0])} is an address; name the folder to clone it into with "
                           "--clone-to")
    repos, marketplace = resolve_targets(options, configured if isinstance(configured, str) else None)
    clones = [(address, clone_target(address, options.clone_to)) for address in addresses]
    targets = {target: address for address, target in clones}
    if len(targets) < len(clones):
        shown = ", ".join(common.failure_text(address) for address, _ in clones)
        raise InstallError(f"two addresses would be cloned into one folder; name each once: {shown}")
    configured_paths = [Path(path) for path in loop_config.repo_paths(existing)]
    validate(repos, marketplace, configured_paths, tuple(targets))
    config_text(existing, repos, marketplace)
    listed = all_repos(existing, repos)
    describe_install(listed, marketplace, timer_files(options), targets)
    if not options.yes and not confirm():
        print("Cancelled; nothing was written.")
        return 1
    for address, target in clones:
        clone(address, target)
    if clones:
        validate(repos, marketplace, configured_paths)
    write_install(repos, marketplace)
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
            found = discover(Path(options.search or os.getcwd()))
            found |= {"missing": missing_entries(options, found["marketplace"]), "installs": installs_listing()}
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
