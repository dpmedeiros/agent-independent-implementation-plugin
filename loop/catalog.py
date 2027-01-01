"""What a marketplace's catalog names, and where it differs from the configured repos (Release 6): for ship's pins and
words, `improve repos` and the installer's `--discover`.

A catalog and a manifest are data: of what they hold, only a plain github.com address and a plain name are returned.
"""

from pathlib import Path
import re

from loop import checks, common, state as loop_state

FILE = ".claude-plugin/marketplace.json"
BASE = "refs/remotes/origin/main"
# A normalized repo, and an address as an entry gives it that holds no user part but `git`.
REPO = re.compile(r"github\.com/[a-z0-9._-]+/[a-z0-9._-]+")
ADDRESS = re.compile(r"(?:git@github\.com:|(?:https?|ssh|git)://(?:git@)?github\.com/)[A-Za-z0-9._/-]+", re.IGNORECASE)


def entry_url(entry: object) -> str | None:
    """Return the address of an entry's source: its `url`, or the one its `github` form stands for."""
    source = entry.get("source") if isinstance(entry, dict) else None
    if not isinstance(source, dict):
        return None
    if source.get("source") == "github" and isinstance(source.get("repo"), str):
        return f"https://github.com/{source['repo']}"
    url = source.get("url")
    return url if isinstance(url, str) else None


def entry_repo(entry: object) -> str | None:
    """Return the normalized github.com repo of an entry, or None when it names none."""
    url = entry_url(entry)
    repo = common.normalize_repo_url(url) if url else None
    return repo if repo and REPO.fullmatch(repo) else None


def read(marketplace: Path) -> tuple[list, str | None]:
    """Return (entries, None) for the catalog on the marketplace checkout's origin/main, without a fetch, or ([], why)
    when it can't be read."""
    missing = f"no {FILE} on origin/main"
    if not common.is_checkout(marketplace):
        return [], missing
    try:
        document = checks.json_at(marketplace, BASE, FILE)
    except (checks.TooLarge, OSError) as stopped:
        return [], str(stopped)
    if document is checks.MISSING:
        return [], missing
    if document is checks.UNREADABLE:
        return [], "it isn't valid JSON"
    plugins = document.get("plugins") if isinstance(document, dict) else None
    return (plugins if isinstance(plugins, list) else []), None


class Unreadable(Exception):
    """A checkout's origin can't be read, which is not the same as having none on github.com."""


def github_origin(path: Path) -> str | None:
    """Return the normalized github.com repo of a checkout's origin, or None when it has none. Raises Unreadable."""
    unreadable = Unreadable(f"can't read the origin of {path}")
    if not common.is_checkout(path):
        raise unreadable
    try:
        result = common.checkout_git(path, "remote", "get-url", "origin")
    except (common.CheckoutUnreadable, OSError):
        raise unreadable from None
    if result.returncode == 2:  # `git remote get-url` exits 2 only for a remote that isn't there.
        return None
    if result.returncode != 0:
        raise unreadable
    return common.normalize_repo_url(result.stdout.strip())


def manifest_name(path: Path) -> str | None:
    """Return the plain `name` of the manifest on a repo's default branch, or None when there is none to read."""
    try:
        base = common.base_ref(path)
        for manifest in checks.LOOP_MANIFESTS if base else ():
            document = checks.json_at(path, base, manifest)
            if document is not checks.MISSING:
                name = document.get("name") if isinstance(document, dict) else None
                return loop_state.safe_name(name)
    except (common.CheckoutUnreadable, checks.TooLarge, OSError):
        pass
    return None


def difference(entries: list, path: Path, removed: bool = True) -> str:
    """Return what a repo's line adds when the catalog has its plugin at another address, or, with `removed`, not at all.
    A repo whose origin isn't on github.com gets no words."""
    try:
        origin = github_origin(path)
    except Unreadable:
        return ""
    if origin is None or any(entry_repo(entry) == origin for entry in entries):
        return ""
    name = manifest_name(path)
    if name is None:
        return ""
    named = [entry for entry in entries if isinstance(entry, dict) and entry.get("name") == name]
    moved = next((repo for entry in named if (repo := entry_repo(entry))), None)
    if moved:
        return f"; the marketplace has {name} from {moved}, not from this repo"
    return "; no marketplace entry has its name or address" if removed and not named else ""


def moved_words(marketplace: Path | None, repo: Path) -> str:
    """Return what ship's line about a repo adds when its plugin moved; nothing when the catalog can't be read."""
    return difference(read(marketplace)[0], repo, removed=False) if marketplace else ""


def unconfigured(entries: list, repos: list[Path], skip_moved: bool = False) -> list[tuple[str, str]]:
    """Return (name, address) for each entry with a github.com address that no checkout in `repos` has as its origin.
    With `skip_moved`, an entry a repo's plugin moved to is that repo's, which its line says. Of a repo whose origin
    can't be read, an entry with its folder's name, as its name or at the end of its address, may be that repo's, so it
    is left out too."""
    origins, unread = {}, set()
    for path in repos:
        try:
            origins[path] = github_origin(path)
        except Unreadable:
            unread.add(path.name.lower())
    listed = {entry_repo(entry) for entry in entries}
    moved = {manifest_name(path) for path, origin in origins.items()
             if skip_moved and origin and origin not in listed} - {None}
    found = []
    for entry in entries:
        repo = entry_repo(entry)
        if not repo or repo in origins.values():
            continue
        plain, last = loop_state.safe_name(entry.get("name")), repo.rpartition("/")[2]
        if plain not in moved and not unread & {(plain or "").lower(), last}:
            url = entry_url(entry)
            name = plain or last
            found.append((name, url if ADDRESS.fullmatch(url) else f"https://{repo}"))
    return found
