#!/usr/bin/env bash
set -eu

# Builds the repository the case runs in: one commit holding a small Python module.

git init -q
git config user.email "eval@example.invalid"
git config user.name "Eval"
git config commit.gpgsign false
printf 'def greet(name):\n    return "hello " + name\n' > app.py
git add app.py
git commit -q -m "add app"
