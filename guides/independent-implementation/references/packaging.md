# Plugin packaging

## Plugin versions

Bump the plugin version in the same change as any edit to the package, including edits to bundled skills, guides, hooks, configuration and assets. Before choosing the version, fetch the remote default branch and read the current version from its manifests, not from the local branch. Check the current release and use a version that has not already identified a different build. Keep the version consistent across the manifests for all supported hosts and any marketplace entries that declare it. Verify the version before committing and pushing.

Use the project's package verifier to compare the declared versions with the intended version. If it has no such check, compare the version fields with a JSON tool. For example, with `jq` and both portable and Claude Code manifests, set `version` to the intended release version and run this from the package root.

```sh
jq -e -s --arg expected "$version" 'length == 2 and all(.[]; .version == $expected)' plugin.json .claude-plugin/plugin.json
```

## Plugin dependencies

When a plugin's skill, hook or instruction requires a skill, agent or tool from another plugin, decide before release how it behaves when that plugin is missing. Either detect the missing plugin and fall back to behavior that still works, or declare the dependency where the plugin's installers will see it, such as its README and install instructions. Never block, require or instruct the use of something the installation may not have. Ask the user to choose when the right behavior isn't clear, and test the missing-plugin case with the plugin's own tests.
