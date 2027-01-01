# Independent Implementation

Give a code fix and its tests to separate agents. The test writer shows which check fails before the implementer edits production code. You can reuse an existing test if it already catches the failure. An independent reviewer checks the resulting change and its evidence.

## Install

Install from the [Agent Plugin Marketplace](https://github.com/dpmedeiros/agent-plugin-marketplace). If you installed an older copy from this repository’s marketplace, remove it first.

### Codex

```sh
codex plugin marketplace add dpmedeiros/agent-plugin-marketplace --ref main
codex plugin add independent-implementation@agent-plugin-marketplace
```

The plugin adds no Codex hook. On Claude Code it adds one [reminder for typed review commands](docs/hooks.md).

### Claude Code

```sh
claude plugin marketplace add dpmedeiros/agent-plugin-marketplace
claude plugin install independent-implementation@agent-plugin-marketplace
```

Open a fresh project session. Run `/independent-implementation:independent-implementation` with your request.

Some Claude Code sessions carry a host rule to start agents only when you ask, so a small fix may stop to ask before it starts the role agents. To avoid that, add this line to your own `CLAUDE.md` or `AGENTS.md`: "When I ask for a code change, use subagents: start the independent-implementation role agents its procedures call for, without asking me first." Role agents add cost, because each one runs its own session.

## Use the skill

Before a coding task, select Independent Implementation in the skills picker or name it in your request. The skill follows your project’s approval and review rules. [Engineering workflows](https://github.com/dpmedeiros/agent-plugin-marketplace/blob/main/docs/engineering-workflows.md)

> Use Independent Implementation to fix the duplicate export. Have a separate test writer check whether our retry test catches it. Show me the failing check before you change production code.

Writers and reviewers on both hosts start with [Code Style](guides/independent-implementation/CODE_STYLE.md). It points to the references needed for the change. See [how the guidance is compared](evals/prompts/guidance-comparison.md).

### How many review rounds can a change take?

A change gets at most two reviews of each type, not counting a one-off review you ask for yourself, which you can do at any time. The first covers the whole candidate. A second happens only when a finding is rejected or split off, a correction adds or reworks a mechanism, a blocker or its fix touches security, data loss or corruption, publishing, credentials, permissions (including who may approve or waive), settings, code that runs in a hook, or input from outside, or a gap in coverage or required evidence remains. It covers the corrections, their effects and those gaps, including work added since the first. Otherwise a fix shown by a test or a direct check closes the finding, or the approver waives it.

| Review type | What the reviewer checks |
| --- | --- |
| [Antagonistic design](skills/independent-implementation/references/review-design.md) | Can a realistic sequence of events break a design assumption? Would the planned tests catch it? |
| [Implementation](skills/independent-implementation/references/review-implementation.md) | Does one change meet its requirements, and do its tests cover the affected behavior? |
| [Integration](skills/independent-implementation/references/review-integration.md) | Do separately developed changes work together, and do the tests cover their interactions? |
| [Security](skills/independent-implementation/references/review-security.md) | Can authorized users still act while unauthorized requests cause no protected action or disclosure? |

A separate security review applies when you request it, your project requires it or a change materially affects protections, trust boundaries or exposure to untrusted input. An ordinary review can’t clear that requirement.

**When no review is left, or the second still returns blockers, the coordinator stops** and brings them to you for a decision. To set a different maximum, use a [review policy file](#set-a-review-policy) or say so in your personal or project instructions. See [the review limit](skills/independent-implementation/references/review.md#limit-review-rounds).

### Set a review policy

A `.agents/independent-implementation.json` file, committed to a project or kept in your home folder, sets whether reviewers may read the web themselves and the maximum reviews of each type.

```json
{
  "review": {"network": "web", "max_reviews": {"security": 3}}
}
```

The project file counts once it is on the branch a change merges into. `"web"` has no effect where the packaged reviewer exists, as in Claude Code, because that reviewer has no network tool. Some reviews stay strict whatever the file says. See [review policy files](docs/review-policy.md).

## Use the engineering roles

- **Defect investigator** reproduces a failure and reports what it observed.
- **Designer** prepares a proposal for you to review.
- **Implementer** makes the assigned production change.

**Codex** looks for named agents in its own configuration. After installing the plugin, ask the [setup skill](skills/setup-engineering-roles/SKILL.md) to make the three roles available. Choose this project (`.codex/agents/`) or all your projects (`~/.codex/agents/`).

> Set up the engineering roles in Codex for this project. Keep the default models.

Open a fresh Codex session and look for `independent-implementation-defect-investigator`. Rerun setup only if `get-agent-args` reports a [stale role definition](skills/setup-engineering-roles/SKILL.md#refresh-a-stale-codex-role). [Where setup writes files](skills/setup-engineering-roles/references/role-files.md)

**Claude Code** loads the roles directly from the enabled plugin’s `agents/` folder. Open a fresh session and look for `independent-implementation:defect-investigator`. No setup is needed.

**Try it in either client**

> Ask the plugin’s defect investigator to reproduce this test failure. Give me the command and observed failure before anyone edits production code.

You can also [choose a model for a role](skills/setup-engineering-roles/SKILL.md#check-or-change-a-model) in either client. A project choice takes priority over your personal default. The workflow asks before substituting another agent.

## More tools

- [Code Review](skills/code-review/SKILL.md) uses a fresh read-only reviewer by default, including when another skill requests a review. If the host can't provide one, the report says so. You can require an [independent review](skills/independent-implementation/references/review.md), which checks the verdict against the exact revision. [Review Sources](skills/review-sources/SKILL.md) covers source selection.
- [Skill Authoring](skills/skill-authoring/SKILL.md) covers changes to skills, prompts, and hooks.
- [Inspect Java Dependencies](skills/inspect-java-dependencies/SKILL.md) locates the source for the exact dependency version.
- [Implementation Post-mortem](skills/implementation-post-mortem/SKILL.md) diagnoses what went wrong, identifies who owns the fix and recommends where to make it. The session diagnoses itself by default, and you can ask for a separate agent instead. If a long session has been idle long enough for its prompt cache to expire (about an hour), start a fresh session on the same machine and give the skill the old session’s ID. Reopening the old session reloads its whole context first.

## Evaluate the plugin

Run the offline suite with Python 3.11 or later.

```sh
python3 -B -m unittest discover -s tests -v
```

See the [evaluation guide](evals/README.md) for test coverage and authorized model trials.

## License

[Apache License 2.0](LICENSE)
