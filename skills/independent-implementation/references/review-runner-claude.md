# Claude Code CLI

Apply these instructions with the [shared native CLI preflight](review-native-cli.md).

Run both invocations from `evidence_dir`. Use Claude Code 2.1.280 or later for Opus 5.5 and check flag support in `claude --help`. Confirm required managed and local policy remains in force under restricted and safe mode. Use `--bare` only if the preflight verifies the approved authentication path and preserves required policy with that flag.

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

During preflight, check `system/init` for the approved model and authentication source, permission mode `dontAsk`, and empty tool and MCP inventories. Confirm the callable inventory and effective connector and hook settings with trusted runtime evidence. For each built-in plugin that still appears, check the installed version's tool and hook registration or trusted loader diagnostics to establish what prevents it from acting, including any automatic instruction loads. Use hook events to corroborate those checks. [Claude CLI flags](https://code.claude.com/docs/en/cli-reference#cli-flags) · [Managed MCP configuration](https://code.claude.com/docs/en/managed-mcp#exclusive-control-with-managed-mcp-json) · [Connector settings](https://code.claude.com/docs/en/settings#exceptions-to-managed-settings-precedence)

After the candidate run, inspect its own initialization, hook, and result events and verify the same controls. The result's `modelUsage` can identify model usage. Verify effort as well using trusted evidence such as policy-approved `claude_code.api_request` events with `model` and `effort`. Match the events to the candidate session and the requests that produced its verdict. Check for caps, environment overrides, or fallback. [API request event](https://code.claude.com/docs/en/monitoring-usage#api-request-event)
