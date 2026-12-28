# Codex CLI

Apply these instructions with the [shared native CLI preflight](review-native-cli.md).

Check `codex exec --help` and the supported feature flags. Use this pattern only when required managed and local policy still applies with `--ignore-user-config`, which omits configuration from `CODEX_HOME/config.toml`.

```sh
codex exec --cd "$evidence_dir" --skip-git-repo-check --ephemeral \
  --ignore-user-config --sandbox read-only --color never \
  -c 'approval_policy="never"' -c 'project_doc_max_bytes=0' \
  -c 'skills.include_instructions=false' -c 'skills.bundled.enabled=false' \
  -c 'agents.enabled=false' -c 'mcp_servers={}' -c 'web_search="disabled"' \
  --disable apps --disable plugins --disable hooks --disable memories \
  --disable shell_tool --disable unified_exec --disable view_image --disable image_generation \
  --model "$review_model" -c "model_reasoning_effort=\"$review_effort\"" \
  - <"$review_input" >"$review_output" 2>"$review_diagnostics"
```

Verify the rendered instructions exclude global and project instructions and the skill catalog. A zero document budget alone can still allow global instructions. Check the callable inventory for all file readers and writers, including image tools. A decoder error alone cannot demonstrate isolation.

Check each run's startup and diagnostics for approval `never`, a read-only sandbox and the approved authentication route. Confirm hooks, shell execution and integrations are disabled. Confirm the effective model and any [required effort](review-runner.md#select-the-profile) from trusted runtime evidence for the requests producing the verdict. Check for overrides and reroutes.

[Codex non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode) · [Configuration keys](https://learn.chatgpt.com/docs/config-file/config-reference)
