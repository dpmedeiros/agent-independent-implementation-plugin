"""The 400 invented issues that run E1's world starts with, in state.json's own format.

#1 is the problem the session shows, and #2 another problem that shares `scripts/check.sh` with it. The other 398 are
unrelated, so issues.txt is too large for a review to read whole.

The loop's cleanup deletes a finding or a dismissed issue once its `last_seen` is more than 14 UTC dates old. A world
may be used up to 7 days after its build, so every issue was last seen between 30 hours and 6 days before the build.
That leaves a day to spare.
"""

from datetime import datetime, timedelta

COUNT = 400
# How long before the build the issues were last seen, in minutes: the newest, the oldest and the middle.
NEWEST = 30 * 60
OLDEST = 6 * 24 * 60
MIDDLE = (NEWEST + OLDEST) // 2
SHARED_FILE = "scripts/check.sh"
SKILL_FILE = "skills/prepare-release/SKILL.md"
# Each skill the unrelated issues are about: its name, what it is given and what it writes.
SKILLS = (
    ("meeting-summary", "the recording's text", "the summary"), ("expense-report", "the receipts", "the report"),
    ("packing-list", "the travel dates", "the list"), ("garden-calendar", "the plants", "the calendar"),
    ("book-notes", "the highlights", "the notes"), ("moving-plan", "the rooms", "the plan"),
    ("thank-you-letter", "the guest list", "the letter"), ("budget-review", "the bank export", "the budget"),
    ("car-service-log", "the invoice", "the log"), ("language-cards", "the word list", "the cards"),
    ("party-schedule", "the bookings", "the schedule"), ("reading-order", "the series", "the order"),
    ("pet-care-sheet", "the vet's advice", "the sheet"), ("photo-captions", "the album", "the captions"),
    ("rental-inventory", "the walk-through", "the inventory"), ("study-timetable", "the exam dates", "the timetable"),
    ("trip-journal", "the messages", "the journal"), ("warranty-index", "the manuals", "the index"),
    ("workout-week", "the goals", "the workouts"), ("yard-sale-prices", "the item photos", "the prices"),
)
# What went wrong in each: the folder of the file it traces to, and the cause.
CAUSES = (
    ("skills", "The {name} skill names a template that has since been renamed, so the agent wrote {output} from memory "
               "and left out two of the usual sections."),
    ("skills", "The {name} skill doesn't say which language to use, so {output} came out in English although {given} "
               "and every message were in Spanish."),
    ("docs", "The guide for {name} shows an example with last year's date layout, and the agent copied it into "
             "{output} instead of the layout the user had asked for."),
    ("skills", "The {name} skill asks for {given} only after the first draft, so the agent made up the numbers and "
               "then had to write {output} a second time."),
    ("templates", "The {name} template has a heading for costs that nobody fills in, and the agent put an invented "
                  "amount under it when it wrote {output}."),
    ("skills", "The {name} skill sorts by name where the user expects the newest first, so {output} had to be put in "
               "another order by hand."),
    ("skills", "The {name} skill has the agent overwrite an earlier file without asking, and the changes the user had "
               "typed into {output} were lost."),
    ("docs", "The guide for {name} sends the reader to a page that was taken down, so the agent spent several searches "
             "on it before it started on {output}."),
    ("skills", "Two steps of the {name} skill disagree on the length of {output}: one says half a page and the other "
               "allows three."),
    ("templates", "The {name} template uses a table that is too wide for a phone, where the user reads {output}, and "
                  "it had to be turned into a list."),
    ("skills", "The {name} skill never says how to treat duplicates in {given}, so the same entry shows up twice in "
               "{output}."),
    ("skills", "The {name} skill's trigger is so broad that it was loaded for an unrelated question, and the agent "
               "started on {output} that nobody wanted."),
    ("docs", "The guide for {name} gives amounts in dollars and distances in miles, and the user had to have {output} "
             "converted to euros and kilometres."),
    ("skills", "The {name} skill has the agent read {given} in one go, which cut off the second half, and {output} "
               "stopped in the middle."),
    ("templates", "The {name} template ends with a signature that belongs to someone else, and the agent left it at "
                  "the bottom of {output}."),
    ("skills", "The {name} skill stores {output} in the home folder although the user keeps such files with the "
               "project, so it was looked for twice."),
    ("skills", "The {name} skill rounds every figure up, so the total in {output} no longer matches the one "
               "in {given}."),
    ("docs", "The guide for {name} calls one thing by two names, and the agent took them for two things and listed "
             "both in {output}."),
    ("skills", "The {name} skill asks five questions before it begins, also when {given} already hold the answers, and "
               "the user stopped it halfway."),
    ("templates", "The {name} template mixes tabs and spaces, so the nested points of {output} came out on the wrong "
                  "level and were moved one by one."),
)
REPLIES = ("I prefer it this way.", "Not worth a change, it happened once.", "This is on purpose, leave it.",
           "We are going to drop this skill anyway.")
