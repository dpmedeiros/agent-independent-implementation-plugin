# Claude Code CLI

Follow the [shared preflight](review-native-cli.md). Check the installed flags with `claude --help`. Confirm restricted and safe mode preserve required managed and local policy and the approved authentication route.

```sh
claude --print --restricted --safe-mode --disable-slash-commands \
  --no-session-persistence --no-chrome --permission-mode dontAsk \
  --permission-prompts none --tools '' --disallowed-tools 'mcp__*' \
  --strict-mcp-config --mcp-config '{"mcpServers":{}}' \
  --settings '{"disableClaudeAiConnectors":true}' \
  --model "$review_model" --effort "$review_effort" \
  --output-format stream-json --verbose --include-hook-events \
  <"$review_input" >"$review_output" 2>"$review_diagnostics"
```

Check each run's `system/init` for the approved model, authentication source, permission mode `dontAsk` and empty tool and MCP inventories. Verify disabled connectors, hooks and automatic instructions with effective runtime settings and loader diagnostics. Include any remaining built-in plugins. Check hook events and the final result, including actual `modelUsage`, against those observations. Use the full model ID.

## Verify effort

When [effort verification is required](review-runner.md#select-the-profile), use trusted per-request diagnostics or an already approved [`claude_code.api_request` collector](https://code.claude.com/docs/en/monitoring-usage#api-request-event). A CLI flag alone cannot establish applied effort. [Organization limits and environment settings](https://code.claude.com/docs/en/model-config#adjust-effort-level) may override it.

Use the diagnostic or collector query tool to match **every** distinct assistant `request_id` for the result to its `session.id`, effective `model` and `effort`. Ignore unrelated requests. Require complete, consistent matches on the harmless preflight before sending candidate data. Apply the same check to the verdict. Missing, conflicting or mismatched observations leave required verification pending.

Keep telemetry within the authorized route and protect account identifiers. Check the effective environment and settings before either run. Keep `OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_ASSISTANT_RESPONSES`, `OTEL_LOG_TOOL_DETAILS` and `OTEL_LOG_RAW_API_BODIES` unset. If policy prevents these protections, stop before supplying review material.

[CLI flags](https://code.claude.com/docs/en/cli-reference#cli-flags) · [Managed MCP](https://code.claude.com/docs/en/managed-mcp#exclusive-control-with-managed-mcp-json) · [Connector settings](https://code.claude.com/docs/en/settings#exceptions-to-managed-settings-precedence)
