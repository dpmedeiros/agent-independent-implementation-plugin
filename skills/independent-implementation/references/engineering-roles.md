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

Use the project's model requirements. When it leaves the choice open, match the model to the work. A smaller model can follow a precise specification or handle mechanical edits. Use a stronger model for design decisions, ambiguous requirements and review.

Use an agent type limited to the tools its role needs. For a research or review question, use a read-only type. Run routine Git moves, verification commands and publication commands as coordinator. Assign version bumps and regenerated files to the implementer or fixer (the test writer for a test file) under the [coordinator boundary](../SKILL.md#coordinator-boundary). Assign each conflicted file under [Keep the coding roles independent](implement-behavior.md#keep-the-coding-roles-independent). If the coordinator needs a fresh context, save the plan, branch and results before assigning the next phase.

## Resume or start fresh

Every turn of an agent resends its whole context, and an expired prompt cache makes the first resend cost full price. A Claude Code subagent's cache lasts about five minutes idle. Use the same five minutes when the host's figure is unknown, as on Codex and Conocidex.

For more work for any agent whose role fits it, other than a reviewer:

- Resume the agent for a short correction or question about its recent work while its cache is warm.
- Start fresh for a new unit of work or a different repository, whether the agent is warm or idle and even with context capacity left.
- Within the same unit, start fresh when it has been idle past the cache lifetime, unless its context is small or would be costly to rebuild. Then resume.
- For a replacement, follow [Keep the coding roles independent](implement-behavior.md#keep-the-coding-roles-independent).

Never resume a reviewer for a new verdict, including a re-review after fixes. Follow [independent review](review.md) for the rule. A clarifying question about the reviewer's own finding may resume it while warm.

## Select the configured role

For a designer, implementer or defect investigator, resolve the plugin's role before each assignment. Run the installed [role setup command](../../setup-engineering-roles/scripts/setup_roles.py) with `dispatch --client CLIENT --role ROLE` from the project. Use the [setup skill](../../setup-engineering-roles/SKILL.md) to identify the client or configure an unavailable role. Pass the returned fields unchanged on the host's agent call along with the authorized assignment. Claude Code uses `Agent.subagent_type` and, when an override applies, `Agent.model`. Codex uses `spawn_agent.agent_type`. On stock Codex, open a fresh session after setup or any model change or reset. Check the returned name against the current session's available roles. Treat the expected model as unverified until the host reports the child's model.

For an assignment to edit files, check the running host’s tool catalog for `propose_assignment`. When available, call it with the resolved plugin `role` and the exact project files in `write_paths`. The host presents the role, effective model and files for one native confirmation. Use that confirmation directly. After approval, pass the returned `assignment_id` to `spawn_agent` with the resolved `agent_type` and the work request. Include that ID on each supported handoff to an existing worker. Depending on the host version, the handoff tool is `send_input`, `send_message`, or `followup_task`. A declined, failed or unanswered proposal leaves the work pending. Keep the assignment on hold if the dispatch tool cannot carry its ID. When the work is complete, use `end_assignment` with that ID and let the user confirm the release of its files.

If the host lacks `propose_assignment`, follow the role and substitution procedure below and report that the host provides no native assignment confirmation for this work. When the user requires host enforcement, hold the assignment until a capable host is available.

If a configured assignment needs a substitute, identify the assignment, the expected role and model, and the proposed agent and model. On a host that offers native substitution approval, use its confirmation for the proposed operation. Otherwise obtain the user’s approval in chat. Wait for approval before launching or handing the assignment to an existing worker. A role sharing the same model still counts as a substitute. If an identity or model is unknown, resolve it before requesting approval. Continue unrelated authorized work while the assignment waits. Observe the same rule when resuming an assignment or delegating it again.

For Codex, check the actual role and model in the host's SubagentStart event when available. Claude Code shows the running subagent's model and effort in `/tasks`. Record missing runtime evidence explicitly. A saved preference or requested tool argument establishes only the expected setting.
