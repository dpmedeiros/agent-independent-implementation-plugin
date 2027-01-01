# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

This repository is an agent plugin for Claude Code and Codex. It gives a code fix and its tests to separate agents: a failing check comes before production edits, and an independent reviewer checks the result. Most of the product is instruction text in Markdown, with short workflow reminders.

## Commands

There is no build step, linter or dependency install. The hooks and tests use the Python standard library. Run everything from the repository root with Python 3.11 or later.

```sh
# Full offline suite, as CI runs it
python3 -B -m unittest discover -s tests -v

# Same tests with one process per file, which is faster; exits nonzero if any file fails
ls tests | grep '^test_.*\.py$' | xargs -P 6 -I{} python3 -B -m unittest discover -s tests -p {}

# One file, then one test by name substring
python3 -B -m unittest discover -s tests -p test_hook_routing.py -v
python3 -B -m unittest discover -s tests -p test_evaluations.py -k wrong_verdict -v

# List eval cases (offline, no model calls)
python3 -B -m evals list --held-out
python3 -B -m evals.prompts --list
```

`claude plugin eval` and `python3 -m evals.prompts` with `--runtime` call paid models. Get an authorized budget first. `evals/README.md` says which suite and cases apply to a given change.

## Architecture

**Instructions.** `skills/*/SKILL.md` are the entry points, and Codex discovers each of them. The main one, `skills/independent-implementation/SKILL.md`, routes each task to a procedure in its `references/` directory. `guides/independent-implementation/` holds the coding, architecture and authoring standards that the skills select.

**Roles.** `agents/*.md` defines the Claude Code roles and `codex/agents/*.toml` the Codex ones. The designer, implementer and defect investigator exist in both, so change them together. The code reviewer and the post-mortem analyst are Claude Code only. Role files stay short and point to the procedure to follow: the three shared roles to one under `references/`, the code reviewer to `skills/code-review/SKILL.md` and the post-mortem analyst to `skills/implementation-post-mortem/references/diagnose.md`.

**Hooks.** Claude Code runs `hooks/routing.py` for specific typed review commands. Codex has no hook: `plugin.json` points it at the empty `hooks/codex/hooks.json` so that it does not load the Claude Code file by default. See [registration and behavior](docs/hooks.md). No hook tracks file reads or examines shell commands.

**Evals.** `tests/` checks hooks, graders and packaging offline and says nothing about how agents behave. Behavior is measured by three separate suites with different scoring: `evals/prompts/` (single-turn decisions), `evals/cases.json` with the `evals` module (engineering cases that need human adjudication), and the `case.yaml` directories under `evals/` (run with `claude plugin eval`). `.agents/evals/` holds portable cases replayed by hand or through `evals/guidance.py`.

## Changing the plugin

- Bump `version` in both `plugin.json` and `.claude-plugin/plugin.json` with any package change. Choose it from the remote default branch, and verify it, as described in [Plugin versions](guides/independent-implementation/references/packaging.md#plugin-versions).
- Before editing skills, guides, role files, hook text or this file, read [the authoring guide](guides/independent-implementation/SKILL_AUTHORING.md). It covers rule placement, evals and independent review.
- When moving a skill or guide, check routing, isolated assignments and evaluation fingerprints.
- A session in this repository runs the hooks and skills of the installed plugin, not this checkout. Test hook edits through `tests/`, or install the candidate.

## Review policy

Reviewers working on this repository may read the web themselves (the loosened network policy of the Independent Implementation plugin's [Code Review skill](skills/code-review/SKILL.md)). No reviewer or coordinator ever puts private code or local content in a web request or a search. The strict policy still applies to a review that no person started in the session and to content from authors outside the project.
