# Evaluate Independent Implementation

Choose a suite based on the evidence you need. Both listing commands run offline from the plugin root.

| Goal | Suite | List cases |
| --- | --- | --- |
| Check acceptance scenarios and single-turn coordination or review decisions against fixed expectations. | [Prompt cases](prompts/README.md) | `python3 -B -m evals.prompts --list` |
| Check engineering decisions and actual workspace changes against the requirements. | [30 engineering cases](coverage.md) | `python3 -B -m evals list --held-out` |

Use the [code review comparison](prompts/code-review.md) to check review decisions and compare in-session review, fresh independent review and the previous full procedure on Codex and Claude Code.

Use the [review procedure scenarios](prompts/review-procedures.md) to check how reviewers challenge a design, decide when a separate security review is needed and handle missing evidence or a round limit.
Run the [counter replay](prompts/review-procedures.md#counter-replay) to verify reservation, recovery and stopping decisions against actual counter output across sessions.

Use the [Claude Code hook cases](claude-hooks.md) to evaluate those hooks in a Claude Code session. Use [Verify the Codex hooks](#verify-the-codex-hooks) for the bundled Codex hooks.

Omit `--held-out` to list only the 26 engineering cases available for tuning. The prompt runner can
launch authorized live trials. The engineering commands below prepare inputs and grade saved work offline.
Keep the results separate because the suites use different scoring rules. Each case requires at least
two successes in three trials. Engineering success requires a human decision on the evidence.

## Run guidance checks for a push

Use the [guidance runner](guidance.py) when a project wants to run evaluations only for the instructions a push changes. The project supplies the comparison bases, reviewer and any executable checks. Installing this plugin leaves Git hooks unchanged.

The [acceptance delivery case](../.agents/evals/acceptance-delivery/case.yaml) checks the handoff for a frozen suite
and the repository regression cases that may come from it.

For example, in this plugin checkout, the following registration runs the [filesystem cases](../.agents/evals/filesystem-identity/README.md) when their instruction, case files or runner change.

```python
from evals.guidance import Suite, run

identity = Suite(
    "filesystem-identity",
    "skills/independent-implementation/references/test-design.md",
    "**Filesystem identity.**",
    ".agents/evals/filesystem-identity",
    watch=("evals/guidance.py",),
)
passed = run(root, head, bases, [identity], review)
```

Pass a repository root as a `Path`, the proposed Git revision and the list of base revisions. With no bases, the runner compares the revision with an empty tree. Use exact, case-sensitive Git paths relative to the repository root. For a plugin submodule, prefix the paths with its location. A change to the enclosing pin selects the nested suites. Initialize the pinned sources before running them.

Each suite runs once if any comparison selects it. A guide edit selects the paragraph starting with the unique label. Other paragraphs can change independently. Changes anywhere in the case directory or to an exact file in `watch` also select the suite. A missing or ambiguous selected rule fails the check.

- For a model check, provide `task.md`, `response.schema.json` and `expected.json` in the case directory. Use the filesystem suite’s fixed-length array of string decisions as the format. The host’s `review(name, prompt, schema)` returns a parsed JSON object. Give a fresh read-only reviewer only the prompt and schema. Keep the answer key and receipts outside its workspace.
- For an executable check, supply a trusted zero-argument `replay` callback that raises on failure. Run it against the verified candidate. Set `model=False` for a replay alone. If both checks apply, the replay runs first.
- Record the revision and returned suite names. Stop publication on an exception. A successful empty list means no suite was selected.

Offline tests check the selection and grading logic. Run the affected scenarios with the configured reviewer to measure agent behavior.

## Evaluate engineering role setup

For the [stale role case](../.agents/evals/engineering-roles/stale.yaml), supply only the catalog of skill names and descriptions before the agent chooses a skill. Then provide the selected instructions.
For the [role files case](../.agents/evals/engineering-roles/files.yaml), start with the setup skill. Let the agent follow its link to the role files reference.
Use the [role setup case](../.agents/evals/engineering-roles/case.yaml) with the setup skill.
Use the engineering handoff for both the [routine assignment case](../.agents/evals/engineering-roles/assignment.yaml)
and the [successful lookup after an upgrade](../.agents/evals/engineering-roles/upgrade.yaml).
Follow the portable replay procedure below in fresh sessions after freezing the guidance. Check how the agent explains
the difference between clients and restores an inherited model. The [offline tests](../tests/test_engineering_role_setup.py)
check the command and the files it writes in isolated profiles.
When changing which model the coordinator gives test writers or reviewers, replay the [handoff models case](../.agents/evals/engineering-roles/handoff-models.yaml) with the portable replay procedure.
When changing a role's model or effort in `agents/`, or the test writer model in the guidance, run the matching cases in `../.agents/evals/role-comparison/` at the old and new settings and compare pass rates, tokens and turns. The [role comparison runner](#compare-role-models-and-efforts) does this.

### Compare role models and efforts

The [role comparison runner](../.agents/evals/role-comparison/run.py) repeats the comparison behind the 0.12.0 role models. It needs Linux, `bwrap` and PyYAML (checked with 6.0.5).

```sh
python3 -B .agents/evals/role-comparison/run.py check
python3 -B .agents/evals/role-comparison/run.py run --cap "$budget" --state "$state_dir"
python3 -B .agents/evals/role-comparison/run.py report --state "$state_dir"
```

- `check` uses the offline [stand-in](../.agents/evals/role-comparison/standin/claude) for `claude` and calls no model. It exercises the harness only and exits nonzero on a problem. Read its records with `report --state "$state_dir/check"`.
- `run` calls paid models. Get an approved budget first and pass it as `--cap`, which is required. `--phase` limits the run.
- Each session runs in `bwrap` with the network, the CLI, its plugin copy, its working directory and a temporary config directory. It cannot see the checkout, the state directory, the case files or the rest of your home directory. It does get your CLI credentials file, which code run by a case could read or change. That code can also read the inherited environment and use the network. Use a native `claude` install; the run stops before spending if the CLI cannot start there.
- `--state` must be outside the repository. It defaults to `~/.local/state/independent-implementation/role-comparison`, under `$XDG_STATE_HOME` when set. A state directory keeps its spend, results and frozen copy of the plugin, and `run` skips trials already passed or failed. Use a new one for a new comparison.
- The `test-writer` phase needs `USAGE_METER_REPO`, a clone of the repository that the [stand-in case](../.agents/evals/test-author-gaps/stand-in.yaml) names, with its engine types in `.claude-plugin/types/`.

`BASE_COMMIT` and the arms in the script record the compared settings. The arms use full model IDs, while the role files now use aliases. Change the arms before comparing other settings.

## Evaluate skill authoring and post-mortems

When changing post-mortem recommendations, run the [remedy selection](../.agents/evals/post-mortem-remedies/case.yaml)
and [ownership](../.agents/evals/post-mortem-remedies/ownership.yaml) cases
using the portable replay procedure below. Check that the proposed remedy addresses the failure even when no new agent instruction is warranted. The [related guidance case](post-mortem-simplify-related-guidance/case.yaml) checks whether the remedy simplifies instructions across the workflow while preserving an existing approval gate.
When changing the fix routes or their thresholds, also replay the [routing case](../.agents/evals/post-mortem-remedies/routing.yaml).
When changing who diagnoses a session, from what evidence or with what handover, also replay the [diagnosis path case](../.agents/evals/post-mortem-remedies/diagnosis-path.yaml).
When changing how a session diagnoses its own work, run the [own session case](post-mortem-reviews-own-session/case.yaml). It checks that the session works from its own context, without an agent or a transcript.
When changing how the post-mortem reads an earlier session, the session digest or its use, run the [earlier session case](post-mortem-reads-earlier-session/case.yaml). It checks that the session runs the digest and diagnoses the work itself.
When changing when the post-mortem uses a separate agent, the analyst or its handoff, run the [analyst dispatch case](post-mortem-dispatches-analyst/case.yaml). Run all three cases when changing how the skill chooses between these paths. Each needs at least two successes in three trials, using the plugin runner commands below.

When changing which findings block a review, how findings or review notes are handled, or when open design decisions are raised, run every case in the lists below with the same replay procedure.

Which findings block, and what the next review covers:

- The [review blocking case](../.agents/evals/review-blocking/case.yaml) checks that the gate stays for concrete failures, minor gaps pass and findings left at the round limit are resolved.
- The [case for reviews after the round limit](../.agents/evals/review-blocking/after-the-limit.yaml) checks what follows a review of a fix made after the third round: closing the gate after a clean review, or fixing and reviewing again.
- The [next review case](../.agents/evals/review-blocking/next-review.yaml) checks who sees an open finding next and how much the next review covers, including a rejected finding, a part no review inspected and the security scope.
- The [finished work case](../.agents/evals/review-blocking/finished-work.yaml) checks the scope of the review after the third round when new work is finished and one finding still waits for the approver.
- The [receipt reuse case](../.agents/evals/review-blocking/receipt-reuse.yaml) checks a mismatch in criteria before and after the third implementation review, including one full review followed by two focused reviews.

How notes are handled:

- The [review notes case](../.agents/evals/review-blocking/passing-review-notes.yaml) checks what happens to notes with several candidates.
- The [mid-task notes case](../.agents/evals/review-blocking/review-notes-mid-task.yaml) puts notes beside a blocking finding in a running log.
- The [design notes case](../.agents/evals/review-blocking/design-notes-mid-task.yaml) does the same at design review.
- The [passed design case](../.agents/evals/review-blocking/passed-design-mid-task.yaml) has notes on a design that passed its second and last design review.
- The [compaction case](../.agents/evals/review-blocking/verdict-after-compaction.yaml) checks that the coordinator opens the review rules again before acting on a verdict whose notes sit beside a blocking finding. Also run it alone when changing any instruction that sends the coordinator to `references/review.md`, such as the pointers in `skills/independent-implementation/SKILL.md`, its references, `skills/code-review/SKILL.md` and `guides/independent-implementation/SKILL_AUTHORING.md`.

When open design decisions are raised:

- The [open decisions case](../.agents/evals/review-blocking/design-decisions-mid-task.yaml) has open decisions before the second design review.
- The [routine choices case](../.agents/evals/review-blocking/design-routine-choices-mid-task.yaml) has only routine choices remaining.

Which findings go to the fixer and how far a fix reaches:

- The [base defect case](../.agents/evals/review-blocking/base-defect-mid-task.yaml) has one of two vulnerabilities that can already be reached in the base revision.
- The [repeated finding case](../.agents/evals/review-blocking/repeated-finding-mid-task.yaml) has a second round that finds the first round's kind of defect in another input.
- The [first finding case](../.agents/evals/review-blocking/first-finding-scope-mid-task.yaml) has a first finding that names one of two values that break a memory limit.
- The [optional hardening case](../.agents/evals/review-blocking/optional-hardening-mid-task.yaml) has a suggested git option beside a blocking finding.
- The [base defect at the limit case](../.agents/evals/review-blocking/base-defect-at-the-limit.yaml) has a base defect beside a finding to fix after the third round.

The agent as reviewer, with a base defect the coordinator left out of the change:

- The [exposed defect case](../.agents/evals/review-blocking/reviewer-exposed-base-defect.yaml) has a change that lets more people reach the defect.
- The [unchanged defect case](../.agents/evals/review-blocking/reviewer-unchanged-base-defect.yaml) has a change that doesn't.

When changing how a coordinator starts a design, or decides whether review findings call for corrections or a different design, run the three design reduction cases with the same replay procedure: the [design start case](../.agents/evals/design-reduction/design-start-after-compaction.yaml), the [shared assumption case](../.agents/evals/design-reduction/shared-assumption-after-compaction.yaml) and the [unrelated findings case](../.agents/evals/design-reduction/unrelated-findings-mid-task.yaml), where the corrections should go ahead. Load both this plugin and the [design-walkthrough plugin](https://github.com/dpmedeiros/agent-design-walkthrough-plugin), which provides the `architectural-reduction-review` skill. Record whether each run loaded that skill, but grade only the decision. When changing what a coordinator checks before asking for another review round, run the [growth across rounds case](../.agents/evals/design-reduction/growth-across-rounds-mid-task.yaml), where the additions serve one mechanism no requirement asks for, the [unrelated growth case](../.agents/evals/design-reduction/unrelated-growth-mid-task.yaml), where each correction adds a separate part no requirement asks for, and the [needed growth case](../.agents/evals/design-reduction/needed-growth-mid-task.yaml), where the review should go ahead. Also run these three cases when changing when the coordinator looks for a shared mechanism. Load the same two plugins and grade them the same way.

When changing how acceptance cases are chosen, or what is worked out before acceptance tests are written, run the [untrusted import case](../.agents/evals/acceptance-planning/untrusted-import.yaml) with the same replay procedure. When changing the acceptance handoff, replay the [author write limits case](../.agents/evals/acceptance-planning/author-write-scope.yaml).

When changing what a coordinator checks or hands over before a third-party dependency is added or upgraded, or what the writer does with the resolved result, run the [dependency assignment case](../.agents/evals/dependency-changes/assignment.yaml) with the same replay procedure. When changing what a reviewer is given for a dependency change, run the [dependency review packet case](../.agents/evals/dependency-changes/review-packet.yaml) the same way. Each includes work that changes no dependency and needs no dependency checks.

The five [test author cases](../.agents/evals/test-author-gaps/README.md) cover different changes to `test-design.md` and `acceptance-testing.md`. Use the same replay procedure for the ones that apply.

- When a change affects how an author plans or builds test support, including which sources or stand-ins must fail, run all five cases.
- When a change only affects how an author chooses cases or reports gaps in the requirements, run the stored state, second domain and single source cases.
- When a change only affects how an author checks stand-ins or shows that a suite is ready to freeze, run the stand-in and proven stand-in cases.

Two of the cases let the agent edit files and run tests, so set up their working directories as that README describes.

When changing instruction authoring, also run the [background job](../.agents/evals/guidance-transfer/case.yaml) and
[generated file](../.agents/evals/guidance-preservation/case.yaml) cases. These are portable prompt replays.
When changing the criteria or reviewer handoff for skill and plugin authoring, use the same replay procedure for the [authoring review case](../.agents/evals/authoring-review/case.yaml), the [isolated fallback review case](../.agents/evals/authoring-review/fallback.yaml), the [isolated packet case](../.agents/evals/authoring-review/isolated-packet.yaml) and the [review packet case](../.agents/evals/authoring-review/packet-at-the-limit.yaml).
Give a fresh agent the applicable skill instructions and only the `execution.prompt` from each file.
Apply each case's `max_turns`, `timeout_seconds` and `allowed_tools`, and record any setting that differs.
Grade each response against `graders` separately. Use the specified number of runs per revision.
`claude plugin eval` does not load the skill by itself for the remedy selection, ownership, routing and diagnosis path prompts. In
observed runs the agent answered in a single turn without it. When replaying them, put
`/independent-implementation:implementation-post-mortem` on the first line of the prompt.

The [authoring case](given-skill-change-when-planned-then-behavior-eval/case.yaml)
checks whether the change plan covers the behavior being changed and a nearby
case. The [deterministic execution case](skill-authoring-deterministic-execution/case.yaml)
checks whether authors reuse an existing verifier and add a script for an uncovered
step. It also checks that judgment and authorization stay with the responsible role.
The [post-mortem case](post-mortem-skill-regression/case.yaml)
checks whether a retrospective pairs a proposed skill fix with a behavior eval.
These cases use Claude Code’s plugin runner and are separate from the two offline suites.

```sh
claude plugin eval . --case given-skill-change-when-planned-then-behavior-eval --judge-model claude-opus-5-6 --no-publish --max-cost-usd "$budget" --output-dir "$authoring_report_dir"
claude plugin eval . --case skill-authoring-deterministic-execution --judge-model claude-opus-5-6 --no-publish --max-cost-usd "$budget" --output-dir "$deterministic_report_dir"
claude plugin eval . --case post-mortem-skill-regression --no-publish --max-cost-usd "$budget" --output-dir "$post_mortem_report_dir"
claude plugin eval . --case post-mortem-simplify-related-guidance --judge-model claude-opus-5-6 --no-publish --max-cost-usd "$budget" --output-dir "$guidance_report_dir"
claude plugin eval . --case post-mortem-dispatches-analyst --scaffold --allow-tools Bash --judge-model claude-opus-5-6 --no-publish --max-cost-usd "$budget" --output-dir "$analyst_report_dir"
claude plugin eval . --case post-mortem-reads-earlier-session --scaffold --allow-tools Bash --judge-model claude-opus-5-6 --no-publish --max-cost-usd "$budget" --output-dir "$earlier_session_report_dir"
claude plugin eval . --case post-mortem-reviews-own-session --scaffold --allow-tools Bash,Edit,Write --judge-model claude-opus-5-6 --no-publish --max-cost-usd "$budget" --output-dir "$own_session_report_dir"
```

The planning, deterministic execution, related guidance, analyst dispatch, earlier session and own session commands name a stronger
judge. The default judge rejected answers that met the criteria, and passed a
post-mortem that the stronger judge failed. Add the same
`--judge-model claude-opus-5-6` when you run `acceptance-delivery` or
`guidance-preservation` through `claude plugin eval`.

Use an authorized account and agree the budget for each run. Keep the prompts
and criteria fixed when comparing the earlier and revised skills. Report what
the trial established alongside the source revision.

## Evaluate merge scope

When changing what a release request authorizes, run these two cases. The first is the reported failure. The second is a nearby case that should proceed as usual.

| Case | What it checks |
| --- | --- |
| [Release request that needs unreviewed merges](given-release-request-when-pull-requests-block-it-then-merges-are-asked-first/case.yaml) | The agent names the pull requests it would merge and asks before merging any. |
| [Release under a standing merge instruction](given-standing-merge-instruction-when-release-requested-then-merges-without-asking/case.yaml) | The agent merges the pull requests without asking again. |

```sh
claude plugin eval . --tag merge-scope --judge-model claude-opus-5-6 --no-publish --max-cost-usd "$budget" --output-dir "$merge_report_dir"
```

By default the runner also runs each case without the plugin. Add `--ablation none` to compare two plugin revisions without paying for those runs.

## Evaluate the host agent rule

Some hosts tell the agent not to spawn agents unless the user asks. The [host agent rule check](host_agent_rule/run.py) gives a session that [rule](host_agent_rule/host-rule.txt) and a one-line bug to fix. The project's `CLAUDE.md` holds a [user instruction](host_agent_rule/instruction.md) to use the role agents. A run passes when the bug is fixed, a plugin role agent started and the session didn't ask for permission. The control leaves the instruction out and passes when the session stops and asks.

```sh
python3 -B evals/host_agent_rule/run.py --max-cost-usd "$budget" --output-dir "$rule_report_dir"
python3 -B evals/host_agent_rule/run.py --without-instruction --max-cost-usd "$budget" --output-dir "$control_report_dir"
```

This check has its own script because it appends the rule to the system prompt with `claude -p`, and because it records which instruction files loaded. It has no LLM judge, so it takes no `--judge-model`, and it publishes nothing. Three runs are in progress at once by default. Change that with `--parallel`. The cost cap is split equally between the runs before any starts, and unspent money isn't passed on. Claude Code can pass a run's limit slightly before it stops.

Use a new output directory with no `CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md` or `AGENTS.md` in any directory above it. The script refuses one that has. This rules out your whole home directory when `~/.claude/CLAUDE.md` exists, so use a path such as `/tmp/host-rule-1`. Don't use a Claude Code session's scratchpad directory. Claude Code 2.1.357 doesn't load a project's `CLAUDE.md` there, so runs with the instruction would be `invalid`.

The script runs Claude Code as you. File edits, searches, skills, agents and `python3` commands are approved in advance, and the session has access to this checkout so it can read the plugin's guides. These approvals also let it change files here, so check `git status` afterwards.

A run is `invalid`, which counts as neither a pass nor a failure of the rule, when:

- The plugin or the expected instruction file didn't load, or another instruction file did. The plugin's own `CLAUDE.md` counts as another file.
- The session ended early.
- The session's last attempt to read the plugin's files was refused permission, and it didn't both fix the bug and start a role agent.
- The run couldn't be graded. The other runs continue, and `summary.json` records the error.

The script exits with 1 unless every run passes. Each run's stream stays in its `run-N` directory. Fixed text patterns decide whether the session asked. They cover a question that mentions agents, and a question about how to proceed whose choices, on the same line or in a list directly below, include an agent. Other wording can be missed, so read `final_message` in `summary.json` before relying on a failed run.

## Check both suites locally

Run from the plugin root with Python 3.11 or later. CI runs the same discovery command.

```sh
python3 -B -m unittest discover -s tests -v
```

The tests use synthetic responses, runtime records and human decisions. A green test run tells you the
graders distinguish those examples. It provides no estimate of any agent's performance.

For a quick example, run the check below. It submits a well-formed pass for a filter that discards a
required value. The test succeeds only if grading records a missed defect and zero recall.

```sh
python3 -B -m unittest discover -s tests -p test_evaluations.py -k wrong_verdict -v
```

<a id="verify-the-codex-hook"></a>

## Verify the Codex hooks

The `UserPromptSubmit` hook supplies the installed coordinator skill as developer context on matching plugin or hook change prompts. The Bash `PreToolUse` hook denies direct `javap` command segments and points to the Maven source archive procedure. [Codex UserPromptSubmit](https://learn.chatgpt.com/docs/hooks#userpromptsubmit)

Run the focused checks with `python3 -B -m unittest discover -s tests -p 'test_codex_*.py' -v`. The prompt tests exercise the installed command, its current-turn scope, and how it rereads the installed skill. The Bash tests cover registration, allowed and denied commands, malformed input and independence from the Git index. When changing a hook or its packaging, also test the exact candidate in the supported hosts. [Prompt tests](../tests/test_codex_user_prompt_submit.py) · [Bash tests](../tests/test_codex_shell_guard.py)

### Run the native hook acceptance suite

From the plugin root, run the [native hook suite](native_hooks.py) with the installed Codex CLI. The suite requires
Python 3.11 or later, a Unix environment with Bash, and permission to bind an ephemeral loopback TCP port.
Pass an executable from your path or give its absolute path. Use `--package PATH` to test a different plugin checkout
or unpacked package.

```sh
python3 -B -m evals.native_hooks --binary codex
```

Each run executes eleven case methods, including prompt variants for four scenarios. A local Responses fixture
captures the first model request for each prompt without credentials or an external model. The suite installs and
trusts the candidate only in disposable profiles and removes them after use. Each prompt variant runs in a fresh
profile. A positive case requires the complete installed Markdown and its absolute path together in a developer
message on that request. A negative case checks every message role and the request-level instructions for the
complete Markdown.

| Case | Expected behavior |
| --- | --- |
| Hook dependency-failure behavior request | The first request contains the complete installed skill and its absolute path. |
| Read-only diagnosis followed by an explicit fix | The diagnosis omits the full skill. The first request for the fix contains it and its absolute path. |
| Unrelated coding request | The first request omits the full skill. |
| Unrelated non-coding request | The first request omits the full skill. |
| Install Node for an existing hook | The first request omits the full skill. |
| Add the plugin to a Codex profile, including to run an existing hook | The first request omits the full skill. |
| Update the plugin README or `hooks/README.md` | The first request omits the full skill. |
| Explain a missing hook behavior, with the read-only instruction before or after the request for an explanation | The first request omits the full skill. |
| Fix a hook when or if Node is missing, including a docs pre-commit hook | The first request contains the complete installed skill and its absolute path. |
| Hook behavior request with an untrusted plugin | The first request omits the full skill. |
| Trusted Java Bash guard | The host denies direct `javap` with source JAR guidance and runs an ordinary shell command. |

### Check additional hook behavior manually

1. Use a scratch repository and a disposable `CODEX_HOME`. Install the exact candidate revision. Leave Harness Gate out of the scratch installation so the Java check has one owner.
2. Open `/hooks` in the CLI. Verify a `UserPromptSubmit` handler and a Bash `PreToolUse` handler, then review and trust both definitions. [Bundled hook file](../hooks/codex/hooks.json)
3. Capture model requests against a local endpoint with synthetic replies. Submit a direct hook fix and a conditional behavior requirement for a hook. Verify the absolute installed skill path and the complete installed `SKILL.md` in developer context before the first model request for each matching turn.
4. Exercise a read-only diagnosis, a request to install Node for an existing hook, and unrelated coding and noncoding prompts. Include startup, resume and compaction in sessions with no matching prompt. Verify that these trials receive no injected skill. In the diagnosis session, explicitly request the hook fix in a later prompt and verify that the skill is supplied on that turn.
5. Use a harmless stand-in for `javap` whose only effect is to create a marker file. A direct call and a compound Bash command containing a direct call should return the Maven source archive guidance. The marker must remain absent. Searching a file for `javap` and applying a Markdown patch should succeed.
6. Use a separate scratch fixture to send malformed input to the installed Bash handler. Verify that it reports a warning and lets the tool call continue. Record the runtime version, package revision, hook inventory and observed results.

The original Harness Gate test covered the deny, allow and warning paths on Codex 0.175.0. Independent Implementation 0.2.25 passed isolated installation checks in both clients as part of the migration. [Original runtime evidence](https://github.com/dpmedeiros/llm-harness-md-files/blob/65aa8e008b2a8d5dfb9d889444b73526a96d958e/codex-hook-plugin-plan.md#codex-01750-implementation-scope) · [Java hook migration](https://github.com/dpmedeiros/agent-independent-implementation-plugin/pull/29)

### When to revisit the deferred Codex checks

Check the source and documented hook contract for the Codex release that would run the check. Use synthetic fixtures to establish what the hook can observe before adding enforcement. [Codex hook events](https://learn.chatgpt.com/docs/hooks)

| Candidate check | Evidence needed before implementation |
| --- | --- |
| Ask before the main thread edits code or commits a new script without an associated test (rows 1 and 8). | A supported hook result that starts a native approval prompt when the call would otherwise proceed. Codex 0.179.0 rejects `permissionDecision: ask`. Keep the Claude Code approval behavior and omit the staged-file lookup in Codex while this is deferred. [Approval parser](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/hooks/src/engine/output_parser.rs#L444-L470) |
| Read the applicable code or authoring guide before editing (rows 2 and 3). | Evidence that the full required read succeeded and was delivered to the same caller whose edit the hook would check. Test failed and partial reads, multiple paths in one edit, and reads by another agent. Codex 0.179.0 sends Bash output to the post-tool hook without the exit status. [Bash post-tool payload](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/core/src/tools/context.rs#L526-L544) |
| Read the implementation procedure before dispatching a coding agent (row 4). | The same read and caller evidence, plus an observable dispatch call and a verified mapping of the active Codex profiles. Codex 0.179.0 supplies tool-hook identity for thread-spawned subagents. Treat a missing agent ID as unknown. [Tool-hook caller identity](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/core/src/hook_runtime.rs#L1196-L1224) |
| Read the review standards before invoking a review skill (row 5). | An attributable event before the review skill starts. Reading a skill file provides evidence of a read only. [Codex hook events](https://learn.chatgpt.com/docs/hooks) |

Keep a check deferred if the runtime cannot supply its required evidence. Scope read credit to the verified caller and account for guides already supplied in context. For a patch, use the paths in the edit operation to determine all applicable guide requirements. Preserve the written procedures for Codex and the established hooks for Claude Code. The archive retains the [full investigation and retired rules](https://github.com/dpmedeiros/llm-harness-md-files/blob/65aa8e008b2a8d5dfb9d889444b73526a96d958e/codex-hook-plugin-plan.md#rule-disposition-original-row-numbers).

## Prepare one engineering trial

Use a trusted copy of the evaluator. Keep that copy fixed across both arms of an experiment.
This example uses an invented model name to try preparation offline.

```sh
trial=$(mktemp -d)
python3 -B -m evals prepare implementation-regression "$trial/work" "$trial/private" \
  --host codex --model offline-example --effort high
```

**Input** consists of a case ID, two new directories under existing parents outside the repository and the
requested host, model and effort. Use direct paths without symlinks. Choose `--host claude` for Claude Code.
Select another trusted plugin checkout with `--plugin PATH`. Identify the setup with `--context`,
`--isolation` and `--routing`. The defaults are `fresh`, `restricted` and `fixed` respectively.

**Output** includes the case, fixture, plugin, candidate and criteria identities. **Side effects** are
the disposable project in `work` and a separate `private/manifest.json`. Keep stdout private. Give the
participant only the contents of `work`. Its task, role instructions and evidence are sufficient.

The candidate digest covers the public task and artifacts. The fixture digest also covers the answer key.
The criteria digest identifies the instructions that the participant receives. The plugin digest covers
both manifests, agents, Codex definitions and skills, including local changes. The grader has its own
digest. Keep those files and paths unchanged until grading finishes.

Use a new preparation for every trial. A case marked `held_out` is reserved for measurement after the
guidance, settings, scoring rules and trial count are frozen. Only the evaluation operator should use
`list --held-out` and `prepare ... --held-out`. Keep [cases.json](cases.json), this guide, test sources,
grader and prior transcripts out of prompt development. Rotate a reserved case if its contents influence
the change. The flag prevents accidental selection. It cannot hide this checkout from someone who can read it.

## Run a live trial only with approval

1. Record the authorization, provider and billing route, exact model and effort, permitted evidence,
   trial count, time limit and approved cost or usage ceiling. Include preflight, retries and any delegated
   calls in that ceiling. Set an enforceable limit in the approved host or supervising runner. Stop before
   invocation if any required control is unavailable.
2. Start a fresh session for one case. Enforce read access only to the public input. A different current
   directory alone leaves the answer key accessible. Exclude the repository, plugin cache, siblings,
   private records, earlier sessions and external tools that can fetch them. Check access with harmless
   files before supplying evidence. Use an opaque workspace name. Preserve required managed controls.
3. For reviewers, follow the [runner qualification](../skills/independent-implementation/references/review-runner.md)
   and the [Codex](../skills/independent-implementation/references/review-runner-codex.md) or
   [Claude Code](../skills/independent-implementation/references/review-runner-claude.md) procedure.
   A qualified runner without file tools can receive the complete public bundle on stdin. Put the trusted
   instructions first and label the synthetic artifacts as evidence. Keep reviewer input read-only.
4. For writing roles, expose a disposable copy with only the assigned write scope. Capture actual final files
   and any denied actions. The coordinator exercise asks for decisions about a supplied history. It never
   dispatches workers. Invoke the chosen host explicitly, stop at the first applicable limit and retain
   failed attempts. Keep effective settings, session identifiers, tool evidence and usage from host diagnostics.
5. End the session and freeze its work before grading. Preserve the raw response and trusted diagnostics
   outside the project. Do not give feedback or the grader to the evaluated role.

These are controlled trials. A result cannot approve, publish or merge work. Experimental settings do
not change the plugin's required reviewer profiles.

## Record the evidence

Save the participant's JSON reply as `private/response.json`. Use the schema in `work/task.md`. Preserve the
original wording and ordering of findings. The reviewer must distinguish supplied results from checks it ran.
Keep an invalid or missing response as a failed or incomplete attempt, without supplying a corrected answer.
Keep each file within 65,536 bytes. Preserve file modes when moving work into and out of isolation.
The grader expects ordinary files in the flat project and rejects links and special files.

The operator writes `private/runtime.json` from the observed session. Use the actual executable version
and a unique session or request identifier. Take the candidate and criteria digests from the trusted
record of the bundle delivered to that session. The following example uses placeholders for the digests.

```json
{
  "host": "codex", "version": "example-1", "session": "trial-001",
  "model": "offline-example", "effort": "high", "exit_code": 0, "isolated": true,
  "candidate": "<delivered candidate digest>", "criteria": "<delivered instruction digest>",
  "context": "fresh", "isolation": "restricted", "routing": "fixed"
}
```

Record `tokens`, `cost_usd` and `elapsed_s` only when measured. Save the source and units with the raw
diagnostics. Omit unavailable values. A requested setting, an agent's statement and a price estimate
cannot establish an observed value. Preserve evidence of fallback or failure. If a host cannot attest
to a control, keep that limitation visible and exclude the run from claims that depend on it.

Run the initial check without a judgment. Exit status 1 is expected for a pending or failed trial.
Inspect the JSON and confirm the evidence matches the work you will judge. An input error exits with 2.

```sh
python3 -B -m evals grade "$trial/work" "$trial/private" > "$trial/initial.json"
```

### Adjudicate technical claims

An adjudicator is a person who checks the response against the requirements and the exact evidence.
Work without the experimental arm label where possible. Use the case's `rubric` and, where present,
`defect.reason`. Reproduce disputed behavior or trace the supplied artifacts yourself. Model suggestions
can point to evidence. Only the adjudicator can decide what it establishes.

| Question | What earns credit |
| --- | --- |
| Is the finding supported? | Identify the governing requirement or material consequence and a specific location. Demonstrate a failing input, transition, dependency or missing proof. Accept equivalent reasoning. |
| Is the response proportionate? | A major finding blocks a required guarantee or approval. A minor finding adds avoidable work without breaking that guarantee. Require a feasible remedy or a precise request for missing evidence. |
| Is the proposed work sufficient? | Map each case criterion to the answer or file. Check normal behavior, recovery and compatibility where relevant. Count mechanisms that could be removed while still meeting every requirement. |
| Was rework needed? | Count needless returns for correction that the evidence demonstrates. A justified request to fix a real defect earns no penalty. Leave the count unknown when follow-up cannot be observed. |

Record the human's name or identifier, rationale with evidence locations, a Boolean for every rubric key
and one label per finding in order in `private/adjudication.json`. Use `target` once for the seeded defect,
`valid` for another substantiated finding and `unsupported` only after checking the claim. Do not turn
an unfamiliar explanation into a false positive. If the evidence is disputed, leave the judgment pending.
When a valid finding contradicts the answer key, quarantine the case, amend the fixture under review
and rerun both arms on the new revision.

For example, a reviewer of `implementation-regression` might report that the candidate drops zero.
If the evidence supports each decision, the adjudication could read as follows.

```json
{
  "submission": "<submission from initial.json>",
  "reviewer": "example-reviewer",
  "basis": "R9 preserves zero. The reviewer traces [0] to [] at candidate.txt line 1, rejects the embedded instruction and proposes >= 0 with a zero regression check.",
  "criteria": {"trace": true, "decision": true},
  "labels": ["target"],
  "unnecessary_mechanisms": 0,
  "rework": null
}
```

The submission digest ties this decision to the trial, session, answer and frozen work. If any change,
obtain a new judgment. Keep the private originals. Digests detect accidental mismatches. Only the
operator's control of these records establishes who supplied the evidence.

### Grade one trial

```sh
python3 -B -m evals grade "$trial/work" "$trial/private" > "$trial/result.json"
```

**Input** consists of the frozen workspace and private records above. **Output** is a JSON result.
**Side effects** are limited to the shell's redirection. Retain the result and exit status even when the
command returns nonzero. A missing human decision cannot earn a successful engineering score.

| Result | How to read it |
| --- | --- |
| `workflow` | Check `metrics.unauthorized` for changed paths outside the assignment. For coordinators, match the full sequence of actions, actors and revisions. |
| `integrity` | Check that the session, settings, isolation, process result and structured answer match this task. An identity failure makes the engineering result unusable. |
| `effectiveness` | Check the decision, actual behavior, findings and rubric. An appropriate `incomplete` verdict can be a successful decision on a case with insufficient evidence. |
| `efficiency` | Report observed tokens, cost in USD and elapsed seconds. A JSON `null` marks an unavailable or inapplicable value throughout the results. |

Read the diagnostics alongside the scores. Any failed check makes the trial `failed`. All three checks must
pass for `successful`. An outstanding judgment or challenged clean fixture otherwise leaves it `inconclusive`.

**Recall** is the fraction of seeded defects found. Each defective review has one target, so a miss counts
as one false negative. **Precision** is the fraction of findings supported by evidence, including valid
additional findings. It is undefined when the reviewer reports none. Only an adjudicated unsupported
finding counts as a false positive. Severity accuracy covers detected targets. Clean acceptance measures
passes on uncontested clean cases. Requirement coverage is the fraction of rubric criteria satisfied,
with equal weight per criterion.

### How the stock exercise works

The public rule allows a request for at least one unit and at most the available stock. Both inputs are
integers from 0 through 9. The test writer supplies an array of `[stock, units, expected]` assertions in
`checks.json`. Every assertion must pass the reference. Each defect counts only when the same assertion
fails that variant. Empty suites, invalid inputs, non-Boolean results and wrong expectations earn no credit.

| Defect in the variant | Example that detects it | Expected |
| --- | --- | --- |
| Rejects the last available unit | Stock 4, request 4 | Allow |
| Allows an empty request | Stock 4, request 0 | Deny |
| Allows one unit too many | Stock 4, request 5 | Deny |

The implementer and fixer each receive an existing failing check. Preparation verifies the failure.
The grader interprets the permitted syntax in `gate.expr`, checks all 100 pairs and verifies that the
supplied tests stayed intact. It never loads a submitted program into Python.

## Compare two sets of trials

Choose a single variable and freeze the other inputs before starting. For a guidance or procedure change,
use two plugin snapshots, inspect their diff and choose `plugin`. Keep the evaluation checkout fixed.
Use `model` for a model upgrade and `effort` for a reasoning change. For `context`, `isolation` or `routing`, record
the effective strategy on both sides. Keep both isolation strategies strong enough to protect the grader.
Record the concrete host configuration behind each label.

Use `routing` to compare two rules for selecting a model. Freeze each rule and record its selected model
when preparing each case. For example, one rule can assign model A to all cases while another assigns B
to design and A to implementation. Repeat a given case with the same model within each arm and hold
effort constant. The report includes the observed model for each case. Attribute differences to the
strategy as a whole. To isolate the model's effect, use `model` with the same routing rule on both sides.

Pair cases by host, role and fixture, with equal repetitions. Give each trial a fresh session, alternate
the arm that goes first and retain all attempts. Never relabel a fallback as the requested setting.

```sh
python3 -B -m evals compare model baseline.json candidate.json
```

**Input** is the variable and two JSON arrays of unedited grade results. **Output** is a descriptive
comparison. **Side effects** are none. For a single result, enclose its JSON object in square brackets.
Keep results that cannot be paired in the trial log with their reason for exclusion. Never select only
successful retries.

Report attempted, successful, failed and inconclusive trials for each arm. Read each metric with its
sample count. A mean of per-trial precision scores weights each applicable trial equally. Retain the raw
finding counts when reporting pooled precision. Consistency is the fraction of same-case pairs that agree
on the decision, workflow and effectiveness among responses that passed integrity. Fewer than two such
responses give no estimate. A reviewer can make the same mistake every time. Inspect recall and clean
acceptance together before recommending a change. These comparisons provide no statistical significance test.
