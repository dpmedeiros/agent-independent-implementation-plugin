"""config.toml: the writer for the one schema the loop uses, and the reader that names a file it can't parse.

The standard library reads TOML but can't write it. dump() writes top-level strings, integers, booleans and arrays of
strings, then one level of [repo."<path>"] tables holding the same value types. A value of any other type stops the
write with a ConfigError that names its key, so a rewrite never drops what it can't represent. Comments are not kept.
Callers hold the state lock (loop.state) around a load, a change and a dump.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import tomllib
from typing import NamedTuple

from loop import cli

BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
REPO_TABLE = "repo"
DEFAULT_SHIP = "prepare"
REFUSAL = "config.toml has a value improve can't rewrite: "
DEFAULT_FINDINGS_DAYS = 14
FINDINGS_DAYS_RANGE = range(7, 366)


class ConfigError(Exception):
    """config.toml can't be read or written as it is; its message names the file or the key and is fit to print."""


def quote(text: str) -> str:
    """Quote a TOML basic string. JSON's escapes are TOML's, except that json.dumps leaves U+007F raw."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ConfigError(f"{REFUSAL}{text!r}") from None
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def key_text(name: str) -> str:
    return name if BARE_KEY.fullmatch(name) else quote(name)


def value_text(name: str, value: object) -> str:
    """Return the TOML text of a supported value, or raise ConfigError naming the key."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return quote(value)
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return "[" + ", ".join(quote(item) for item in value) + "]"
    raise ConfigError(REFUSAL + name)


def lines_of(values: dict) -> list[str]:
    return [f"{key_text(name)} = {value_text(name, value)}" for name, value in values.items()]


def table_lines(tables: object) -> list[str]:
    """Return the lines of every [repo."<path>"] table, a blank line before each."""
    if not isinstance(tables, dict) or not all(isinstance(values, dict) for values in tables.values()):
        raise ConfigError(REFUSAL + REPO_TABLE)
    lines = []
    for path, values in tables.items():
        lines += ["", f"[{REPO_TABLE}.{quote(path)}]", *lines_of(values)]
    return lines


def dump(document: dict) -> str:
    """Return the TOML text of a document in the loop's schema, or raise ConfigError naming the key it can't write."""
    top_level = {name: value for name, value in document.items() if name != REPO_TABLE}
    lines = lines_of(top_level)
    if REPO_TABLE in document:
        lines += table_lines(document[REPO_TABLE])
    text = "\n".join(lines).lstrip("\n")
    return text + "\n" if text else ""


def load(state: Path) -> dict | None:
    """Return the parsed config.toml in the state directory, None when it doesn't exist, or raise ConfigError when it
    doesn't parse. A missing file means the loop is off; an empty one is an empty document."""
    path = state / "config.toml"
    if not path.is_file():
        return None
    try:
        return tomllib.loads(path.read_bytes().decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path} does not parse as TOML ({error}); fix or move it away") from error


# The repos, as every writer fills in what 0.2.81's configuration lacks


def repo_paths(document: dict) -> list[str]:
    repos = document.get("repos")
    return [repo for repo in repos if isinstance(repo, str)] if isinstance(repos, list) else []


def repo_tables(document: dict) -> dict:
    tables = document.get(REPO_TABLE)
    return tables if isinstance(tables, dict) else {}


def repo_name(path: str | Path) -> str:
    """Return a configured repo's name: the last part of the path as it is configured, never the name of what a link
    there leads to. Its refs, its `published.json` entries, its clone and its default key are found by this name."""
    return Path(path).name


def repo_key(document: dict, path: str) -> str:
    """Return the key of a configured repo: its table's `key`, or its name."""
    table = repo_tables(document).get(path)
    key = table.get("key") if isinstance(table, dict) else None
    return key if isinstance(key, str) and key else repo_name(path)


class Repo(NamedTuple):
    """A configured repo: the key items and refs know it by, the path of the user's checkout or folder, and whether it
    is a folder the loop tracks without git (K2). Its refs, base and fixes live in `home`."""

    key: str
    path: Path
    folder: bool = False

    @property
    def home(self) -> Path:
        """Where git reads and writes this repo's refs: its checkout, or for a folder its store (K11)."""
        return store_path(self.path) if self.folder else self.path

    @property
    def names(self) -> set[str]:
        """The names a file of this repo may be written with (K43): its key, and its directory's name."""
        return {self.key, repo_name(self.path)}


