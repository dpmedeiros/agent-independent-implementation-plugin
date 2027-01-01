# Skill and plugin authoring

Apply this guide to text agents follow, including repository instructions, role definitions, prompts, references and hook messages. For skills, use the available Skill Creator or equivalent unless the user directs otherwise. Before changing any bundled file, apply [plugin packaging](references/packaging.md).

## Progressive disclosure

Keep the purpose, common steps and constraints every reader needs in the entry point. Move substantial conditional detail to a reference and say when to read it. Keep short procedures together when a split offers no useful choice.

## One authoritative home per rule

State the decision at the broadest scope the evidence supports. Keep exact values where required. Put incident details in an eval. State the trigger and action directly. Preserve confidentiality and other applicable limits in every branch and output. Use the governing rules to specify exceptions and who, if anyone, may grant them. If a conflict remains unresolved, withhold the affected action. Never assume the requester can waive a rule. Explain nonobvious risks.

Search prompts, hooks, checklists and downstream consumers for copies. Verify which readers, including isolated ones, can reach the source rule and its completion criteria before acting. Access on request counts. For those readers, replace copies with instructions to read the exact source section. Supply the complete applicable rule and completion criteria only where the source is inaccessible. Update loaders, copies, fingerprints and enforcement together.

## Automate deterministic steps

Automate repeatable checks and actions where errors, repetition or consequences justify the maintenance cost. Reuse reliable commands, scripts and host operations. When they leave a material gap and the inputs, rules and results are specifiable, bundle and test a focused script. Inspect actual output or trusted records. Send ambiguity to the responsible role. Preserve human judgment and authorization.

<a id="evaluate-description-changes"></a>

<a id="evaluate-skill-changes"></a>

## Evaluate guidance changes

Behavioral evals are required when a change alters a decision, action or output the agent is expected to make. A mechanical edit that alters none (for example a corrected path, a command prefix, a renamed file or a typo) needs no eval; say in the handoff why it is mechanical. Where evals are required, plan and run the affected ones on the proposed revision, including for changes to scripts and reading paths. Add cases for changed or uncovered behavior. For preserved behavior, explain which expectations still apply and why. Use realistic inputs and grade observable decisions, actions or outcomes. Cover the failure, a nearby valid case and a different application of shared rules.

Fix inputs and grading criteria before comparing revisions in fresh sessions with equivalent settings and tools. For description changes include a held-out prompt with independent wording. Claim improvement only if held-out performance holds or improves. Respect authorization and run limits. Record revisions, cases and outcomes. Resolve regressions and rerun affected cases. Report unavailable runs and leave verification pending.

## Review instruction changes

Before handoff obtain independent implementation review under the [review procedure](../../skills/independent-implementation/references/review.md). Without the installed plugin, start a fresh read-only reviewer without inherited history that meets the [Code Review conditions](../../skills/code-review/SKILL.md). Supply the complete trusted text, paths and revisions of this guide, applicable references, project and harness standards, [blocking findings](../../skills/independent-implementation/references/review.md#blocking-findings), [resolution and re-review](../../skills/independent-implementation/references/review.md#resolve-findings-and-re-review), [design approval](../../skills/independent-implementation/references/review.md#compare-the-candidate-with-the-reviewed-design) and [design reopening](../../skills/independent-implementation/references/implement-behavior.md#implement-one-behavior) (step 4). Include [Review Sources](../../skills/review-sources/SKILL.md) in full when the reviewer selects sources. Separately supply requirements, exact candidate, diff, proposed instructions, reading paths and results. Request findings and a verdict. Resolve and re-review under those rules. Before designing a change to guidance, and before sending back several blocking findings or a repeated kind of finding from a review, follow the reduction step in [Coordinate assignments](../../skills/independent-implementation/SKILL.md#coordinate-assignments). Without a reviewer report the gap and ask the user to arrange review before merging.

### Authoring review criteria

At design review check the proposed workflow and verification plan. At final implementation and integration review check the shipped workflow even without a reviewed design, and check any claim an edit is mechanical. Unmet criteria block approval.

- Where [evals are required](#evaluate-guidance-changes), reconcile changed and uncovered behavior with the maintained case inventory. Verify authorization, run limits, grading and threshold results for every required case on the exact candidate. State separately what observed behavior and offline checks establish and what remains unverified.
- Trace entry points through handoffs, including isolated readers. Verify rule access, automation, result checks, authorization and opportunities to remove redundant work while preserving controls and coverage.
- For plugins verify packaging, dependencies, hook registration, installation and loading on supported hosts under project release rules.
