---
name: improvement-loop-setup
description: Set up the opt-in improvement loop, which reviews your Claude Code sessions when you run improve review, or every 15 minutes through an optional timer, and prepares plugin fixes for `improve ship`. Run only when the user asks to set up the improvement loop; never start it on your own.
---

# Set up the improvement loop

The loop is for Claude Code on macOS, Linux or WSL2. The installer, `loop/install.py` at the plugin root, checks the platform itself and refuses elsewhere. Run it as `python3 "$plugin_root/loop/install.py"`, where `plugin_root` is this plugin's absolute root, three directories above this file.

1. Ask the user which directory holds their plugin and marketplace checkouts, unless they already said. Run `python3 "$plugin_root/loop/install.py" --discover --search <directory>`. It prints JSON with `marketplace`, `repos` and `installs`.
2. Show the user the marketplace, the repos, every `installs` entry (path and purpose; the `claude_dir` entry names the directory where Claude Code keeps their sessions), and this: If you install the timer, every 15 minutes it starts a background Claude session to review each Claude Code session you have left for two hours whose repos got commits, at most 2 each time and 10 a day. Without the timer, reviews run only when you run improve review. Reviews use your tokens. Nothing is pushed until you run improve ship. On macOS, show this instead: Reviews run only when you run improve review; the timer isn't available on macOS yet. Reviews use your tokens. Nothing is pushed until you run improve ship. Ask for one confirmation of all of it, and let them correct the list first.
3. On Linux and WSL2, ask whether to install the timer. Say that it needs a systemd user manager (on WSL2, systemd turned on in `/etc/wsl.conf`) and that a login kept in an environment variable, such as `ANTHROPIC_API_KEY`, doesn't reach it. Don't ask on macOS, which has no timer yet.
4. After the user confirms, run `python3 "$plugin_root/loop/install.py" --repos <repo> ... --marketplace <marketplace> --yes` with the confirmed paths, and add `--timer` when the user said yes to the timer. The loop may already be installed: run the same steps. The installer keeps the repos already configured and adds the new ones.
5. Report the files the installer wrote or left unchanged and any warning it prints. If it names missing requirements or refuses, nothing was installed: tell the user why, then start again from step 1 once they have fixed it. On Linux the requirements can include `bwrap` and `socat`, which Claude Code's sandbox needs for the loop's reviews. If the installer exits 1 with `the loop is installed, but the timer isn't`, the loop works and reviews run by hand; tell the user the reason it printed and that `improve timer on` installs the timer once they have fixed it.

Tell the user to run `improve --help`. `python3 "$plugin_root/loop/install.py" --uninstall` removes the loop and the timer. The guide is `docs/improvement-loop.md` at the plugin root.
