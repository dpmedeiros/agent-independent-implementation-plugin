"""Install and run the Independent Implementation launcher for a dedicated Conocidex profile."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile


MARKETPLACE = "agent-plugin-marketplace"
PLUGIN = "independent-implementation"
PLUGIN_ID = f"{PLUGIN}@{MARKETPLACE}"
LAUNCHER = "conocidex-hooks.py"
STATE = ".conocidex-hooks"
HOOKS = "hooks.json"
READY = ".ready"
INSTRUCTIONS = "developer-instructions.txt"
MODES = ("commit", "patch")
VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]*")
BUNDLE_TARGET = re.compile(
    rf"{re.escape(STATE)}/{VERSION.pattern}/bundle-[a-z0-9_]+/(?:{'|'.join(MODES)})/{re.escape(HOOKS)}"
)
REINSTALL = f"Run `conocidex plugin add {PLUGIN_ID}` with this profile's CODEX_HOME and retry."


def has_worktree_marker(directory):
    marker = directory / ".git"
    if marker.is_file():
        with marker.open("rb") as stream:
            return stream.read(8) == b"gitdir: "
    return (marker / "HEAD").is_file()


def require_outside_worktree(path):
    if any(has_worktree_marker(directory) for directory in (path, *path.parents)):
        raise OSError("Choose a profile directory outside any Git worktree.")


def require_trusted_ancestors(path, *, create=False):
    """Check canonical directories from the root down before trusting their children."""
    trusted_owners = (0, os.getuid())
    for directory in reversed(path.parents):
        try:
            status = directory.lstat()
        except FileNotFoundError:
            if not create:
                raise
            directory.mkdir(mode=0o700, exist_ok=True)
            status = directory.lstat()

        shared_write = status.st_mode & 0o022
        sticky = status.st_mode & stat.S_ISVTX
        if (not stat.S_ISDIR(status.st_mode) or status.st_uid not in trusted_owners
                or (shared_write and not sticky)):
            raise OSError(f"Unsafe profile parent {directory}. Choose a path owned by you or root with the sticky bit "
                          "on any parent writable by other users.")


def private_directory(path):
    """Create or verify a directory accessible only to the current user."""
    path.mkdir(mode=0o700, exist_ok=True)
    status = path.lstat()
    if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.getuid() or status.st_mode & 0o077:
        raise OSError(f"Expected a private directory owned by the current user at {path}.")


def owned_selection(profile):
    """Return the relative target of a launcher-owned declaration, if one exists."""
    path = profile / HOOKS
    if path.is_symlink():
        target = path.readlink()
        declaration = profile / target
        if (BUNDLE_TARGET.fullmatch(str(target)) and declaration.resolve() == declaration
                and declaration.with_name(READY).is_file()):
            return target
    if os.path.lexists(path):
        raise OSError(f"{path} already exists. Choose a dedicated profile without a manual {HOOKS}.")
    return None


def install(profile):
    """Copy a standalone launcher without replacing user files."""
    profile = profile.expanduser().resolve()
    require_outside_worktree(profile)
    require_trusted_ancestors(profile, create=True)
    private_directory(profile)
    owned_selection(profile)

    source = Path(__file__).resolve()
    destination = profile / LAUNCHER
    with tempfile.TemporaryDirectory(dir=profile) as staging:
        temporary = Path(staging) / LAUNCHER
        shutil.copyfile(source, temporary)
        temporary.chmod(0o600)
        try:
            os.link(temporary, destination)
        except FileExistsError:
            status = destination.lstat()
            if (not stat.S_ISREG(status.st_mode) or status.st_uid != os.getuid() or status.st_mode & 0o077
                    or destination.read_bytes() != source.read_bytes()):
                raise OSError(f"{destination} already exists. Move it aside to install this launcher.") from None
    print(f"Installed {destination}")


def enabled_version(environment):
    """Read the exact enabled plugin version from the profile's Conocidex registry."""
    command = ["conocidex", "plugin", "list", "--marketplace", MARKETPLACE, "--json"]
    try:
        result = subprocess.run(command, env=environment, check=True, capture_output=True, text=True)
        listing = json.loads(result.stdout)
    except FileNotFoundError:
        raise OSError("Conocidex was not found. Install it or add it to PATH and retry.") from None
    except (subprocess.CalledProcessError, ValueError):
        raise OSError(f"Could not read the Conocidex plugin registry. {REINSTALL}") from None

    installed = listing.get("installed") if isinstance(listing, dict) else None
    if not isinstance(installed, list):
        raise OSError(f"Could not read the installed Conocidex plugins. {REINSTALL}")
    matches = [entry for entry in installed if isinstance(entry, dict) and entry.get("pluginId") == PLUGIN_ID]
    if len(matches) != 1 or matches[0].get("installed") is not True or matches[0].get("enabled") is not True:
        raise OSError(f"{PLUGIN_ID} must be installed and enabled. {REINSTALL}")

    version = matches[0].get("version")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise OSError(f"Conocidex reported an invalid version for {PLUGIN_ID}. {REINSTALL}")
    return version