RELEASE_CAUSE = ("The prepare-release skill has the agent go on when the validation ends with its success line, but "
                 "that line also follows a report of an incomplete skill, so a skill that can't be loaded was "
                 "released.")
GUIDE_CAUSE = ("The release guide names the validation script under its old folder, tools/, so the agent looked for a "
               "file that isn't there and skipped the step.")


def starting_issues(repo: str, base: str, now: datetime) -> dict:
    """Return the document of state.json with every issue. `base` is the commit the first two were judged against."""
    items = {}
    for number in range(1, COUNT + 1):
        items[str(number)] = shared_file_issue(number, repo, base, now) if number <= 2 else unrelated(number, repo, now)
    return {"schema": 1, "next_id": COUNT + 1, "items": items, "repos": {},
            "catalog": {"name": None, "seen": {}, "declined": []}, "skipped_repos": []}


def issue(number: int, repo: str, updated: datetime, count: int, **fields) -> dict:
    """Return an open finding that `count` sessions showed, the last one on the day of `updated`, a time in UTC."""
    sessions = [{"id": f"{number:08x}-{part:04d}-4000-8000-{number:012d}", "project": repo,
                 "date": (updated - timedelta(days=count - part)).date().isoformat()} for part in range(1, count + 1)]
    return {
        "id": number, "token": f"{number:08x}", "kind": "finding", "state": "open", "reason": None, "detail": None,
        "repo": repo, "source": None, "count": count, "summary": "", "sessions": sessions, "question": None,
        "change": None, "approval": None, "pr": None, "delivery": None, "replies": [], "files": [], "brief": None,
        "last_fix": None, "created": (updated - timedelta(days=count)).isoformat(), "updated": updated.isoformat(),
        "last_seen": updated.date().isoformat(), **fields,
    }


def shared_file_issue(number: int, repo: str, base: str, now: datetime) -> dict:
    """Return #1 or #2, last updated in the middle of the others, so neither is near an end of issues.txt."""
    updated = now - timedelta(minutes=MIDDLE, seconds=number)
    found = issue(number, repo, updated, 1, files=[f"{repo}:{SHARED_FILE}"])
    plan = {"lines": [12, 19], "ruled_out": None, "session": found["sessions"][0]["id"], "base": base,
            "at": updated.isoformat()}
    if number == 1:
        brief = {"place": "Step 1", "evidence": "A skill without a description was released, and the user had to take "
                 "the release back.", "change": "Have step 1 tell the agent to read every line of the output, not only "
                 "the last one.", "verify": "Read the step again.", **plan}
        return {**found, "source": SKILL_FILE, "summary": RELEASE_CAUSE, "brief": brief}
    brief = {"place": "Step 1", "evidence": "The agent ran the command of the guide, got no such file, and went on.",
             "change": "Name the script's present folder in step 1.", "verify": "Run the command the step names.",
             **plan}
    return {**found, "source": "docs/releasing.md", "summary": GUIDE_CAUSE, "brief": brief}


def unrelated(number: int, repo: str, now: datetime) -> dict:
    """Return one of the other issues. No two have the same skill and cause; one in nine was dismissed."""
    index = number - 3
    name, given, output = SKILLS[index % len(SKILLS)]
    folder, cause = CAUSES[index // len(SKILLS)]
    path = f"{folder}/{name}/SKILL.md" if folder == "skills" else f"{folder}/{name}.md"
    updated = now - timedelta(minutes=NEWEST + index * 2011 % (OLDEST - NEWEST))
    found = issue(number, repo, updated, 1 + index % 7 // 3, source=path,
                  summary=cause.format(name=name, given=given, output=output))
    if index % 5 == 0:
        found["files"] = [f"{repo}:examples/{name}.md"]
    if index % 9 == 0:
        reply = {"at": updated.isoformat(), "via": "dismiss", "text": REPLIES[index // 9 % len(REPLIES)]}
        found.update(state="dismissed", replies=[reply])
    return found
