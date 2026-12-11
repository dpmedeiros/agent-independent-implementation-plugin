# Qualify an independent review runner

Prefer the project's existing independent runner. Inspect how it starts a clean session, applies permission controls, routes evidence and authentication, and records effective model and effort. Run the preflight checks before giving it candidate data. If it cannot qualify, use a native CLI pattern only where the same checks pass.

- Use a frozen snapshot, a separate review workspace, and coordinator-owned receipts outside that workspace. Verify that the session cannot write to the snapshot or live candidate, mutate Git state, or reach external repository writes. Exclude writable aliases and mounts, write-capable tools and integrations, and tool-accessible credentials. Any shell or scratch access must be independently confined and any model-accessible shell must lack network access and an unsandboxed path.
- Verify the effective tool inventory, sandbox, approvals, hooks, and managed integrations before running. Check any reported built-in component for additional tool or hook paths. Use runtime configuration evidence and a harmless canary for uncertain controls, on disposable data. Preserve required managed and local policy. When controls cannot be established without bypassing that policy, keep the gate pending.
- Confirm the allowed authentication path and evidence destinations, including telemetry, before sending the review input. Use a new conversation with automatic instructions, prior memory, and user and project plugins excluded. Keep runtime diagnostics and review artifacts with the project's protected verification records.

Run the selected review profile in an isolated session. Confirm that the requested model and effort are available within the approved runtime, its managed limits, and the gate's rules. An alternative qualifies only when the gate already permits it and the runtime confirms both settings. For example, a project might permit Sol at `xhigh` for Astra or another Opus model with a supported effort for Opus 5.5. If the approved option is unavailable or a fallback differs from it, record what happened and leave the gate pending. Use the already authorized provider and billing path. Fable 5.2 requires informed opt-in. [Claude model settings and limits](https://code.claude.com/docs/en/model-config#organization-effort-limits) · [Fable usage credits](https://code.claude.com/docs/en/model-config#fable-and-usage-credits)

## Staged files in a project runner

If a project runner needs staged files, enforce read access to the staged snapshot separately from write protection. Before staging the candidate, use the runner's actual reader to confirm a permitted read of a harmless file inside staging and denied reads of harmless files outside it, including through any available path aliases. Keep the live checkout, prior conversations, coordinator receipts, and credentials outside the enforced read scope. If the runner cannot demonstrate this scope, use a complete stdin bundle in a qualified runner with file tools disabled or leave the gate pending.

## Native CLI fallback

When using a native CLI pattern, follow the [native CLI preflight](review-native-cli.md) before supplying candidate data.
