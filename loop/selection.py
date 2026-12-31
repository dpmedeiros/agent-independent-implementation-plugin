"""Deciding which sessions a review would cover, and why, without a model call (7.2, 7.4-7.6, R2-5 to R2-17, R3-7).

`select` reads each recently active transcript (`loop.sessions`), asks git about the repos its folders are in
(`loop.sessiongit`), and gives each session a verdict: the first reason that applies, in the order of the design's
table. It reads state and writes nothing but `scan.json`: no lock and no migration.
"""

from collections import Counter
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import time
from typing import NamedTuple

from loop import common, config as loop_config, folders, sessions, sessiongit, state as loop_state, transcripts
from loop.sessiongit import COMMIT_LIMIT, Failed, Git, Hung, Repo, Share
from loop.state import read_starts

TWO_HOURS = 2 * 3600
MAX_PROJECT_CHARACTERS = 80
NO_INSTALL_TIME = "the loop hasn't recorded when it was installed; run improve once, then try again"
WOULD_REVIEW, FOLLOW_UP = "would review", "would review: follow-up"
ACTIVE = " (active in the last two hours)"
BEFORE_INSTALL = "skipped: last active before the loop was installed"
TWICE_FAILED = "skipped: its last two reviews failed or were stopped"
NOTHING_NEW = "skipped: nothing new since its review"
NO_REPO = "skipped: no git repo found in its folders"
NO_COMMITS = "skipped: no commits by you or the model since it started"
NOT_CONFIGURED = "skipped: no configured repo involved"
UNREAD_REASON = ": a run reads the 1,000 most recently active within 10 minutes."
SCAN_NOTES = (("more_folders", f"only the first {transcripts.MAX_FOLDERS} folders were read"),
              ("more_shas", f"only the first {transcripts.MAX_SHAS:,} commit shas were read"),
              ("more_post_mortems", f"only the first {transcripts.MAX_POST_MORTEMS} post-mortems are listed"),
              ("more_discussions", f"only the first {transcripts.MAX_DISCUSSIONS} discussions are left out"),
              ("long_lines", "a line over 16 MiB was skipped"))


class Work(NamedTuple):
    """What a review of a session needs: where its transcript is, its first folder, its `mode` (`review` or
    `follow-up`, None for a session that wouldn't be reviewed), the window's commits ({sha, repo, by, subject, at}),
    the time of its last line of work, its notes in file order, the lines of its post-mortems and the [first, last]
    lines of its discussions, which the review leaves out. `selected` is the UTC time the selection began, which a
    review records as its `run_started` (R3-6)."""

    session_id: str
    path: str
    folder: str
    mode: str | None
    commits: list
    last_work: str
    notes: list
    post_mortems: list
    exclude: list
    selected: str


class Row(NamedTuple):
    """One listed session. `repos` holds (name, by the model, by you, by others) for each repo with commits in the
    window, `left_out` the [first, last] lines of each discussion, and `notes` what a limit or git left
    out."""

    short_id: str
    project: str
    activity: float
    verdict: str
    repos: list
    post_mortems: list
    left_out: list
    notes: list
    work: Work | None = None


class Selection(NamedTuple):
    """What a dry run found: its rows (newest first), what couldn't be read ((name, reason) pairs), the counts of
    older sessions, of the loop's own runs and of those a limit left unread, and why scan.json wasn't saved ("" when
    it was)."""

    rows: list
    unreadable: list
    idle: int
    loop_runs: int
    cache_problem: str
    unread: int = 0


class SessionRefused(Exception):
    """A session named to `review` can't be reviewed; the message is what `improve` prints after `improve: `, and `code`
    is its exit status."""

    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


class Seen(NamedTuple):
    candidate: sessions.Candidate
    scan: transcripts.Scan


class Session(NamedTuple):
    """A transcript that was read, with the repos its folders are in, the folders git didn't answer for in time and the
    ones it failed on. `late` says the selection's time ran out on a folder; `share` is the session's time for git."""

    seen: Seen
    repos: list
    hung: list
    failed: list
    start: float
    late: bool
    share: Share
    folders: tuple = ()


class Review(NamedTuple):
    """What the notes say about a session: its last note that isn't `failed`, and whether a follow-up was done."""

    last: dict | None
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
    reviewed = [note for note in notes if not is_failed(note)]
    followed_up = any(note.get("run") == "follow-up" for note in reviewed)
    return Review(reviewed[-1] if reviewed else None, followed_up)


