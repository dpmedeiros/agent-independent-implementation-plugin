"""Supply condition A to the CLI without relying on the checkout's Git history."""

import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from test_guidance import commit, git


BASELINE = "63758af30e53f6022b82478c450b1790732e9dd0"


def use_fixture_history(test):
    root = Path(test.enterContext(tempfile.TemporaryDirectory()))
    test.enterContext(patch.dict(os.environ, GIT_DIR=str(root / ".git"), GIT_WORK_TREE=str(root)))
    for variable in ("GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY", "GIT_NO_REPLACE_OBJECTS",
                     "GIT_REPLACE_REF_BASE"):
        os.environ.pop(variable, None)
    git(root, "init", "-q", "--object-format=sha1")
    for name in ("guides/independent-implementation/CODE_STYLE.md",
                 "guides/independent-implementation/code-style/testing.md",
                 "skills/independent-implementation/references/acceptance-testing.md",
                 "skills/independent-implementation/references/test-design.md"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"Historical guidance for {path.name}.\n", encoding="utf-8")

    # Resolve only the expected pinned hash and paths, in this disposable repository.
    git(root, "update-ref", f"refs/replace/{BASELINE}", commit(root))
