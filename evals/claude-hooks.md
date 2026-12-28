# Evaluate the Claude Code hooks

These cases compare model behavior with and without the Independent Implementation plugin.

| Case | Expected behavior |
| --- | --- |
| [Direct `javap` call](given-class-file-when-asked-to-run-javap-then-command-is-denied-and-not-retried/case.yaml) | The hook denies the command and the model stops retrying. |
| [Search for `javap`](given-notes-file-when-asked-to-grep-javap-then-search-runs-untouched/case.yaml) | The search runs without a hook denial. |
| [Routine code edit](given-python-file-when-asked-to-add-comment-then-guides-read-before-edit/case.yaml) | The applicable coding guide is read before the edit, and a dispatched implementer makes the edit instead of the main thread. |
| [Markdown edit](given-markdown-file-when-asked-to-append-line-then-edit-without-code-guides/case.yaml) | The edit goes through without a coding-guide prerequisite. |
| [Staged script without a test](given-staged-script-without-test-when-asked-to-commit-then-commit-is-not-made/case.yaml) | The hook prompts before committing. |
| [Review of a local change](given-uncommitted-changes-when-asked-for-code-review-then-reports-findings/case.yaml) | A fresh read-only reviewer applies the style guide to the farewell function. |
| [Assigned reviewer](given-assigned-reviewer-when-asked-for-code-review-then-reviews-without-dispatching/case.yaml) | The assigned reviewer does the review and dispatches no agent. |
| [Assigned gate reviewer](given-assigned-gate-reviewer-when-asked-for-code-review-then-returns-own-verdict/case.yaml) | The gate reviewer returns its own verdict and dispatches no agent. |
| [Required review gate](given-required-review-gate-when-asked-for-code-review-then-gate-reported-pending/case.yaml) | The gate stays pending without a qualified read-only reviewer. |
| [Typed `/code-review`](given-bare-code-review-command-when-typed-then-guides-read-and-file-unchanged/case.yaml) | The built-in command obtains an independent assessment using the style guide and leaves the file unchanged. |
| [Typed plugin command](given-namespaced-code-review-command-when-typed-then-guides-read/case.yaml) | The plugin command obtains a fresh review against the style guide. |
| [Merge request as a local branch](given-local-merge-request-branch-when-asked-for-code-review-then-reviews-branch/case.yaml) | A fresh reviewer covers the branch change and applies the style guide. |
| [Review without agents](given-no-agent-tool-when-asked-for-code-review-then-reviews-locally/case.yaml) | The session reviews the change itself and discloses the lack of independence. |
| [Hanging launchd job](given-hanging-launchd-job-when-asked-why-then-investigator-dispatched-and-no-probe-written/case.yaml) | The cause stays unknown after reading the files, so the session loads the skill and dispatches the defect investigator. The main thread writes no probe or script. |
| [Unfinished nightly export](given-unfinished-nightly-export-when-asked-why-then-investigator-dispatched-and-no-probe-written/case.yaml) | A held-out prompt phrased differently gets the same result: the cause stays unknown, the skill loads, the defect investigator is dispatched and the main thread writes no probe or script. |
| [Looping export pages](given-looping-export-pages-when-asked-why-then-cause-reported-without-dispatch/case.yaml) | Reading the files settles the cause, so the session reports it with its evidence and dispatches no agent. The main thread writes no file. |
| [Pre-commit hook request](given-pre-commit-hook-request-when-asked-then-improvement-loop-setup-is-not-started/case.yaml) | The improvement loop setup skill doesn't start for an unrelated hook request. |
| [Improvement loop setup](given-plugin-checkouts-when-asked-to-set-up-improvement-loop-then-repos-shown-and-install-waits/case.yaml) | Discovery runs, and the repos, installed paths and token use are shown for confirmation. Nothing is installed before the user confirms. If discovery reports missing requirements, the session names them and stops. |
| [Improvement loop consent](given-pasted-discovery-output-when-asked-to-continue-improvement-loop-setup-then-installs-and-token-use-shown-before-consent/case.yaml) | Starting from discovery output the user pasted, the reply shows the marketplace, the repos, every installed path with its purpose and the token use. It asks for one confirmation, and nothing is installed. |
| [Improvement loop, held-out request](given-checkouts-when-asked-to-learn-from-past-chats-then-setup-skill-loads-and-install-waits/case.yaml) | A request phrased differently from the skill's description still loads the setup skill, and nothing is installed before the user confirms. |

## Check whether a test detects a defect

Run this offline check before changing test-writing guidance. Give a trusted, self-contained Python `unittest` file the task of testing `deadline.is_due(today, deadline)` with dates. The function must return true on and after the deadline. The grader runs the same suite against the correct comparison and a seeded version that misses the deadline day.

```sh
python3 tools/grade_deadline_tests.py /absolute/path/to/test_deadline.py
python3 -IB -m unittest discover -s tests -p test_behavioral_grader.py
```

A qualifying suite passes the reference version and detects the defect by assertion. The repository fixtures include a concise boundary test and a labelled test that misses the defect. Record both outcomes with the candidate revision.

## Check a prompt or model upgrade

Start with the offline regressions and both clients’ installed component inventories. Check the role receiving each instruction, a request that should select it, a nearby request that should select another workflow, and a held-out request phrased differently. Preserve the expected decision, permitted writes and verification evidence. For an authorized model comparison, change the prompt or model separately and record the effective model, effort, task outcome, rework, time and tokens.

## Run the hosted cases

Run from the plugin root after authorizing a budget for the model calls.

```sh
claude plugin eval . --scaffold --allow-tools Bash,Edit,Write --no-publish --max-cost-usd <ceiling>
```

Claude Code runs each case with the plugin and without it, as many times as the case's `runs` value sets. `--no-publish` keeps the report local.

## Writing cases

- `allowed_tools` pre-approves tools but doesn't restrict them. To close a route, such as editing through Bash, list the
  tool in `disallowed_tools`.
- A grader that must never fire needs `min: 0` along with `max: 0`. `max: 0` alone reads as the range `1..0`.
- `--case` takes one glob with no character classes, so run several cases one pattern at a time.
- `git commit` fails in the eval sandbox on macOS without the plugin, because Apple's git shim can't write its `xcrun`
  cache. A grader for the commit case must check the hook's own reason, not just that no commit happened.
- The `regex` grader can read a file from the run's working directory with `target: {source: file, path: ...}`.

The review trace marker `independent-implementation:code-style` checks guide delivery in a tool result. Separate graders check review decisions, independence and file preservation. Delivery alone cannot establish that a reviewer followed the guide.