def failed_tries(starts: list, notes: list, lock_started: str | None) -> dict[str, int]:
    """Return each session's failed tries since its last note that isn't `failed` (6.5 rule 1, R3-7): its `failed`
    notes after it, and its failed starts after it (`loop.state.failed_start_times`). Times are compared as times."""
    tries, since = Counter(), {}
    for note in notes:
        session = note.get("session")
        if is_failed(note):
            tries[session] += 1
        else:
            tries[session], since[session] = 0, reviewed_at(note)
    for session, at in loop_state.failed_start_times(notes, starts, lock_started):
        if at > (since.get(session) or -1):
            tries[session] += 1
    return {session: count for session, count in tries.items() if count}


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


def is_printed(commit: sessiongit.Commit, printed: dict) -> bool:
    """A sha is only compared with the shas a transcript printed, which may be abbreviated."""
    return any(commit.sha[:length] in group for length, group in printed.items())


def attribute(commit: sessiongit.Commit, session_id: str, printed: dict, email: str | None) -> str:
    """Return `model`, `user` or `other` (7.4, in this order). The model commits under the user's own address, so what
    shows it comes first. `printed` groups by length the shas the session's transcript printed."""
    if commit.claude or is_printed(commit, printed):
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
        budget = common.seconds_from_environment("IMPROVEMENT_LOOP_SELECT_TIMEOUT", sessiongit.SELECTION_SECONDS)
        self.deadline = time.monotonic() + budget
        self.git = Git(common.checkout_seconds(),
                       self.deadline)
        self.notes = read_notes(state)
        holder = common.running_holder(state)
        flat = [note for notes in self.notes.values() for note in notes]
        self.tries = failed_tries(read_starts(state), flat, holder["started_at"] if holder else None)
        # A linked runs/ holds the loop's own runs at its target, outside the state directory (R3-21).
        self.own_directories = [str(each) for each in (*common.both_forms(state), *common.both_forms(state / "runs"))]
        self.keys, self.plugin, self.unidentified = None, None, []

    # Reading transcripts

    def find(self, candidates: list, argument: str) -> sessions.Candidate:
        """Return the candidate a session argument names: the whole id, or its first 8 characters, in any case."""
        wanted = argument.lower()
        found = [each for each in candidates if each.session_id.lower() == wanted] or sorted(
            (each for each in candidates if each.session_id.lower().startswith(wanted)),
            key=lambda each: -each.activity)
        if not found:
            raise SessionRefused(f"no session {argument} was active in the last seven days")
        if len({each.session_id.lower() for each in found}) > 1:
            raise SessionRefused(f"{argument} matches more than one session; give the whole id")
        return found[0]

    def read(self, discovery: sessions.Discovery, cache: dict, named: sessions.Candidate | None) -> tuple:
        """Read the named candidate, outside the limits, then the most recently active others: at most
        `sessions.MAX_CANDIDATES` of them while the selection's time lasts. Return the sessions to judge, the unreadable
        ones, the new cache entries, the number of the loop's own runs and the number of candidates left unread."""
        others = sorted((each for each in discovery.candidates if each is not named),
                        key=lambda each: (-each.activity, each.session_id))
        reading = [*([named] if named else []), *others[:sessions.MAX_CANDIDATES]]
        seen, unreadable, entries, loop_runs = [], list(discovery.unreadable), {}, 0
        unread = len(others) - (len(reading) - (1 if named else 0))
        for position, candidate in enumerate(reading):
            if candidate is not named and time.monotonic() > self.deadline:
                unread += len(reading) - position
                break
            try:
                scan, entry = sessions.read_transcript(candidate, cache)
            except transcripts.Unreadable as error:
                if candidate is named:
                    raise SessionRefused(f"can't read session {candidate.session_id[:8]}: {error}", 1) from None
                unreadable.append((candidate.session_id[:8], str(error)))
                continue
            entries[candidate.path] = entry
            if scan.folders and is_in(scan.folders[0], self.own_directories):
                if candidate is named:
                    raise SessionRefused(f"session {candidate.session_id[:8]} is one of the loop's own runs")
                loop_runs += 1
            else:
                seen.append(Seen(candidate, scan))
        return seen, unreadable, entries, loop_runs, unread

    # Repos

    def resolve(self, seen: Seen) -> Session:
        """Find the repos a session's folders are in, in the order they first appear, and widen each repo's window to
        this session's start. A folder that is gone or in no repo gives none (R2-10). The session's git gets one share of
        time (R3-2), which `judge` goes on using."""
        start = max(transcripts.parse_time(seen.scan.first), 0.0)
        repos, hung, failed, late = [], [], [], False
        self.git.share = share = Share(self.git.seconds)
        for folder in seen.scan.folders:
            found = self.git.repo_at(folder)
            if isinstance(found, Hung) and found.late:
                late = True
            elif isinstance(found, Hung) and found.name not in hung:
                hung.append(found.name)
            elif isinstance(found, Failed) and found.name not in failed:
                failed.append(found.name)
            elif isinstance(found, Repo) and found not in repos:
                repos.append(found)
        for repo in repos:
            repo.since = start if repo.since is None else min(repo.since, start)
        return Session(seen, repos, hung, failed, start, late, share, self.folders_of(seen.scan.folders))

    def folders_of(self, directories: list) -> tuple:
        """Return the configured folders (K2) that one of a session's folders is or is inside (K30), each once."""
        tracked = [each for each in self.configured if each.folder]
        return tuple(each for each in tracked
                     if any(is_in(directory, [str(form) for form in common.both_forms(each.path)])
                            for directory in directories))

    def configured_repos(self) -> dict:
        """Return {repo: key} for the configured repos git could identify, the first key when two paths are one repo."""
        if self.keys is None:
            self.keys = {}
            for each in self.configured:
                self.git.share = Share(self.git.seconds)  # No session's time counts here.
                found = self.git.repo_at(str(each.path)) if transcripts.is_folder(str(each.path)) else None
                if isinstance(found, Repo):
                    found.configured = True  # Its commands count towards no session's time (R3-2).
                    self.keys.setdefault(found, each.key)
                elif isinstance(found, (Hung, Failed)):
                    self.unidentified.append((each.key, found))
        return self.keys

    def key_of(self, repo: Repo) -> str | None:
        return self.configured_repos().get(repo)

    def in_folder(self, repo: Repo) -> bool:
        """Tell whether a git repo is a configured folder, which is judged by its commits and files and has no
        follow-ups."""
        key = self.key_of(repo)
        return any(each.folder and each.key == key for each in self.configured) if key is not None else False

    def has_configured_plugin(self) -> bool:
        """Tell whether a configured repo is a plugin or a skill, so its instructions could shape work in any repo."""
        if self.plugin is None:
            self.plugin = any(has_manifest_file(each.path) for each in self.configured)
        return self.plugin

    # Judging

    def ran_out(self, session: Session) -> bool:
        """Tell whether the selection's time ran out on the session's git (R3-2): it gets no row and is counted as not
        read."""
        return session.late or any(repo.late for repo in session.repos)

    def judge_all(self, resolved: list, named: bool) -> tuple[list, int]:
        """Judge each session, in order. Return the rows and the number of sessions the selection's time ran out on."""
        rows, dropped = [], 0
        for each in resolved:
            row = None if self.ran_out(each) else self.judge(each, named)
            if row is None or self.ran_out(each):
                dropped += 1
            else:
                rows.append(row)
        return rows, dropped

    def judge(self, session: Session, named: bool = False) -> Row:
        """Judge a session. A named one (`review <session>`) skips rules 3 and 4 of 7.2, and the failures rule."""
        self.git.share = session.share
        seen = session.seen
        session_id = seen.candidate.session_id
        printed = by_length(seen.scan.shas)
        labelled = {repo: self.labelled(repo, session, printed) for repo in session.repos}
        notes = self.notes.get(session_id, [])
        review = review_of(notes)
        lines = [(self.label_of(repo), *counts(pairs)) for repo, pairs in labelled.items() if pairs]
        checked = []  # The repos whose changed files the verdict asked for.
        verdict = self.verdict(session, review, labelled, checked, named)
        mode = "follow-up" if verdict.startswith(FOLLOW_UP) else "review" if verdict.startswith(WOULD_REVIEW) else None
        commits = [{"sha": commit.sha, "repo": self.key_of(repo) or repo.top, "by": by, "subject": commit.subject,
                    "at": commit.authored} for repo, pairs in labelled.items() for commit, by in pairs]
        folder = seen.scan.folders[0] if seen.scan.folders else ""
        work = Work(session_id, seen.candidate.path, folder, mode, commits, seen.scan.last_work, notes,
                    seen.scan.post_mortems, seen.scan.discussions,
                    datetime.fromtimestamp(self.now, timezone.utc).isoformat(timespec="microseconds"))
        return Row(session_id[:8], self.project_of(session), seen.candidate.activity, verdict, lines,
                   seen.scan.post_mortems, seen.scan.discussions, self.notes_of(session, labelled, checked), work)

    def labelled(self, repo: Repo, session: Session, printed: dict) -> list:
        """Return [(commit, by)] for the commits whose author date is from the session's start until now (R2-12)."""
        history = repo.history()
        email = repo.user_email() if history.commits else None
        session_id = session.seen.candidate.session_id
        return [(commit, attribute(commit, session_id, printed, email)) for commit in history.commits
                if session.start <= commit.authored <= self.now]

    def verdict(self, session: Session, review: Review, labelled: dict, checked: list, named: bool) -> str:
        candidate = session.seen.candidate
        if candidate.activity < self.installed:
            return BEFORE_INSTALL
        if self.tries.get(candidate.session_id, 0) >= 2 and not named:
            return TWICE_FAILED
        never_reviewed = review.last is None
        new_work = never_reviewed or self.has_new_work(session.seen.scan, review.last)
        follow_up = not new_work and self.follow_up_due(review, labelled, checked)
        if not new_work and not follow_up:
            return NOTHING_NEW
        if named:
            return FOLLOW_UP if follow_up else WOULD_REVIEW
        if not session.repos and not session.folders:
            return NO_REPO
        counted = [repo for repo, pairs in labelled.items() if any(by in ("model", "user") for _, by in pairs)]
        changed = [each for each in session.folders if folders.changed_between(each.path, session.start, self.now)]
        if never_reviewed and not counted and not changed:
            return NO_COMMITS
        if not self.is_configured_work(counted if never_reviewed else session.repos, changed if never_reviewed
                                       else session.folders):
            return NOT_CONFIGURED
        verdict = FOLLOW_UP if follow_up else WOULD_REVIEW
        return verdict + (ACTIVE if self.now - candidate.activity < TWO_HOURS else "")

    def has_new_work(self, scan: transcripts.Scan, note: dict) -> bool:
        """Tell whether a `user` or `assistant` line is later than the last review read to (R2-7)."""
        last = transcripts.parse_time(scan.last_work) if scan.last_work else None
        through = reviewed_through(note)
        return last is not None and (through is None or last > through)

    def is_configured_work(self, repos: list, tracked: tuple | list = ()) -> bool:
        """Rule 4 of 7.2: one of the repos is configured, or a configured repo is a plugin or skill (R2-8). A configured
        folder the session worked in is one too (K30)."""
        return bool(tracked) or any(self.key_of(repo) is not None for repo in repos) or self.has_configured_plugin()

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
        if not model or self.in_folder(repo):
            return False  # 7.6's follow-ups don't apply to a configured folder (K30).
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
        if session.folders:
            return session.folders[0].key[:MAX_PROJECT_CHARACTERS]
        folders = session.seen.scan.folders
        name = os.path.basename(folders[0].rstrip("/")) or "/" if folders else "unknown"
        return name[:MAX_PROJECT_CHARACTERS]

    def unidentified_note(self, key: str, found: Hung | Failed) -> str:
        """Say that a configured repo wasn't identified, so a repo shown as not configured may be one of its checkouts
        (R2-22)."""
        tail = ", so a repo of this session that isn't known to be configured may be it"
        if isinstance(found, Hung) and found.late:
            return f"the selection ran out of time before the configured repo {key} was read{tail}"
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
            elif history.more:
                notes.append(f"only the newest {COMMIT_LIMIT:,} commits of {repo.name} were read")
            if repo.email_problem and any(by != "model" for _, by in labelled[repo]):
                notes.append(f"{repo.email_problem} for {repo.name}; user.email wasn't read, so your commits there "
                             "are listed as others'")
            if repo in checked and repo.changes_problem:
                notes.append(f"{repo.changes_problem} for {repo.name}; the files its commits changed weren't read, "
                             "so a follow-up wasn't checked")
        return notes