def package_preparer(profile, version, patch_guide_gate):
    """Locate the profile cache entry and check the selected hook entry points."""
    package = profile / "plugins/cache" / MARKETPLACE / PLUGIN / version
    files = ["hooks/conocidex/prepare_profile.py", "hooks/conocidex/commit_guard.py"]
    if patch_guide_gate:
        files.append("hooks/conocidex/patch_gate.py")
    if package.resolve() != package or any(
        not (package / name).is_file() or not (package / name).resolve().is_relative_to(package) for name in files
    ):
        raise OSError(f"The installed {PLUGIN_ID} package at {package} is incomplete. {REINSTALL}")
    return package / files[0]


@contextmanager
def lock_state(state):
    """Serialize launcher operations. The generator inherits the lock until it exits."""
    try:
        import fcntl
    except ImportError:
        raise OSError("The managed Conocidex launcher requires Unix file locking.") from None

    private_directory(state)
    descriptor = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield descriptor
    finally:
        os.close(descriptor)


def prepare_bundle(directory, mode, preparer, lock_descriptor):
    """Write a new bundle at its final path, isolated from existing files."""
    private_directory(directory)
    generation = Path(tempfile.mkdtemp(prefix="bundle-", dir=directory))
    bundle = generation / mode
    command = [sys.executable, "-B", str(preparer), str(bundle)]
    if mode == "patch":
        command.append("--patch-guide-gate")
    if subprocess.run(command, pass_fds=(lock_descriptor,)).returncode:
        raise OSError(f"Could not prepare Conocidex hooks. {REINSTALL}")
    return bundle


def publish_selection(profile, target):
    """Point the user declaration at a complete bundle with one atomic change."""
    current = owned_selection(profile)
    if current is None:
        (profile / HOOKS).symlink_to(target)
    elif current != target:
        with tempfile.TemporaryDirectory(dir=profile / STATE) as staging:
            temporary = Path(staging) / HOOKS
            temporary.symlink_to(target)
            temporary.replace(profile / HOOKS)


def synchronize(profile, environment, patch_guide_gate):
    """Select a bundle and return the invocation-specific developer instructions."""
    require_outside_worktree(profile)
    require_trusted_ancestors(profile)
    private_directory(profile)
    owned_selection(profile)
    mode = "patch" if patch_guide_gate else "commit"

    with lock_state(profile / STATE) as descriptor:
        version = enabled_version(environment)
        preparer = package_preparer(profile, version, patch_guide_gate)
        directory = Path(STATE) / version
        current = owned_selection(profile)
        if current is not None and current.is_relative_to(directory) and current.parent.name == mode:
            bundle = profile / current.parent
        else:
            bundle = prepare_bundle(profile / directory, mode, preparer, descriptor)
        declaration = bundle / HOOKS
        if not declaration.is_file() or declaration.is_symlink():
            raise OSError(f"Could not read the generated hook declaration at {declaration}.")
        instructions = (bundle / INSTRUCTIONS).read_bytes().decode("utf-8") if patch_guide_gate else None
        target = declaration.relative_to(profile)
        if target != current:
            (bundle / READY).touch(exist_ok=False)
            publish_selection(profile, target)
    return instructions


def reject_guide_override(extra):
    """Reject a client override that would replace the required patch guides."""
    arguments = iter(extra)
    for argument in arguments:
        if argument == "--":
            break
        if argument in ("-c", "--config"):
            value = next(arguments, "")
        elif argument.startswith("--config="):
            value = argument.removeprefix("--config=")
        elif argument.startswith("-c"):
            value = argument.removeprefix("-c").removeprefix("=")
        else:
            continue
        key, equals, _ = value.partition("=")
        if equals and key.strip() == "developer_instructions":
            raise OSError("--patch-guide-gate supplies developer_instructions. Remove the -c/--config override.")


def run(profile, patch_guide_gate, sync_only, extra):
    """Refresh the hooks, then start Conocidex in the caller's project directory."""
    if patch_guide_gate:
        reject_guide_override(extra)
    environment = dict(os.environ, CODEX_HOME=str(profile))
    instructions = synchronize(profile, environment, patch_guide_gate)
    if sync_only:
        return

    command = ["conocidex", "--enable", "hooks", "--enable", "pre_tool_use_human_approval"]
    if instructions is not None:
        command.extend(["-c", "developer_instructions=" + json.dumps(instructions, ensure_ascii=False)])
    os.execvpe(command[0], command + extra, environment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    installation = commands.add_parser("install", help="copy the launcher to an isolated profile")
    installation.add_argument("profile", type=Path)
    launch = commands.add_parser(
        "run", help="synchronize hooks and launch Conocidex", epilog="Use -- before client arguments.",
    )
    launch.add_argument(
        "--patch-guide-gate", action="store_true", help="also require guide delivery for direct patches",
    )
    launch.add_argument("--sync-only", action="store_true", help="prepare the hooks without launching Conocidex")

    arguments = sys.argv[1:]
    separator = arguments.index("--") if "--" in arguments else len(arguments)
    args = parser.parse_args(arguments[:separator])
    extra = arguments[separator + 1:]
    try:
        if args.command == "install":
            if extra:
                installation.error("install does not take client arguments")
            install(args.profile)
        else:
            run(Path(__file__).resolve().parent, args.patch_guide_gate, args.sync_only, extra)
    except (OSError, RuntimeError, UnicodeError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
