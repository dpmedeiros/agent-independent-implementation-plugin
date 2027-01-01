"""Acceptance tests for the read-only pane: section 5 of docs/design/improvement-loop-reduction.md, with the upgrade
row of docs/design/improvement-loop-release-6.md (section 1).

Two seams are reachable offline with the standard library. The data is `improve --json`, run as a subprocess. The mod
is read as text, laid out as docs/design/improvement-loop-release-8.md lays it out: one module named in
hooks/hooks.json under `modules`, with its files under hooks/mod/. Reading text can't show that the pane draws, presses
or links correctly; that needs `claude plugin test` on a computer that runs hooks modules.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

from loop_sandbox import PLUGIN_ROOT  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, PLUGIN, ItemCommandTestCase, item_document, manifests_and_guide, merged_change, review_question,
)

SHA = "5" * 40
PULL_REQUEST_URL = "https://github.com/acme/widget-plugin/pull/41"
HOSTILE = "<script>alert(1)</script>\njavascript:alert(1)"
BAD_URLS = (
    "javascript:alert(1)", "http://github.com/acme/widget-plugin/pull/2", "JavaScript:https://github.com/a/b/pull/3",
    "https://github.com/a/b/pull/4\n<script>", 'https://github.com/a/b/pull/5"><script>', 7, None,
)


def pull_request(url, number=41):
    return {"number": number, "url": url, "state": "OPEN", "by_loop": True, "opened_at": "2026-12-20T10:00:00+00:00"}


def open_pull_request_item(number, url, **fields):
    return item_document(number, "waiting", reason="pull-request-open", change=merged_change(SHA),
                         pr=pull_request(url), **fields)


class PaneDataTests(ItemCommandTestCase):
    def pane_data(self):
        result = self.improve("--json")
        self.assertSucceeded(result)
        return json.loads(result.stdout)

    def add_to_state(self, *items, **document_fields):
        path = self.sandbox.state / "state.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["items"].update({str(item["id"]): item for item in items})
        document["next_id"] = max((int(number) for number in document["items"]), default=0) + 1
        document.update(document_fields)
        path.write_text(json.dumps(document), encoding="utf-8")

    def test_given_a_ready_fix_a_pull_request_and_a_finding_when_listed_then_each_row_has_what_the_pane_shows(self):
        # Given a fix with its quarantine ref, an item whose pull request is open, and a finding
        ready = self.list_fix(manifests_and_guide("1.2.4"), BRANCH)["id"]
        self.add_to_state(open_pull_request_item(50, PULL_REQUEST_URL), item_document(51))

        # When
        rows = {row["id"]: row for row in self.pane_data()["items"]}

        # Then number, label, state, repo and date, and what tells a ready fix from the other rows
        shown = ("label", "state", "reason", "repo")
        self.assertEqual([rows[ready][name] for name in shown], ["fix", "waiting", "ready-to-ship",
                                                                 PLUGIN])
        self.assertRegex(rows[ready]["date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual([rows[50][name] for name in shown], ["fix", "waiting", "pull-request-open",
                                                              PLUGIN])
        self.assertEqual([rows[51][name] for name in shown], ["finding", "open", None, PLUGIN])
        self.assertEqual(rows[51]["date"], "2026-12-20")
        self.assertIsNone(rows[51]["pr"])
        # and the link of the row with a pull request
        self.assertEqual(rows[50]["pr"].get("url"), PULL_REQUEST_URL)

    def test_given_pull_request_addresses_that_are_not_https_when_listed_then_only_the_https_one_is_a_link(self):
        # Given one good address among bad ones
        self.write_items(open_pull_request_item(1, PULL_REQUEST_URL), *(
            open_pull_request_item(number, url) for number, url in enumerate(BAD_URLS, 2)))

        # When
        rows = {row["id"]: row for row in self.pane_data()["items"]}

        # Then
        links = {number: (row["pr"] or {}).get("url") for number, row in rows.items()}
        self.assertEqual(links, {1: PULL_REQUEST_URL, **{number: None for number in range(2, 2 + len(BAD_URLS))}})

    def test_given_an_address_of_another_pull_request_number_when_listed_then_it_is_no_link(self):
        self.write_items(open_pull_request_item(1, PULL_REQUEST_URL), item_document(
            2, "waiting", reason="pull-request-open", change=merged_change(SHA),
            pr=pull_request(PULL_REQUEST_URL, 2)))

        rows = {row["id"]: row for row in self.pane_data()["items"]}

        self.assertEqual({number: row["pr"].get("url") for number, row in rows.items()},
                         {1: PULL_REQUEST_URL, 2: None})

    def test_given_hostile_text_in_an_item_when_listed_then_none_of_it_reaches_the_json(self):
        # Given every field a review or a transcript can write
        self.write_items(item_document(
            1, repo=HOSTILE, source=HOSTILE, summary=HOSTILE, reason=HOSTILE, detail=HOSTILE, files=[HOSTILE],
            brief={"place": HOSTILE, "change": HOSTILE}, question={**review_question(), "text": HOSTILE},
            sessions=[{"id": HOSTILE, "project": HOSTILE, "date": HOSTILE}]))

        # When
        data = self.pane_data()

        # Then
        self.assertEqual([row["id"] for row in data["items"]], [1])
        text = json.dumps(data)
        for fragment in ("<script", "javascript:", "alert("):
            self.assertNotIn(fragment, text)

    def test_given_each_label_when_the_hook_counts_them_then_the_json_gives_the_same_counts(self):
        # Given two open pull requests, two findings, one with an old item's question, and expired findings
        self.write_items(open_pull_request_item(1, PULL_REQUEST_URL), open_pull_request_item(2, PULL_REQUEST_URL),
                         item_document(3), item_document(4, question=review_question()))
        self.add_to_state(expired=[{"date": datetime.now(timezone.utc).date().isoformat(), "count": 3}])

        # When
        data = self.pane_data()
        hook = self.run_command("hooks/hook_start.py", env=self.hook_env())

        # Then
        labels = [row["label"] for row in data["items"]]
        self.assertEqual([labels.count(name) for name in ("fix", "finding")], [2, 2])
        self.assertEqual(data["expired"], 3)
        self.assertIn("2 pull requests open, 2 findings, 3 findings expired",
                      json.loads(hook.stdout)["systemMessage"])

    def test_given_pause_and_resume_as_the_pane_runs_them_when_listed_then_paused_follows(self):
        # Given the environment the mod gives its commands, and one recorded upgrade
        record = {"version": "1.2.4", "improvements": 2, "at": "2026-12-20T10:00:00+00:00"}
        self.write_items()
        self.add_to_state(upgrades={"widget-plugin@acme-market": record})

        # When / Then
        self.assertIs(self.pane_data()["paused"], False)
        self.assertSucceeded(self.improve("pause", CLAUDECODE=""))
        paused = self.pane_data()
        self.assertIs(paused["paused"], True)
        self.assertEqual(paused["upgrades"], [{"plugin": "widget-plugin@acme-market", **record}])
        self.assertSucceeded(self.improve("resume", CLAUDECODE=""))
        self.assertIs(self.pane_data()["paused"], False)


MOD = PLUGIN_ROOT / "hooks" / "mod"
MOD_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs")


def without_comments(text):
    """Drop block comments and whole-line comments, which may name what the mod must not do."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"(?m)^\s*//.*$", "", text)


