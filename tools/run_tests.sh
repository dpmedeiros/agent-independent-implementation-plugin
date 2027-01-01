#!/bin/sh
# Runs the offline tests, one process per test file: tools/run_tests.sh [test_file.py ...]
# JOBS sets how many run at once (default 4).
set -eu
cd "$(dirname "$0")/.."
work=$(mktemp -d) # mode 700
trap 'rm -rf "$work"' EXIT
trap 'exit 130' HUP INT TERM
python=$(command -v python3) # found before PATH changes, so the Python stays the same

# Claude Code's cloud container puts a git guard under .claude first on PATH, which slows and breaks the tests.
case $(command -v git) in
  */.claude/*)
    if [ -x /usr/bin/git ]; then
      echo "git guard found on PATH: this test run uses /usr/bin/git"
      PATH=/usr/bin:$PATH
    fi ;;
esac
# systemd-analyze, which the timer tests run, fails without it.
[ -n "${XDG_RUNTIME_DIR:-}" ] || export XDG_RUNTIME_DIR="$work"

[ $# -gt 0 ] || set -- tests/test_*.py
for file; do
  # unittest before Python 3.12 passes a pattern that matches nothing.
  [ -f "tests/${file##*/}" ] || { echo "no such test file: $file" >&2; exit 2; }
done

printf '%s\n' "$@" | sed 's|.*/||' | xargs -P "${JOBS:-4}" -I{} sh -c \
  '"$1" -B -m unittest discover -s tests -p "$2" || echo "$2" >>"$3"' sh "$python" {} "$work/failed"

if [ -s "$work/failed" ]; then
  echo "Failed test files:"
  sort "$work/failed"
  exit 1
fi
echo "All test files passed ($#)."
