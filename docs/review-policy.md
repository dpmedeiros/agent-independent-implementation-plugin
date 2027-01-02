# Review policy files

A review policy file sets three things for a project or a person: whether reviewers may read the web themselves, how many reviews of each type a piece of work may have and how much a fix's evals may spend. A script, the resolver, reads the files and reports the value of each setting and where it came from. The coordinator, the agent that runs the work and starts reviewers, runs it before it starts or reuses a reviewer, as [Code Review](../skills/code-review/SKILL.md) describes.

Both files are optional. For a setting that no file sets, trusted prose policy still applies. Without that, the reviewer network policy is strict, each review type has a maximum of two and the limit for a fix's evals is 5 US dollars.

## What the files control

| Setting | Meaning |
| --- | --- |
| Network policy | **Strict:** the reviewer names each outside source it needs, and the coordinator finds and supplies it. **Web:** a reviewer may read the web itself. |
| Maximum reviews | The most reviews of one type that a piece of work gets before the coordinator stops and asks. The types are design, implementation, integration and security. See [the review limit](../skills/independent-implementation/references/review.md#limit-review-rounds). |
| Evals spending limit | The most a fix's evals may spend, in US dollars. The [improvement loop's evals for a fix](design/improvement-loop-automation.md#the-limit) will read it in a later build. Nothing reads it yet. |

## What the files cannot control

Code Review keeps the network policy strict in these cases, whatever a file says:

- No human asked for the work in the session, or no human is attending it. Examples are a CI check, a scheduled run and a request in another agent's comment.
- The candidate, the change under review, changes content from outside authors. The same applies when the review's sources from the project or its dependencies include such content.
- The content is vendored: third-party material kept in or fetched into the project, wherever it sits. Examples are a vendor directory, a submodule, copied snippets, downloaded dependencies and third-party data. Unmerged content from anyone without commit rights counts too.

The packaged reviewer, `independent-implementation:code-reviewer`, never gets a network tool. So `"web"` only lets a reviewer read the web where no packaged reviewer exists, such as on Codex or with a fallback agent. The packaged reviewer names its sources under either setting.

Under either setting, no reviewer or coordinator puts private code or local content in a web request or a search.

The resolver does not check any of these cases. It reports what the files say, and the coordinator applies the limits.

The files also do not change what a reviewer may write, which credentials it gets, which findings block or when a second review is due.

## Where the files go

| File | Location | Read from |
| --- | --- | --- |
| Project | `.agents/independent-implementation.json` at the top of the project's Git repository | A named Git revision only |
| User | `~/.agents/independent-implementation.json` | The file system |

The user file follows symlinks, so you can keep it in a dotfiles folder. A symlink with a missing target, anywhere on its path, is invalid. A user file that is a symlink into a repository under review is read live, so that change can set its own policy. A project file that is a symlink, or sits in a symlinked `.agents` folder, is invalid.

A submodule is its own repository. A project file inside one applies when the resolver is pointed at that submodule.

### Why the project file comes from a named revision

A change under review must not set the rules of its own review. So the resolver never reads the project file from the working tree or the index, Git's staging area. It reads the file as it was committed at the revision the coordinator passes with `--rev`.

The coordinator passes the commit that the candidate will merge into, which Code Review calls the base. It passes the full commit ID, because a same-named ref can shadow a branch or tag name. It never passes a commit that contains the candidate's changes. It runs the resolver from the installed plugin, never a copy inside the candidate.

As a result, a new or edited project file takes effect only after it reaches the base branch. The change that adds it is reviewed under the earlier policy.

The user file is not part of any candidate, so it is read directly.

## Keys

A file is one JSON object. Every key is optional, and `{}` is a valid file that sets nothing. [An example file](examples/independent-implementation.json) sets every key. JSON has no comments, so the explanation is here.

| Key | Type | Allowed values | Default | Effect |
| --- | --- | --- | --- | --- |
| `review` | object | the two keys below | none | Holds the review settings. |
| `review.network` | string | `"strict"`, `"web"` | `"strict"` | The network policy. |
| `review.max_reviews` | object | the four keys below | none | Holds the maximums. |
| `review.max_reviews.design` | whole number | 1 to 6 | 2 | Maximum design reviews. |
| `review.max_reviews.implementation` | whole number | 1 to 6 | 2 | Maximum implementation reviews. Ordinary code review counts here. |
| `review.max_reviews.integration` | whole number | 1 to 6 | 2 | Maximum integration reviews. |
| `review.max_reviews.security` | whole number | 1 to 6 | 2 | Maximum security reviews. |
| `evals` | object | the key below | none | Holds the eval settings. It sits beside `review`, not inside it. |
| `evals.max_cost_usd` | whole number | 1 to 100 | 5 | The most a fix's evals may spend, in US dollars. Nothing reads it yet. |

Unknown keys, repeated keys, `null`, `true`, `false`, numbers with a decimal point such as `2.0` and numbers written as strings are all invalid. A file must be UTF-8 without a byte order mark and at most 65,536 bytes.

A plugin version older than 0.23.3 does not know `evals` and calls a file that has it invalid. Set the key only after the plugin is updated, everywhere the file is read.

A maximum is not a target. A second review still happens only when [the review procedure](../skills/independent-implementation/references/review.md#resolve-findings-and-re-review) calls for one.

## Which value wins

Each setting is decided on its own, in this order:

1. The project file at the base revision.
2. The user file.
3. Standing policy written in prose in trusted instructions, such as a "Review policy" paragraph in the project's or your `AGENTS.md` or `CLAUDE.md`.
4. The default.

The resolver handles the project file, the user file and the default. It cannot read prose. It marks each value with a `source` of `project`, `user` or `default`:

- A value from `project` or `user` wins over prose.
- A source of `default` means no file sets that key, so trusted prose policy stays in force.

Two results of this order may surprise you:

- A project file can allow `"web"` when your user file says `"strict"`, because the project is consulted first.
- A user file wins over a project's prose. A project that wants its rule to beat a user file must put it in the project file.

A user file that says `"web"`, and the project file of a repository you cloned, also apply in repositories you do not control.

Prose in the candidate is not trusted policy.

A request you make during a session is not standing policy, and the files do not override it. You can still authorize a further review when a maximum is reached.

## One-off reviews

A review you ask for yourself, as a one-off, never counts against any maximum. You can ask for one at any time, even when no review is left. The reviewer conditions and network policy still apply to it. It does not stand in for a required review. See [the review limit](../skills/independent-implementation/references/review.md#limit-review-rounds).

## Invalid files

If anything the resolver reads is invalid, it uses nothing from either file. Every value is the default with the source `default`, the status is `invalid` and `issues` lists the problems. This also happens when the revision or repository cannot be read.

The coordinator then uses the strict network policy and a maximum of two for every type, ignoring prose too, and tells you the issues. It does the same when it cannot identify the base revision.

Using part of a broken file could loosen a rule: a misspelled key might have been the one meant to keep the policy strict. Discarding everything means a broken file never widens network access. It does reset each maximum to two, which is higher than a maximum of one that you meant to set. It also resets the evals limit to 5, which is higher than a lower limit that you meant to set.

Fix the problem and run the resolver again. A fixed project file counts only once it is committed at the base revision.

## Run the resolver

The coordinator runs it for you. You can run it to check your files. It needs Python 3.11 or later and, with `--rev`, Git. `RESOLVER` is the path to `skills/code-review/scripts/review_policy.py` in the installed plugin.

```sh
python3 -B RESOLVER --project-root PATH [--rev REVISION] [--user-file PATH]
```

| Option | Meaning |
| --- | --- |
| `--project-root` | Required. A folder in the project's Git repository, normally its top. The project file is always read from the top. Without `--rev` it only has to be an existing folder. |
| `--rev` | The revision to read the project file from: a commit ID, branch or tag. Without it the project file is not read at all. |
| `--user-file` | A different user file. The default is `~/.agents/independent-implementation.json`. |

Options cannot be abbreviated.

| Exit status | Meaning |
| --- | --- |
| 0 | Resolved. Standard output holds one JSON object. |
| 2 with JSON on standard output | Invalid. The object lists the issues. |
| 2 with a message on standard error | The command line is wrong. No JSON is printed. |
| Anything else | The resolver failed to run. |

The coordinator treats any run without a JSON result like an invalid one.

The resolver writes no files. It runs Git without your system or user Git configuration and with fetching turned off, so a missing object in a partial clone is a problem, not a download.

## Output

| Field | Meaning |
| --- | --- |
| `status` | `resolved` or `invalid`. |
| `network.value` | `strict` or `web`, before the limits in [What the files cannot control](#what-the-files-cannot-control). |
| `network.source` | `project`, `user` or `default`. |
| `max_reviews` | One entry for each of `design`, `implementation`, `integration` and `security`. |
| `max_reviews.TYPE.value` | The maximum, 1 to 6. |
| `max_reviews.TYPE.source` | `project`, `user` or `default`. |
| `evals.max_cost_usd.value` | The most a fix's evals may spend in US dollars, 1 to 100. Nothing reads it yet. |
| `evals.max_cost_usd.source` | `project`, `user` or `default`. |
| `project_file.path` | The path looked for in the repository. |
| `project_file.rev` | The `--rev` value as given, or `null` without one. |
| `project_file.commit` | The full ID of the commit it resolved to, or `null`. |
| `project_file.present` | Whether the commit has an entry at that path, or a symlink or file where the `.agents` folder belongs. It is `false` when the resolver did not look, could not read the revision or found the entry but could not read its content (the blob). |
| `user_file.path` | The literal `~/.agents/independent-implementation.json` without `--user-file`, so the output does not reveal your home folder. With it, the absolute path of the file given. |
| `user_file.present` | `false` when the file is missing. `true` for a broken symlink on the path or a path that cannot be checked. |
| `issues` | Only when invalid. Each entry has `file`, which is `project` or `user`, and `problem`, a sentence. Problems with the revision or repository use `project`. |

The coordinator records the whole object with the review.

### A resolved result

Here the project file holds `{"review": {"network": "strict", "max_reviews": {"security": 3}}}` and the user file holds `{"review": {"network": "web", "max_reviews": {"design": 3}}}`.

```json
{
  "status": "resolved",
  "network": {
    "value": "strict",
    "source": "project"
  },
  "max_reviews": {
    "design": {
      "value": 3,
      "source": "user"
    },
    "implementation": {
      "value": 2,
      "source": "default"
    },
    "integration": {
      "value": 2,
      "source": "default"
    },
    "security": {
      "value": 3,
      "source": "project"
    }
  },
  "evals": {
    "max_cost_usd": {
      "value": 5,
      "source": "default"
    }
  },
  "project_file": {
    "path": ".agents/independent-implementation.json",
    "rev": "main",
    "commit": "2d7aba450044c195ba442d8724ad2bb8a76d9396",
    "present": true
  },
  "user_file": {
    "path": "~/.agents/independent-implementation.json",
    "present": true
  }
}
```

### An invalid result

Here the user file holds `{"review": {"netwrok": "web"}}`. The valid project file is discarded too.

```json
{
  "status": "invalid",
  "network": {
    "value": "strict",
    "source": "default"
  },
  "max_reviews": {
    "design": {
      "value": 2,
      "source": "default"
    },
    "implementation": {
      "value": 2,
      "source": "default"
    },
    "integration": {
      "value": 2,
      "source": "default"
    },
    "security": {
      "value": 2,
      "source": "default"
    }
  },
  "evals": {
    "max_cost_usd": {
      "value": 5,
      "source": "default"
    }
  },
  "project_file": {
    "path": ".agents/independent-implementation.json",
    "rev": "main",
    "commit": "2d7aba450044c195ba442d8724ad2bb8a76d9396",
    "present": true
  },
  "user_file": {
    "path": "~/.agents/independent-implementation.json",
    "present": true
  },
  "issues": [
    {
      "file": "user",
      "problem": "\"review\" has the unknown key \"netwrok\"."
    }
  ]
}
```

## Problems and fixes

Words in capitals stand for the part that varies.

### In either file

| Problem | Cause | Fix |
| --- | --- | --- |
| `The file is larger than 65536 bytes.` | The file is too large. | Remove what does not belong. A full policy is a few lines. |
| `The file is not valid UTF-8 JSON without a byte order mark: DETAIL.` | A syntax error, a comment, a trailing comma, another encoding, a byte order mark, an empty file or extreme nesting. | Fix what the detail points to. Save as UTF-8 without a byte order mark. |
| `The key "KEY" appears more than once in one object.` | A repeated key. | Keep one. |
| `The top level must be a JSON object.` | The file is a list, string, number or `null`. | Wrap the settings in `{"review": {}}`. |
| `"review" must be a JSON object.` | `review` has another type. | Give it an object. |
| `"max_reviews" must be a JSON object.` | One number or a list was given for all types. | Give each type its own key. |
| `"evals" must be a JSON object.` | `evals` has another type. | Give it an object. |
| `NAME has the unknown key "KEY".` | A typo or an unsupported setting. `NAME` is `The top level`, `"review"`, `"max_reviews"` or `"evals"`. | Correct or remove the key. |
| `"network" must be "strict" or "web".` | Another value, including `"Web"`. | Use one of the two in lower case. |
| `The maximum for "TYPE" must be a whole number from 1 to 6.` | Out of range, or not a whole number. | Use 1 to 6 without quotes or a decimal point. |
| `"max_cost_usd" must be a whole number from 1 to 100.` | Out of range, or not a whole number. | Use 1 to 100 without quotes or a decimal point. |

### With the repository or the project file

These have `"file": "project"`. In a `DETAIL` from Git, your home folder appears as `~`.

| Problem | Cause | Fix |
| --- | --- | --- |
| `The project root is not an existing directory.` | A wrong `--project-root`. | Pass the repository's folder. |
| `The revision must not start with a hyphen.` | The revision looks like a Git option. This message appears only with `--rev=-x`. With `--rev -x` you get a usage error and no JSON. | Pass a commit ID, branch or tag. |
| `Git could not resolve the revision to a commit: DETAIL` | A misspelled or unfetched revision, a repository with no commits, a revision that names a file or folder, a folder outside any repository, Git missing, Git taking over 30 seconds, or a repository that Git refuses because another user owns it. | Fetch the base branch or pass its commit ID. For an ownership refusal, run as the owner: the resolver ignores the `safe.directory` setting. |
| `Git could not read the project file from the revision: DETAIL` | A damaged repository, an object missing from a partial clone, or Git taking over 30 seconds. | Fetch the object yourself or repair the repository. |
| `PATH in the revision is a symlink or another unexpected kind of entry.` | `.agents` is not a folder, or the project file is not a regular file. | Commit a real folder and a real file to the base branch. |

### With the user file

These have `"file": "user"`.

| Problem | Cause | Fix |
| --- | --- | --- |
| `The file cannot be checked: REASON.` | Part of the path is not a folder, or permissions block it. | Fix the path or permissions. |
| `The path is not a regular file.` | A folder, pipe or device is at the path. | Replace it with a file. |
| `A folder on the path is a symlink whose target is missing.` | A parent folder, such as `~/.agents`, is a broken symlink. | Fix or remove the link. |
| `The file cannot be read: REASON.` | No read permission, or a symlink whose target is gone. | Fix the permission or the link. |

A missing user file is not a problem.

## Examples

### A strict project that allows three security reviews

Commit this as `.agents/independent-implementation.json`:

```json
{
  "review": {"network": "strict", "max_reviews": {"security": 3}}
}
```

Reviewers stay strict even for a user whose file says `"web"`. Each other type follows the user file, then prose, then two.

### A user who allows web reading everywhere

Put this in `~/.agents/independent-implementation.json`:

```json
{
  "review": {"network": "web"}
}
```

It applies to every project whose file does not set `network`, subject to [the limits](#what-the-files-cannot-control).

### A project overriding its user's file

The user file holds `{"review": {"network": "web", "max_reviews": {"design": 4}}}` and the project file holds `{"review": {"network": "strict"}}`. The network policy is `strict` from the project. The design maximum is 4 from the user, because the project does not set it.

### A typo in a key name

A file holds `{"review": {"netwrok": "web"}}`. The result is `invalid` with `"review" has the unknown key "netwrok".`, as [shown above](#an-invalid-result). Rename the key to `network`.

## Move a prose policy into the file

Suppose `CLAUDE.md` or `AGENTS.md` has a paragraph like this:

> Reviewers working on this repository may read the web themselves. Allow up to three security reviews.

1. Write the settings to `.agents/independent-implementation.json`: `{"review": {"network": "web", "max_reviews": {"security": 3}}}`.
2. Merge the file into the base branch. Until then the prose still applies.
3. Run the resolver with that branch and check that both sources are `project`.
4. Remove the settings from the prose. Keep any rule that a file cannot express, and any text that agents without this plugin rely on.

You need not copy conditions that Code Review already applies, such as staying strict for unattended work or keeping private code out of searches.

## Limits and non-goals

- The files hold only these three settings. They do not choose reviewers or models, grant tools or credentials, or require a review.
- The resolver does not enforce anything. The host enforces a reviewer's tools, and the coordinator follows the result.
- It does not count reviews. The work record holds the count.
- A maximum cannot be lower than 1 or higher than 6. To require no review, set that in your review requirements, not here.
- The review procedure spells out the scope of the first and second review only.
- A cloud or CI machine may have no user file. Put settings that must travel in the project file.
