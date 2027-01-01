# Probe results. claude --version: 2.1.358 (Claude Code), /opt/node22/bin/claude
Scripts/logs here: env.sh, p1.sh, p1.log, p1b.sh, httpgit.py. Logged-out runs: `unshare -m -n` with tmpfs over /home/claude
(clean `env -i` alone still reported loggedIn=true from a credential under that home); auth status then: loggedIn false, authMethod none.

## P1 marketplace/plugin update — OBSERVED (throwaway HOME, logged out, no network but loopback)
Works without a login: yes (marketplace add/update, install, update, list; all exit 0).
Sources tried: local directory, and git over http://127.0.0.1. `file://...git` was refused ("Invalid marketplace source format", exit 1).

Flags: `marketplace update [name]` -> only --json (no --scope; --json result line only with a name). No name = update all.
`plugin update <plugin>` -> -s/--scope user|project|local|managed (default auto-detect), --json, -y, --accept-command <sha256>.
`install --scope` accepts user|project|local (default user).

`claude plugin marketplace update probe-git` (exit 0): "Refreshing marketplace cache... Cloning repository ... Replacing the existing
marketplace clone... ✔ Successfully updated marketplace: probe-git". Re-clones; installed versions unchanged.
`claude plugin update probe-plug@probe-git` BEFORE marketplace update (source already at v2): exit 0 "already at the latest version (1)"
  -> does NOT fetch a git marketplace. Run marketplace update first.
After it: exit 0 "✔ Plugin "probe-plug" updated from 1 to 3 for scope user. Restart to apply changes."
Directory marketplace: plugin update reads the source folder directly (1->2 with no marketplace update); `plugin list` shows
  "Read from: <dir>/plug" (loaded from the folder, not the cache).
--json: {"command":"update","outcome":"ok","pluginId":..,"scope":"user","updateOutcome":"updated"|"up_to_date","oldVersion":"2","newVersion":"3",..}
  failure: {"outcome":"failed","failureCode":"not_found"}; marketplace: "failureCode":"not_configured".

Exit codes (1 for all errors): unknown plugin ("Plugin "nope" not found"); not installed at scope ("is not installed at scope project (<cwd>)");
`--scope bogus` ("Unknown scope ... Use one of: user, project, local, managed"); unknown marketplace; unreachable git source
("Failed to refresh marketplace" — old clone is kept, and a following plugin update still works from it).
Bare name `plugin update probe-plug`: exit 1 if installed from two marketplaces ("Include the marketplace name"), else resolved.

Scope behaviour (installed at user + project + local in proj/):
- no --scope, run inside proj: updated ONLY the local install (3->4); user and project stayed 3. From another cwd: user install.
- --scope project / local from an UNRELATED cwd still updated the install recorded for proj/ (single such record).
  Before any project install existed, the same flag gave "not installed at scope project".

Old version's cache dir: NOT removed. cache/<mp>/<plugin>/<oldversion>/ stays and gets `.orphaned_at` (epoch ms).
(An empty `.in_use/` directory also appeared in some git-marketplace version dirs.) Removal after a delay: not testable here (see P6 docs).

Version semantics (p1b): content changed without a version bump -> "already at the latest version (4)", cache keeps OLD content.
No `version` in plugin.json -> version becomes a 12-hex commit id (e.g. 997c49dddc51); update applies it.

## P2 where the plugin list is kept — OBSERVED (under $CLAUDE_CONFIG_DIR, default ~/.claude)
plugins/known_marketplaces.json:
  {"probe-git":{"source":{"source":"git","url":"http://..."},"installLocation":"<cfg>/plugins/marketplaces/probe-git","lastUpdated":"ISO"},
   "probe-mp":{"source":{"source":"directory","path":"<dir>"},"installLocation":"<dir>","lastUpdated":"ISO"}}
plugins/marketplaces/<name>/  = git checkout; the plugin list is <installLocation>/.claude-plugin/marketplace.json.
  A directory marketplace gets no copy: installLocation is the source folder itself. (A built-in "anthropic-plugin-directory" also exists by name.)
plugins/installed_plugins.json:
  {"version":2,"plugins":{"<plugin>@<mp>":[{"scope":"user|project|local","projectPath":"(project/local only)","installPath":"<cfg>/plugins/cache/<mp>/<plugin>/<ver>",
   "version":"3","installedAt":"ISO","lastUpdated":"ISO","gitCommitSha":"<40 hex>","entryDeclarations":{"strict":true,"relativeSource":"./plug"}}]}}
