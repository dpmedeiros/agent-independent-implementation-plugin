---
name: improvement-loop-setup
description: Set up the opt-in improvement loop that triages each Claude Code session in the background and prepares plugin fixes for `improve ship`. Run only when the user asks to set up the improvement loop; never start it on your own.
---

# Set up the improvement loop

The loop is for Claude Code on macOS, Linux or WSL2. The installer, `loop/install.py` at the plugin root, checks the platform itself and refuses elsewhere. Run it as `python3 "$plugin_root/loop/install.py"`, where `plugin_root` is this plugin's absolute root, three directories above this file.

1. Ask the user which directory holds their plugin and marketplace checkouts, unless they already said. Run `python3 "$plugin_root/loop/install.py" --discover --search <directory>`. It prints JSON with `marketplace`, `repos` and `installs`.
2. Show the user the marketplace, the repos, every `installs` entry (path and purpose), and this: After a Claude Code session with at least two user turns ends, a background Claude session reviews it, and improve review reviews your other sessions when you run it. Reviews use your tokens. Nothing is pushed until you run improve ship in your own terminal. Ask for one confirmation of all of it, and let them correct the list first.
3. After the user confirms, run `python3 "$plugin_root/loop/install.py" --repos <repo> ... --marketplace <marketplace> --yes` with the confirmed paths.
4. Report the files the installer wrote or left unchanged and any warning it prints. If it names missing requirements or refuses, nothing was installed: tell the user why, then start again from step 1 once they have fixed it. On Linux the requirements can include `bwrap` and `socat`, which Claude Code's sandbox needs for the loop's background sessions.

Tell the user to run `improve --help`. `python3 "$plugin_root/loop/install.py" --uninstall` removes the loop. The guide is `docs/improvement-loop.md` at the plugin root.
