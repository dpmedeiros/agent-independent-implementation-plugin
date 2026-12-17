# Claude Code CLI

Apply these instructions with the [shared native CLI preflight](review-native-cli.md).

Run both invocations from `evidence_dir`. Use Claude Code 2.1.280 or later for Opus 5.5 and check flag support in `claude --help`. Confirm required managed and local policy remains in force under restricted and safe mode. Use `--bare` only if the preflight verifies the approved authentication path and preserves required policy with that flag.

Set `review_telemetry_endpoint` to `http://127.0.0.1:<port>/v1/logs`, served by the receiver in [Verify effort](#verify-effort). Use the same endpoint and receiver for preflight and candidate run. Switch only the capture path, `review_capture`, with the input, output and diagnostics paths of the native CLI preflight.

```sh
CLAUDE_CODE_ENABLE_TELEMETRY=1 OTEL_LOGS_EXPORTER=otlp \
OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=http/json \
OTEL_EXPORTER_OTLP_LOGS_ENDPOINT="$review_telemetry_endpoint" \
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

After the candidate run, inspect its own initialization, hook, and result events and verify the same controls. The result's `modelUsage` can identify model usage. Verify effort as described next.

## Verify effort

The stream-json output carries no effort level. The `claude_code.api_request` event reports the `model` and `effort` Claude Code applied. Verified on Claude Code 2.1.345 on macOS. On another version, rely on the preflight's matching event. [API request event](https://code.claude.com/docs/en/monitoring-usage#api-request-event) · [Effort level precedence](https://code.claude.com/docs/en/model-config#adjust-effort-level)

- **Environment.** In preflight, record the `OTEL_*` and `CLAUDE_CODE_ENABLE_TELEMETRY` values in the process environment and effective settings. Stop with the review pending if the four variables would displace a destination the policy requires. `OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_ASSISTANT_RESPONSES`, `OTEL_LOG_TOOL_DETAILS` and `OTEL_LOG_RAW_API_BODIES` must be absent, because each can copy review content, including the bundle, into events. Unset inherited ones where policy permits, otherwise stop with the review pending.
- **Exporter.** Do not use `OTEL_LOGS_EXPORTER=console`. Under `--print` it creates no exporter and drops the event (`getOtlpLogExporters: types=[]`, `Event dropped (no event logger initialized): api_request`).
- **Receiver.** A long run exports at start, in batches and at exit, and the `api_request` event can be in a later request, so a single-connection listener loses it. For each invocation, run this loop as a background task with that invocation's `review_capture`:

  ```sh
  while true; do printf 'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}' \
    | nc -l 127.0.0.1 "$port" >>"$review_capture"; done
  ```

  `lsof -nP -iTCP:"$port"` must show the port free before the start. After it, `lsof -nP -iTCP:"$port" -sTCP:LISTEN` must show an `nc` whose parent in `ps -axo pid,ppid,command` is the loop shell. Retry briefly, because the `nc` pid changes per connection and the check can land between them. Otherwise stop with the review pending. Stop the loop by its task or process id after the process exits. The port is briefly closed between connections and an export in that gap is lost. The syntax is Apple BSD netcat. Other netcat builds and receivers are untested.
- **Privacy.** Every event carries `user.email`, `user.account_uuid`, `user.account_id`, `user.id` and `organization.id`. Keep captures with the protected verification records, outside the review workspace.

Read the captures after the process exits. The next request line can follow a body on the same line, so extract the bodies with `grep`, which assumes single-line `Content-Length` bodies. Chunked and compressed bodies are untested. Treat any `jq` error as not observed, because `jq` drops everything after the first unparseable document.

```sh
grep -a -o '{"resourceLogs".*}' "$review_capture" \
  | jq '.resourceLogs[].scopeLogs[].logRecords[]
    | select(.body.stringValue=="claude_code.api_request")
    | [.attributes[] | select(.key|test("^(session\\.id|model|effort|request_id)$"))
       | {(.key): .value.stringValue}] | add'
```

Set `review_model` to the full model id that `system/init` reports, because an alias fails the comparison. For every distinct `request_id` among the assistant events that produced the run's result (the verdict, or `PREFLIGHT_OK` in preflight; one response can span several assistant events sharing a `request_id`), find an event whose `request_id` equals it, whose `session.id` equals the run's `session_id`, whose `model` equals `review_model` and whose `effort` equals `review_effort`. Events for other requests neither satisfy nor fail the check. Preflight must produce a matching event before candidate data is sent. Check the candidate run the same way.

The event reports the applied effort: with `CLAUDE_CODE_EFFORT_LEVEL=low` beside `--effort high`, it reported `low` while stream-json, stderr and the debug log showed none. Per the documentation, a cap from the organization or `maxEffortLevel` also lowers it, with the warning in the debug log under stream-json, and `effort` is absent when Claude Code sends no effort level. A different or absent `effort` leaves effort unverified.

A listener that sent no reply produced `First logs export: FAILED (socket hang up)` in the debug log, exit 0 and empty stderr, so no matching event means effort was not observed. When a preflight shows none, rerun it with `--debug-file <path>` and look for `getOtlpLogExporters: types=["otlp"], protocol=http/json, endpoint=` and `First logs export: SUCCESS`. Add no debug file to a candidate run, and repeat the preflight with the unchanged command.

When no matching event exists, record the effort as requested and not verified. [Check the receipt and close the gate](review.md#check-the-receipt-and-close-the-gate) and [Compare recorded observations](review-native-cli.md#compare-recorded-observations) state how a missing or mismatched observation affects the receipt and the gate.
