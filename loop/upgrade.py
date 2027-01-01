"""The plugin upgrade after `improve ship` settles a merge (Release 6): `claude plugin marketplace update`, then
`claude plugin update`, and one line for each plugin. No line changes ship's exit code.

What the commands print is data: a failure code is shown only when it is plain, and a version is stored only when it is.
"""

import json
import os
from pathlib import Path
import posixpath
import shlex
import shutil
import subprocess
import tempfile
from typing import NamedTuple

from loop import checks, common, sessions, shiplog, state as loop_state

TIMEOUT_SECONDS = 300
ANSWER_BYTES = common.MIB
NOT_INSTALLED = ("not_configured", "not_installed", "not_found")
UNREADABLE_ANSWER = "unreadable answer"


class Delivery(NamedTuple):
    """A marketplace entry that a settled merge is in: the catalog's name, the entry, the repo it names and the commit
    it now names."""

    catalog: str
    entry: dict
    repo: Path
    commit: str

    @property
    def plugin(self) -> str:
        return f"{self.entry['name']}@{self.catalog}"


def upgrade_all(deliveries: list[Delivery], marketplace: Path, repos: list[Path]) -> None:
    """Update each delivered plugin once and print its line. `repos` are the configured ones."""
    plugins: dict[str, tuple[Delivery, int]] = {}
    for delivery in deliveries:  # The last commit a run pinned is the one the entry names.
        plugins[delivery.plugin] = (delivery, plugins.get(delivery.plugin, (None, 0))[1] + 1)
    for delivery, count in plugins.values():
        print(loop_state.sanitize(upgrade(delivery, count, marketplace, repos)), flush=True)


def upgrade(delivery: Delivery, count: int, marketplace: Path, repos: list[Path]) -> str:
    """Update one plugin, record what arrived, and return the line about it. Nothing here raises: the fix is merged and
    pinned, so nothing may fail the ship."""
    plugin = delivery.plugin
    update = f"claude plugin update {shlex.quote(plugin)}"
    first = f"claude plugin marketplace update {shlex.quote(delivery.catalog)}"
    try:
        state = common.state_dir()
        clone = sessions.claude_directory(state) / "plugins" / "marketplaces" / delivery.catalog
        # A refresh replaces Claude Code's clone, with what the user has there.
        skipped = os.path.realpath(clone) in {os.path.realpath(path) for path in (marketplace, *repos)}
        folder = shlex.quote(str(clone if skipped else marketplace))
        pull = f"git -C {folder} pull --ff-only"
        first = pull if skipped else first
        return run_upgrade(delivery, count, state, skipped, folder, pull, update, first)
    except Exception as error:  # noqa: BLE001
        return f"{plugin}: couldn't be updated (unexpected error: {error!r}); run {first}, then {update}"


def run_upgrade(delivery: Delivery, count: int, state: Path, skipped: bool, folder: str, pull: str, update: str,
                first: str) -> str:
    plugin, commit = delivery.plugin, delivery.commit
    with checks.budget(fetch_missing=True):
        if (checks.is_loop_repo(delivery.repo, checks.base_of(delivery.repo))
                and checks.tree_entry_mode(delivery.repo, commit, "loop/improve.py") not in checks.REGULAR_FILE_MODES):
            return f"{plugin}: not updated, because {commit[:12]} has no improvement loop and the update would remove it"
        wanted = version_at(delivery)

    answer, why = None, None
    if not skipped:
        answer, why = claude(state, "marketplace", "update", "--json", "--", delivery.catalog)
    if why is None:
        answer, why = claude(state, "update", "--json", "--", plugin)
    if why is None:
        new, outcome = answer.get("newVersion"), answer.get("updateOutcome")
        old, scope = answer.get("oldVersion"), answer.get("scope")
        if not isinstance(new, str) or outcome not in ("updated", "up_to_date"):
            why = UNREADABLE_ANSWER
    if why in NOT_INSTALLED:
        return f"{plugin}: isn't installed in Claude Code here, so nothing was updated"
    if why is not None:
        return f"{plugin}: couldn't be updated ({why}); run {first}, then {update}"

    if wanted is None:
        return f"{plugin}: is at {new}; the loop can't tell whether that has the fix"
    if new != wanted:
        return (f"{plugin}: is at {new}, not {wanted}, so it may lack the fix; if Claude Code reads the marketplace "
                f"from {folder}, run {pull}, then {update}")
    if outcome == "up_to_date":
        return (f"{plugin}: was at {wanted} already, the version of the merged fix; if an earlier commit had that "
                "version too, this install may lack the fix until the plugin's version is raised")
    if not isinstance(old, str) or not isinstance(scope, str):
        return f"{plugin}: couldn't be updated ({UNREADABLE_ANSWER}); run {update}"
    if all(map(loop_state.safe_name, (wanted, delivery.entry["name"], delivery.catalog))):
        shiplog.upgraded(plugin, wanted, count)
    fixes = "1 fix" if count == 1 else f"{count} fixes"
    return (f"{plugin}: updated from {old} to {wanted} at {scope} scope ({fixes}); restart Claude Code sessions to use "
            "it")


def version_at(delivery: Delivery) -> str | None:
    """Return the version Claude Code gives the plugin at the delivered commit, or None when it can't be told."""
    path = delivery.entry["source"].get("path")
    if path is not None and not isinstance(path, str):
        return None
    manifest = posixpath.join((path or "").removeprefix("./").strip("/"), ".claude-plugin/plugin.json")
    try:
        document = checks.json_at(delivery.repo, delivery.commit, manifest)
    except checks.TooLarge:
        return None
    if not isinstance(document, dict):
        return None
    if "version" in document:
        version = document["version"]
        return version if isinstance(version, str) and version else None
    return None if "version" in delivery.entry or path is not None else delivery.commit[:12]


def claude(state: Path, *arguments: str) -> tuple[dict | None, str | None]:
    """Run `claude plugin <arguments>` from the state directory, in a process group of its own. Return (answer, None)
    for the JSON on its last line when that says it worked, else (None, why)."""
    command = shlex.split(os.environ.get("IMPROVEMENT_LOOP_CLAUDE", "claude"))
    if not command or shutil.which(command[0]) is None:
        return None, "claude isn't on PATH"
    # A file, not a pipe, so that only the end of what the command printed is ever held in memory.
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen([*command, "plugin", *arguments], cwd=state, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.DEVNULL, start_new_session=True,
                                   env=common.claude_environment(state, os.environ))
        try:
            process.wait(timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            return None, "timed out"
        finally:
            common.kill_process_group(process)
        output.seek(max(output.seek(0, os.SEEK_END) - ANSWER_BYTES, 0))
        printed = output.read().decode("utf-8", "replace")

    try:
        answer = json.loads(printed.rstrip().split("\n")[-1])
    except common.JSON_ERRORS:
        answer = None
    if not isinstance(answer, dict):
        answer = {}
    if process.returncode == 0 and answer.get("outcome") == "ok":
        return answer, None
    code = loop_state.safe_name(answer.get("failureCode"))
    return None, code or (f"exit {process.returncode}" if process.returncode else UNREADABLE_ANSWER)
