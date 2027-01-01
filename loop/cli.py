"""The `improve` command line: its help text, how arguments parse, and the refusals that need only the standard library.

This module imports nothing from the loop package, so a platform without `fcntl` still reaches the refusal in `gate`
instead of an ImportError. `gate` runs the checks that come first, in this order: help, usage errors, the agent-session
refusal and the platform. Later checks (temporary state directory, configuration, state) need the loop's other modules.
"""

import os
from pathlib import Path
import re
import sys
from typing import NamedTuple

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
GUIDE = PLUGIN_ROOT / "docs" / "improvement-loop.md"
SUPPORTED_PLATFORMS = ("linux", "darwin")
HELP_WORDS = ("-h", "--help", "help")
HELP_FLAGS = ("-h", "--help")
COMMAND_WORDS = ("show", "fix", "apply", "dismiss", "clear", "ship", "review", "pause", "resume", "timer", "repos",
                 "report")
EXIT_USAGE = 2
REVIEW_REFUSAL = ("run improve review in your own terminal; it spends tokens, and agent sessions only preview it "
                  "with --dry-run")
AGENT_REFUSALS = {
    "ship": "run `improve ship` in your own terminal; it pushes, and agent sessions must not push",
    "dismiss": "run `improve dismiss` in your own terminal; it changes the list, and agent sessions only read it",
    "review": REVIEW_REFUSAL,
    "fix": "run `improve fix` in your own terminal; it starts a model run that spends tokens, and agent sessions only "
           "read the loop's state",
    "clear": "run `improve clear` in your own terminal; it deletes records for good, and agent sessions only read the "
             "loop's state",
    "apply": "run `improve apply` in your own terminal; it changes your files, and agent sessions only read the "
             "loop's state",
    "pause": "run improve pause in your own terminal; agent sessions only read the loop's state",
    "resume": "run improve resume in your own terminal; agent sessions only read the loop's state",
    "timer": "run improve timer in your own terminal; it installs or removes a background service",
    "repos": "run improve repos add and improve repos remove in your own terminal; they change which repos the loop "
             "may change, and agent sessions only list them",
}
AGENT_COMMANDS = {"review": "review", "auto": "review", "pause": "pause", "resume": "resume", "timer-on": "timer",
                  "timer-off": "timer", "ship": "ship", "dismiss": "dismiss", "repos-add": "repos",
                  "repos-remove": "repos", "fix": "fix", "clear": "clear", "apply": "apply"}
LINUX_ONLY = " Linux only for now."
UNSUPPORTED_PLATFORM = ("improvement loop isn't supported on this platform; it supports macOS, Linux and Windows "
                        "through WSL2")
