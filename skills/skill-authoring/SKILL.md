---
name: skill-authoring
description: Apply local review and release checks before editing agent instructions, skills, prompts, hooks or plugin files. Use alongside the host's authoring tools, including for Markdown-only changes.
---

# Skill authoring

Use the host's authoring tools for creation and packaging. Apply the matching checks below even when another skill performs the edit.

- For any agent instruction edit, follow [One authoritative home per rule](../../guides/independent-implementation/SKILL_AUTHORING.md#one-authoritative-home-per-rule), [Evaluate guidance changes](../../guides/independent-implementation/SKILL_AUTHORING.md#evaluate-guidance-changes) and [Review instruction changes](../../guides/independent-implementation/SKILL_AUTHORING.md#review-instruction-changes). Include repository instructions and hook text.
- When creating or revising a workflow, [identify steps that can execute deterministically](../../guides/independent-implementation/SKILL_AUTHORING.md#prefer-deterministic-execution).
- Before creating or editing a skill, read the [authoring guide](../../guides/independent-implementation/SKILL_AUTHORING.md) in full.
- Before changing a plugin or any bundled file, read [Plugin versions](../../guides/independent-implementation/SKILL_AUTHORING.md#plugin-versions) and [Plugin dependencies](../../guides/independent-implementation/SKILL_AUTHORING.md#plugin-dependencies). Follow the plugin's release instructions.