plugins/cache/<mp>/<plugin>/<version>/  = installed copy.
settings.json (user): {"extraKnownMarketplaces":{name:{source}},"enabledPlugins":{"plugin@mp":true}};
project scope writes <proj>/.claude/settings.json, local writes settings.local.json (enabledPlugins only).
Docs (code.claude.com/docs/en/plugins/loading.md, fetched): orphaned version dirs are removed by a background sweep once
.orphaned_at is >= 14 days old, skipping ones a live session uses; sweep runs only while >= 1 install is recorded.
Relative-path plugins of a locally added marketplace load in place. Auto-update is off by default for third-party marketplaces.
`plugin install name@mp` refreshes the marketplace first (docs); `plugin update` did NOT for a git one (observed).

## P3 gate G1 (design 10.6) — OBSERVED
Prototypes under g1/ (hooks.json with `hooks` + `"modules":[...]`; module path is relative to hooks/hooks.json).
`claude plugin validate`:
  ./register.ts (inside hooks/)         -> "✔ Validation passed with warnings", exit 0, "modules: hooks/register.ts"
  ../claude/mod/register.ts (outside)   -> passed, exit 0, "modules: claude/mod/register.ts"
  repo HEAD copy (git archive) with its real hooks + modules ../claude/mod/register.ts -> passed, exit 0
  ../../shared/register.ts              -> exit 1 "The module path leaves the plugin directory"
  missing file                          -> exit 1 "no such file"
  two entries                           -> exit 1 "names one hooks module per plugin; a second entry is refused"
Loads: interactive `claude --plugin-dir g1/outside` (logged out, tmux): status line "⚠ g1-outside: g1-probe-loaded";
  debug: "hooks module g1-outside@inline loaded (worker, environment 1, tier user); events: session.start" and, with a
  SessionStart command hook in the same hooks.json, "Hooks: SessionStart:startup [...] (plugin g1-outside@inline) finished with status 0"
  (p4-debug.log). => G1 passes on Linux CLI. Not testable here: desktop app, macOS. Not tested: marketplace-installed (cached) mod.
