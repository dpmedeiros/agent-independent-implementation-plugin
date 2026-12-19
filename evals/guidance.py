"""Select guidance evaluations from committed changes and grade each selected suite once."""

from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess


@dataclass(frozen=True)
class Suite:
    """Trusted host configuration. Only the host supplies executable callbacks."""

    name: str
    guide: str
    label: str
    directory: str
    watch: tuple[str, ...] = ()
    replay: Callable[[], None] | None = None
    model: bool = True


Tree = dict[PurePosixPath, tuple[str, str]]
Reviewer = Callable[[str, str, dict], dict]


def _git(root: Path, *args: str) -> bytes:
    # A hook's GIT_DIR and object database belong to the caller, not a nested checkout.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    result = subprocess.run(["git", "--no-replace-objects", "-C", str(root), *args], env=env,
                            stdin=subprocess.DEVNULL, capture_output=True)
    if result.returncode:
        raise ValueError(f"Cannot read Git inputs in {root}: {os.fsdecode(result.stderr).strip()}")
    return result.stdout


def _tree(root: Path, revision: str) -> Tree:
    entries = {}
    for record in _git(root, "ls-tree", "-rz", "--full-tree", revision).split(b"\0"):
        if not record:
            continue
        metadata, name = record.split(b"\t", 1)
        mode, _, oid = metadata.decode("ascii").split()
        entries[PurePosixPath(os.fsdecode(name))] = mode, oid
    return entries


def _read(root: Path, tree: Tree, path: PurePosixPath) -> str:
    for parent in path.parents:
        mode, pin = tree.get(parent, ("", ""))
        if mode == "160000":
            nested = root / parent
            if nested.resolve() != nested or not (nested / ".git").exists():
                raise ValueError(f"Initialize the pinned submodule at {nested}")
            return _read(nested, _tree(nested, pin), path.relative_to(parent))
    mode, oid = tree.get(path, ("", ""))
    if mode not in {"100644", "100755"}:
        raise ValueError(f"Expected a committed regular file at {root / path}")
    return _git(root, "cat-file", "blob", oid).decode("utf-8")


def _paragraph(text: str, label: str) -> str | None:
    if not label or text.count(label) != 1:
        return None
    for paragraph in re.split(r"\n(?:[ \t]*\n)+", text.replace("\r\n", "\n")):
        if paragraph.startswith(label) and paragraph.removeprefix(label).strip():
            return paragraph.rstrip("\n")
    return None


def _affected(root: Path, suite: Suite, candidate: Tree, previous: Tree, changes: set[PurePosixPath]) -> bool:
    guide = PurePosixPath(suite.guide)
    directory = PurePosixPath(suite.directory)
    watched = [directory, *map(PurePosixPath, suite.watch)]
    # A gitlink is the only changed path visible for inputs inside a submodule.
    if any(path in changes or changes.intersection(path.parents) for path in watched):
        return True
    if changes.intersection(guide.parents) or any(directory in path.parents for path in changes):
        return True
    if guide not in changes:
        return False
    if guide not in previous or guide not in candidate:
        return True
    before = _paragraph(_read(root, previous, guide), suite.label)
    return before is None or before != _paragraph(_read(root, candidate, guide), suite.label)


def _validate_key(schema: dict, key: dict) -> None:
    """Accept only a closed object containing a fixed count of decisions from a string enum."""
    try:
        decisions = schema["properties"]["decisions"]
        count = decisions["minItems"]
        choices = decisions["items"]["enum"]
    except (KeyError, TypeError) as error:
        raise ValueError("Missing decisions schema, count or choices") from error
    if type(count) is not int or count < 1 or type(decisions.get("maxItems")) is not int:
        raise ValueError("Decision counts must be positive integers")
    if not isinstance(choices, list) or not choices or not all(isinstance(s, str) and s.strip() for s in choices):
        raise ValueError("Expected a nonempty list of decision strings")
    if schema.get("additionalProperties") is not False or not isinstance(schema.get("$schema", ""), str):
        raise ValueError("Expected a closed object schema")
    shape = {
        "type": "object", "required": ["decisions"], "additionalProperties": False,
        "properties": {"decisions": {
            "type": "array", "minItems": count, "maxItems": count,
            "items": {"type": "string", "enum": choices},
        }},
    }
    if {k: v for k, v in schema.items() if k != "$schema"} != shape or len(set(choices)) != len(choices):
        raise ValueError("Expected a closed decisions schema with a fixed count and distinct choices")
    if not isinstance(key, dict) or set(key) != {"decisions"} or not isinstance(key["decisions"], list):
        raise ValueError("Expected an answer key with just a decisions array")
    if len(key["decisions"]) != count or any(item not in choices for item in key["decisions"]):
        raise ValueError("Answer key does not match the decision count or choices")


def _evaluate(root: Path, tree: Tree, suite: Suite, review: Reviewer | None) -> None:
    paragraph = _paragraph(_read(root, tree, PurePosixPath(suite.guide)), suite.label)
    if paragraph is None:
        raise ValueError(f"Expected one nonempty paragraph starting with {suite.label!r} in {suite.guide}")
    if suite.replay is not None:
        suite.replay()
    if not suite.model:
        if suite.replay is None:
            raise ValueError("A replay-only suite requires a replay callback")
        return
    if review is None:
        raise ValueError("A model evaluation requires a reviewer")
    directory = PurePosixPath(suite.directory)
    task = _read(root, tree, directory / "task.md")
    if not task.strip():
        raise ValueError("Empty evaluation task")
    schema = json.loads(_read(root, tree, directory / "response.schema.json"))
    key = json.loads(_read(root, tree, directory / "expected.json"))
    _validate_key(schema, key)
    prompt = ("Use only the policy and task below. Do not use tools. Return only JSON.\n\n"
              f"Policy\n\n{paragraph}\n\n{task}")
    if review(suite.name, prompt, schema) != key:
        raise ValueError(f"Reviewer decisions differ from {directory / 'expected.json'}")


def run(root: Path, head: str, bases: list[str], suites: list[Suite], review: Reviewer | None = None) -> list[str]:
    """Run affected suites in registration order. Return their names or raise on the first failure."""
    root = root.resolve()
    candidate = _tree(root, head)
    comparisons = []
    for base in set(bases):
        previous = _tree(root, base)
        changes = {path for path, _ in candidate.items() ^ previous.items()}
        comparisons.append((previous, changes))
    if not comparisons:
        comparisons.append(({}, set(candidate)))

    passed = []
    for suite in suites:
        if not any(_affected(root, suite, candidate, before, changes) for before, changes in comparisons):
            continue
        try:
            _evaluate(root, candidate, suite, review)
        except ValueError as error:
            raise ValueError(f"Guidance evaluation {suite.name} failed. {error}") from error
        passed.append(suite.name)
    return passed
