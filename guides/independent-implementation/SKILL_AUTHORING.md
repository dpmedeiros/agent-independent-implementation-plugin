# Skill and plugin authoring

For any agent instruction edit, apply [Progressive disclosure](#progressive-disclosure), [Directives](#directives), [One authoritative home per rule](#one-authoritative-home-per-rule), [Evaluate guidance changes](#evaluate-guidance-changes) and [Review instruction changes](#review-instruction-changes). For a plugin or bundled file, also check [versions](#plugin-versions) and [dependencies](#plugin-dependencies).

When creating or editing a skill, use the available Skill Creator or equivalent unless the user specifies otherwise. These checks still apply when the host has no creator.

## Progressive disclosure

Keep the purpose, common steps and constraints needed on every invocation in `SKILL.md`. Put substantial detail for a particular mode, provider, format or unusual case in a focused reference, with a precise pointer that says when to read it. Read only the references needed for the current task.

A skill description or a pointer to another document decides whether an agent loads the material. Say what the material is, then name each situation that should load it once, with the most distinguishing words first. Leave procedure to the body, because descriptions load on every turn. When an agent misses needed material, fix the pointer wording before copying the material inline.

Split by a real task branch: one provider's deployment instructions or one document format's editing procedure can be loaded independently. Keep a short, self-contained skill in one file when an extra routing layer would add no useful choice.

When moving rules, follow [one authoritative home per rule](#one-authoritative-home-per-rule). Inspect consumers that copy, load or fingerprint the instructions, and update them with the moved files so isolated workflows retain the same rules and protections.

## One authoritative home per rule

Identify the decision behind the example. State the rule at the broadest scope the evidence supports. Check a different situation where it should apply and a nearby one where it should stop. Keep exact values when the contract requires them. Put incident details in the eval.

On every edit, search the repository and its consumers for overlapping rules. Check prompts, hooks and checklists too. Consolidate repeated instructions at their owner. If a hook or other reminder can direct its reader to the rule before acting, replace the repeated rule with that pointer. Verify that each reader can reach the rule and its completion criteria, including in isolated sessions. Preserve triggers, actions and exceptions when a reader needs the rule supplied in context. Keep rare details in the reference that needs them.

## Directives

State the required action directly. Keep conditions and necessary guardrails beside it. Omit commentary that merely announces the directive as the standard or repeats a rejected alternative.

Name the annotation, pattern or command to use. Explain framework mechanics only when the agent needs them to act correctly; explain a directive's reason when it is not obvious.

End each workflow step on a condition the agent can check. When completeness matters, cover every required item, such as "every public flag appears in the release notes" in place of "check the release notes".

Cut a standalone line that only restates what the agent already does by default or what one quick lookup supplies, such as a config file or `--help`. Keep unwritten conventions, reasons and gotchas a lookup won't reveal. Settle a disputed default by observed behavior in an eval. Keep every guardrail, trigger, exception and authorization limit, even when it looks obvious.

## Automate deterministic steps

When authoring a plugin workflow, automate every step whose inputs, rules and results can be specified. Reuse an existing trusted command, script or host operation when it covers the step. Otherwise, bundle a focused script and have the workflow call it. Verify the outcome from tool output or structured host records. Surface ambiguous or missing evidence to the responsible role. Keep judgment and authorization with their existing owners.

<a id="evaluate-description-changes"></a>

<a id="evaluate-skill-changes"></a>

## Evaluate guidance changes

For every guidance edit, run the affected behavioral evals against the proposed revision. Include changes to references, scripts and how readers reach a rule. Include the eval in the change plan. Add or update cases alongside any changed behavior or missing coverage. For a behavior-preserving edit, state in the plan which contract stays fixed and why that keeps the existing expected results valid.

Use realistic inputs and grade observable decisions, actions or results. Cover the motivating failure and a nearby valid case. For a shared rule, include a different application. Fix inputs and grading criteria before comparing old and new guidance in fresh sessions with equivalent settings and tools. For skill descriptions, include a held-out prompt that shares no wording with the change. Claim a gain only if held-out performance holds steady or improves.

Follow the suite’s authorization and limits. Record revisions, cases and outcomes. Resolve regressions and rerun affected cases. If a required run is unavailable, report the gap and leave verification pending. Distinguish offline fixture checks from observed agent behavior.

## Review instruction changes

An agent instruction file is any file whose text agents load as instructions. Examples include skills and their references, agent definitions, commands and prompts, hook-injected text, `AGENTS.md`, `CLAUDE.md`, and the guides they link to as rules. Its text is the behavior, so don't skip review on a change to one as a documentation-only change.

Before handoff, get an independent implementation review in a fresh read-only session. Follow the [independent review procedure](../../skills/independent-implementation/references/review.md) when the plugin is installed. When the plugin is absent, send a fresh reviewer without write tools a packet with both of the following parts.

- **Trusted instructions.** Identify the trusted revision of this guide and of each applicable project or harness standard. Copy the applicable [authoring review criteria](#authoring-review-criteria) and the text of the rules they cite from those revisions. Include applicable project and harness review rules with their paths and revisions so the reviewer can apply them with skill discovery off.
- **Candidate evidence.** Give the reviewer the requirements, exact candidate and diff. Include the proposed instruction text, affected reading paths and check results tied to the candidate.

Ask for findings and a verdict of **pass**, **changes required**, or **incomplete**. If you can't start such a session, report the change as unreviewed and ask the user to run the review before merging. [Resolve the findings and re-review](../../skills/independent-implementation/references/review.md#resolve-findings-and-re-review) before handoff. When the plugin is absent, copy that section and the blocking findings rule into the packet.

### Authoring review criteria

Apply these criteria to design, implementation and integration reviews when the change affects agent-facing guidance or the behavior of a skill or plugin.

At design review, apply each criterion to the proposed workflow and its verification plan. At final implementation or integration review, apply each criterion to the shipped workflow. Compare the maintained eval case inventory with the changed or previously uncovered behavior even when there is no reviewed design. Verify that every required case ran against the exact candidate and that the recorded outcomes meet the suite's thresholds.

- **Behavioral evaluation.** Check that coverage includes affected cases and adds or updates cases for changed or uncovered behavior. Check what the cases observe, how they are run and graded, and whether the suite's authorization and run limits are met. Require evidence of observed agent behavior for behavioral results. In the final verdict, state what the behavioral evidence and each relevant offline fixture or structural check establish. Identify any behavioral requirement that remains unverified despite passing offline or structural checks. [Evaluate guidance changes](#evaluate-guidance-changes)
- **Deterministic execution.** Identify affected steps whose inputs, rules and results can be specified. Check that the workflow reuses a trusted operation when one covers the step and calls a focused bundled script for remaining deterministic steps. Check that the workflow inspects the results and keeps judgment and authorization with their responsible roles. [Automate deterministic steps](#automate-deterministic-steps)
- **Instruction placement.** Check that the main skill keeps what readers need every time and directs them to focused references when needed. Search instructions, prompts and hooks for a second copy of the same rule. Verify that every consumer can reach the authoritative rule and its completion criteria, including in isolated sessions. [Progressive disclosure](#progressive-disclosure) · [One authoritative home per rule](#one-authoritative-home-per-rule)
- **Workflow simplification.** Trace the whole affected workflow from its entry points through the branches, checks and handoffs it uses. Look for steps or repeated reads that can be removed or combined. Verify that changes preserve requirements, access to the governing instructions, hook behavior, and eval coverage and thresholds.
- **Plugin packaging.** Check applicable package versions, included files and hook registration. Verify dependency declarations or fallback behavior. Check affected installation and loading paths on the supported hosts under the project's release requirements. [Plugin versions](#plugin-versions) · [Plugin dependencies](#plugin-dependencies)

Apply the [blocking findings](../../skills/independent-implementation/references/review.md#blocking-findings) rule to sort findings from notes and choose the verdict. An unmet authoring review criterion is an unmet requirement, so it blocks. Leave the gate pending on **changes required** or **incomplete** until the findings are resolved.

## Plugin versions

Bump the plugin version in the same change as any edit to the package, including edits to bundled skills, guides, hooks, configuration and assets. Before choosing the version, fetch the remote default branch and read the current version from its manifests, not from the local branch. Check the current release and use a version that has not already identified a different build. Keep the version consistent across the manifests for all supported hosts and any marketplace entries that declare it. Verify the version before committing and pushing.

Use the project's package verifier to compare the declared versions with the intended version. If it has no such check, compare the version fields with a JSON tool. For example, with `jq` and both portable and Claude Code manifests, set `version` to the intended release version and run this from the package root.

```sh
jq -e -s --arg expected "$version" 'length == 2 and all(.[]; .version == $expected)' plugin.json .claude-plugin/plugin.json
```

## Plugin dependencies

When a plugin's skill, hook or instruction requires a skill, agent or tool from another plugin, decide before release how it behaves when that plugin is missing. Either detect the missing plugin and fall back to behavior that still works, or declare the dependency where the plugin's installers will see it, such as its README and install instructions. Never block, require or instruct the use of something the installation may not have. Ask the user to choose when the right behavior isn't clear, and test the missing-plugin case with the plugin's own tests.
