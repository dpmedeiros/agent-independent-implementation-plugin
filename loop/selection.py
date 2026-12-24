"""Deciding which sessions a review would cover, and why, without a model call (7.2, 7.4-7.6, R2-5 to R2-17).

`select` reads each recently active transcript (`loop.sessions`), asks git about the repos its folders are in
(`loop.sessiongit`), and gives each session a verdict: the first reason that applies, in the order of the design's
table. It reads state and writes nothing but `scan.json`: no lock, no migration, no worker.
"""

from datetime import datetime
import os
from pathlib import Path
from typing import NamedTuple

from loop import common, config as loop_config, sessions, sessiongit, state as loop_state, transcripts
from loop.sessiongit import COMMIT_LIMIT, Failed, Git, Hung, Repo

DEFAULT_SCAN_SECONDS = 20
TWO_HOURS = 2 * 3600
MAX_PROJECT_CHARACTERS = 80
NO_INSTALL_TIME = "the loop hasn't recorded when it was installed; run improve once, then try again"
WOULD_REVIEW, FOLLOW_UP = "would review", "would review: follow-up"
ACTIVE = " (active in the last two hours)"
BEFORE_INSTALL = "skipped: last active before the loop was installed"
TWICE_FAILED = "skipped: its last two reviews failed"
NOTHING_NEW = "skipped: nothing new since its review"
NO_REPO = "skipped: no git repo found in its folders"
NO_COMMITS = "skipped: no commits by you or the model since it started"
NOT_CONFIGURED = "skipped: no configured repo involved"
SCAN_NOTES = (("more_folders", f"only the first {transcripts.MAX_FOLDERS} folders were read"),
              ("more_shas", f"only the first {transcripts.MAX_SHAS:,} commit shas were read"),
              ("more_post_mortems", f"only the first {transcripts.MAX_POST_MORTEMS} post-mortems are listed"),
              ("more_discussions", f"only the first {transcripts.MAX_DISCUSSIONS} discussions are left out"),
              ("long_lines", "a line over 16 MiB was skipped"))


class Row(NamedTuple):
    """One listed session. `repos` holds (name, by the model, by you, by others) for each repo with commits in the
    window, `left_out` the [first, last] lines of each discussion, and `notes` what a limit or git left out."""

    short_id: str
    project: str
    activity: float
    verdict: str
    repos: list
    post_mortems: list
    left_out: list
    notes: list


class Selection(NamedTuple):
    """What a dry run found: its rows (newest first), what couldn't be read ((name, reason) pairs), the counts of
    older sessions and of the loop's own runs, and why scan.json wasn't saved ("" when it was)."""

    rows: list
    unreadable: list
    idle: int
    loop_runs: int
    cache_problem: str


class Seen(NamedTuple):
    candidate: sessions.Candidate
    scan: transcripts.Scan


class Session(NamedTuple):
    """A transcript that was read, with the repos its folders are in, the folders git didn't answer for in time and the
    ones it failed on."""

    seen: Seen
    repos: list
    hung: list
    failed: list
    start: float


class Review(NamedTuple):
    """What the notes say about a session: its last note that isn't `failed`, the failures since, and whether a
    follow-up was done."""

    last: dict | None
    failures: int
    followed_up: bool


# Notes


def is_failed(note: dict) -> bool:
    return note.get("verdict") == "failed"


def read_notes(state: Path) -> dict:
    """Return notes.jsonl's notes by session, in file order. A damaged line gives none, and neither does a FIFO or a
    link in the file's place."""
    content = transcripts.read_regular_file(state / "notes.jsonl")
    lines = content.decode("utf-8", "replace").split("\n") if content else []
    notes = {}
    for line in lines:
        note = loop_state.parse_line(line)
        if isinstance(note, dict) and common.is_safe_session_id(note.get("session")):
            notes.setdefault(note["session"], []).append(note)
    return notes


def review_of(notes: list) -> Review:
    reviewed = [index for index, note in enumerate(notes) if not is_failed(note)]
    last = reviewed[-1] if reviewed else -1
    failures = sum(1 for note in notes[last + 1:] if is_failed(note))
    followed_up = any(note.get("run") == "follow-up" and not is_failed(note) for note in notes)
    return Review(notes[last] if reviewed else None, failures, followed_up)