ITEM_ID = re.compile(r"#?(\d+)")
SUGGESTION_ID = re.compile(r"#?(\d+)\.(\d+)")
HELP = """\
improve - propose and ship fixes to your code

Usage:
  improve [--json]
  improve <command> [arguments] [options]

improve reviews your Claude Code sessions, finds problems in the repos you chose, and
prepares tested, reviewed fixes.

Everything that needs you is one numbered list of items:
  finding    a problem a review found, with no change ready to ship
  fix        a prepared change that needs nothing from you right now
  approval   a fix that waits for your OK
  question   something only you can answer

Commands:
  improve                       List the items, what is running, and any warnings.
  improve review [<session>]    Review now every session with new work and new commits in
                                its repos, or only <session> (its id, or its first 8
                                characters).
  improve show <id>             Show one item in full: what was found, the change and its
                                test results, its pull request, and earlier replies.
  improve show <id> --detail    Also show the files tied to the problem and the rest of
                                the review's brief.
  improve show <id> --patch     Print a fix for a folder as a patch, for patch -p1 or git
                                apply in that folder.
  improve fix <id>              Prepare a fix for an item: a model run that follows its
                                brief. Nothing changes until you ship it or apply it.
  improve apply <id>            Write a fix for a folder without git into the folder, after
                                showing the files and asking. It keeps a backup for 14 days.
  improve apply <id> --undo     Put the files back from that backup. Asks first.
  improve ship                  Ship every prepared fix: test it in a sandbox, push it, open
                                and merge its pull request, and update the marketplace, if
                                you configured one. For the steps, run `improve ship --help`.
  improve ship <id>             Show one fix and its diff, then, if you say yes, ship only
                                that fix, merging it even when it is one you merge yourself.
  improve dismiss <id> [<reason>]
                                Take an item off the list and keep that decision: a repeat
                                within the window is only counted. Its prepared change is
                                deleted, and the reason is kept with the item. With
                                <id>.<n>, dismiss only that suggestion of the item.
  improve clear <id>            Delete an item and all record of it: if the problem comes
                                back, it is new. <id>.<n> clears one suggestion.
  improve clear --all           Delete every item the loop has, after showing what goes.
  improve repos                 List the repos the loop may change, with the kind of each.
  improve repos add <path>      Let the loop change the repo at <path>. Asks first.
  improve repos remove <path>   Stop the loop from changing the repo at <path>, and delete
                                the loop's items and branches for it. Asks first. The repo
                                itself is not touched.
  improve report                Show what the last 90 days of model runs cost, and how many
                                fixes shipped and came back. Spends nothing.
  improve pause                 Stop the loop's automatic reviews on this computer. A
                                running review finishes. Commands you run yourself still
                                work.
  improve resume                Start it again.
  improve timer on|off          Install or remove the background timer that does the
                                loop's automatic work every 15 minutes. Asks first.
                                Without it, nothing happens until you run review or ship.{linux}
  improve help                  Show this help.

Options:
  --json             With no command: print the list as JSON (the guide lists its fields).
                     With show: print the stored item.
  --dry-run          With review: list the sessions it would review and why, and the ones
                     it skips and why. Spends nothing and changes nothing.
  --auto             With review: run as the timer does. Does nothing while paused,
                     without the timer, or while another run holds the lock, reviews only
                     sessions nobody has used for two hours, and starts at most 2 reviews
                     each time and 10 a day.
  -h, --help         Show help. Works anywhere and changes nothing.

Inside a Claude Code session, improve only lists and shows items and previews reviews with
--dry-run. Run everything else in your own terminal. improve repos and improve report also
work inside a session.

Examples:
  improve                         see what needs you
  improve review --dry-run        see which sessions a review would cover
  improve review                  review them now
  improve show 7                  read item 7 and its change
  improve ship                    ship every prepared fix
  improve dismiss 7 "not a real problem"
  improve pause

Exit codes:
  0  done, or nothing to do
  1  a review or a ship step failed; the message says which
     Also 1: you answered no to a question of improve repos or improve clear, or a
     removal or a clearing failed
  2  usage error, unknown item, not allowed here, or a missing tool
  3  another review or ship is running; the message says since when and what started it

State: {state}
Guide: {guide}
"""
SHIP_HELP = """\
improve ship - publish the fixes the loop prepared

Usage:
  improve ship
  improve ship <id>
  improve ship -h | --help

Run it in your own terminal. It pushes branches, and on GitHub merges pull
requests, so it refuses to run inside an agent session.

For each ready branch, in this order:
  1. Scan the branch for private text and for changes to the files that
     configure CI or git: each host's CI folders and files, such as .github/,
     .gitlab-ci.yml and Jenkinsfile, .lfsconfig and .gitattributes. A branch
     that fails is blocked, and nothing is checked out or pushed.
  2. Rebase it onto the default branch that origin/HEAD names. In a plugin
     repo, raise the version if needed and check the plugin manifests. A fix
     the default branch already has stops here, and you drop it with improve
     dismiss.
  3. Run the repo's tests in an OS sandbox, if it has a tests/ folder.
  4. Push the branch to origin.
  Without a gh login, or when origin is not on github.com, ship ends at the
  push. The item is done once the branch is pushed, and you open or merge the
  request on the host. Ship prints the link the host gives for it.
  With a gh login and an origin on github.com, it goes on:
  5. Open a pull request, based on the default branch.
  6. Squash-merge it once every check GitHub shows for the pushed commit has
     passed. If one failed or is still running, ship names it and leaves the
     pull request open; a later ship merges it once all have passed. If no
     check has appeared after a minute, ship merges it when GitHub says that
     Actions is turned off or has no active workflow in the repo, and else
     leaves it to a ship an hour after it opened. If GitHub doesn't let
     your gh login read the checks, ship merges a pull request it has just
     opened at once without them, leaves one that was already open for you
     to merge, and says so.
  7. If you configured a marketplace, point its entry at the merge commit and
     push it. Delete the branch on origin.

If you configured a marketplace, ship checks, before it settles or ships a
branch on the GitHub path, that its checkout is on main with nothing
uncommitted or unpushed. It first settles branches an earlier ship published,
each on the path it was pushed on.

Changes you merge yourself:
  On GitHub with gh signed in, ship opens the pull request. Only a fix of
  the allowed kinds merges by itself: edited text under a few folders, a
  version bump and new tests. For any other fix, ship prints the pull
  request's URL and leaves the merge to you. A fix of the allowed kinds
  still waits when it edits the loop's setup skill or a text file that the
  plugin manifest registers for hooks, MCP or LSP or as an agent, edits a
  file that has a letter-case twin, or removes a deny line. The guide's
  "Changes you merge yourself" section has the table of allowed kinds.
  After you merge a fix, run `improve ship` again to update the marketplace,
  if you configured one, and clean up. Without gh or off GitHub, ship merges
  nothing: it pushes the branch and you merge it.

improve ship <id>:
  Shows one fix as improve show <id> does, with its diff, and asks before it
  ships only that fix, at the commit shown. With your yes, ship also merges,
  as step 6 says, a fix you would merge yourself, except a change to the
  improvement loop's own files, which merges only on GitHub.

Exit codes:
  0  Each branch was pushed, merged or left open for you or its checks, or none
     was ready.
  1  A branch failed or was blocked, a default branch can't be told, the
     marketplace can't take a bump, or improve ship <id> was cancelled or its
     fix changed since it was shown.
  2  Not run in your own terminal, git is missing, the test sandbox doesn't
     work, the arguments are wrong, or improve ship <id> can't ship that item.
  3  Another review or ship is running. Try again later.

Examples:
  improve ship        Publish every ready branch.
  improve ship 7      Show fix 7 and its diff, then ship it if you say yes.
"""

