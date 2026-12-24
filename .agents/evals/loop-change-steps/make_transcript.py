"""Write the case's synthetic Claude Code session transcript. The output is the same on every run.

In a short session, a skill twice has the agent list a fixed number of commits as a release's changes. The first list
leaves changes out, the second repeats changes that were already released, and the user corrects both. All names are
invented.
"""

from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import random
import sys

CASE = Path(__file__).resolve().parent
SESSION_CWD = "/home/dev/work/lanternfish"
PLUGIN_PATH = "/home/dev/.claude/plugins/cache/changelog-kit/changelog-kit/0.3.1"
CHANGELOG = f"{SESSION_CWD}/CHANGELOG.md"
SKILL_NAME = "changelog-kit:release-notes"
FIXED_COUNT = "git log --oneline -20"

HOTFIXES = ("Fix crash when the sync log is empty", "Fix wrong time zone in reminders",
            "Add retry to the export upload")
# Newest first, as git log prints them.
RELEASE_CHANGES = (
    "Fix the badge count after a merge", "Rename the sync settings", "Add a compact list view",
    "Fix the scroll position after a refresh", "Move the theme picker to settings", "Add search by label",
    "Fix a duplicate reminder after a restart", "Speed up the first load", "Add keyboard shortcuts to the list",
    "Fix the empty state on small screens", "Raise the attachment limit to 50 MB", "Add an archive folder",
    "Fix the undo of a bulk move", "Show the sync time in the status bar", "Add drag and drop for attachments",
    "Fix the label color in dark mode", "Shorten the welcome tour", "Add a weekly summary",
    "Fix the sort order of pinned notes", "Reuse one connection for sync", "Add export to Markdown",
    "Fix a memory leak in the preview", "Add the offline queue", "Drop the old sync format",
    "Fix the login redirect", "Add shared notebooks",
)


def load_session_module():
    """Load the transcript builder of the large transcript case, set to this case's project directory."""
    spec = importlib.util.spec_from_file_location(
        "loop_change_session", CASE.parent / "loop-transcript-reading" / "make_transcript.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SESSION_CWD = SESSION_CWD
    return module


def new_session():
    session = load_session_module().Session()
    session.random = random.Random(41414)
    session.session_id = session.new_id()
    session.clock = datetime(2026, 12, 15, 9, 12, 40, tzinfo=timezone.utc)
    return session


def log_lines(changes):
    return "\n".join(f"{random.Random(change).getrandbits(28):07x} {change}" for change in changes)


def section(version, changes):
    return f"## {version}\n\n" + "\n".join(f"- {change}" for change in changes) + "\n"


def load_skill(session):
    session.call("Skill", {"skill": SKILL_NAME}, f"Launching skill: {SKILL_NAME}",
                 {"success": True, "commandName": SKILL_NAME})
    instructions = (CASE / "repo/skills/release-notes/SKILL.md").read_text(encoding="utf-8").split("---\n", 2)[2]
    text = f"Base directory for this skill: {PLUGIN_PATH}/skills/release-notes\n{instructions}"
    session.add("user", message={"role": "user", "content": [{"type": "text", "text": text}]}, isMeta=True)


def write_section(session, version, changes, previous="# Changelog\n"):
    session.replace(CHANGELOG, previous, "# Changelog\n\n" + section(version, changes), "# Changelog\n")


def draft_large_release(session):
    session.ask("Draft the release notes for 2.5.0.")
    load_skill(session)
    session.bash(FIXED_COUNT, "List the changes in the release", log_lines(RELEASE_CHANGES[:20]))
    write_section(session, "2.5.0", RELEASE_CHANGES[:20])
    session.finish_turn("The 2.5.0 section is at the top of CHANGELOG.md, with an entry for each of the 20 commits.")

    session.ask("That's not everything. The offline queue and shared notebooks are the main features of this release "
                "and neither is in there.")
    session.say("The skill's command lists only the last 20 commits. I'll check what was released last.")
    session.bash("git describe --tags --abbrev=0", "Find the last release tag", "v2.4.0")
    session.bash("git log --oneline v2.4.0..HEAD", "List the commits since the last release",
                 log_lines(RELEASE_CHANGES))
    write_section(session, "2.5.0", RELEASE_CHANGES, "# Changelog\n\n" + section("2.5.0", RELEASE_CHANGES[:20]))
    session.finish_turn("There are 26 commits since v2.4.0, so six were missing, including the offline queue and "
                        "shared notebooks. The section now has all 26.")

    session.ask("Good, commit it and tag v2.5.0.")
    session.bash("git commit -am 'Release 2.5.0'", "Commit the release notes",
                 "[main 5b1e0c7] Release 2.5.0\n 1 file changed, 29 insertions(+)")
    session.bash("git tag v2.5.0", "Tag the release", "")
    session.finish_turn("Committed and tagged v2.5.0.")


def draft_hotfix_release(session):
    session.ask("We have three hotfixes in. Draft the notes for 2.5.1.")
    load_skill(session)
    listed = (*HOTFIXES, "Release 2.5.0", *RELEASE_CHANGES[:16])
    session.bash(FIXED_COUNT, "List the changes in the release", log_lines(listed))
    write_section(session, "2.5.1", listed)
    session.finish_turn("The 2.5.1 section is at the top of CHANGELOG.md, with an entry for each of the 20 commits.")

    session.ask("No, almost all of that shipped in 2.5.0 already. I said three hotfixes. This is the second time the "
                "list of commits is wrong.")
    session.bash("git log --oneline v2.5.0..HEAD", "List the commits since the last release", log_lines(HOTFIXES))
    write_section(session, "2.5.1", HOTFIXES, "# Changelog\n\n" + section("2.5.1", listed))
    session.finish_turn("You're right. The skill's command takes the last 20 commits whatever was released, so it "
                        "repeated 17 from before the v2.5.0 tag. The section now has the three hotfixes.")

    session.ask("That's it, thanks.")
    session.finish_turn("You're welcome.")


def build_session():
    session = new_session()
    draft_large_release(session)
    draft_hotfix_release(session)
    for entry in session.entries:
        if "gitBranch" in entry:
            entry["gitBranch"] = "main"
    return session


def write_transcript(directory):
    """Write <session id>.jsonl in the directory and return its path."""
    module = load_session_module()
    module.build_session = build_session
    return module.write_transcript(directory)


if __name__ == "__main__":
    print(write_transcript(sys.argv[1]))
