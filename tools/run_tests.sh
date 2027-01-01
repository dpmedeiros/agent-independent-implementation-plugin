#!/bin/sh
# Runs the offline tests, one process per test file: tools/run_tests.sh [test_file.py ...]
# JOBS sets how many run at once (default 4).
set -eu
cd "$(dirname "$0")/.."
work=$(mktemp -d) # mode 700
trap 'rm -rf "$work"' EXIT
trap 'exit 130' HUP INT TERM
# Claude Code's cloud container puts a git guard under .claude on PATH, which slows and breaks the tests.
# Only that git's own folder leaves PATH, and only for this run.
guard=
while git=$(command -v git) && case $git in */.claude/*) ;; *) false ;; esac; do
  guard=${git%/git}
  rest=
  set -f
  IFS=:
  for entry in $PATH; do
    [ "$entry" = "$guard" ] || rest=${rest:+$rest:}$entry
  done
  unset IFS
  set +f
  [ "$rest" != "$PATH" ] || { echo "cannot take $guard off PATH: tests not run" >&2; exit 1; }
  PATH=$rest
done
if [ -n "$guard" ]; then
  git=$(command -v git) || { echo "no git on PATH besides the guard in $guard: tests not run" >&2; exit 1; }
  echo "git guard taken off PATH for this test run, which uses $git"
fi
# systemd-analyze, which the timer tests run, fails without it.
[ -n "${XDG_RUNTIME_DIR:-}" ] || export XDG_RUNTIME_DIR="$work"

[ $# -gt 0 ] || set -- tests/test_*.py
for file; do
  # unittest before Python 3.12 passes a pattern that matches nothing.
  [ -f "tests/${file##*/}" ] || { echo "no such test file: $file" >&2; exit 2; }
done

printf '%s\n' "$@" | sed 's|.*/||' | xargs -P "${JOBS:-4}" -I{} sh -c \
  'python3 -B -m unittest discover -s tests -p "$1" || echo "$1" >>"$2"' sh {} "$work/failed"

if [ -s "$work/failed" ]; then
  echo "Failed test files:"
  sort "$work/failed"
  exit 1
fi
echo "All test files passed ($#)."
