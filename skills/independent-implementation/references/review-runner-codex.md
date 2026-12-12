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

Render the instructions for the review workspace with the selected configuration. Verify that user-global instructions, project instructions and the skill catalog are absent. A zero project-document budget alone can still leave global instructions in the input. Use a clean review profile or a process-scoped instruction mount that preserves managed controls and the authorized authentication route. Check the actual callable inventory for file readers as well as writers. An image decoder rejecting a text canary does not establish read isolation.

During preflight, check the startup model and effort against the approved profile, along with approval `never` and the read-only sandbox. Use effective configuration and runtime diagnostics to verify the approved authentication route and that model shell execution, hooks, and integrations are disabled. Verify denied writes using harmless canaries if the read-only controls are uncertain.

After the candidate run, check its own startup and runtime diagnostics for the same controls. Use trusted runtime evidence for the requests that produced its verdict to confirm model and effort and check for overrides or reroutes. [Codex non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode) · [Codex configuration keys](https://learn.chatgpt.com/docs/config-file/config-reference)
