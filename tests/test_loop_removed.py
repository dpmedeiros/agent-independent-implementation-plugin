"""The package ships without the improvement loop, which lives on a branch of its own."""
import json
from pathlib import Path, PurePosixPath
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]

# Everything the package ships except tests/, which has to name the loop to check for it. Listing the entries keeps
# out what a checkout may hold besides, such as .git or local settings. Claude-only skills would go in claude/.
SHIPPED = ("README.md", "CLAUDE.md", "plugin.json", ".claude-plugin", ".agents", ".github", "agents", "claude", "codex",
           "docs", "evals", "guides", "hooks", "skills", "tools")

# "loop" and "improve" are ordinary words, so only the loop's name, paths, hook and commands count.
LOOP_MENTION = re.compile(
    r"improvement[\s_-]+loop"
    r"|(?<![\w-])loop/"
    r"|\bevals/loop-"
    r"|\bhook_start\b"
    r"|`improve\b"
    r"|\bimprove (?:ship|timer|repos|dismiss|pause|resume)\b",
    re.IGNORECASE)


def files_under(path):
    """The files at or below path, without compiled Python; none when it doesn't exist."""
    candidates = [path] if path.is_file() else sorted(path.rglob("*"))
    return [file for file in candidates if file.is_file() and "__pycache__" not in file.parts]


def mentions_of(files):
    """Describe the first loop mention in each file's path or text as `path: mention`."""
    found = []
    for file in files:
        name = file.relative_to(ROOT).as_posix()
        mention = LOOP_MENTION.search(f"{name}\n{file.read_text(encoding='utf-8', errors='replace')}")
        if mention:
            found.append(f"{name}: {mention.group()}")
    return found


class LoopRemovedTests(unittest.TestCase):
    def test_given_the_package_when_the_loop_folder_is_listed_then_it_holds_no_file(self):
        self.assertEqual([], [file.name for file in files_under(ROOT / "loop")])

    def test_given_the_claude_manifest_when_its_skill_folders_are_read_then_the_loops_folder_is_not_among_them(self):
        # Given
        manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))

        # When: the field may be absent, one folder or a list of them.
        declared = manifest.get("skills", [])
        folders = [PurePosixPath(folder) for folder in ([declared] if isinstance(declared, str) else declared)]

        # Then
        self.assertNotIn(PurePosixPath("claude/skills"), folders)

    def test_given_every_skill_in_the_package_when_read_then_none_is_about_the_loop(self):
        # Given
        skills = [file for entry in SHIPPED for file in files_under(ROOT / entry) if file.name == "SKILL.md"]
        self.assertIn(ROOT / "skills" / "independent-implementation" / "SKILL.md", skills)

        # Then
        self.assertEqual([], mentions_of(skills))

    def test_given_the_shipped_files_when_read_then_none_mentions_the_loop(self):
        for entry in SHIPPED:
            with self.subTest(entry=entry):
                self.assertEqual([], mentions_of(files_under(ROOT / entry)))


class LoopMentionTests(unittest.TestCase):
    def test_given_text_about_the_loop_when_searched_then_it_is_a_mention(self):
        for text in ("the improvement loop", "an improvement\nloop", "skills/improvement-loop-setup/SKILL.md",
                     "[state](../../loop/state.py)", "`loop/` holds", ".agents/evals/loop-repeats/README.md",
                     "run improve ship", "`improve review` reviews", "hooks/hook_start.py"):
            with self.subTest(text=text):
                self.assertIsNotNone(LOOP_MENTION.search(text))

    def test_given_ordinary_uses_of_the_words_when_searched_then_none_is_a_mention(self):
        for text in ("given-looping-export-pages-when-asked-why", "export.py loops until its alarm ends it",
                     "a loop or a queued task", "an ephemeral loopback TCP port", "identify what should improve.",
                     "Does the guidance improve decisions?", "improve review quality", 'subtype == "hook_started"'):
            with self.subTest(text=text):
                self.assertIsNone(LOOP_MENTION.search(text))


if __name__ == "__main__":
    unittest.main()
