"""Run `claude` with a stream of every event instead of one result object, keep the stream in a file and print its last
line, which is that result object.

Usage: stream_claude.py STREAM CLAUDE [CLAUDE'S OWN FLAGS] <the arguments the loop gives claude>. The loop runs it in
place of `claude` (`IMPROVEMENT_LOOP_CLAUDE`), reads the result object from its standard output and records the cost.
"""

import os
from pathlib import Path
import subprocess
import sys

STREAM_FLAGS = ("--output-format", "stream-json", "--verbose")


def without_output_format(arguments: list[str]) -> list[str]:
    """Return the arguments without `--output-format` and its value, which the stream's flags replace."""
    if "--output-format" not in arguments:
        return arguments
    at = arguments.index("--output-format")
    return [*arguments[:at], *arguments[at + 2:]]


def last_line(path: Path) -> bytes:
    """Return the last line of the file that isn't blank, or nothing."""
    with path.open("rb") as stream:
        found = b""
        for line in stream:
            found = line if line.strip() else found
    return found


def main(arguments: list[str]) -> int:
    path, claude, passed = Path(arguments[0]), arguments[1], arguments[2:]
    # The variable names this script, which the agent has no use for.
    environment = {name: value for name, value in os.environ.items() if name != "IMPROVEMENT_LOOP_CLAUDE"}
    with path.open("wb") as stream:
        code = subprocess.run([claude, *STREAM_FLAGS, *without_output_format(passed)], env=environment, stdout=stream,
                              check=False).returncode
    sys.stdout.buffer.write(last_line(path))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
