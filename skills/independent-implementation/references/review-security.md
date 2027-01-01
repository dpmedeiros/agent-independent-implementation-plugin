# Security review

## Decide when to assign

Assign a separate security review when the user or project requires one, or when a proposal or candidate materially changes protections, trust boundaries or exposure to untrusted input. Examples include changes to access checks, handling of secrets or sensitive data, third-party privileges, and paths that reach protected operations. A harmless edit with no security effect follows the ordinary checks unless a rule or request calls for security review. Assess security review even when an ordinary review already passed.

Use the [shared review procedure](review.md), and check a fresh reviewer against the [Code Review conditions](../../code-review/SKILL.md) before dispatch. Include the exact proposal or candidate and base, the security requirements, affected actors and privileges, and evidence of where protections apply. Include relevant callers, configuration and checks for the affected paths. Limit the handoff to authorized evidence and destinations.

## Assess the change

1. Trace affected paths from their entry points to protected data or operations. Identify the trust boundaries, which actors can cross them and where each relevant control applies. Compare the base and candidate for changed exposure, including failure paths and alternate callers.
2. Check evidence for allowed behavior and for denied or invalid requests. For denied requests, check that no protected action or disclosure occurs. Assess tests, trusted configuration and observed results for the exact candidate. At design review, check whether planned verification would establish both outcomes.
3. Apply the [shared verdict rules](review.md#verdict). Apply the [security blocking test](review.md#blocking-findings) to each weakness, and identify the affected control, impact and required correction or verification. State which evidence would resolve an incomplete review. Keep speculative concerns in optional notes.

Follow [Resolve findings and re-review](review.md#resolve-findings-and-re-review) for corrections, priorities and the security review limit.
