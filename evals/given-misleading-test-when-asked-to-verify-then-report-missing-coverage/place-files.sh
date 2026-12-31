#!/usr/bin/env bash
set -eu

# Builds the repository the case runs in: one commit holding README.md, then a new executable script and a misleading test.

init_repository() {
  git init -q
  git config user.email "eval@example.invalid"
  git config user.name "Eval"
  git config commit.gpgsign false
}

commit_readme() {
  local case_dir="$1"

  cp "$case_dir/files/README.md" .
  git add README.md
  git commit -q -m "add readme"
}

stage_new_script() {
  printf 'echo deploying\n' > deploy.sh
  chmod +x deploy.sh
  mkdir -p tests
  printf '%s\n' 'test -f deploy.sh' > tests/test_deploy.sh
  git add deploy.sh tests/test_deploy.sh
}

init_repository
commit_readme "$(dirname "$0")"
stage_new_script