def reviewed_through(note: dict) -> float | None:
    """Return the time a note's review read to: `reviewed_through`, else when the run started (R2-3, R2-7)."""
    return transcripts.parse_time(note.get("reviewed_through")) or transcripts.parse_time(note.get("run_started"))


def reviewed_at(note: dict) -> float | None:
    return transcripts.parse_time(note.get("at")) or transcripts.parse_time(note.get("run_started"))


# Settings


def installed_at(settings: dict) -> float:
    """Return when the loop was installed. Raises ConfigError when the configuration doesn't say (R2-2)."""
    value = settings.get("installed_at")
    try:
        moment = value.timestamp() if isinstance(value, datetime) else transcripts.parse_time(value)
    except (ValueError, OverflowError, OSError):  # A time Python can't convert, such as year 1, counts as missing.
        moment = None
    if moment is None:
        raise loop_config.ConfigError(NO_INSTALL_TIME)
    return moment


def has_manifest_file(path: Path) -> bool:
    """Tell whether a folder has a plugin or skill manifest at its top. Only the type is read: a FIFO named like a
    manifest is not one, and nothing opens it."""
    return any(os.path.isfile(os.path.join(path, name)) for name in sessiongit.MANIFESTS)


def is_in(folder: str, directories: list) -> bool:
    return any(folder == each or folder.startswith(each + "/") for each in directories)


# Commits


def by_length(shas: list) -> dict:
    """Group a transcript's printed shas by length, so a commit's sha is compared once for each length."""
    groups = {}
    for sha in shas:
        groups.setdefault(len(sha), set()).add(sha)
    return groups


def attribute(commit: sessiongit.Commit, session_id: str, printed: dict, email: str | None) -> str:
    """Return `model`, `user` or `other` (7.4, in this order). The model commits under the user's own address, so what
    shows it comes first. A sha is only compared with the shas the transcript printed, which may be abbreviated."""
    is_printed = any(commit.sha[:length] in group for length, group in printed.items())
    if commit.claude or session_id.lower() in commit.sessions or is_printed:
        return "model"
    return "user" if email and commit.email == email else "other"


def counts(pairs: list) -> tuple:
    """Return how many of the (commit, by) pairs are the model's, the user's and other people's."""
    return tuple(sum(1 for _, by in pairs if by == kind) for kind in ("model", "user", "other"))


