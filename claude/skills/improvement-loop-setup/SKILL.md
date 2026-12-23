---
name: improvement-loop-setup
description: Set up the opt-in improvement loop that triages each Claude Code session in the background and prepares plugin fixes for `improve ship`. Run only when the user asks to set up the improvement loop; never start it on your own.
---

# Set up the improvement loop

Run the bundled [installer](../../loop/install.py) as `python3 "$plugin_root/loop/install.py"`, where `plugin_root` is this plugin's absolute root, two directories above this file.

1. Ask the user which directory holds their plugin and marketplace checkouts, unless they already said. Run `python3 "$plugin_root/loop/install.py" --discover --search <directory>`. Show the user the marketplace and repos it prints, and ask them to confirm or correct the list.
2. After the user confirms, run `python3 "$plugin_root/loop/install.py" --repos <repo> ... --marketplace <marketplace> --yes` with the confirmed paths.
3. Report the files the installer wrote or left unchanged and any warning it prints. If it names missing requirements, nothing was installed: tell the user what to install, then start again from step 1 once they confirm. On Linux these can include `bwrap` and `socat`, which Claude Code's sandbox needs for the loop's background sessions.

Tell the user that background sessions run sandboxed in the state directory's `runs/`, that `improve` lists prepared branches, `improve ship` pushes and merges them, and `python3 "$plugin_root/loop/install.py" --uninstall` removes the loop.
