---
name: code-review
description: Read and apply this guidance for any code review, including one started by another skill or a built-in command. Covers source code, branches, pull requests and merge requests.
---

# Code review

## Read the standards

Read [Clean Code](../../guides/independent-implementation/CLEAN_CODE.md) and [Clean Architecture](../../guides/independent-implementation/CLEAN_ARCHITECTURE.md) in full before reviewing, unless this conversation already has them.

Read [review details](references/details.md) before reviewing a pull request or merge request.

## Choose the review workflow

When coordinating a review, follow the [independent review procedure](../independent-implementation/references/review.md) if a review gate requires it or the user explicitly asks for a formal independent review.

When another skill or a built-in command is conducting the review, apply the guidance above within that workflow.

When this skill conducts the review, review the change yourself if your instructions explicitly name you as the reviewer and you had no part in writing or discussing the change. A general request for code review leaves the reviewer assignment open.

For other reviews conducted by this skill, dispatch a fresh agent without this conversation's history. In Claude Code, use `independent-implementation:code-reviewer`. Give it the exact target, the requirements, the paths of this skill and both guides, and its role as reviewer of a change it did not write or discuss. Ask it to leave files unchanged, and leave out your own conclusions. Check the lines it cites, credit it, and separate what it checked from what you checked and what remains unverified.

If you cannot dispatch one, review it yourself and say first that the review was not independent.
