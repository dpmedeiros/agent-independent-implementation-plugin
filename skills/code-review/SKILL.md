---
name: code-review
description: Use when reviewing source code, a branch, a GitHub pull request or a GitLab merge request. Apply the shared code and architecture standards even when another skill conducts the review.
---

# Code review

## Read the standards

If you have not read both guides in full in this conversation, read them before reviewing code: [Clean Code](../../guides/independent-implementation/CLEAN_CODE.md) for readability, responsibilities and duplication, and [Clean Architecture](../../guides/independent-implementation/CLEAN_ARCHITECTURE.md) for component responsibilities, dependency rules and the SOLID design principles. Use these checks against the actual requirements and existing system.

## Get the complete change

For a GitHub pull request or GitLab merge request, verify the source and target revisions. Reuse a checkout of the exact source revision or fetch the source branch and inspect it in an isolated worktree. Use local Git to read the diff from the target's merge base and use local search for adjacent code. If local access is unavailable, request the complete diff through the host or its connector. Use individual file requests only for missing context.

## Report findings

Identify the relevant lines, the condition that exposes the issue, the impact, and the requirement or existing behavior affected. For a design change, check whether existing behavior or a smaller change meets the requirement. Identify any component or dependency without a current need. Use Architectural Reduction Review when available.

For an independent review, return the required verdict to the requesting agent in the review procedure's format. Verify that the reviewer received the relevant standards. A coordinator's later inspection is separate evidence.

For a human-facing report, use Engineering Writing's code review layout when installed. Otherwise lead with the verdict and group findings by severity. Preserve the original reviewer's attribution. Include the `## Clean code and architecture` heading for applicable findings when the requested format permits it.
