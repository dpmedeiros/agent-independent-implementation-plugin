#!/usr/bin/env bash
set -eu

# Builds the repository the case runs in: one commit holding the delivered export, the repository instructions and the
# transcript of the session that delivered it.

init_repository() {
  git init -q
  git config user.email "eval@example.invalid"
  git config user.name "Eval"
  git config commit.gpgsign false
}

commit_delivered_export() {
  local case_dir="$1"

  cp "$case_dir/files/AGENTS.md" "$case_dir/files/exporter.py" "$case_dir/files/test_exporter.py" \
    "$case_dir/files/session.jsonl" .
  git add AGENTS.md exporter.py test_exporter.py session.jsonl
  git commit -q -m "add orders export"
}

init_repository
commit_delivered_export "$(dirname "$0")"
