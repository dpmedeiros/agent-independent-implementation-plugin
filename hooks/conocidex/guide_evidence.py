"""Identify the bundled edit guides consistently in user profiles and patch hook input."""

import hashlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from read_gate import (  # noqa: E402
    CODE_EDIT_GUIDES,
    LANGUAGE_STEMS,
    SKILL_EDIT_GUIDES,
    default_docs_root,
    language_guides,
)

GUIDES_ROOT = Path(default_docs_root())


def guide_id(relative_path):
    return relative_path.replace("/", ".")


def guide_revision(contents):
    return hashlib.sha256(contents).hexdigest()


def edit_guide_paths():
    languages = (guide for suffix in LANGUAGE_STEMS for guide in language_guides("file" + suffix, GUIDES_ROOT))
    return tuple(dict.fromkeys((*CODE_EDIT_GUIDES, *languages, *SKILL_EDIT_GUIDES)))