class PaneFilesTests(unittest.TestCase):
    def sources(self):
        """The mod's own code by file name: not its tests, their fixtures or type declarations."""
        found = {
            path.relative_to(MOD).as_posix(): without_comments(path.read_text(encoding="utf-8"))
            for path in sorted(MOD.rglob("*"))
            if path.suffix in MOD_SUFFIXES and not re.search(r"\.test\.|\.d\.ts$|(^|/)fixtures\.", path.as_posix())
        }
        self.assertTrue(found, "hooks/mod/ holds no mod code")
        return found

    def code(self):
        return "\n".join(self.sources().values())

    def assertNowhere(self, patterns):
        for name, text in self.sources().items():
            for pattern in patterns:
                with self.subTest(file=name, pattern=pattern):
                    self.assertNotRegex(text, pattern)

    def test_given_the_reduced_design_when_the_mod_is_read_then_it_asks_for_no_ok(self):
        self.assertNowhere([r"your OK"])

    def test_given_the_plugin_when_claude_code_loads_it_then_one_module_under_hooks_mod_and_none_for_codex(self):
        modules = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8")).get("modules")

        self.assertEqual(len(modules or []), 1, "hooks/hooks.json names no single module")
        module = (PLUGIN_ROOT / "hooks" / modules[0]).resolve()
        self.assertTrue(module.is_file(), f"{modules[0]} does not exist")
        self.assertIn(MOD.resolve(), module.parents)
        codex = json.loads((PLUGIN_ROOT / "hooks" / "codex" / "hooks.json").read_text(encoding="utf-8"))
        self.assertNotIn("modules", codex)

    def test_given_the_mod_when_read_then_it_lists_pauses_resumes_and_shows_the_show_command(self):
        code = self.code()

        for word in ("--json", "pause", "resume"):
            self.assertRegex(code, rf"""["'`]{word}["'`]""")
        self.assertIn("improve show ", code)

    def test_given_the_mod_when_read_then_it_names_no_other_improve_command_and_no_other_launcher(self):
        # `fix` is also a label, so it is refused only as an argument of a process the mod runs.
        self.assertNowhere([
            r"""["'`](ship|review|dismiss|apply|clear|repos|timer|report|install|--commit|--detach|--seen)["'`]""",
            r"""\.process\.(run|spawn)\([^;]*["'`]fix["'`]""",
            r"\bimprove (?!(show|pause|resume|--json|repos add)\b)(ship|fix|review|dismiss|apply|clear|repos|timer|report)\b",
            r"\bchild_process\b", r"\bBun\.", r"\bDeno\.", r"""from\s+["']node:""",
        ])

    def test_given_an_item_of_a_repo_that_is_not_configured_when_drawn_then_a_fixed_sentence_says_how_to_add_it(self):
        code = self.code()

        # The mod reads the field, and no row without it may lose its show command.
        self.assertRegex(code, r"\brepo_configured\b")
        self.assertIn("improve show ", code)
        # The sentence names the command, and takes nothing from the JSON but the item's number.
        sentences = re.findall(r"""(["'`])((?:(?!\1)[^\n])*improve repos add(?:(?!\1)[^\n])*)\1""", code)
        self.assertTrue(sentences, "no fixed sentence names improve repos add")
        for _, sentence in sentences:
            self.assertLessEqual(set(re.findall(r"\$\{([^}]*)\}", sentence)), {"item.id"}, sentence)

    def test_given_a_fix_of_a_repo_that_is_not_configured_when_counted_then_the_counts_set_it_apart(self):
        counting = re.search(r"function counts\(.*?\n}\n", self.code(), flags=re.DOTALL)

        self.assertIsNotNone(counting, "the mod has no counts function")
        self.assertRegex(counting.group(0), r"(?i)repo_?configured|unconfigured")

    def test_given_the_mod_when_read_then_it_makes_no_network_call_and_starts_no_session(self):
        self.assertNowhere([
            r"\bfetch\s*\(", r"\bXMLHttpRequest\b", r"\bWebSocket\b", r"\bEventSource\b", r"\$\.(net|http)\b",
            r"\$\.prompt\b", r"\$\.agent", r"\$\.session\.(start|spawn|create|submit)\b",
        ])

    def test_given_the_mod_when_read_then_rows_are_text_nodes_with_no_markup_built_from_data(self):
        self.assertIn("<Text", self.code())
        self.assertNowhere([
            r"innerHTML|outerHTML|insertAdjacentHTML|dangerouslySetInnerHTML|document\.write", r"\beval\s*\(",
            r"new Function\b", r"<Markdown\b", r"""\son[a-z]+=["']""",
        ])

    def test_given_the_mod_when_read_then_it_links_only_to_https_addresses(self):
        self.assertIn("https:", self.code().replace("\\/", "/"))
        self.assertNowhere([r"(?i)\bhttp:", r"(?i)\bjavascript:", r"(?i)\b(file|data):/"])

    def test_given_an_upgrade_record_when_the_mod_words_it_then_it_uses_release_6_s_line(self):
        code = self.code()

        self.assertIn("is installed", code)
        self.assertIn("Restart this session to use it.", code)


if __name__ == "__main__":
    unittest.main()
