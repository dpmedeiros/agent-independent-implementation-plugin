# Engineering handoffs

## Prepare a handoff

Carry the original authorization in the first assignment and subsequent handoffs: scope, allowed actions, evidence types, destination and any expiry. Reuse it for revisions inside those terms. A change of scope, destination, evidence or billing needs fresh authority for the affected action. Honor managed denials and continue other authorized work. Keep implementation, acceptance and publication decisions separate. Name the specific action and the rule or tool requiring approval.

Keep the inputs to a baseline check unchanged until the runner records its result. Use a separate checkout for concurrent edits or wait for the check to finish.

Give each agent the applicable requirements, relevant source material, agreed interfaces, verification commands, permitted edits, and the evidence it needs to return. Specify the files or excerpts to read and which files it must leave untouched. Pass the facts you already gathered instead of asking the agent to orient itself. Set a tool-call budget and a size limit for the returned report, and tell the agent to stop and report what remains unresolved when it reaches either one. When the change alters an existing interface, such as a function signature, have the development test writer search the whole test suite for its callers and update assigned development tests or report each one. Refer affected protected acceptance tests to their author. Gather shared paths, commands and conventions once. Agents who edit code read the required project and language guides themselves. For an independent review, [prepare the review input](review.md#prepare-the-review) and leave the verdict to the reviewer.

When there is a reviewed design, include its exact revision or snapshot digest, the approved scope and the owner responsible for design or scope changes. Identify the retained components and dependencies in the affected flows as part of the design handoff.

When several agents in one role divide a deliverable, assign each required item to exactly one of them and one target file before dispatch. Items include requirements, rule IDs and sections. Record this item-to-owner list and include it in each handoff. When a deliverable includes a file loaded on every invocation, give its author a size target. Check each returned result against the list and any size target.

For each development test writer and independent acceptance author, include [test design](test-design.md) and the applicable project testing rules in the assignment. Each author derives cases independently.

Resolve each role procedure from the project’s selected plugin revision, or from the installed release when the project has no pin. Give the worker that revision and the exact reference or excerpt. A missing local copy or stale session catalog does not authorize substituting a different revision.

Record the assigned role, permitted writes and actual context mode. Start the development test writer or investigator with a bounded fresh handoff when inherited solution proposals could bias the result. Use the [acceptance author assignment](acceptance-testing.md#assign-the-author) for independently established acceptance coverage. Include governing requirements, authorizations and any verified failure they need. Record a runtime-confirmed model and effort when required. An assignment label alone establishes neither settings nor isolation.

Use the project's model requirements. When it leaves the choice open, match the model to the work. A smaller model can follow a precise specification or handle mechanical edits. Use a stronger model for design decisions, ambiguous requirements and review. In Claude Code, the development test writer and the independent acceptance author have no packaged role, so the coordinator starts each with `model: "sonnet"` on the Agent call unless the user or project names a model for them; a model named for test writers applies to both.

Use an agent type limited to the tools its role needs. For a research or review question, use a read-only type. Run routine Git moves, verification commands and publication commands as coordinator. Assign version bumps and regenerated files to the implementer or fixer (the test writer for a test file) under the [coordinator boundary](../SKILL.md#coordinator-boundary). Assign each conflicted file under [Keep the coding roles independent](implement-behavior.md#keep-the-coding-roles-independent). If the coordinator needs a fresh context, save the plan, branch and results before assigning the next phase.

## Resume or start fresh

Every turn of an agent resends its whole context, and an expired prompt cache makes the first resend cost full price. A Claude Code subagent's cache lasts about five minutes idle. Use the same five minutes when the host's figure is unknown, as on Codex.

For more work for any agent whose role fits it, other than a reviewer:

- Resume the agent for a short correction or question about its recent work while its cache is warm.
- Start fresh for a new unit of work or a different repository, whether the agent is warm or idle and even with context capacity left.
- Within the same unit, start fresh when it has been idle past the cache lifetime, unless its context is small or would be costly to rebuild. Then resume.
- For a replacement, follow [Keep the coding roles independent](implement-behavior.md#keep-the-coding-roles-independent).

Never resume a reviewer for a new verdict, including a re-review after fixes. Follow [independent review](review.md) for the rule. A clarifying question about the reviewer's own finding may resume it while warm.

## Select the configured role

Before assigning a `designer`, `implementer` or `defect-investigator`, **run `get-agent-args`**. It reads the current settings and prints the arguments for the agent call as JSON. It leaves files untouched and starts no agent.

Run the installed [script](../../setup-engineering-roles/scripts/setup_roles.py) from the session’s working directory to include nested settings. Use its absolute path for `$script`. These examples look up the implementer.

| Client | Look up the role | Pass unchanged | Verify after launch |
| --- | --- | --- | --- |
| Codex | `python3 -B "$script" get-agent-args --client codex --role implementer` | `spawn_agent.agent_type` | Check the role and model in `SubagentStart` when available. |
| Claude Code | `python3 -B "$script" get-agent-args --client claude --role implementer` | `Agent.subagent_type` and `Agent.model` when present | Check the running model and effort in `/tasks`. |

Codex reads the model from the named role definition. In Claude Code, omitting a returned `model` can cause the agent to use the packaged default. The plugin’s hooks don’t enforce the lookup or check the arguments.

**Distinguish the expected model from the running model.** When explaining a role choice, include how to verify it after launch. A saved preference or tool argument establishes only the expected model. If the host doesn’t report the running model, record that gap.

Check that the returned name is available in the session. If Codex trust or project discovery is managed externally, verify which settings loaded. Leave trust decisions to the user. If the lookup fails, the role is missing or the host cannot enforce required file restrictions, hold the assignment and explain why. Otherwise pass the returned fields with the authorized assignment.

If the lookup succeeds, skip setup even after a plugin upgrade. Rerun setup only if `get-agent-args` reports `Stale Codex role definition`. In that case, [refresh the reported scope](../../setup-engineering-roles/SKILL.md#refresh-a-stale-codex-role) and wait for a successful lookup in a fresh session before assigning the role.

For a first installation, follow [Codex setup](../../setup-engineering-roles/SKILL.md#set-up-codex). Claude Code loads roles directly from the plugin. Change a saved model only when requested.

If a configured assignment needs a substitute, identify the assignment, the expected role and model, and the proposed agent and model. Resolve unknown identities or models first. Wait for the user’s approval before launching a substitute or handing the assignment to an existing worker, even if the substitute uses the same model. Apply the same rule when resuming or delegating again. Continue unrelated authorized work while waiting.
