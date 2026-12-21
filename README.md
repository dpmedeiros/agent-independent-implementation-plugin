# Independent Implementation

Keep test writing, production implementation, and subsequent production fixes independent. The skill tells the coordinating agent what evidence to verify between roles and how to prepare a candidate for independent review. Assess [independent acceptance coverage](skills/independent-implementation/references/acceptance-testing.md#determine-applicability) before each production change. Reuse existing tests when independent verification establishes that they cover the required behavior.

**We strongly recommend reading the [engineering workflows guide](https://github.com/dpmedeiros/agent-plugin-marketplace/blob/main/docs/engineering-workflows.md).** Learn when an existing test is sufficient and how to verify a correction independently.

## Install

The plugin bundles the [coding guides](skills/independent-implementation/references/implement-behavior.md#coding-standards) and [review guides](skills/code-review/SKILL.md#read-the-standards).

Install Independent Implementation from the shared marketplace. If you installed it from this repository's old marketplace, remove that copy before installing from the shared catalog. [Agent Plugin Marketplace](https://github.com/dpmedeiros/agent-plugin-marketplace)

### Codex

```sh
codex plugin marketplace add dpmedeiros/agent-plugin-marketplace --ref main
codex plugin add independent-implementation@agent-plugin-marketplace
```

With the plugin enabled, open `/hooks` to review and trust its bundled `UserPromptSubmit` and Bash hooks. The desktop app also offers hook review under Settings > Hooks. Review changed hook definitions after a plugin update. The same setup applies to Conocidex. [Codex hook trust](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks)

The prompt hook supplies the full installed Independent Implementation skill and its absolute path as developer context before the first model request for a matching turn. It checks the current English prompt for a direct change request such as “Fix the Conocidex UserPromptSubmit hook” or a behavior requirement such as “When the hook's dependencies fail, it should notify the session.” If a diagnosis leads to an edit, name the plugin or hook in the follow-up request. [Installed skill](skills/independent-implementation/SKILL.md) · [Codex UserPromptSubmit](https://learn.chatgpt.com/docs/hooks#userpromptsubmit)

For other coding tasks, select Independent Implementation from the Codex skills picker or name it in the request. [When to use the skill](#use-the-skill)

### Claude Code

```sh
claude plugin marketplace add dpmedeiros/agent-plugin-marketplace
claude plugin install independent-implementation@agent-plugin-marketplace
```

Start a new Claude Code session in your project and run `/independent-implementation:independent-implementation` with your request.

## Use the skill

**Implement an authorized fix**

> Use Independent Implementation to fix the duplicate export in issue #42. Have an independent test writer check whether our retry test catches it. Add only missing coverage and show the baseline result before assigning production edits.

**Review a candidate**

> Independently review this pull request at its current head against the acceptance criteria in issue #42. Check which tests ran and flag any criterion they leave uncovered. Keep the review read-only.

Use the [skill](skills/independent-implementation/SKILL.md) for every coding task in a runtime that supports separate agents, before the first edit. Addressing review comments and small changes count. It applies the target project's approval, verification, and review rules.

If the work has a reviewed design, the coordinator checks what the candidate ships and how it behaves before delivery. If a material departure surfaces, the coordinator routes a correction or brings the proposed design change to the responsible approver. [Compare the candidate with the reviewed design](skills/independent-implementation/references/review.md#compare-the-candidate-with-the-reviewed-design)

One implementation authorization covers preparing and running tests within scope. For [formal verification](skills/independent-implementation/references/review-native-cli.md#check-formal-implementation-evidence), add `--formal-context` to the receipt check. A pass covers the supplied review identities, test selections and finding dispositions for that candidate. The coordinator still verifies their sources and checks that the tests detect the relevant errors. This offline check works independently of Agile Workflow and grants no delivery authority.

Clean delivery closes with the verification summary. Material rework, failure, an unresolved blocker or avoidable user intervention calls for an [implementation post-mortem](skills/implementation-post-mortem/SKILL.md). To run it directly, select `independent-implementation:implementation-post-mortem` from the Codex skills picker or invoke `/independent-implementation:implementation-post-mortem` in Claude Code.

## Review code and choose sources

Use [Code Review](skills/code-review/SKILL.md) to review local changes, a GitHub pull request or a GitLab merge request. Use [Review Sources](skills/review-sources/SKILL.md) before excluding a candidate source from a review. For a required independent review, follow the [review procedure](skills/independent-implementation/references/review.md) to qualify the reviewer and verify the verdict.

In Claude Code, run `/independent-implementation:code-review` to call the review skill directly.

## Author skills and plugins

Use [Skill Authoring](skills/skill-authoring/SKILL.md) before changing agent instructions, including skills, prompts and hooks. Use the host’s authoring tools to create and package these resources. Skill Authoring covers how to review those changes and version the resulting package.

## Inspect Java dependencies

Use [Inspect Java Dependencies](skills/inspect-java-dependencies/SKILL.md) to read the source and official documentation for the exact dependency version the project uses.

In Codex and Claude Code, the Bash hook blocks direct `javap` command segments and gives the Maven source archive procedure. The hook has limited visibility into nested shell invocations. If you installed Harness Gate, remove it so the Java check runs once.

## Claude Code hooks

- Before agent instruction edits, Claude Code checks that the agent read the [authoring guide](guides/independent-implementation/SKILL_AUTHORING.md). The hook covers skills and their references, `AGENTS.md`, `CLAUDE.md`, agent and command Markdown, and Markdown in hook and bundled guide directories.
- Before code edits, Claude Code checks that the agent read the bundled coding guides for the applicable language. It then prompts if the main thread attempts the edit.
- Before dispatching a coding agent, Claude Code checks that the agent read the independent implementation guide.
- A Skill call whose last name segment contains `review` requires both review guides. The check is case-insensitive. When a review slash command is typed directly, the hook adds an instruction to read the guides because Claude Code emits no Skill call for that route.
- A Bash `git commit` prompts when a recognized new script lacks an associated staged test and no test file in the index names it.

The read checks record guide access. An internal hook error allows the action and prints a warning. Shell-based edits bypass the code edit check. The commit check has limits when staging and committing in one Bash call or when using a different working directory.

## Optional Conocidex hooks

The standard plugin installation provides the [prompt trigger](#codex) in Conocidex. The optional user-profile patch guide gate checks delivery of the applicable coding and authoring guides for individual edits.

Conocidex can ask for approval before a local Bash `git commit` adds a script without an associated test. The hook uses
the same staged-test and indexed-test rules as the Claude Code check. It inspects the index in the tool's working
directory. Its scope is a single direct commit using the current index. Commands with chains, expansions,
redirections, Git global options or partial-commit options fall outside this check. The hook blocks a commit in scope
if it cannot read the staged index.

### Set up the profile and launcher

The managed launcher requires Python 3.9 or later, Unix file locking and `conocidex` on your `PATH`. Run the installer
once from the root of a trusted Independent Implementation release or checkout. Choose a dedicated `CODEX_HOME`
directory outside your Git worktrees. The installer creates a private directory if needed. An existing profile must
belong to you and have no manual `hooks.json`. Run `chmod 700 "$profile"` on that directory if other users have access.

The profile's parent directories must belong to you or root. Any parent writable by other users needs the sticky bit,
as on a standard `/tmp`. These rules keep other users from replacing your profile and its launcher.

```sh
profile="$HOME/.conocidex-independent-implementation"
python3 -B hooks/conocidex/install_hooks.py install "$profile"
```

Set `profile` to the directory containing the launcher path printed by the installer. Use that resolved path for setup
and launch, including when you supplied a symlink. Use Conocidex to configure the profile's provider and credentials.

```sh
CODEX_HOME="$profile" conocidex plugin marketplace add dpmedeiros/agent-plugin-marketplace --ref main
CODEX_HOME="$profile" conocidex plugin add independent-implementation@agent-plugin-marketplace
```

From your project directory, start Conocidex through the launcher. Pass any Conocidex arguments after `--`.

```sh
python3 -B "$profile/conocidex-hooks.py" run
```

The launcher prepares a user hook declaration from the version enabled in this profile and starts Conocidex with hooks
and native hook approval enabled. Open `/hooks` to review and trust the user declaration. The trusted hook blocks an
uncovered commit if native hook approval is disabled. Conocidex applies its approval policy when deciding whether it
can ask.

### After a plugin update

Refresh the marketplace and install the published update into the same profile.

```sh
CODEX_HOME="$profile" conocidex plugin marketplace upgrade agent-plugin-marketplace
CODEX_HOME="$profile" conocidex plugin add independent-implementation@agent-plugin-marketplace
```

The next launcher run switches to the enabled version in the profile, so you can keep the same profile and provider
configuration. Open `/hooks` to review and trust the updated declaration. To prepare the declaration without opening a
session, run `python3 -B "$profile/conocidex-hooks.py" run --sync-only`.

If the launcher reports a missing, disabled or incomplete plugin, check the installation in that profile and retry.

### Require guide delivery for direct patches

Add `--patch-guide-gate` to each launcher run that should enforce this check.

```sh
python3 -B "$profile/conocidex-hooks.py" run --patch-guide-gate
```

The launcher copies the installed guides into the profile, records their revisions in the user declaration and
supplies the full guides as developer instructions for that invocation. Remove any `-c` or `--config` argument
that sets `developer_instructions` when using this mode. Guide delivery is verified for local root sessions using
the direct Responses HTTP route. Finish running sessions in this profile before switching hook modes because they
share the profile's `hooks.json`. Open `/hooks` after switching to review and trust the selected declaration.

A patch touching governed paths needs confirmed delivery of every applicable guide in the same request. For example,
a patch that edits a Python file alongside ordinary Markdown needs the coding guide. Moving an instruction file also
requires the authoring guide. Ordinary Markdown can proceed when the hook can determine the paths and none are governed.
Conocidex blocks governed child patches because the installed build supplies guide proof only for the root caller. The
check denies a patch when its path metadata is unavailable.

Bash outcomes supply no guide evidence, and the build supplies no guide proof before dispatching an agent or invoking
a skill. Continue following the written procedures for those operations. The patch hook denies governed edits when it
cannot confirm delivery of a required guide. Native hook approval for patches remains deferred. [Conocidex verification](evals/README.md#verify-the-conocidex-hooks)

### Manual setup

Use `prepare_profile.py` when the launcher is unavailable or you prefer to manage the user hook declaration yourself.
Run it from the trusted package root with a new profile directory outside your Git worktrees. Keep the package at
its current path because the profile refers to its scripts.

```sh
python3 -B hooks/conocidex/prepare_profile.py "$profile"
CODEX_HOME="$profile" conocidex --enable hooks --enable pre_tool_use_human_approval
```

For the optional patch check, add `--patch-guide-gate` to the preparation command. Supply the entire generated
`developer-instructions.txt` as `developer_instructions` in that profile's configuration or as
`thread/start.developerInstructions` when starting a thread through the app server. Review and trust the user
declaration in `/hooks`. Create a fresh profile when the package or its guides change. To adopt the launcher later,
choose a profile with no manual `hooks.json`.

## Use the engineering roles

- **Codex.** To opt in, inspect the [role files](codex/agents/) in a trusted plugin checkout. Copy the selected files to your project's `.codex/agents/` after checking for filename and role-name conflicts with existing agents. Keep existing definitions and resolve any collision before copying. In a new session in the trusted project, ask for `designer`, `implementer`, or `defect-investigator` by name. See the [Codex custom agent guide](https://learn.chatgpt.com/docs/agent-configuration/subagents#custom-agents).
- **Claude Code.** The installed plugin exposes the [role files](agents/) under the `independent-implementation:` prefix. Select a scoped name, such as `independent-implementation:implementer`, in a new session. Opus 5.5 requires Claude Code 2.1.280 or later and Sonnet 5.5 requires 2.1.284 or later. Check the running agent's model and effort under `/tasks`. [Plugin subagents](https://code.claude.com/docs/en/sub-agents#choose-the-subagent-scope) · [Model requirements](https://code.claude.com/docs/en/model-config#available-models)

For a difficult implementation or investigation, try a higher supported effort on the current model before changing models, within the project's cost policy and managed limits. For an unavailable preset, an approved Opus model can cover a Sonnet assignment. Set an approved override in the project's Codex role file or a separately named project-local Claude agent. Check the effective model and effort and report substitutions. [Claude model restrictions](https://code.claude.com/docs/en/model-config#restrict-model-selection) · [Claude effort limits](https://code.claude.com/docs/en/model-config#organization-effort-limits)

Obtain authorization before changing providers or incurring separate charges. Claude Fable 5.2 (`claude-fable-5-2`, Claude Code 2.1.321 or later) is available by informed opt-in. Non-interactive Fable runs can bill to usage credits without prompting. [Fable requirements](https://code.claude.com/docs/en/model-config#work-with-fable) · [Fable usage credits](https://code.claude.com/docs/en/model-config#fable-and-usage-credits)

The test writer and fixer use the project's model policy and separate contexts. Use the [review profiles and runner procedure](skills/independent-implementation/references/review.md) for required independent design, implementation, and integration reviews.

To evaluate an effort change during authorized work, compare comparable assignments within the same role and model. Record observed settings, first-pass correctness, missed defects, rework, user interventions and elapsed time. Compare medium and high on bounded implementation before changing defaults. Evaluate output verbosity separately. Keep required reviewer profiles until the project approves a change supported by those results.

## Evaluate the plugin

When revising baseline or final review sequencing, replay the [coordination cases](.agents/evals/coordination.md).

Run `python3 -B -m unittest discover -s tests -v` from this checkout with Python 3.11 or later.
The offline tests check both suites and the review receipt validator without calling a model.

Start with the [evaluation guide](evals/README.md) to choose between the 30 prompt cases
and the 30 engineering cases. For the Claude Code hooks, see the [hook evaluations](evals/claude-hooks.md). The [coverage matrix](evals/coverage.md) explains which
decisions require human judgment.

Live trials require separate authorization. Before tuning a procedure, run each selected case
three times. At least two trials must pass. An inconclusive result earns no pass.

## License

This package is distributed under the [Apache License 2.0](LICENSE).