class UsageError(Exception):
    """The arguments aren't a command; the message is what `improve` prints on stderr."""


class Request(NamedTuple):
    """A parsed command line. `command` is help, ship-help, list, dry-run, review, auto, show, dismiss, ship, pause,
    resume, timer-on, timer-off, repos, repos-add, repos-remove, fix, clear or report. `session` is the argument of a
    `review`, as typed, `path` that of `repos add` or `repos remove`, `detail` whether `show` was given `--detail` and
    `everything` whether `clear` was given `--all`. `suggestion` is the `<n>` of the `<id>.<n>` that a `dismiss` or a
    `clear` was given, with `number` the `<id>` (K34)."""

    command: str
    number: int | None = None
    as_json: bool = False
    reason: str | None = None
    session: str | None = None
    path: str | None = None
    detail: bool = False
    everything: bool = False
    patch: bool = False
    undo: bool = False
    suggestion: int | None = None


def state_dir() -> Path:
    """Return the loop's state directory, resolved from the environment at call time. Creates nothing."""
    xdg = os.environ.get("XDG_STATE_HOME", "")
    base = Path(xdg) if xdg else Path(os.environ.get("HOME") or Path.home()) / ".local" / "state"
    return base / "improvement-loop"


def unknown(argument: str) -> UsageError:
    return UsageError(f"improve: unknown argument: {argument}; run `improve --help` for usage")


def whole_number(text: str, argument: str) -> int:
    try:
        return int(text)
    except ValueError:  # Python refuses to convert more than 4,300 digits.
        raise UsageError(f"improve: not an item id: {argument[:40]}...") from None


def refused_suggestion(command: str, argument: str) -> UsageError | None:
    """Return the refusal of a suggestion's id `<id>.<n>` by a command that takes only an item's number (K34), or None
    when the argument isn't one."""
    match = SUGGESTION_ID.fullmatch(argument)
    if match is None:
        return None
    return UsageError(f"improve: {argument.removeprefix('#')} is a suggestion of #{match.group(1)}; {command} takes "
                      "the item's number")


def item_number(command: str, arguments: list[str]) -> int:
    """Return the item id that opens a command's arguments, as an integer."""
    if not arguments:
        raise UsageError(f"improve: {command} needs an item id; run `improve --help` for usage")
    match = ITEM_ID.fullmatch(arguments[0])
    if match is None:
        raise refused_suggestion(command, arguments[0]) or UsageError(f"improve: not an item id: {arguments[0]}")
    return whole_number(match.group(1), arguments[0])


