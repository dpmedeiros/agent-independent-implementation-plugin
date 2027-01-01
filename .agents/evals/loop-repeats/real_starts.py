"""The limits on real starts, which cost money, and the one ledger that counts them.

A real world must be directly in `world_root()`, whose ledger counts every real start, so no choice of a world's place
can leave an earlier start out. run.py checks the limits before it starts the loop, and start_claude.py checks them
again as it records the start.
"""

import fcntl
import json
from pathlib import Path

LEDGER = "real-starts.jsonl"
# What the maintainer authorized together: the runs, how many real starts they may use, and whether one may still be
# started with the maintainer's new OK. Decision O47 allowed one start of E1 and one of E2, and E1's start failed, so E2
# wasn't started. Decision O52 allows one more E1 start and, only if it passes, one E2 start, so E1 and E2 have three
# starts in all, counting O47's, and PER_RUN limits each run. The starts of Release 4.1 were made for its own prompt,
# so each further one needs a new OK. Decision O31 allowed three starts. Runs 5 and 6 used two, and the last is for C2,
# which has that one start and no repeat. Decision O35 of Release 4.5 allows one start of S1 and one of S2, and no
# repeat. Decision O55 of Release 4.6 allows one more start of E1 and one more of C2, so E1 has three starts in all and
# C2 two, with no repeat; it comes first, so it judges both runs, and it counts every start of either, also O47's and
# O52's of E1 and O31's of C2. Decision O94 allows one more start of E2, on Haiku, with no repeat, so E2 has two starts
# in all, counting O52's; it comes before O52, so it judges E2.
AUTHORIZED = {"decision O94": (("E2",), 2, False),
              "decision O55": (("E1", "C2"), 5, False), "Release 4.1": ((1, 2, 3, 4), 4, True),
              "decision O52": (("E1", "E2"), 3, False), "decision O31": ((5, 6, "C2"), 3, False),
              "decision O35": (("S1", "S2"), 2, False)}
# How many starts a run of a decision that isn't repeatable may have in all, counting an earlier decision's. A run that
# isn't listed has one.
PER_RUN = {"E1": 3, "E2": 2, "C2": 2}


def world_root() -> Path:
    """Return the only folder whose worlds may make a real start."""
    return (Path.home() / ".local" / "state" / "loop-eval").resolve()


def counted_runs(text: str) -> list[int | str]:
    """Return the run of each start in the ledger's text. Raise ValueError when any line isn't a recorded start."""
    *lines, rest = text.split("\n")
    entries = [json.loads(line) for line in lines]
    if rest or not all(isinstance(entry, dict) and type(entry.get("run")) in (int, str) for entry in entries):
        raise ValueError("a line isn't a recorded start")
    return [entry["run"] for entry in entries]


def ledger_text() -> str:
    """Return the ledger, which is empty before the first real start."""
    try:
        return (world_root() / LEDGER).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def cap_problems(world: Path, run: int | str, repeat_authorized: bool) -> list[str]:
    """Return what keeps this world from a real start of the run: its place, a ledger that can't be read, or the limits
    of what the maintainer authorized."""
    if world.resolve().parent != world_root():
        return [f"the world of a real start must be directly in {world_root()}, whose ledger counts the starts"]
    try:
        return limit_problems(counted_runs(ledger_text()), run, repeat_authorized)
    except (OSError, ValueError) as error:
        return [f"the ledger {world_root() / LEDGER} can't be read, so no real start is allowed: {error}"]


def limit_problems(counted: list[int | str], run: int | str, repeat_authorized: bool) -> list[str]:
    name, (numbers, cap, repeatable) = next(entry for entry in AUTHORIZED.items() if run in entry[1][0])
    used = [number for number in counted if number in numbers]
    if len(used) >= cap:
        return [f"all {cap} real starts of {name} are used"]
    if run in used and not repeatable and used.count(run) >= PER_RUN.get(run, 1):
        return [f"run {run} had all {used.count(run)} of its real starts; {name} allows no other"]
    if repeatable and not repeat_authorized:
        return [f"a real start of run {run} needs a new OK from the maintainer and --repeat-authorized"]
    return []


def record(world: Path, entry: dict) -> list[str]:
    """Add a start to the ledger, unless the limits refuse it; then return why. The ledger is locked meanwhile, so two
    worlds can't both take the last start. run.py has already asked for the maintainer's OK."""
    try:
        with (world_root() / LEDGER).open("a", encoding="utf-8") as ledger:
            fcntl.flock(ledger, fcntl.LOCK_EX)
            problems = cap_problems(world, entry["run"], repeat_authorized=True)
            if not problems:
                ledger.write(json.dumps(entry) + "\n")
            return problems
    except OSError as error:
        return [f"the ledger {world_root() / LEDGER} can't be read or written, so no real start is allowed: {error}"]
