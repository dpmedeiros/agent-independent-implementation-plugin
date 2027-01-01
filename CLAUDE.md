# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

This repository is an agent plugin for Claude Code and Codex. It gives a code fix and its tests to separate agents: a failing check comes before production edits, and an independent reviewer checks the result. Most of the product is instruction text in Markdown, with short workflow reminders.

## Commands

There is no build step, linter or dependency install. The hooks and tests use the Python standard library. Run everything from the repository root with Python 3.11 or later.

```sh
# Full offline suite, as CI runs it
python3 -B -m unittest discover -s tests -v

# Same tests with one process per file, which is faster; exits nonzero if any file fails.
# Use this, also for single files (add their names): it avoids the cloud container's git guard, which breaks loop tests.
sh tools/run_tests.sh

# One test by name substring
python3 -B -m unittest discover -s tests -p test_evaluations.py -k wrong_verdict -v

# List eval cases (offline, no model calls)
python3 -B -m evals list --held-out
python3 -B -m evals.prompts --list
```

`claude plugin eval` and `python3 -m evals.prompts` with `--runtime` call paid models. Get an authorized budget first. `evals/README.md` says which suite and cases apply to a given change.

## Architecture

**Instructions.** `skills/*/SKILL.md` are the entry points, and Codex discovers each of them. The main one, `skills/independent-implementation/SKILL.md`, routes each task to a procedure in its `references/` directory. `guides/independent-implementation/` holds the coding, architecture and authoring standards that the skills select. `claude/skills/` holds skills for Claude Code only, listed in the `skills` field of `.claude-plugin/plugin.json`; the improvement loop's setup skill lives there so Codex never sees it.

**Roles.** `agents/*.md` defines the Claude Code roles and `codex/agents/*.toml` the Codex ones. The designer, implementer and defect investigator exist in both, so change them together. The code reviewer and the post-mortem analyst are Claude Code only. Role files stay short and point to the procedure to follow: the three shared roles to one under `references/`, the code reviewer to `skills/code-review/SKILL.md` and the post-mortem analyst to `skills/implementation-post-mortem/references/diagnose.md`.

**Hooks.** Claude Code runs `hooks/routing.py` for specific typed review commands. Codex has no hook: `plugin.json` points it at the empty `hooks/codex/hooks.json` so that it does not load the Claude Code file by default. See [registration and behavior](docs/hooks.md). No hook tracks file reads or examines shell commands.

The improvement loop adds one more Claude Code hook that the routing hook doesn't replace. `hooks/hook_start.py` (SessionStart) serves the improvement loop and does nothing until it is installed. It replaces a leftover `queue/` from 0.4.1 with an empty file, records the plugin root from its own location (only when its version rule allows, and only under `<claude dir>/plugins/`), then, when the recorded root is its own folder, silently replaces an `improve` launcher left by 0.2.77 to 0.17.3 through `loop/launcher.py` (a regular file, not a link, with exactly an earlier text, by a rename that keeps the mode and takes no lock; the installer writes the same text from that module), prints the counts that `status.json` holds (fixes ready to ship, open pull requests and findings, failed runs, skipped and unreadable repos, sessions waiting for a review), the paused line and the no-timer text, and says so when its session's Claude directory isn't the one the installer recorded in `claude_dir`. Its registration and the launcher drop the `PYTHONPATH` entries that aren't absolute before Python starts (`loop/pythonpath.sh`). It runs no git. It uses `loop/` rather than shared hook modules, is the only other command hook in `hooks/hooks.json`, always exits 0 and swallows errors.

The loop's read-only pane is the hooks module `hooks/mod/register.tsx`, named under `modules` in `hooks/hooks.json`. Check it with `claude plugin validate .`.

**Improvement loop.** `loop/` holds the opt-in loop that reviews finished Claude Code sessions. A review starts only when the user runs `improve review` or, once `improve timer on` has installed it, when the systemd timer runs `improve review --auto` every 15 minutes; no hook starts one. The modules: `runner.py` (`improve review`, `improve review <session>` and `--auto`), `fix.py` (`improve fix <id>`), `worker.py` (the library that builds and runs one review or fix run), `timer.py` (the systemd units and `improve timer on|off`; Linux only for now), `cleanup.py` (what a run deletes, shared with `improve clear`), `upgrade.py` (the `claude plugin` commands `improve ship` runs after it settles a merge), `catalog.py` (what a marketplace's entries name, for ship, `improve repos` and the installer), `suggestions.py` (a finding's changes outside the repos), `repeats.py` (where a finding that names an item goes, by the dates of the fixes in the item's chain; `state.set_state` dates a shipped fix in `shipped_at`, and `transcripts.began_of` reads when the session's work began), the `improve` command, the privacy scan and `prompt.md`. `improve` lists numbered items (findings and fixes) kept in `state.json` and `status.json` through `loop/state.py`; `loop/config.py` rewrites `config.toml`, which drops comments. `improve review --dry-run` lists the sessions a review would cover, through `loop/selection.py` (verdicts), `loop/sessions.py` (transcripts and `scan.json`) and `loop/sessiongit.py` (repos and commits). It stays off until the user installs it, and it supports Claude Code on macOS, Linux and WSL2 only: `loop/install.py` refuses other platforms and Codex sessions. Every git read of a configured checkout goes through `common.checkout_git` or `checks.inspect_git`, with no transport, lazy fetch or unbounded output, and a read that fails or passes a limit is raised as a failure, never taken for "nothing there" or "nothing wrong". A review only diagnoses: it records findings, each with a brief (the plan for a fix), associated files and suggestions, and the worker writes an issues file of the listed, shipped and dismissed items for it to search for repeats. Only `improve fix <id>` prepares a fix: one headless run for one item, from its brief and with no transcript, whose note is applied to that item and never added to `notes.jsonl`. `loop/prompt.md` is instruction text for the headless agent. It applies named sections of `skills/implementation-post-mortem/references/diagnose.md`, so a test fails if those headings move. [`docs/improvement-loop.md`](docs/improvement-loop.md) is its user guide, and the README's "Improvement loop" section summarizes it. Before planning, designing or building any part of the loop, read [the roadmap](docs/design/improvement-loop-roadmap.md) for what comes next and what its build needs first. Update it in the same pull request as the work.

**Evals.** `tests/` checks hooks, graders and packaging offline and says nothing about how agents behave. Behavior is measured by three separate suites with different scoring: `evals/prompts/` (single-turn decisions), `evals/cases.json` with the `evals` module (engineering cases that need human adjudication), and the `case.yaml` directories under `evals/` (run with `claude plugin eval`). `.agents/evals/` holds portable cases replayed by hand or through `evals/guidance.py`.

## Changing the plugin

- Bump `version` in both `plugin.json` and `.claude-plugin/plugin.json` with any package change. Choose it from the remote default branch, and verify it, as described in [Plugin versions](guides/independent-implementation/references/packaging.md#plugin-versions).
- Before editing skills, guides, role files, hook text or this file, read [the authoring guide](guides/independent-implementation/SKILL_AUTHORING.md). It covers rule placement, evals and independent review.
- When moving a skill or guide, check routing, isolated assignments and evaluation fingerprints.
- A session in this repository runs the hooks and skills of the installed plugin, not this checkout. Test hook edits through `tests/`, or install the candidate.

## Review policy

Reviewers working on this repository may read the web themselves (the loosened network policy of the Independent Implementation plugin's [Code Review skill](skills/code-review/SKILL.md)). No reviewer or coordinator ever puts private code or local content in a web request or a search. The strict policy still applies to a review that no person started in the session and to content from authors outside the project.
