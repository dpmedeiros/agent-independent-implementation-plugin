"""Create an isolated Conocidex user profile with the optional workflow hooks."""

import argparse
import json
from pathlib import Path
import shlex
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guide_evidence import GUIDES_ROOT, edit_guide_paths, guide_id, guide_revision  # noqa: E402

HOOKS_ROOT = Path(__file__).resolve().parent


def hook_group(matcher, script, **options):
    command = shlex.join([sys.executable, "-B", str(HOOKS_ROOT / script)])
    handler = {"type": "command", "command": command, "timeout": 10, "onFailure": "block", **options}
    return {"matcher": matcher, "hooks": [handler]}


def patch_guide_files(profile):
    requirements, files, developer_instructions = [], {}, []
    for guide in edit_guide_paths():
        contents = (GUIDES_ROOT / guide).read_bytes()
        identifier = guide_id(guide)
        revision = guide_revision(contents)
        relative = Path("guides") / identifier
        files[relative] = contents
        requirements.append({
            "id": identifier, "revision": revision, "sha256": revision, "path": str(profile / relative),
        })
        developer_instructions.append(contents)
    files[Path("developer-instructions.txt")] = b"\n\n".join(developer_instructions)
    return requirements, files


def has_worktree_marker(directory):
    marker = directory / ".git"
    if marker.is_file():
        with marker.open("rb") as stream:
            return stream.read(8) == b"gitdir: "
    return (marker / "HEAD").is_file()


def prepare_profile(profile, patch_guide_gate):
    """Create a new profile. Publish the hook declarations after writing their guide inputs."""
    profile = profile.expanduser().absolute()
    destination = profile.parent.resolve() / profile.name
    if any(has_worktree_marker(parent) for parent in destination.parents):
        raise OSError("Choose a profile directory outside any Git worktree.")

    groups = [hook_group("^Bash$", "commit_guard.py")]
    files = {}
    if patch_guide_gate:
        requirements, files = patch_guide_files(destination)
        groups.append(hook_group("^apply_patch$", "patch_gate.py", inputVersion=2, guideRequirements=requirements))
    files[Path("hooks.json")] = (json.dumps({"hooks": {"PreToolUse": groups}}, indent=2) + "\n").encode("utf-8")

    destination.mkdir(mode=0o700)
    for relative, contents in files.items():
        path = destination / relative
        path.parent.mkdir(exist_ok=True)
        with path.open("xb") as stream:
            stream.write(contents)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path, help="previously nonexistent CODEX_HOME directory")
    parser.add_argument("--patch-guide-gate", action="store_true", help="also prepare the opt-in patch guide check")
    args = parser.parse_args()
    try:
        prepare_profile(args.profile, args.patch_guide_gate)
    except OSError as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
