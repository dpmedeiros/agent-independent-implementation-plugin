# Independent Implementation

Give a code fix and its tests to separate agents. The test writer shows which check fails before the implementer edits production code. You can reuse an existing test if it already catches the failure. An independent reviewer checks the resulting change and its evidence.

## Install

Install from the [Agent Plugin Marketplace](https://github.com/dpmedeiros/agent-plugin-marketplace). If you installed an older copy from this repository’s marketplace, remove it first.

### Codex

```sh
codex plugin marketplace add dpmedeiros/agent-plugin-marketplace --ref main
codex plugin add independent-implementation@agent-plugin-marketplace
```

Review and trust the plugin’s hooks in `/hooks` or Settings > Hooks. For [Conocidex](https://github.com/dpmedeiros/codex/tree/conocidex), run the same commands with `conocidex`.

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

## Use the engineering roles

- **Defect investigator** reproduces a failure and reports what it observed.
- **Designer** prepares a proposal for you to review.
- **Implementer** makes the assigned production change.

| Client      | Make a role available                                                                                                                                                                            |
|-------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Stock Codex | Use the [setup skill](skills/setup-engineering-roles/SKILL.md) and choose personal or project setup. Open a fresh session. For example, select `independent-implementation-defect-investigator`. |
| Conocidex   | Enable the plugin and open a fresh session. A build with plugin role discovery offers `independent-implementation:defect-investigator`. Older builds use the stock Codex setup.                  |
| Claude Code | Install the plugin and open a fresh session. Select `independent-implementation:defect-investigator`. Use `/tasks` to see the worker’s model and effort.                                         |

> Ask the plugin’s defect investigator to reproduce this test failure. Give me the command and observed failure before anyone edits production code.

Use the [setup skill](skills/setup-engineering-roles/SKILL.md) to set a role’s model. A project choice overrides your personal default. Reset the project choice to inherit the personal setting again. The workflow asks before it substitutes another agent. Host-enforced file assignments in Conocidex are still under development.

If you’re unsure which client is running, use the [host identity check](skills/setup-engineering-roles/SKILL.md#identify-the-running-client).

## Optional Conocidex hooks

Use a dedicated profile if you want approval prompts for commits that add a script without a test. The same profile can check that the host delivered the required coding guides before a patch. [Profile setup and hook limits](docs/hooks.md#optional-conocidex-profile)

## More tools

- [Code Review](skills/code-review/SKILL.md) checks a candidate against its requirements. [Review Sources](skills/review-sources/SKILL.md) governs which sources to inspect.
- [Skill Authoring](skills/skill-authoring/SKILL.md) covers changes to skills, prompts, and hooks.
- [Inspect Java Dependencies](skills/inspect-java-dependencies/SKILL.md) locates the source for the exact dependency version. The Bash hook directs direct `javap` calls to the source archive procedure.
- [Implementation Post-mortem](skills/implementation-post-mortem/SKILL.md) diagnoses what went wrong, identifies who owns the fix and recommends where to make it. The session diagnoses itself by default, and you can ask for a separate agent instead. If a long session has been idle long enough for its prompt cache to expire (about an hour), start a fresh session on the same machine and give the skill the old session’s ID. Reopening the old session reloads its whole context first.

## Improvement loop (opt-in, Claude Code)

The improvement loop reviews your Claude Code sessions and prepares fixes for the git repos you choose: plugin repos, repos of skills or ordinary repos. It's off until you install it, and it works with Claude Code only, on macOS, Linux and Windows through WSL2. Reviews use your Claude tokens.

Reviews start in one of two ways:

- **Automatically, on a timer.** On Linux, and on WSL2 with systemd, `improve timer on` installs a timer. Every 15 minutes it reviews sessions you have left for two hours whose repos got commits, at most 2 each time and 10 a day. The timer is off until you turn it on, so after an upgrade from a version before 0.5.0, automatic reviews stop until you do.
- **By hand, in your terminal.** `improve review` reviews your recent sessions now, `improve review <session>` reviews one, and `improve review --dry-run` lists which sessions a review would cover and why, without reviewing anything. On macOS this is the only way.

Ending a session starts no review. Either way, you read each prepared fix and run `improve ship` yourself, and nothing is pushed before that. A fix comes once a second session shows the problem.

Add any git repo with `improve repos add <path>`, and list or remove repos with `improve repos` and `improve repos remove <path>`. A marketplace is optional. To set it up, ask Claude Code to set up the improvement loop. The [improvement loop guide](docs/improvement-loop.md) covers installing, every `improve` command, what the loop may read and write, and uninstalling.

## Evaluate the plugin

Run the offline suite with Python 3.11 or later. The cases that run a real `bwrap` skip where unprivileged user namespaces are unavailable, for example under the AppArmor restriction on some CI runners. The Ubuntu CI leg installs `bubblewrap` and `socat`.

```sh
python3 -B -m unittest discover -s tests -v
```

See the [evaluation guide](evals/README.md) for test coverage and authorized model trials.

## License

[Apache License 2.0](LICENSE)