def store_path(path: str | Path) -> Path:
    """Return the store of a folder: a bare repository at <state>/folders/<name>.git, which stands in for a checkout."""
    return cli.state_dir() / "folders" / f"{repo_name(path)}.git"


def is_folder(document: dict, path: str) -> bool:
    """Tell whether the configured path is a folder: only its table's `folder = true` says so, never what is at the
    path or whether a store exists (K2)."""
    table = repo_tables(document).get(path)
    return isinstance(table, dict) and table.get("folder") is True


def repos(document: dict) -> list[Repo]:
    return [Repo(repo_key(document, path), Path(path), is_folder(document, path)) for path in repo_paths(document)]


def findings_days(document: dict) -> tuple[int, bool]:
    """Return the findings window in days (K18) and whether the setting is usable. `findings_days` is optional: without
    it the window is 14 days, and so it is for a value that isn't a whole number from 7 to 365, which isn't usable."""
    value = document.get("findings_days")
    if value is None:
        return DEFAULT_FINDINGS_DAYS, True
    if isinstance(value, int) and not isinstance(value, bool) and value in FINDINGS_DAYS_RANGE:
        return value, True
    return DEFAULT_FINDINGS_DAYS, False


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def with_defaults(document: dict) -> dict:
    """Return a copy of the document with `installed_at` and, for each repo without one, a [repo] table whose key is
    the directory name and whose ship setting is `prepare`. Everything else is kept. A `repo` that isn't a table of
    tables, such as `repo = "x"` or `[[repo]]`, raises ConfigError, as the writer would refuse it."""
    if REPO_TABLE in document and not isinstance(document[REPO_TABLE], dict):
        raise ConfigError(REFUSAL + REPO_TABLE)
    merged = {**document}
    merged.setdefault("installed_at", now_text())
    tables = dict(repo_tables(document))
    for path in repo_paths(document):
        tables.setdefault(path, {"key": repo_name(path), "ship": DEFAULT_SHIP})
    if tables or REPO_TABLE in document:
        merged[REPO_TABLE] = tables
    return merged


def without_repos(document: dict, paths: list[str]) -> dict:
    """Return the document without these paths in `repos` and without their [repo] tables, and keep everything else.
    A `repos` or `repo` value of another shape raises ConfigError, as the writer would refuse it."""
    known = document.get("repos", [])
    if not isinstance(known, list):
        raise ConfigError(REFUSAL + "repos")
    merged = {**document, "repos": [repo for repo in known if repo not in paths]}
    if REPO_TABLE in document:
        if not isinstance(document[REPO_TABLE], dict):
            raise ConfigError(REFUSAL + REPO_TABLE)
        merged[REPO_TABLE] = {path: table for path, table in document[REPO_TABLE].items() if path not in paths}
    return merged


def with_install(document: dict, repos: list[str], marketplace: str | None, folders: list[str] = ()) -> dict:
    """Return the document with the given repos and folders added to `repos` (those already there stay where they are,
    and a path spelled differently counts as the one already there) and the marketplace set when one is given (without
    one, the document's own stays, if it has one), and the defaults of with_defaults for everything. A folder gets
    `folder = true` in its table in the same write; a git repo loses a `folder` that a table left by a hand edit still
    holds (K2). A `repos` value that isn't a list of strings raises ConfigError, never loses an entry."""
    known = document.get("repos", [])
    if not isinstance(known, list) or not all(isinstance(repo, str) for repo in known):
        raise ConfigError(REFUSAL + "repos")
    listed = {Path(repo) for repo in known}
    added = []
    for repo in [*repos, *folders]:
        if Path(repo) not in listed:
            listed.add(Path(repo))
            added.append(repo)
    merged = {**document, "repos": [*known, *added]}
    if marketplace is not None:
        merged["marketplace"] = marketplace
    tables = dict(repo_tables(document))
    for path in added:
        table = {name: value for name, value in (tables.get(path) or {}).items() if name != "folder"}
        if path in folders:
            tables[path] = {**({"key": repo_name(path), "ship": DEFAULT_SHIP} if not table else table), "folder": True}
        elif table or path in tables:
            tables[path] = table
    if tables or REPO_TABLE in document:
        merged[REPO_TABLE] = tables
    return with_defaults(merged)
