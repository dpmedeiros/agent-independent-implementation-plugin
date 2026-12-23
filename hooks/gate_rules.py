"""Pure rule knowledge for the hook modules: which files are code, which names are review skills and where guides sit.

Every gate is a proxy. It proves that a path matched or a name matched, not that a guide was followed. Nothing here
touches the file system, and the rules that only `read_gate.py` uses live in that script.
"""
import os

DOCS_DIR_NAME = "guides/independent-implementation"

CODE_EXTENSIONS = frozenset(
    ".java .kt .js .jsx .ts .tsx .mjs .cjs .py .sh .go .rs .rb .c .cc .cpp .h .hpp .cs .swift .scala .php".split()
    + [".ipynb", ".plist"]
)

REVIEW_NAME_PART = "review"


def last_segment(name):
    """The part of a skill name after its final colon, so `plugin:code-review` and `code-review` compare equal."""
    return name.split(":")[-1]


def extension_of(path):
    return os.path.splitext(path)[1].lower()


def is_code_file(path):
    return extension_of(path) in CODE_EXTENSIONS


def has_path_suffix(path, suffix):
    """True when `path` equals `suffix` or ends with `/` + `suffix`, so a longer directory name never matches."""
    return path == suffix or path.endswith("/" + suffix)


def is_review_skill(name):
    """True when the part of `name` after its last colon contains `REVIEW_NAME_PART`, in any letter case.

    The match is a plain substring, so `preview` counts, and a plugin prefix or middle segment that contains the text
    does not.
    """
    return REVIEW_NAME_PART in last_segment(name).lower()
