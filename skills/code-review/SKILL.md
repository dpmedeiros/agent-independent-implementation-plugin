---
name: code-review
description: Use when reviewing source code, a branch, a GitHub pull request or a GitLab merge request. Apply the shared code and architecture standards even when another skill conducts the review.
---

# Code review

## Read the standards

Read [Clean Code](../../guides/independent-implementation/CLEAN_CODE.md) and [Clean Architecture](../../guides/independent-implementation/CLEAN_ARCHITECTURE.md) in full before reviewing, unless this conversation already has them.

## Review in an independent agent

Review the change yourself, and skip the dispatch below, only if you are running the built-in `/code-review` or your instructions name you the reviewer of a change you did not write or discuss. Being asked for a review does not name you the reviewer.

If you are arranging a review required as a gate, follow the [independent review procedure](../independent-implementation/references/review.md) instead of the steps below.

In every other case, dispatch a fresh agent without this conversation's history. In Claude Code, use `independent-implementation:code-reviewer`. Give it the exact target, the requirements, the paths of this skill and both guides, and its role as reviewer of a change it did not write or discuss. Ask it to leave files unchanged, and leave out your own conclusions. Check the lines it cites, credit it, and separate what it checked from what you checked and what remains unverified.

If you cannot dispatch one, review it yourself and say first that the review was not independent.

Read [review details](references/details.md) for a pull or merge request, or on a host other than Claude Code.
