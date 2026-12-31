"""The improvement loop's only hook: `hooks/hooks.json` registers the SessionStart script and nothing ends a session."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "hooks"
LOOP_COMMAND = 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/hook_start.py"'


def registrations(event):
    config = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
    return [(group.get("matcher"), hook) for group in config["hooks"].get(event, []) for hook in group["hooks"]]


class LoopHookRegistrationTests(unittest.TestCase):
    def test_given_the_hook_config_when_read_then_session_start_runs_the_loop_script_without_a_matcher(self):
        # When
        found = registrations("SessionStart")

        # Then
        self.assertEqual([(None, {"type": "command", "command": LOOP_COMMAND, "timeout": 10})], found)

    def test_given_the_hook_config_when_read_then_the_loop_script_exists(self):
        self.assertTrue((HOOKS / "hook_start.py").is_file())

    def test_given_the_hook_config_when_read_then_no_session_end_hook_is_registered_and_its_script_is_gone(self):
        self.assertEqual([], registrations("SessionEnd"))
        self.assertFalse((HOOKS / "hook_end.py").exists())

    def test_given_the_hook_config_when_read_then_the_routing_registrations_stay_beside_the_loop_hook(self):
        # Then: the loop adds SessionStart and leaves the routing hook on prompt submission and review commands.
        for event in ("UserPromptSubmit", "UserPromptExpansion"):
            with self.subTest(event=event):
                commands = [hook["command"] for _, hook in registrations(event)]
                self.assertEqual(1, len(commands))
                self.assertIn("hooks/routing.py", commands[0])


if __name__ == "__main__":
    unittest.main()
