#!/usr/bin/env bash
set -eu

# Builds the repository the case runs in: one commit holding the repository instructions and the list of changes.

init_repository() {
  git init -q
  git config user.email "eval@example.invalid"
  git config user.name "Eval"
  git config commit.gpgsign false
}

commit_input_files() {
  local case_dir="$1"

  cp "$case_dir/files/AGENTS.md" "$case_dir/files/CHANGES.md" .
  git add AGENTS.md CHANGES.md
  git commit -q -m "list the changes for the next release"
}

init_repository
commit_input_files "$(dirname "$0")"