Docs (loading.md): with two same-named plugins from different marketplaces only one loads its hooks module.
`claude plugin test [dir]`: exists. "Runs every *.test.ts and *.test.tsx under dir"; imports `test, expect, mock` from
  'claude-code/testing'; no login, no package install needed; exit 1 on failure. Observed 1 pass each for inside/outside (g1/*/load.test.ts).
Types file: written by the engine, no command. When the built-in plugin-authoring skill is loaded:
  /tmp/claude-0/bundled-skills/2.1.358/<hash>/plugin-authoring/types/claude-code.d.ts (reference.md + examples/ beside it);
  once a mod is hot-reloaded: <mod>/.claude-plugin/types/claude-code/index.d.ts (per the skill text; not observed).
  A turn-start event is named `turn.start` in the types (G5).

## P4 interactive flags — OBSERVED
`claude --help` lists --setting-sources <sources> (user, project, local), --strict-mcp-config, --settings <file-or-json>,
--append-system-prompt <prompt> (also --plugin-dir, --debug-file, --mcp-config).
Under tmux, logged out, no network, all four together + --plugin-dir/--debug-file: TUI reached the input prompt
("Claude Code v2.1.358 ... Not logged in · run /login", "auto mode on"); no prompt submitted (p4.sh).
Needed a pre-seeded $CLAUDE_CONFIG_DIR/.claude.json (hasCompletedOnboarding, theme, projects.<cwd>.hasTrustDialogAccepted)
to skip onboarding/trust. --strict-mcp-config seen in the debug log. Not testable here: whether the settings/appended
prompt take effect (needs a model call); behaviour when logged in.

## P5 systemd user services — NOT TESTABLE HERE (observed cause)
PID 1 is /process_api (Firecracker init), no /run/systemd/system, XDG_RUNTIME_DIR unset.
`systemctl --user status` -> "Failed to connect to bus: No medium found"; `systemctl status` -> "System has not been booted
with systemd as init system (PID 1). Can't operate." (binaries exist).

## P6 what loads as text — from official docs (plugins/components.md, manifest-reference.md); not run
Markdown instructions: skills (skills/<n>/SKILL.md + supporting files; descriptions always listed, body on use; also a root
SKILL.md), commands (commands/*.md, or inline `content` in plugin.json), agents (agents/**.md body = subagent system prompt),
output styles (output-styles/*.md). CLAUDE.md at plugin root is NOT loaded.
Other routes by which plugin text can reach the model: hooks (hooks.json; incl. prompt/agent-type hooks and whatever hook
output adds), hooks modules (e.g. prompt.compose/prompt.submit can rewrite), monitors (stdout arrives as notifications),
MCP servers (tools), LSP (diagnostics), workflows/*.js (agent prompts inside code).
Not model text: themes (JSON UI), bin/ (on PATH), userConfig.
Docs also: components pointing outside the plugin root are rejected.

## Release 8 prototype gate, Linux terminal (second assignment)
Claude Code 2.1.358, logged out, network namespace, tmux. Mod: gate-mod/ (register.tsx); shim.sh stands for ~/.local/bin/improve.
Scripts: gstart.sh, g6setup.sh, g6update.sh. Logs: g-debug.log (G2-G4), n-debug.log (G11), h-debug.log (G6), gh*/ticks.log.
The host process was started with CLAUDECODE=1. `claude plugin validate gate-mod` passed (a types contract may not contain `export {}`).

G2 OBSERVED pass: row "v1 status-one | none [ Env ] [ Detach ] [ Inherit ] ... [-]" above the prompt. Press works by
  ctrl+x Tab then the Button's hotkey, and by a mouse click (SGR sequence sent through tmux). Desktop: not testable here.
G3 OBSERVED pass: $.process.run([<HOME>/.local/bin/improve,'env'],{env:{CLAUDECODE:''}}) -> "exit=0 CLAUDECODE=[]" (empty, not unset).
  Detach (python Popen start_new_session, stdin/out/err DEVNULL): call returned in 58 ms; child (sleep 40) wrote its file at
  1798753397, 30 s after /exit at 1798753367.
  Negative control: a shell `(sleep 8 ...) &` that keeps stdout open made the call take 8004 ms -> detach must close all stdio.
G4 OBSERVED pass: $.clock.every(30000) fired while idle (289430, 319440, 349448); $.fs.stat/$.fs.read of status.json under
  $HOME/.local/state (outside project gw/) with no permission prompt; /bin/sh call at session.start exit 0; row changed
  30115 ms after the file changed. Not tested: idle after a model turn, idle for hours, desktop.
  $.fs.stat returns {kind,size,mtimeMs,...}: no `version`; the mod compared mtimeMs (status.json's own `version` needs a read).
G5 not needed (G2, G4 pass). Event: `turn.start` (types: on("turn.start", ($,e,next)), e.turnId, e.agentId for subagents).
G6 OBSERVED pass (git marketplace over http, installed/cached mod): marketplace update + plugin update 0.1.0->0.2.0 ("Restart to
  apply changes"); 35 s later the row still v1; `/reload-plugins` -> "Reloaded: 1 plugin ..." and the row read v2; $.state kept the
  last press; session.start ran again ("raised for gate-mod (loaded later)"); the new timer picked up a later status change.
G11 OBSERVED pass: with no config.toml: no row, no ticks.log, module loaded, no ERROR/WARN line naming the mod. One DEBUG
  line "$.fs.stat (gate-mod): .../config.toml failed: ENOENT". The [ERROR] lines present are offline marketplace/install checks.
  Native Windows: not testable here.
G10 not run. Types: $.prompt.submit({text, consent?, asUser?, wait?}). consent = words (1-4096 chars) for the person's act
  (a press on the plugin's element, not a role="dismiss"/`action` Button; typed own command; $.ui.ask answer), once per act, no
  Stop/clear/resume since; then the turn "counts as the person's". Never stored; transcript only marks the prompt; not with
  wait:false. Without asUser the model reads it framed "The <plugin> plugin sent a message"; origin stays {kind:'plugin'}.
  => Section 7.8's transcript marker should not assume a plain user prompt; G10 must check the recorded shape.
Section 10 APIs vs types: all exist: $.ui.open({id,title}), $.ui.copy({text,surface}) (object, not a string), $.ui.resolve,
  $.ui.notify (unused by design), $.session.append (type "system" = model never reads), $.clock.every, $.fs.stat/read,
  $.process.run(argv,{env,timeoutMs<=600000}), $.process.hookEnv() (includes CLAUDE_CODE_SESSION_ID and CLAUDECODE),
  $.state (via atom/read/update; needs a `types` contract declared in plugin.json), $.prompt.submit+consent.
  `isInteractive` is on session.start's input. Only difference: no stat "version".
