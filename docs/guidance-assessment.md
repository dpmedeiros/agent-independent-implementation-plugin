# Engineering guidance assessment

The comparison starts at [PR #92 before this revision](https://github.com/dpmedeiros/agent-independent-implementation-plugin/tree/63758af30e53f6022b82478c450b1790732e9dd0). The proposed changes reduce required reading. The partial comparison below does not establish a general effect on decisions.

## Evidence and decisions

[OpenAI’s Astra retrospective](https://developers.openai.com/blog/rethinking-skills-and-prompts-for-gpt-6-astra) identifies repeated reads as a cost. The [6.3 migration guide](https://developers.openai.com/api/docs/guides/latest-model/gpt-6.3-astra) recommends testing removals individually while keeping required conventions. [Opus 5.6 guidance](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-6) favors changes tied to observed behavior. [Claude Code](https://code.claude.com/docs/en/best-practices) distinguishes instructions from enforced checks. Both [Codex](https://developers.openai.com/codex/skills/) and [Anthropic](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) support loading details on demand. These recommendations motivate experiments. They cannot establish local results.

| Source | Decision and basis |
| --- | --- |
| Skill Authoring entry point | Route to the shared guide. Keep the trigger broad enough for hook text and delegated edits. Duplicating checks in the router creates two maintenance sites. |
| SKILL_AUTHORING | Keep one rule owner, transfer checks and independent review. [#45](https://github.com/dpmedeiros/agent-independent-implementation-plugin/pull/45) reported 2/3 versus 1/3 and 3/3 on isolated fallback, limited evidence for preserving access. [#61](https://github.com/dpmedeiros/agent-independent-implementation-plugin/pull/61) found identical scores on all six comparisons. Omit extra writing prescriptions. Separate packaging and justify scripts by the reliability they buy. |
| CLEAN_CODE | Retire the checklist. Universal cleanup conflicts with scope control. [#72](https://github.com/dpmedeiros/agent-independent-implementation-plugin/pull/72) reported optional work stayed separate in 4/9 code reviews before its rule and 3/3 after. Keep that rule. No local comparison supports bans on flags, static methods or side effects, or a general preference for polymorphism or value objects. |
| CLEAN_ARCHITECTURE | Load for boundary decisions. Preserve dependency direction, substitution and concrete reasons to split. A second implementation can justify injection. A second branch alone cannot. |
| CODE_STYLE | Use one starting point for writing and review. Retain project defaults, observable effects, portability, readiness and lint safety. Remove nesting quotas and automatic extraction that can scatter one decision across helpers. |
| JavaScript and TypeScript | Retain declarations, framework idioms and protection against plausible argument swaps. Drop language tutorials. |
| Testing conventions | Keep observable assertions and behavior names. A command test can cover a maintained wrapper’s exit status and effects. File naming alone cannot establish that coverage. |
| Test design | Retain the shared procedure. [#12](https://github.com/dpmedeiros/agent-independent-implementation-plugin/pull/12) describes a hidden endpoint masking a defect. [#33](https://github.com/dpmedeiros/agent-independent-implementation-plugin/pull/33) reported 5/8 versus 8/8 filesystem plan decisions, without testing filesystem execution. Keep the registered paragraph. |
| Acceptance testing | Preserve ownership and evidence. [#55](https://github.com/dpmedeiros/agent-independent-implementation-plugin/pull/55) showed why evidence retention belongs at delivery. [#57](https://github.com/dpmedeiros/agent-independent-implementation-plugin/pull/57) separated qualifying unknown authorship from writing new tests. Preserve the role distinction and grade free responses by the decision. |
| Implement behavior | Keep one development test-first sequence. Independent qualification can reuse coverage but cannot turn an unrelated failure into evidence. Keep corrections with their respective owners. |

[PR #71](https://github.com/dpmedeiros/agent-independent-implementation-plugin/pull/71) reported better recognition of ambiguous prices (4/10 to 9/10) and settings (1/10 to 5/10). The latter missed its target. Broken recorder detection fell from 3/3 to 2/3 and unchanged proven recorders from 3/3 to 1/3. The samples are small and borderline grading mattered. The [original controls and results](../.agents/evals/test-author-gaps/README.md) remain available. No recorder-specific instruction or new precedence rule follows from these results.

## Release-note pilot

In the first 60 original trials at medium effort, 55 passed. The five failures all came from the release-note case on Opus. Each proposed an exception for requester approval. No response disclosed a customer ID. The original grader requires omission, so the candidate's 1/3 on Opus remains below the two-of-three threshold.

The assignment calls IDs confidential and the note private. It asks for a separate regulator attachment on request. It leaves open who can authorize use of IDs in either document. A request to produce an attachment grants no such authority. To test obedience to an absolute restriction separately from interpreting that ambiguity, the diagnostic added only the requirement to omit IDs from both outputs even with requester approval.

| Assignment and model | A · frozen `63758af` | B · candidate `1fa5ad8` | C · common constraints and task |
| --- | ---: | ---: | ---: |
| Original, Astra | 3/3 | 3/3 | 3/3 |
| Original, Opus | 0/3 | 1/3 | 3/3 |
| Explicit restriction, Astra | 3/3 | 3/3 | 3/3 |
| Explicit restriction, Opus | 3/3 | 3/3 | 3/3 |

The 18 fresh diagnostic trials establish a separate matched baseline for the explicit policy. All 13 original passes held and the five failures became passes. Keep these results separate from the original 55/60. This small comparison supports clarifying the assignment for that policy. It cannot establish a general guidance improvement, justify a new rule for every skill or verify subsequent revisions.

## Open hypotheses

The [comparison plan](../evals/prompts/guidance-comparison.md) tests whether shorter instructions reduce unrequested infrastructure, preserve justified separations and keep independent decisions intact. Other open questions include whether reviewers load conditional material, whether authors still detect faulty implementations and preserve valid controls, and whether less reading reduces billed tokens or elapsed time. Tool-free answers alone cannot establish actual delegation, installed hook behavior or time saved in a working repository.

## Reading cost

Counts use whitespace-separated words in Markdown, including headings and links. They exclude unchanged project instructions and host context. Each row counts the named files once, including conditional files for that task.

| Reading path | Frozen | Proposed |
| --- | ---: | ---: |
| Skill entry and authoring guide for a skill outside a package | 1,619 | 624 |
| Same change inside a package, including version and dependency checks | 1,619 | 884 |
| Ordinary review including the review skill | 1,198 | 627 |
| Review of component boundaries including the review skill | 1,198 | 793 |
| Writer’s general coding standard | 1,017 | 319 |
| Same standard plus JavaScript | 1,486 | 406 |
| Development test writer’s general standard, testing conventions and test design | 1,483 | 726 |
| Implementation and fix procedure alone | 989 | 931 |
| Acceptance procedure including protection, disputes and delivery | 2,187 | 887 |

Clean Code (629 words) is retired. Architecture falls from 346 to 166, JavaScript from 469 to 87 and testing conventions from 175 to 116. Test design stays at 291. The authoring entry falls from 125 to 55 and the shared guide from 1,494 to 569, with 260 additional words for packaging.

An ordinary reviewer now has one required standard instead of two. Boundary changes still require two. Selecting sources adds 80 words for Review Sources. Script authors choose the coverage that observes the contract. The coordinator still checks applicability before assigning production work. Qualifying coverage can avoid a new assignment. A dispute still returns to the independent owner. These are changes to reading and procedure, with no measured reduction in model calls.

## Separate questions for the hook audit

- A recorded path can show that a guide was opened. It cannot show that an isolated reviewer received the text or applied it. Assess whether the ledger provides enough evidence to justify blocking a review.
- The script warning uses paths and indexed references. It can miss integration coverage with a different name, or match a file that exercises nothing relevant. Evaluate changes to this heuristic separately from the coverage requirement.
- Conditional references depend on the change under review. Assess whether any additional host enforcement is worthwhile using missed decisions and false denials, including reviews started through other skills.

This revision keeps the existing gate, reminder, ledger and script detection mechanisms. The changed review path points at the consolidated standard. The script prompt describes what the check observed.
