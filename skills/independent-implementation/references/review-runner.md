# Qualify an independent review runner

For formal verification, use the project's approved runner or the [native CLI fallback](#native-cli-fallback). Keep the review pending if any required control or observation is missing.

## Select the profile

Use the project's approved settings for design, implementation, integration and security reviews. Otherwise request `gpt-6.3-astra` in Codex or `claude-opus-5-6` in Claude Code at `high` effort. Keep the authorized provider, authentication and billing route. Use an alternative only where already authorized. [Fable 5.2 requires informed opt-in](https://code.claude.com/docs/en/model-config#fable-and-usage-credits).

Record the requested settings. Verify the effective model and route on every run. Verify applied effort in model evaluations and whenever the assignment or policy requires it. Check for caps and overrides. Record unavailable effort as unverified and keep any required verification pending. An unapproved fallback or setting mismatch leaves the review pending.

## Before sharing the candidate

Use trusted startup records to verify these controls. Check uncertain permissions with harmless canaries on disposable data. Retain required managed and local policy.

- Start a new conversation without inherited history, memory, automatic user or project instructions, or plugins from those scopes.
- Isolate the frozen snapshot from the live checkout, Git state, credentials and coordinator records. Verify the effective tools, hooks, approvals, mounts and integrations, including built-ins. Exclude local and remote write paths. Confine any scratch space. A model-accessible shell must have no network access or unsandboxed execution path.
- Verify authentication and all evidence destinations, including telemetry. Store diagnostics and receipts with protected verification records outside the review workspace.

Reuse qualification only while runtime evidence confirms the same executable, version, settings, access, policy, tools and routes. Verify each session's own [observations and receipt](review-native-cli.md#compare-recorded-observations).

## Staged files in a project runner

Test read scope separately. Before staging, use the actual reader on harmless files. Require a successful read inside staging and denied reads outside, including aliases. Exclude the live checkout, prior conversations, credentials and receipts. If scope cannot be proved, supply a complete stdin bundle with file tools disabled in a qualified runner or leave the review pending.

## Native CLI fallback

Follow the [native CLI preflight](review-native-cli.md) before supplying candidate data.
