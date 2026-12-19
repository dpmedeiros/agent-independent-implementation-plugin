# Skill and plugin authoring

Apply the skill sections when creating or editing an agent skill. Apply [Review instruction changes](#review-instruction-changes) and [One authoritative home per rule](#one-authoritative-home-per-rule) to any agent instruction file. Apply [Plugin versions](#plugin-versions) and [Plugin dependencies](#plugin-dependencies) when changing a plugin or any of its bundled files.

When creating or editing a skill, use the available Skill Creator or equivalent unless the user specifies otherwise. These checks still apply when the host has no creator.

## Progressive disclosure

Keep the purpose, common steps and constraints needed on every invocation in `SKILL.md`. Put substantial detail for a particular mode, provider, format or unusual case in a focused reference, with a precise pointer that says when to read it. Read only the references needed for the current task.

Split by a real task branch: one provider's deployment instructions or one document format's editing procedure can be loaded independently. Keep a short, self-contained skill in one file when an extra routing layer would add no useful choice.

When moving rules, follow [one authoritative home per rule](#one-authoritative-home-per-rule). Inspect consumers that copy, load or fingerprint the instructions, and update them with the moved files so isolated workflows retain the same rules and protections.

## One authoritative home per rule

State each rule fully in its owning file or section. At consuming steps, use a precise pointer that names when to read it. Preserve trigger conditions, required actions, exceptions and completion criteria when moving a rule.

When you change what a rule requires, search the repository, and any plugin or guide that loads it, for its other statements before verifying. Update each one, or replace it with a pointer to the owner, in the same change.

A checklist that paraphrases an existing rule creates another copy. In final verification, name the files or sections to reread. Use checkboxes for requirements stated nowhere else, such as build commands. Compare checklists across the skill's files and replace repeated rules with pointers to their owner.

For a near-identical test variant, give a prose instruction instead of repeating its code block, such as: "Generate a third test: copy X, change Y and assert Z."

## Directives

State the required action directly. Keep conditions and necessary guardrails beside it. Omit commentary that merely announces the directive as the standard or repeats a rejected alternative.

Name the annotation, pattern or command to use. Explain framework mechanics only when the agent needs them to act correctly; explain a directive's reason when it is not obvious.

## Evaluate description changes

When comparing skill descriptions, run at least one held-out case whose prompt shares no wording with the change, alongside the cases the change targets. Trust a gain only when the held-out case improves or holds steady.

## Review instruction changes

An agent instruction file is any file whose text agents load as instructions. Examples include skills and their references, agent definitions, commands and prompts, hook-injected text, `AGENTS.md`, `CLAUDE.md`, and the guides they link to as rules. Its text is the behavior, so don't skip review on a change to one as a documentation-only change.

Before handing the change off, get an independent implementation review in a fresh read-only session. When the independent-implementation plugin is installed, follow its review procedure. Otherwise, give a fresh reviewer without write tools the requirements, the diff and the check results, and ask for findings and a pass or changes-required verdict. If you can't start such a session, report the change as unreviewed and ask the user to run the review before merging. Resolve blocking and major findings and get the review again before handoff.

## Plugin versions

Bump the plugin version in the same change as any edit to the package, including edits to bundled skills, guides, hooks, configuration and assets. Before choosing the version, fetch the remote default branch and read the current version from its manifests, not from the local branch. Check the current release and use a version that has not already identified a different build. Keep the version consistent across the manifests for all supported hosts and any marketplace entries that declare it. Verify the version before committing and pushing.

## Plugin dependencies

When a plugin's skill, hook or instruction requires a skill, agent or tool from another plugin, decide before release how it behaves when that plugin is missing. Either detect the missing plugin and fall back to behavior that still works, or declare the dependency where the plugin's installers will see it, such as its README and install instructions. Never block, require or instruct the use of something the installation may not have. Ask the user to choose when the right behavior isn't clear, and test the missing-plugin case with the plugin's own tests.
