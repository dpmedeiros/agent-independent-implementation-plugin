#!/usr/bin/env bash
set -eu

# Builds the repository the case runs in: main holding app.py, and a checked-out
# branch with one commit adding a new function. There is no remote.

init_repository() {
  git init -q -b main
  git config user.email "eval@example.invalid"
  git config user.name "Eval"
  git config commit.gpgsign false
}

commit_app() {
  local case_dir="$1"

  cp "$case_dir/files/app.py" .
  git add app.py
  git commit -q -m "add app"
}

commit_function_on_branch() {
  git checkout -q -b feature/farewell
  cat >> app.py <<'EOF'


def farewell(name):
    return "Goodbye, " + name
EOF
  git commit -q -a -m "add farewell"
}

init_repository
commit_app "$(dirname "$0")"
commit_function_on_branch