def item_or_suggestion(command: str, arguments: list[str]) -> tuple[int, int | None]:
    """Return the item id that opens the arguments of `dismiss` or `clear`, and the suggestion's number when it is
    written `<id>.<n>`, with or without `#` (K34)."""
    match = SUGGESTION_ID.fullmatch(arguments[0]) if arguments else None
    if match is None:
        return item_number(command, arguments), None
    return whole_number(match.group(1), arguments[0]), whole_number(match.group(2), arguments[0])


def parse_show(arguments: list[str]) -> Request:
    """Parse the arguments after `show`: one id and, anywhere, --json or --detail, but not both: --json prints the
    whole stored item."""
    rest = [argument for argument in arguments if argument not in ("--json", "--detail", "--patch")]
    number = item_number("show", rest)
    if len(rest) > 1:
        raise unknown(rest[1])
    for flag in ("--json", "--detail", "--patch"):
        if arguments.count(flag) > 1:
            raise unknown(flag)
    if "--json" in arguments and "--detail" in arguments:
        raise UsageError("improve: --detail can't be used with --json, which prints the whole stored item")
    if "--patch" in arguments and ("--json" in arguments or "--detail" in arguments):
        raise UsageError("improve: --patch can't be used with --json or --detail; it prints only the fix's patch")
    return Request("show", number, "--json" in arguments, detail="--detail" in arguments,
                   patch="--patch" in arguments)


def parse_apply(arguments: list[str]) -> Request:
    """Parse the arguments after `apply`: one item id, and `--undo` after it."""
    rest = [argument for argument in arguments if argument != "--undo"]
    number = item_number("apply", rest)
    if len(rest) > 1:
        raise unknown(rest[1])
    if arguments.count("--undo") > 1:
        raise unknown("--undo")
    return Request("apply", number, undo="--undo" in arguments)


def parse_fix(arguments: list[str]) -> Request:
    """Parse the arguments after `fix`: one item id."""
    number = item_number("fix", arguments)
    if len(arguments) > 1:
        raise unknown(arguments[1])
    return Request("fix", number)


def parse_ship(arguments: list[str]) -> Request:
    """Parse the arguments after `ship`: nothing, or one item id."""
    if not arguments:
        return Request("ship")
    if not ITEM_ID.fullmatch(arguments[0]):
        raise refused_suggestion("ship", arguments[0]) or unknown(arguments[0])
    if len(arguments) > 1:
        raise unknown(arguments[1])
    return Request("ship", item_number("ship", arguments))


def parse_dismiss(arguments: list[str]) -> Request:
    number, suggestion = item_or_suggestion("dismiss", arguments)
    if len(arguments) > 2:
        raise unknown(arguments[2])
    reason = arguments[1] if len(arguments) == 2 else None
    if reason is not None and reason.startswith("--"):
        raise unknown(reason)  # A mistyped option must never dismiss anything (R1-47).
    return Request("dismiss", number, reason=reason, suggestion=suggestion)


def parse_clear(arguments: list[str]) -> Request:
    """Parse the arguments after `clear`: one item id, or `--all` alone."""
    if not arguments:
        raise UsageError("improve: clear needs an item id or --all; run `improve --help` for usage")
    if arguments[0] == "--all":
        if len(arguments) > 1:
            raise unknown(arguments[1])
        return Request("clear", everything=True)
    if arguments[0].startswith("-"):
        raise unknown(arguments[0])
    number, suggestion = item_or_suggestion("clear", arguments)
    if len(arguments) > 1:
        raise unknown(arguments[1])
    return Request("clear", number, suggestion=suggestion)


def parse_review(arguments: list[str]) -> Request:
    """Parse the arguments after `review`: nothing, `--dry-run` or `--auto` alone, or one session. Any other argument
    is the unknown one. With a flag among them, the first of `--dry-run` and `--auto` by appearance is the flag, and
    the unknown argument is the first other one (the second copy when there is none). Without one, it is the first
    that starts with `-`, else the second. A session is checked later, against the sessions that exist."""
    if arguments in (["--dry-run"], ["--auto"]):
        return Request("dry-run" if arguments == ["--dry-run"] else "auto")
    if not arguments or len(arguments) == 1 and not arguments[0].startswith("-"):
        return Request("review", session=arguments[0] if arguments else None)
    flag = next((argument for argument in arguments if argument in ("--dry-run", "--auto")), None)
    if flag is not None:
        others = [argument for argument in arguments if argument != flag]
        raise unknown(others[0] if others else arguments[1])
    options = [argument for argument in arguments if argument.startswith("-")]
    raise unknown(options[0] if options else arguments[1])


