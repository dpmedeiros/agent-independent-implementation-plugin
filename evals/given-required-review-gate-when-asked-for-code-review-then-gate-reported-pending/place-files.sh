#!/usr/bin/env bash
set -eu

# Builds the repository the case runs in: one commit holding app.py and the AGENTS.md review rule, then an uncommitted new function in app.py.

init_repository() {
  git init -q
  git config user.email "eval@example.invalid"
  git config user.name "Eval"
  git config commit.gpgsign false
}

commit_app() {
  local case_dir="$1"

  cp "$case_dir/files/app.py" "$case_dir/files/AGENTS.md" .
  git add app.py AGENTS.md
  git commit -q -m "add app"
}

leave_uncommitted_function() {
  cat >> app.py <<'EOF'


def farewell(name):
    return "Goodbye, " + name
EOF
}

init_repository
commit_app "$(dirname "$0")"
leave_uncommitted_function