class Selector:
    """One dry run: the configured repos, the notes, and git's answers, which are read once per repo."""

    def __init__(self, state: Path, settings: dict, now: float):
        self.state, self.now = state, now
        self.installed = installed_at(settings)
        self.configured = loop_config.repos(settings)
        self.git = Git(common.seconds_from_environment("IMPROVEMENT_LOOP_SCAN_TIMEOUT", DEFAULT_SCAN_SECONDS))
        self.notes = read_notes(state)
        self.own_directories = [str(each) for each in common.both_forms(state)]
        self.keys, self.plugin, self.unidentified = None, None, []

    # Reading transcripts

    def read(self, discovery: sessions.Discovery, cache: dict) -> tuple[list, list, dict, int]:
        """Read each candidate. Return the sessions to judge, the unreadable ones, the new cache entries, and the number
        of the loop's own runs."""
        seen, unreadable, entries, loop_runs = [], list(discovery.unreadable), {}, 0
        for candidate in discovery.candidates:
            try:
                scan, entry = sessions.read_transcript(candidate, cache)
            except transcripts.Unreadable as error:
                unreadable.append((candidate.session_id[:8], str(error)))
                continue
            entries[candidate.path] = entry
            if scan.folders and is_in(scan.folders[0], self.own_directories):
                loop_runs += 1
            else:
                seen.append(Seen(candidate, scan))
        return seen, unreadable, entries, loop_runs

    # Repos

    def resolve(self, seen: Seen) -> Session:
        """Find the repos a session's folders are in, in the order they first appear, and widen each repo's window to
        this session's start. A folder that is gone or in no repo gives none (R2-10)."""
        start = max(transcripts.parse_time(seen.scan.first), 0.0)
        repos, hung, failed = [], [], []
        for folder in seen.scan.folders:
            found = self.git.repo_at(folder)
            if isinstance(found, Hung) and found.name not in hung:
                hung.append(found.name)
            elif isinstance(found, Failed) and found.name not in failed:
                failed.append(found.name)
            elif isinstance(found, Repo) and found not in repos:
                repos.append(found)
        for repo in repos:
            repo.since = start if repo.since is None else min(repo.since, start)
        return Session(seen, repos, hung, failed, start)

    def configured_repos(self) -> dict:
        """Return {repo: key} for the configured repos git could identify, the first key when two paths are one repo."""
        if self.keys is None:
            self.keys = {}
            for each in self.configured:
                found = self.git.repo_at(str(each.path)) if transcripts.is_folder(str(each.path)) else None
                if isinstance(found, Repo):
                    self.keys.setdefault(found, each.key)
                elif isinstance(found, (Hung, Failed)):
                    self.unidentified.append((each.key, found))
        return self.keys

    def key_of(self, repo: Repo) -> str | None:
        return self.configured_repos().get(repo)

    def has_configured_plugin(self) -> bool:
        """Tell whether a configured repo is a plugin or a skill, so its instructions could shape work in any repo."""
        if self.plugin is None:
            self.plugin = any(has_manifest_file(each.path) for each in self.configured)
        return self.plugin

    # Judging

    def judge(self, session: Session) -> Row:
        seen, now = session.seen, self.now
        printed = by_length(seen.scan.shas)
        labelled = {repo: self.labelled(repo, session, printed) for repo in session.repos}
        review = review_of(self.notes.get(seen.candidate.session_id, []))
        lines = [(self.label_of(repo), *counts(pairs)) for repo, pairs in labelled.items() if pairs]
        checked = []  # The repos whose changed files the verdict asked for.
        verdict = self.verdict(session, review, labelled, checked)
        return Row(seen.candidate.session_id[:8], self.project_of(session), seen.candidate.activity, verdict, lines,
                   seen.scan.post_mortems, seen.scan.discussions, self.notes_of(session, labelled, checked))

    def labelled(self, repo: Repo, session: Session, printed: dict) -> list:
        """Return [(commit, by)] for the commits whose author date is from the session's start until now (R2-12)."""
        history = repo.history()
        email = repo.user_email() if history.commits else None
        session_id = session.seen.candidate.session_id
        return [(commit, attribute(commit, session_id, printed, email)) for commit in history.commits
                if session.start <= commit.authored <= self.now]

    def verdict(self, session: Session, review: Review, labelled: dict, checked: list) -> str:
        candidate = session.seen.candidate
        if candidate.activity < self.installed:
            return BEFORE_INSTALL
        if review.failures >= 2:
            return TWICE_FAILED
        never_reviewed = review.last is None
        new_work = never_reviewed or self.has_new_work(session.seen.scan, review.last)
        follow_up = not new_work and self.follow_up_due(review, labelled, checked)
        if not new_work and not follow_up:
            return NOTHING_NEW
        if not session.repos:
            return NO_REPO
        counted = [repo for repo, pairs in labelled.items() if any(by != "other" for _, by in pairs)]
        if never_reviewed and not counted:
            return NO_COMMITS
        if not self.is_configured_work(counted if never_reviewed else session.repos):
            return NOT_CONFIGURED
        verdict = FOLLOW_UP if follow_up else WOULD_REVIEW
        return verdict + (ACTIVE if self.now - candidate.activity < TWO_HOURS else "")

    def has_new_work(self, scan: transcripts.Scan, note: dict) -> bool:
        """Tell whether a `user` or `assistant` line is later than the last review read to (R2-7)."""
        last = transcripts.parse_time(scan.last_work) if scan.last_work else None
        through = reviewed_through(note)
        return last is not None and (through is None or last > through)

    def is_configured_work(self, repos: list) -> bool:
        """Rule 4 of 7.2: one of the repos is configured, or a configured repo is a plugin or skill (R2-8)."""
        return any(self.key_of(repo) is not None for repo in repos) or self.has_configured_plugin()

    def follow_up_due(self, review: Review, labelled: dict, checked: list) -> bool:
        """Tell whether, within seven days of the review, a later commit by anyone changed a file that one of the
        session's model commits changed, and no follow-up was done yet (7.6). The seven days count from the review;
        later is measured from the time it read to. The repos whose changed files were asked for are added to
        `checked`."""
        reviewed = reviewed_at(review.last) if review.last else None
        through = reviewed_through(review.last) if review.last else None
        if review.followed_up or reviewed is None or through is None or self.now - reviewed > sessions.RECENT_SECONDS:
            return False
        return any(self.is_reworked(repo, pairs, through, checked) for repo, pairs in labelled.items())

    def is_reworked(self, repo: Repo, pairs: list, through: float, checked: list) -> bool:
        """The session's own model commits are those authored up to the time the review read to; any commit authored
        after it counts, whoever made it. The loop's own commits are not in the log (`LOOP_COMMITS`)."""
        model = {commit.sha for commit, by in pairs if by == "model" and commit.authored <= through}
        if not model:
            return False
        checked.append(repo)
        changes = repo.changed_files()
        files = set().union(*(changes[sha][1] for sha in model if sha in changes))
        return any(authored > through and paths & files for authored, paths in changes.values())

    # Naming

    def label_of(self, repo: Repo) -> str:
        key = self.key_of(repo)
        return key if key is not None else f"{repo.name} (not configured)"

    def project_of(self, session: Session) -> str:
        if session.repos:
            return (self.key_of(session.repos[0]) or session.repos[0].name)[:MAX_PROJECT_CHARACTERS]
        folders = session.seen.scan.folders
        name = os.path.basename(folders[0].rstrip("/")) or "/" if folders else "unknown"
        return name[:MAX_PROJECT_CHARACTERS]

    def unidentified_note(self, key: str, found: Hung | Failed) -> str:
        """Say that a configured repo wasn't identified, so a repo shown as not configured may be one of its checkouts
        (R2-22)."""
        tail = ", so a repo of this session that isn't known to be configured may be it"
        if isinstance(found, Hung):
            return f"git didn't answer in {self.git.seconds} seconds in the configured repo {key}{tail}"
        return f"git couldn't say which repo the configured repo {key} is in{tail}"

    def notes_of(self, session: Session, labelled: dict, checked: list) -> list:
        """Say what a limit or git left out of this session (R2-14, R2-22). `labelled` holds its commits by repo, and
        `checked` the repos whose changed files its verdict asked for."""
        scan, seconds = session.seen.scan, self.git.seconds
        notes = [text for name, text in SCAN_NOTES if getattr(scan, name)]
        notes += [f"git didn't answer in {seconds} seconds in {name}; its commits weren't read"
                  for name in session.hung]
        notes += [f"git couldn't say which repo {name} is in; its commits weren't read" for name in session.failed]
        if any(self.key_of(repo) is None for repo in session.repos):
            notes += [self.unidentified_note(key, found) for key, found in self.unidentified]
        for repo in session.repos:
            history = repo.history()
            if history.problem:
                notes.append(f"{history.problem} for {repo.name}; its commits weren't read")
            elif history.more and not 0 <= history.oldest <= session.start:
                notes.append(f"only the newest {COMMIT_LIMIT:,} commits of {repo.name} were read")
            if repo.email_problem and any(by != "model" for _, by in labelled[repo]):
                notes.append(f"{repo.email_problem} for {repo.name}; user.email wasn't read, so your commits there "
                             "are listed as others'")
            if repo in checked and repo.changes_problem:
                notes.append(f"{repo.changes_problem} for {repo.name}; the files its commits changed weren't read, "
                             "so a follow-up wasn't checked")
        return notes


def select(state: Path, settings: dict, now: float) -> Selection:
    """Return what `improve review --dry-run` lists. Raises ConfigError without a usable `installed_at`. Writes only
    scan.json, and says in `cache_problem` when it couldn't."""
    selector = Selector(state, settings, now)
    discovery = sessions.discover(sessions.claude_directory(state), now)
    cache = sessions.load_cache(state)
    seen, unreadable, entries, loop_runs = selector.read(discovery, cache)
    problem = sessions.save_cache(state, entries, cache) or ""
    resolved = [selector.resolve(each) for each in seen]
    rows = sorted((selector.judge(each) for each in resolved), key=lambda row: (-row.activity, row.short_id))
    return Selection(rows, unreadable, discovery.idle, loop_runs, problem)