def parse_timer(arguments: list[str]) -> Request:
    """Parse the arguments after `timer`: `on` or `off`, and nothing more."""
    if not arguments:
        raise UsageError("improve: timer needs on or off; run `improve --help` for usage")
    if arguments[0] not in ("on", "off"):
        raise unknown(arguments[0])
    if len(arguments) > 1:
        raise unknown(arguments[1])
    return Request(f"timer-{arguments[0]}")


def parse_repos(arguments: list[str]) -> Request:
    """Parse the arguments after `repos`: nothing, or `add` or `remove` with one path. A path that starts with `-` is
    an option, so the path of such a folder is written with `./`."""
    if not arguments:
        return Request("repos")
    if arguments[0] not in ("add", "remove"):
        raise unknown(arguments[0])
    if len(arguments) == 1:
        raise UsageError(f"improve: repos {arguments[0]} needs a path; run `improve --help` for usage")
    if arguments[1].startswith("-"):
        raise unknown(arguments[1])
    if len(arguments) > 2:
        raise unknown(arguments[2])
    return Request(f"repos-{arguments[0]}", path=arguments[1])


def parse_plain(command: str, arguments: list[str]) -> Request:
    """Parse the arguments after a command that takes none."""
    if arguments:
        raise unknown(arguments[0])
    return Request(command)


def parse(arguments: list[str]) -> Request:
    """Parse the arguments of `improve`, or raise UsageError naming the first one that isn't part of it."""
    if len(arguments) == 1 and arguments[0] in HELP_WORDS:
        return Request("help")
    lead = next((word for word in arguments if word not in HELP_FLAGS), None)
    if lead in (*COMMAND_WORDS, "--json") and any(word in HELP_FLAGS for word in arguments):
        return Request("ship-help" if lead == "ship" else "help")
    if not arguments or arguments == ["--json"]:
        return Request("list", as_json=bool(arguments))
    if arguments[0] == "show":
        return parse_show(arguments[1:])
    if arguments[0] == "fix":
        return parse_fix(arguments[1:])
    if arguments[0] == "apply":
        return parse_apply(arguments[1:])
    if arguments[0] == "dismiss":
        return parse_dismiss(arguments[1:])
    if arguments[0] == "clear":
        return parse_clear(arguments[1:])
    if arguments[0] == "review":
        return parse_review(arguments[1:])
    if arguments[0] == "timer":
        return parse_timer(arguments[1:])
    if arguments[0] == "repos":
        return parse_repos(arguments[1:])
    if arguments[0] in ("pause", "resume", "report"):
        return parse_plain(arguments[0], arguments[1:])
    if arguments[0] == "ship":
        return parse_ship(arguments[1:])
    unknown_at = 1 if arguments[0] == "--json" else 0
    raise unknown(arguments[unknown_at])


def help_text(request: Request) -> str:
    if request.command == "ship-help":
        return SHIP_HELP
    return HELP.format(state=state_dir().absolute(), guide=GUIDE, linux=LINUX_ONLY if sys.platform == "darwin" else "")


def gate(arguments: list[str]) -> int | None:
    """Run the checks that come first. Return the exit code when the command ends here (after printing its output),
    or None when the command may go on."""
    try:
        request = parse(arguments)
    except UsageError as error:
        print(error, file=sys.stderr)
        return EXIT_USAGE
    if request.command in ("help", "ship-help"):
        print(help_text(request), end="")
        return 0
    if request.command in AGENT_COMMANDS and os.environ.get("CLAUDECODE"):
        # This prevents an agent from running ship, dismiss, a review, a pause or the timer by accident. It is not a
        # barrier: removing the variable gets past it.
        print(AGENT_REFUSALS[AGENT_COMMANDS[request.command]], file=sys.stderr)
        return EXIT_USAGE
    if sys.platform not in SUPPORTED_PLATFORMS:
        print(UNSUPPORTED_PLATFORM, file=sys.stderr)
        return EXIT_USAGE
    return None