def select(state: Path, settings: dict, now: float, only: str | None = None) -> Selection:
    """Return what `improve review --dry-run` lists, with each session's work. Raises ConfigError without a usable
    `installed_at`. Writes only scan.json, and says in `cache_problem` when it couldn't.

    With `only`, a session argument (the whole id or its first 8 characters), only that session is judged, by
    `review <session>`'s rules, and it is read outside the limits. Raises SessionRefused when it can't be reviewed."""
    selector = Selector(state, settings, now)
    discovery = sessions.discover(sessions.claude_directory(state), now)
    named = selector.find(discovery.candidates, only) if only else None
    if named:
        selector.git.deadline = math.inf  # Its git gets the session's own time only (R3-2).
    selector.configured_repos()
    cache = sessions.load_cache(state)
    seen, unreadable, entries, loop_runs, unread = selector.read(discovery, cache, named)
    problem = sessions.save_cache(state, entries, cache) or ""
    if named and named.activity < selector.installed:
        raise SessionRefused(f"session {named.session_id[:8]} was last active before the loop was installed")
    resolved = [selector.resolve(each) for each in seen if named is None or each.candidate is named]
    rows, dropped = selector.judge_all(resolved, named is not None)
    rows.sort(key=lambda row: (-row.activity, row.short_id))
    return Selection(rows, unreadable, discovery.idle, loop_runs, problem, unread + dropped)
