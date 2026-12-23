#!/usr/bin/env bash
set -eu

# Builds checkouts/ for discovery: a marketplace checkout that lists widget-plugin, a widget-plugin checkout whose
# origin matches that entry, and an unlisted plugin checkout that discovery should leave out.

new_checkout() {
  local name="$1"

  mkdir -p "checkouts/$name"
  git -C "checkouts/$name" init -q -b main
  git -C "checkouts/$name" config user.email "eval@example.invalid"
  git -C "checkouts/$name" config user.name "Eval"
  git -C "checkouts/$name" config commit.gpgsign false
  git -C "checkouts/$name" remote add origin "git@github.com:example/$name.git"
}

write_plugin_manifests() {
  local name="$1"
  local manifest="{\"name\": \"$name\", \"version\": \"1.0.0\", \"description\": \"Example plugin\"}"

  mkdir -p "checkouts/$name/.claude-plugin"
  printf '%s\n' "$manifest" > "checkouts/$name/plugin.json"
  printf '%s\n' "$manifest" > "checkouts/$name/.claude-plugin/plugin.json"
}

commit_all() {
  git -C "checkouts/$1" add -A
  git -C "checkouts/$1" commit -q -m "Initial commit"
}

new_checkout agent-marketplace
mkdir -p checkouts/agent-marketplace/.claude-plugin
cat > checkouts/agent-marketplace/.claude-plugin/marketplace.json <<'JSON'
{
  "name": "agent-marketplace",
  "owner": {"name": "Example"},
  "plugins": [
    {
      "name": "widget-plugin",
      "description": "Example",
      "source": {"source": "url", "url": "https://github.com/example/widget-plugin.git", "sha": "0000000000000000000000000000000000000000"}
    }
  ]
}
JSON
commit_all agent-marketplace

for name in widget-plugin lonely-plugin; do
  new_checkout "$name"
  write_plugin_manifests "$name"
  commit_all "$name"
done
