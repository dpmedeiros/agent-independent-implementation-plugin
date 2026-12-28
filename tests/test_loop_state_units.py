"""The improvement loop's config writer, item rules, sanitizer, run-lock content and loop-file check, as modules."""

import contextlib
from datetime import date, datetime, time, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import tomllib
import unittest
from unittest import mock

from test_loop_units import commit_all, git, isolated_environment, load, make_temp_dir


CONFIG_REFUSAL = "config.toml has a value improve can't rewrite: "
AWKWARD_STRINGS = {
    "empty": "",
    "double quotes": 'say "hello"',
    "single quotes": "it's '''quoted'''",
    "backslashes": "C:\\new\\table\\",
    "comment and brackets": "a # b [c] = d",
    "newline, carriage return and tab": "one\ntwo\r\nthree\tfour",
    "every C0 control": "".join(chr(code) for code in range(0x20)),
    "DEL": "before\x7fafter",
    "C1 controls": "\x80\x85\x9f",
    "non-ASCII": "caf\u00e9 \u65e5\u672c\u8a9e",
    "line separators": "a\u2028b\u2029c",
    "outside the basic plane": "\U0001f600",
}


class ConfigDumpTests(unittest.TestCase):
    def assert_round_trips(self, document):
        text = load("config").dump(document)
        # Compared as JSON, because Python's True == 1 would hide a boolean written as an integer.
        self.assertEqual(json.dumps(tomllib.loads(text), sort_keys=True), json.dumps(document, sort_keys=True), text)

    def test_given_each_supported_type_when_dumped_then_the_text_parses_back_to_the_same_document(self):
        documents = {
            "no keys": {},
            "string": {"model": "sample-model"},
            "integers": {"zero": 0, "one": 1, "negative": -5, "large": 2**40},
            "booleans": {"paused": True, "enabled": False},
            "arrays of strings": {"repos": ["/work/a", "/work/b"], "empty": []},
            "repo table": {"repo": {"/work/a": {"key": "a", "limit": 3, "local": True, "hold": ["Mon-Fri"]}}},
        }
        for name, document in documents.items():
            with self.subTest(case=name):
                self.assert_round_trips(document)

    def test_given_awkward_text_when_dumped_as_a_value_then_it_survives(self):
        for name, text in AWKWARD_STRINGS.items():
            with self.subTest(case=name):
                self.assert_round_trips({
                    "model": text, "repos": [text, "plain"],
                    "repo": {"/work/a": {"key": text, "hold": ["plain", text]}},
                })

    def test_given_awkward_text_when_dumped_as_a_key_or_repo_path_then_it_survives(self):
        for name, text in {**AWKWARD_STRINGS, "dots": "a.b.c", "spaces": " two words "}.items():
            with self.subTest(case=name):
                self.assert_round_trips({text: "top", "repo": {text: {"key": "a", text: "nested"}}})

    def test_given_a_key_that_ends_with_a_newline_when_dumped_then_it_survives(self):
        # Then: written without quotes, the key would leave a file that no longer parses.
        self.assert_round_trips({"foo\n": "top", "repo": {"/work/a": {"key": "a", "bar\n": "nested"}}})

    def test_given_repo_tables_when_dumped_then_each_has_its_own_quoted_header(self):
        # When
        text = load("config").dump({"repo": {"/work/plugin-a": {"key": "a"}, "/work/b.c": {"key": "b"}}})

        # Then
        headers = [line.strip() for line in text.splitlines() if line.startswith("[")]
        self.assertCountEqual(headers, ['[repo."/work/plugin-a"]', '[repo."/work/b.c"]'])

    def test_given_top_level_keys_after_the_repo_tables_when_dumped_then_they_stay_at_the_top_level(self):
        # Then: written in dictionary order, these would land inside the last [repo] table.
        self.assert_round_trips({"repo": {"/work/a": {"key": "a"}}, "model": "sample", "repos": ["/work/a"]})

    def test_given_unknown_keys_of_supported_types_when_a_file_is_rewritten_then_they_survive(self):
        # Given
        source = ('my_flag = true\nmy_count = 7\n"my key" = "x"\nmy_list = ["p", "q"]\nrepos = ["/work/a"]\n\n'
                  '[repo."/work/a"]\nkey = "a"\nmy_note = "keep"\n')

        # Then
        self.assert_round_trips(tomllib.loads(source))

    def test_given_an_unsupported_top_level_value_when_dumped_then_the_error_names_its_key(self):
        cases = {
            "float": 1.5,
            "date": date(2026, 12, 23),
            "time": time(9, 30),
            "date and time": datetime(2026, 12, 23, 9, 30, tzinfo=timezone.utc),
            "mixed array": ["text", 3],
            "array of integers": [1, 2],
            "nested array": [["text"]],
            "array of tables": [{"name": "x"}],
            "table outside repo": {"name": "x"},
        }
        config = load("config")
        for name, value in cases.items():
            with self.subTest(case=name):
                # When
                with self.assertRaises(config.ConfigError) as raised:
                    config.dump({"model": "sample", "odd_key": value})

                # Then
                self.assertEqual(str(raised.exception), CONFIG_REFUSAL + "odd_key")

    def test_given_an_unsupported_value_in_a_repo_table_when_dumped_then_the_error_names_its_key(self):
        config = load("config")
        cases = {"float": 1.5, "date": date(2026, 12, 23), "nested table": {"name": "x"}, "mixed array": ["text", 3]}
        for name, value in cases.items():
            with self.subTest(case=name):
                # When
                with self.assertRaises(config.ConfigError) as raised:
                    config.dump({"repo": {"/work/a": {"key": "a", "odd_key": value}}})

                # Then
                self.assertTrue(str(raised.exception).startswith(CONFIG_REFUSAL), raised.exception)
                self.assertIn("odd_key", str(raised.exception))


class ConfigLoadTests(unittest.TestCase):
    def setUp(self):
        self.state = make_temp_dir(self)
        self.path = self.state / "config.toml"

    def test_given_no_file_when_loaded_then_none_is_returned_and_nothing_is_created(self):
        # When
        result = load("config").load(self.state)

        # Then
        self.assertIsNone(result)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_given_a_dumped_document_when_loaded_then_it_is_returned(self):
        # Given
        config = load("config")
        document = {"model": "caf\u00e9", "repos": ["/work/a"], "repo": {"/work/a": {"key": "a", "hold": []}}}
        self.path.write_text(config.dump(document), encoding="utf-8")

        # When
        result = config.load(self.state)

        # Then
        self.assertEqual(result, document)

    def test_given_an_empty_file_when_loaded_then_it_is_an_empty_document_not_an_absent_one(self):
        # Given
        self.path.touch()

        # When / Then
        self.assertEqual(load("config").load(self.state), {})

    def test_given_a_file_that_does_not_parse_when_loaded_then_a_config_error_is_raised_and_the_file_is_kept(self):
        config = load("config")
        cases = {"syntax": b"repos = [", "duplicate key": b"a = 1\na = 2\n", "not UTF-8": b'model = "\xff"\n'}
        for name, content in cases.items():
            with self.subTest(case=name):
                # Given
                self.path.write_bytes(content)

                # When
                with self.assertRaises(config.ConfigError):
                    config.load(self.state)

                # Then
                self.assertEqual(self.path.read_bytes(), content)


class ConfigRewriteTests(unittest.TestCase):
    """The design's 6.2: a rewrite never drops a value it can't represent, and never lists a repo twice."""

    def setUp(self):
        self.state = make_temp_dir(self)
        self.path = self.state / "config.toml"

    def test_given_a_repo_key_that_is_not_a_table_when_state_is_loaded_then_it_is_refused_and_nothing_is_written(self):
        head = 'installed_at = "2026-01-01T00:00:00+00:00"\nrepos = ["/work/a"]\n'
        cases = {"text": 'repo = "keep me"\n', "array of tables": '[[repo]]\nship = "merge"\n'}
        config, state = load("config"), load("state")
        for name, text in cases.items():
            with self.subTest(case=name):
                # Given
                self.path.write_text(head + text, encoding="utf-8")

                # When
                with self.assertRaises(config.ConfigError) as raised:
                    with state.transaction(self.state):
                        pass

                # Then
                self.assertEqual(str(raised.exception), CONFIG_REFUSAL + "repo")
                self.assertEqual(self.path.read_text(encoding="utf-8"), head + text)
                self.assertFalse((self.state / "state.json").exists())

    def test_given_configured_repos_that_are_not_all_text_when_a_repo_is_installed_then_it_is_refused(self):
        # Given
        install = load("install")
        existing = {"repos": ["/work/a", 1], "marketplace": "/work/market"}

        # When
        with self.assertRaises(install.InstallError) as raised:
            install.config_text(existing, [Path("/work/b")], Path("/work/market"))

        # Then
        self.assertEqual(str(raised.exception), CONFIG_REFUSAL + "repos")

    def test_given_a_configured_path_spelled_differently_when_it_is_installed_again_then_it_is_listed_once(self):
        install = load("install")
        for spelling in ("/work/a/", "/work//a", "/work/./a"):
            with self.subTest(spelling=spelling):
                # When
                text = install.config_text({"repos": [spelling]}, [Path("/work/a"), Path("/work/b")], Path("/work/m"))

                # Then
                self.assertEqual([Path(path) for path in tomllib.loads(text)["repos"]],
                                 [Path("/work/a"), Path("/work/b")])


class OptionalMarketplaceTests(unittest.TestCase):
    """K6 of Release 4.3: a configuration may name no marketplace."""

    def test_given_no_marketplace_when_a_repo_is_added_then_none_is_written_and_one_already_there_stays(self):
        config = load("config")
        for name, existing, expected in (("none", {}, None), ("one", {"marketplace": "/work/market"}, "/work/market")):
            with self.subTest(configured=name):
                # When
                document = tomllib.loads(config.dump(config.with_install(existing, ["/work/a"], None)))

                # Then
                self.assertEqual((document["repos"], document.get("marketplace")), (["/work/a"], expected))

    def test_given_no_marketplace_when_the_installer_picks_its_targets_then_the_repos_are_enough(self):
        # Given a folder to search that holds no marketplace
        root, install = make_temp_dir(self), load("install")
        options = install.parse_arguments(["--repos", str(root / "a"), "--search", str(root)])

        # When
        try:
            targets = install.resolve_targets(options)
        except install.InstallError as refusal:
            self.fail(f"it was refused: {refusal}")

        # Then
        self.assertEqual(targets, ([root / "a"], None))

    def test_given_no_marketplace_when_ship_checks_it_then_there_is_no_problem(self):
        self.assertIsNone(load("improve").marketplace_problem({"repos": ["/work/a"]}))


class ReposCommandLineTests(unittest.TestCase):
    """K3 to K5 of Release 4.3: how `improve repos` parses, and where it may run."""

    def parse(self, *arguments):
        cli = load("cli")
        try:
            return cli.parse(list(arguments))
        except cli.UsageError as refusal:
            self.fail(f"{arguments} was refused: {refusal}")

    def test_given_each_form_when_parsed_then_it_is_a_command_of_its_own(self):
        commands = [self.parse(*arguments).command for arguments in
                    (("repos",), ("repos", "add", "/work/a"), ("repos", "remove", "/work/a"))]
        self.assertEqual(len(set(commands)), 3, commands)
        self.assertEqual(self.parse("repos", "--help").command, "help")

    def test_given_arguments_that_fit_no_form_when_parsed_then_the_first_that_does_not_fit_is_named(self):
        cli = load("cli")
        cases = {("repos", "list"): "list", ("repos", "--json"): "--json", ("repos", "add"): "repos add",
                 ("repos", "remove"): "repos remove", ("repos", "add", "/work/a", "/work/b"): "/work/b",
                 ("repos", "remove", "/work/a", "--yes"): "--yes"}
        for arguments, named in cases.items():
            with self.subTest(arguments=arguments):
                with self.assertRaises(cli.UsageError) as refused:
                    cli.parse(list(arguments))
                self.assertIn(named, str(refused.exception))
                self.assertIn("run `improve --help` for usage", str(refused.exception))

    def test_given_an_agent_session_when_a_form_is_asked_for_then_only_the_list_may_go_on(self):
        cli = load("cli")
        cases = ((["repos"], None), (["repos", "add", "/work/a"], 2), (["repos", "remove", "/work/a"], 2))
        for arguments, code in cases:
            with self.subTest(arguments=arguments):
                errors = io.StringIO()
                with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}), contextlib.redirect_stderr(errors):
                    self.assertEqual(cli.gate(arguments), code)
                self.assertNotIn("unknown argument", errors.getvalue())

    def test_given_the_help_when_read_then_it_lists_each_form(self):
        cli = load("cli")
        text = cli.help_text(cli.parse(["help"]))
        for form in ("improve repos", "improve repos add <path>", "improve repos remove <path>"):
            with self.subTest(form=form):
                self.assertRegex(text, rf"(?m)^  {re.escape(form)}(?:  |$)")


class TrailingNewlineTests(unittest.TestCase):
    """A name, date or hash followed by a newline isn't a valid one."""

    ITEM = {
        "id": 1, "state": "waiting", "reason": None, "repo": "plugin-a", "replies": [], "pr": None, "question": None,
        "sessions": [{"id": "s1", "project": "plugin-a", "date": "2026-12-20"}],
        "change": {"branch": "auto-improve/plugin-a-1", "head": "a" * 40, "check": None},
    }

    def test_given_stored_values_that_end_with_a_newline_when_the_status_is_made_then_none_is_shown(self):
        # Given
        state = load("state")
        session = self.ITEM["sessions"][0]
        cases = {
            "repo": {"repo": "plugin-a\n"}, "head": {"change": {**self.ITEM["change"], "head": "a" * 40 + "\n"}},
            "date": {"sessions": [{**session, "date": "2026-12-20\n"}]},
        }
        for name, changes in cases.items():
            with self.subTest(field=name):
                # When / Then
                self.assertIsNotNone(state.status_item(self.ITEM)[name])
                self.assertIsNone(state.status_item({**self.ITEM, **changes})[name])

    def test_given_a_session_id_that_ends_with_a_newline_when_checked_then_it_is_not_safe(self):
        common = load("common")
        self.assertTrue(common.is_safe_session_id("s1"))
        self.assertFalse(common.is_safe_session_id("s1\n"))

    def test_given_an_item_id_that_ends_with_a_newline_when_parsed_then_it_is_refused(self):
        cli = load("cli")
        for command in ("show", "dismiss"):
            with self.subTest(command=command):
                self.assertEqual(cli.parse([command, "7"]).number, 7)
                with self.assertRaises(cli.UsageError):
                    cli.parse([command, "7\n"])

    def test_given_help_before_a_command_when_parsed_then_it_is_that_commands_help(self):
        """The help says `--help` works anywhere."""
        cli = load("cli")
        for flag in ("-h", "--help"):
            for command, expected in (("ship", "ship-help"), ("show", "help"), ("dismiss", "help")):
                with self.subTest(flag=flag, command=command):
                    self.assertEqual(cli.parse([flag, command]).command, expected)

    def test_given_an_item_id_too_long_for_a_number_when_parsed_then_it_is_a_usage_error(self):
        """Python refuses to convert more than 4,300 digits."""
        cli = load("cli")
        for command in ("show", "dismiss"):
            with self.subTest(command=command), self.assertRaises(cli.UsageError):
                cli.parse([command, "9" * 5000])


class MovedHeadTests(unittest.TestCase):
    def test_given_a_tested_change_when_ship_records_a_new_head_then_the_old_test_result_is_dropped(self):
        """R1-46: a test result belongs to one commit."""
        # Given
        state = load("state")
        item = state.new_item(state.new_document())
        item["change"] = state.new_change("auto-improve/a-1", "a" * 40, None, {"ran": None, "result": "42 passed"})

        # When
        state.record_outcome(item, state="waiting", reason="commit-changed", head="b" * 40)

        # Then
        self.assertEqual(item["change"]["head"], "b" * 40)
        self.assertIsNone(item["change"]["tests"])


class ReconcileContainmentTests(unittest.TestCase):
    """R1-35: an error part way through one repo undoes that repo's changes and touches no other."""

    def setUp(self):
        root = make_temp_dir(self)
        isolated_environment(self, root)
        self.state = root / "state"
        self.state.mkdir()
        self.repos = {name: self.create_repo(root / name) for name in ("one", "two")}
        listed = json.dumps([str(repo) for repo in self.repos.values()])
        (self.state / "config.toml").write_text(f"repos = {listed}\n", encoding="utf-8")

    def create_repo(self, repo):
        """A checkout one commit ahead of origin/main, with one prepared fix."""
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        commit_all(repo, "base")
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        commit_all(repo, "fix")
        self.prepare(repo, "old")
        return repo

    @staticmethod
    def prepare(repo, suffix):
        git(repo, "update-ref", f"refs/improvement-loop/quarantine/{repo.name}/{suffix}", "HEAD")

    def reconcile(self):
        """Load, reconcile and save. Return the stored document and the repos that couldn't be read."""
        with load("state").transaction(self.state) as loaded:
            load("reconcile").apply(loaded)
        return json.loads((self.state / "state.json").read_text(encoding="utf-8")), loaded.unreadable

    def test_given_an_error_on_a_repos_second_new_item_when_reconciled_then_only_that_repo_is_put_back(self):
        # Given an existing item in each repo, then a moved head and two new fixes in one and a new fix in two.
        before, _ = self.reconcile()
        one, two = self.repos.values()
        commit_all(one, "more")
        for repo, suffix in ((one, "old"), (one, "new-a"), (one, "new-b"), (two, "new-c")):
            self.prepare(repo, suffix)
        refs = load("refs")
        read_date, dated = refs.commit_date, []

        def fail_on_second(repo, sha):
            dated.append(repo.name)
            if repo.name == "one" and dated.count("one") == 2:
                raise RuntimeError("refused for the test")
            return read_date(repo, sha)

        # When
        with mock.patch.object(refs, "commit_date", fail_on_second):
            after, unreadable = self.reconcile()

        # Then
        self.assertEqual(dated.count("one"), 2, "the error was not raised on the second new item")
        self.assertEqual(unreadable, ["one"])
        self.assertEqual({number: after["items"][number] for number in before["items"]}, before["items"])
        self.assertEqual({number: item["repo"] for number, item in after["items"].items() if number not in
                          before["items"]}, {"3": "two"})
        self.assertEqual(after["next_id"], 4)
        log = (self.state / "logs" / "worker.log").read_text(encoding="utf-8")
        self.assertIn("refused for the test", log)
        self.assertIn("one", log)

        # When the error is gone, then the repo catches up.
        after, unreadable = self.reconcile()
        self.assertEqual(unreadable, [])
        self.assertEqual({number: item["repo"] for number, item in after["items"].items()},
                         {"1": "one", "2": "two", "3": "two", "4": "one", "5": "one"})
        self.assertEqual(after["items"]["1"]["reason"], "commit-changed")


class SanitizeTests(unittest.TestCase):
    # The first and last character of each removed range. Newline and tab, inside C0, have their own tests.
    REMOVED = "\x00\x08\x0b\x0c\x0d\x1b\x1f\x7f\x80\x85\x9f\u202a\u202e\u2066\u2069"
    # The characters just outside those ranges.
    KEPT = "\x20\x7e\xa0\u2029\u202f\u2070"
    # One or both ends of each other range Unicode calls default-ignorable: a character that displays nothing.
    IGNORABLE = (
        0xAD, 0x34F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180E, 0x180F, 0x2061, 0x2065, 0x206A, 0x206F, 0x3164,
        0xFE00, 0xFE0F, 0xFFA0, 0xFFF0, 0xFFF8, 0x1BCA0, 0x1BCA3, 0x1D173, 0x1D17A, 0xE0080, 0xE01EF, 0xE0FFF)

    def test_given_control_and_bidirectional_characters_when_sanitized_then_both_modes_remove_them(self):
        for multiline in (False, True):
            for character in self.REMOVED:
                with self.subTest(character=f"U+{ord(character):04X}", multiline=multiline):
                    self.assertEqual(load("state").sanitize(f"a{character}b", multiline), "ab")

    def test_given_direction_marks_when_printed_then_none_reaches_the_terminal(self):
        for mark, form in (("\u200e", "<U+200E>"), ("\u200f", "<U+200F>"), ("\u061c", "<U+061C>")):
            with self.subTest(mark=form):
                state = load("state")
                self.assertEqual([state.sanitize(f"a{mark}b", multiline) for multiline in (False, True)], ["ab", "ab"])
                self.assertEqual(state.visible(f"a{mark}b"), f"a{form}b")

    def test_given_characters_that_show_nothing_when_printed_then_a_diff_shows_them_and_other_text_drops_them(self):
        for code in (0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0xE0000, 0xE0041, 0xE007F):
            with self.subTest(character=f"U+{code:04X}"):
                state, text = load("state"), f"a{chr(code)}b"
                self.assertEqual([state.sanitize(text, multiline) for multiline in (False, True)], ["ab", "ab"])
                self.assertEqual(state.visible(text), f"a<U+{code:04X}>b")

    def test_given_any_other_ignorable_character_when_printed_then_a_diff_shows_it_and_other_text_drops_it(self):
        """R1-71."""
        for code in self.IGNORABLE:
            with self.subTest(character=f"U+{code:04X}"):
                state, text = load("state"), f"a{chr(code)}b"
                self.assertEqual([state.sanitize(text, multiline) for multiline in (False, True)], ["ab", "ab"])
                self.assertEqual(state.visible(text), f"a<U+{code:04X}>b")

    def test_given_letters_ideographs_and_emoji_when_printed_then_they_stay(self):
        state = load("state")
        text = "r\u00e9sum\u00e9 e\u0301 \u624b\u9806 \ud55c\uae00 \u1780 \u1820 \u2764 \U0001f600"
        self.assertEqual([state.sanitize(text), state.sanitize(text, True), state.visible(text)], [text] * 3)

    def test_given_characters_next_to_the_removed_ranges_when_sanitized_then_both_modes_keep_them(self):
        for multiline in (False, True):
            for character in self.KEPT:
                with self.subTest(character=f"U+{ord(character):04X}", multiline=multiline):
                    text = f"a{character}b"
                    self.assertEqual(load("state").sanitize(text, multiline), text)

    def test_given_lone_surrogates_when_sanitized_then_both_modes_remove_them_and_keep_their_neighbours(self):
        """R1-36: a lone surrogate can't be encoded, so printing it would fail."""
        for multiline in (False, True):
            for surrogate in "\ud800\udbff\udc00\udfff":
                with self.subTest(character=f"U+{ord(surrogate):04X}", multiline=multiline):
                    text = f"\ud7ff{surrogate}\ue000\U0001f600"
                    self.assertEqual(load("state").sanitize(text, multiline), "\ud7ff\ue000\U0001f600")

    def test_given_newlines_and_tabs_when_sanitized_as_multiline_then_they_are_kept(self):
        # Given
        text = "one\n\n\ttwo\tthree\nfour"

        # When / Then
        self.assertEqual(load("state").sanitize(text, multiline=True), text)

    def test_given_newlines_and_tabs_when_sanitized_by_default_then_each_run_becomes_one_space(self):
        cases = {
            "one\ntwo": "one two",
            "one\ttwo": "one two",
            "one\n\n\t\ntwo\t\tthree": "one two three",
            "one\r\ntwo": "one two",
            "one  two": "one  two",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(load("state").sanitize(text), expected)

    def test_given_an_escape_sequence_when_sanitized_then_only_its_printable_part_is_left(self):
        self.assertEqual(load("state").sanitize("\x1b[31mred\x1b[0m"), "[31mred[0m")


class ReasonTextTests(unittest.TestCase):
    EXPECTED = {
        "ready-to-ship": "ready to ship",
        "pull-request-open": "pull request open",
        "protected-path": "changes a protected path",
        "outside-allowlist": "changes files you merge yourself",
        "instruction-text": "changes a plugin's or skill's instructions",
        "gate-changes-requested": "the separate review asked for changes",
        "revised": "revised; needs your OK",
        "commit-changed": "changed since your OK",
        "rebase-conflict": "conflicts with the default branch",
        "checks-failed": "checks failed",
        "no-tests-ran": "no tests ran",
        "github-blocked": "GitHub won't merge it yet",
        "push-failed": "push failed",
        "marketplace-moved": "the marketplace moved this plugin",
        "waiting-for-checks": "waiting for checks",
        "held": "held by the repo's hold window",
        "privacy": "contains private text",
        "ci-config": "changes CI or git configuration",  # H8 of Release 4.2
        "too-large": "too large to check",  # R3-20
        "no-github-repo": "no GitHub repo: apply it yourself",
        "marketplace-not-updated": "merged; marketplace not updated",
        "marketplace-protected": "merged; the marketplace branch is protected",
        "upgrade-failed": "merged; plugin update failed",
        "shipped": "merged",
        "pushed": "pushed to origin; merge it there",  # H3 of Release 4.2
        "owner-must-pin": "merged; the marketplace owner must update it",
        "gone": "removed outside the loop",
    }

    def test_given_the_reason_texts_when_read_then_they_are_exactly_the_designs_codes_and_texts(self):
        # Given the design's table is Markdown, so backticks in a text may be its formatting.
        texts = {code: text.replace("`", "") for code, text in load("state").REASON_TEXTS.items()}

        # Then
        self.assertEqual(texts, {code: text.replace("`", "") for code, text in self.EXPECTED.items()})


def make_item(state, *, change=False, question=None, kind="finding"):
    """An item as the design's 6.4 shows it, with the parts the label and the listing may depend on."""
    head = "a" * 40
    return {
        "id": 7, "token": "3f9c02ab", "kind": kind, "state": state, "reason": None, "detail": None, "repo": "plugin-a",
        "source": "skills/x/SKILL.md", "count": 1, "summary": "A problem.",
        "sessions": [{"id": "session-1", "project": "plugin-a", "date": "2026-12-20"}],
        "question": question,
        "change": {"branch": "auto-improve/plugin-a-1", "head": head, "check": None, "shown": None, "tests": None,
                   "gate": None} if change else None,
        "approval": None, "pr": None, "delivery": None, "replies": [],
        "created": "2026-12-20T10:00:00+00:00", "updated": "2026-12-20T10:00:00+00:00",
    }


def review_question(answered):
    return {"text": "Which flag?", "choices": None, "origin": "review", "answered": answered}


def loop_question(answered=False):
    return {"text": "Add plugin-b to the loop?", "choices": ["yes", "no"], "origin": "loop", "answered": answered}


HEAD = "a" * 40
MERGE_CODES = ("protected-path", "outside-allowlist")
CHECK_DETAILS = {"ready": None, "protected-path": "changes guard hook hooks/read_gate.py",
                 "outside-allowlist": "changes src/app.py, which doesn't merge by itself",
                 "privacy": "credential in docs/x.txt", "ci-config": ".github/workflows/ci.yml",
                 "too-large": "git printed more than 64 MiB"}


def make_check(status, **changes):
    """A stored check of the item's head, made with the current rules. A None in `changes` leaves its field out."""
    check = {"sha": HEAD, "status": status, "detail": CHECK_DETAILS[status], "github_only": False, "rules": 4,
             **changes}
    return {name: value for name, value in check.items() if name not in changes or value is not None}


class ApplyCheckTests(unittest.TestCase):
    """The transitions of the design's 8.7 (R1-4), through state.apply_check(item, check, published)."""

    def after(self, state, reason, status, published=False, detail="earlier"):
        """Apply a check to an item and return its state, reason and detail."""
        item = {**make_item(state, change=True), "reason": reason, "detail": detail}
        check = make_check(status)
        load("state").apply_check(item, check, published)
        self.assertEqual(item["change"]["check"], check)
        return item["state"], item["reason"], item["detail"]

    def test_given_an_item_ready_or_held_back_when_a_check_is_applied_then_the_check_decides_its_reason(self):
        for state in ("waiting", "approved"):
            for reason in ("ready-to-ship", *MERGE_CODES):
                for status in ("ready", *MERGE_CODES):
                    with self.subTest(state=state, before=reason, check=status):
                        earlier = None if reason == "ready-to-ship" else "earlier"
                        expected = "ready-to-ship" if status == "ready" else status
                        self.assertEqual(self.after(state, reason, status, detail=earlier),
                                         (state, expected, CHECK_DETAILS[status]))

    def test_given_a_blocked_item_when_a_check_no_longer_blocks_then_it_waits_for_what_the_check_says(self):
        for reason in ("privacy", "ci-config", "too-large"):
            for status in ("ready", *MERGE_CODES):
                with self.subTest(before=reason, check=status):
                    expected = "ready-to-ship" if status == "ready" else status
                    self.assertEqual(self.after("blocked", reason, status),
                                     ("waiting", expected, CHECK_DETAILS[status]))

    def test_given_an_item_with_another_reason_when_a_check_is_applied_then_the_reason_stays(self):
        for reason in ("pull-request-open", "commit-changed", "instruction-text", "gate-changes-requested",
                       "checks-failed", "revised"):
            for status in ("ready", *MERGE_CODES):
                with self.subTest(before=reason, check=status):
                    self.assertEqual(self.after("waiting", reason, status), ("waiting", reason, "earlier"))

    def test_given_an_item_no_check_moves_when_a_check_is_applied_then_only_the_check_is_stored(self):
        for state in ("open", "revising", "shipping", "merged", "done", "dismissed"):
            for status in ("ready", *MERGE_CODES):
                with self.subTest(state=state, check=status):
                    self.assertEqual(self.after(state, None, status), (state, None, "earlier"))

    def test_given_an_item_held_back_when_a_check_blocks_it_then_only_an_unpublished_one_is_blocked(self):
        for reason in MERGE_CODES:
            for status in ("privacy", "ci-config", "too-large"):
                with self.subTest(before=reason, check=status):
                    self.assertEqual(self.after("waiting", reason, status),
                                     ("blocked", status, CHECK_DETAILS[status]))
                    self.assertEqual(self.after("waiting", reason, status, published=True),
                                     ("waiting", reason, "earlier"))


class CurrentCheckTests(unittest.TestCase):
    """A stored check counts only at the change's head and under the current rules."""

    def item(self, check, state="waiting"):
        item = make_item(state, change=True)
        item["change"]["check"] = check
        return item

    def test_given_a_check_of_this_head_and_these_rules_when_read_then_it_is_current_and_not_due(self):
        for status in ("ready", *MERGE_CODES):
            with self.subTest(status=status):
                state, check = load("state"), make_check(status)
                self.assertEqual(state.current_check(self.item(check)), check)
                self.assertIs(state.check_is_due(self.item(check)), False)

    def test_given_a_check_that_is_missing_or_made_otherwise_when_read_then_it_is_absent_and_due(self):
        cases = {
            "none stored": None,
            "no rules": make_check("ready", rules=None),
            "null rules": {**make_check("ready"), "rules": None},
            "much older rules": make_check("ready", rules=1),
            "older rules": make_check("ready", rules=3),
            "later rules": make_check("ready", rules=5),
            "rules as text": make_check("ready", rules="4"),
            "another head": make_check("ready", sha="b" * 40),
        }
        for name, check in cases.items():
            for item_state in ("waiting", "approved", "blocked"):
                with self.subTest(check=name, state=item_state):
                    state, item = load("state"), self.item(check, item_state)
                    self.assertIsNone(state.current_check(item))
                    self.assertIs(state.check_is_due(item), True)

    def test_given_the_rules_change_when_a_stored_check_is_read_then_it_is_due_again(self):
        state, item = load("state"), self.item(make_check("ready"))
        with mock.patch.object(load("common"), "CHECK_RULES", 5, create=True):
            self.assertIsNone(state.current_check(item))
            self.assertIs(state.check_is_due(item), True)
            self.assertIsNotNone(state.current_check(self.item(make_check("ready", rules=5))))

    def reloaded(self, item):
        """Store the item, open and close a transaction as every command does, and return what is stored then."""
        root = make_temp_dir(self)
        isolated_environment(self, root)
        state = load("common").state_dir()
        state.mkdir(parents=True)
        (state / "config.toml").write_text(f'installed_at = "2026-12-01T00:00:00+00:00"\nrepos = ["{root}/api"]\n',
                                           encoding="utf-8")
        document = {**load("state").new_document(), "next_id": 8, "items": {"7": item}}
        (state / "state.json").write_text(json.dumps(document), encoding="utf-8")
        with load("state").transaction(state) as loaded:
            seen = json.loads(json.dumps(loaded.document["items"]["7"]))
        (stored,) = json.loads((state / "state.json").read_text(encoding="utf-8"))["items"].values()
        self.assertEqual(stored, seen)
        return stored

    def details_after_loading(self, rules, item_state):
        """Load an item blocked for a private word by a check with these rules. Return its two details."""
        check = {**make_check("privacy"), "detail": "zorblax", "rules": rules}
        if rules is None:
            del check["rules"]
        stored = self.reloaded({**self.item(check, item_state), "reason": "privacy", "detail": "zorblax"})
        self.assertEqual({**stored["change"]["check"], "detail": None}, {**check, "detail": None})
        return stored["detail"], stored["change"]["check"]["detail"]

    def test_given_a_check_of_rules_before_4_when_state_is_loaded_then_no_detail_of_it_is_kept(self):
        """R4-A80, K21: whatever the item's state."""
        for item_state in ("blocked", "dismissed", "waiting", "done"):
            for rules in (None, 1, 3, "4", 3.5):
                with self.subTest(state=item_state, rules=rules):
                    self.assertEqual(self.details_after_loading(rules, item_state), (None, None))

    def test_given_a_check_of_rules_4_or_later_when_state_is_loaded_then_its_detail_is_kept(self):
        """R4-A80, K21."""
        for item_state in ("blocked", "dismissed"):
            for rules in (4, 5):
                with self.subTest(state=item_state, rules=rules):
                    self.assertEqual(self.details_after_loading(rules, item_state), ("zorblax", "zorblax"))

    def test_given_an_old_check_on_an_item_no_check_moves_when_asked_then_none_is_due(self):
        for item_state in ("open", "revising", "shipping", "merged", "done", "dismissed"):
            with self.subTest(state=item_state):
                self.assertIs(load("state").check_is_due(self.item(make_check("ready", rules=None), item_state)), False)

    def test_given_each_check_when_the_status_is_written_then_protected_follows_a_current_check_only(self):
        cases = {
            "ready": (make_check("ready"), False, False),
            "protected": (make_check("protected-path", github_only=True), True, True),
            "outside the allowed kinds": (make_check("outside-allowlist"), True, False),
            "made with older rules": (make_check("protected-path", rules=None, github_only=True), None, None),
            "privacy": ({**make_check("privacy"), "github_only": None}, None, None),
            "none": (None, None, None),
        }
        for name, (check, protected, github_only) in cases.items():
            with self.subTest(check=name):
                item = {**self.item(check), "reason": "outside-allowlist"}
                shown = load("state").status_item(item)
                self.assertEqual((shown["reason"], shown["protected"], shown["github_only"]),
                                 ("outside-allowlist", protected, github_only))

    def test_given_each_check_status_when_flagged_then_both_merge_codes_are_protected(self):
        expected = {"ready": False, "protected-path": True, "outside-allowlist": True, "privacy": None,
                    "ci-config": None, "too-large": None}
        for status, flag in expected.items():
            with self.subTest(status=status):
                self.assertIs(load("state").protected_flag(make_check(status)), flag)
        self.assertIsNone(load("state").protected_flag(None))


class OwnsTests(unittest.TestCase):
    """state.owns(item, sha): whether an item still holds its branch's ref, which is at `sha`."""

    OTHER = "b" * 40

    def finished(self, reason):
        return {**make_item("done", change=True), "reason": reason}

    def test_given_a_pushed_or_shipped_item_when_its_ref_is_left_over_then_it_owns_it_only_at_its_own_commit(self):
        """H3 of Release 4.2, and R1-31: a ref at another commit is later work, which needs an item of its own."""
        for reason in ("pushed", "shipped"):
            for sha, owned in ((HEAD, True), (self.OTHER, False), (None, False)):
                with self.subTest(reason=reason, ref=sha):
                    self.assertIs(load("state").owns(self.finished(reason), sha), owned)

    def test_given_a_finished_item_with_another_reason_when_a_ref_comes_back_then_it_does_not_own_it(self):
        self.assertIs(load("state").owns(self.finished("gone"), HEAD), False)

    def test_given_an_unfinished_item_when_asked_then_it_owns_its_ref_at_any_commit(self):
        for item_state in ("waiting", "blocked", "dismissed"):
            for sha in (HEAD, self.OTHER, None):
                with self.subTest(state=item_state, ref=sha):
                    self.assertIs(load("state").owns(make_item(item_state, change=True), sha), True)


class LabelTests(unittest.TestCase):
    def assert_labels(self, cases):
        for name, item, expected in cases:
            with self.subTest(case=name):
                self.assertEqual(load("state").label(item), expected)

    def test_given_an_item_without_a_question_when_labeled_then_its_state_and_change_decide(self):
        self.assert_labels((
            ("open", make_item("open"), "finding"),
            ("open, change not cleared yet", make_item("open", change=True), "finding"),
            ("revising without a change", make_item("revising"), "finding"),
            ("blocked change", make_item("blocked", change=True), "finding"),
            ("revising with a change", make_item("revising", change=True), "fix"),
            ("approved", make_item("approved", change=True), "fix"),
            ("shipping", make_item("shipping", change=True), "fix"),
            ("merged", make_item("merged", change=True), "fix"),
            ("waiting", make_item("waiting", change=True), "approval"),
        ))

    def test_given_an_unanswered_question_when_labeled_then_the_item_is_a_question(self):
        asked = review_question(answered=False)
        self.assert_labels((
            ("loop question", make_item("open", kind="question", question=loop_question()), "question"),
            ("finding", make_item("open", question=asked), "question"),
            ("waiting change", make_item("waiting", change=True, question=asked), "question"),
            ("blocked change", make_item("blocked", change=True, question=asked), "question"),
        ))

    def test_given_an_answered_review_question_when_labeled_then_the_state_decides_again(self):
        answered = review_question(answered=True)
        self.assert_labels((
            ("open", make_item("open", question=answered), "finding"),
            ("revising without a change", make_item("revising", question=answered), "finding"),
            ("revising with a change", make_item("revising", change=True, question=answered), "fix"),
            ("waiting", make_item("waiting", change=True, question=answered), "approval"),
        ))


class IsListedTests(unittest.TestCase):
    def test_given_an_item_in_each_state_when_checked_then_only_unfinished_states_are_listed(self):
        states = {"open": True, "revising": True, "waiting": True, "blocked": True, "approved": True, "shipping": True,
                  "merged": True, "resolved": False, "done": False, "dismissed": False}
        for state, expected in states.items():
            for change in (False, True):
                with self.subTest(state=state, change=change):
                    self.assertIs(load("state").is_listed(make_item(state, change=change)), expected)

    def test_given_a_question_when_checked_then_its_state_decides(self):
        cases = (
            ("open loop question", make_item("open", kind="question", question=loop_question()), True),
            ("answered loop question", make_item("done", kind="question", question=loop_question(True)), False),
            ("dismissed finding, unanswered", make_item("dismissed", question=review_question(False)), False),
        )
        for name, item, expected in cases:
            with self.subTest(case=name):
                self.assertIs(load("state").is_listed(item), expected)


class FixDueTests(unittest.TestCase):
    """R4-A2: state.fix_due(item: dict, session_id: str) -> bool, by the rows of Release 4.1's "Which sessions count".

    A fix is due when the item is open, has no change, and its sessions hold one other than the session under review.
    """

    BOTH = ("S1", "S2")
    NEVER = {"S1": False, "S2": False}

    @staticmethod
    def item(state, sessions, **fields):
        change = fields.pop("change", False)
        entries = [{"id": session, "project": "plugin-a", "date": "2026-12-20"} for session in sessions]
        return {**make_item(state, change=change), "sessions": entries, "count": len(set(sessions)), **fields}

    def assert_due(self, item, expected):
        for session, due in expected.items():
            with self.subTest(session=session):
                self.assertIs(load("state").fix_due(item, session), due)

    def test_given_an_item_of_one_session_when_reviewed_then_a_fix_is_due_only_for_another_session(self):
        self.assert_due(self.item("open", ["S1"]), {"S1": False, "S2": True})

    def test_given_an_item_that_lists_one_session_twice_when_reviewed_then_that_session_counts_once(self):
        self.assert_due(self.item("open", ["S1", "S1"], count=2), {"S1": False, "S2": True})

    def test_given_a_count_above_the_sessions_when_reviewed_then_only_the_sessions_decide(self):
        # 0.5.4 also counted repeats within one session.
        self.assert_due(self.item("open", ["S1"], count=3), {"S1": False, "S2": True})

    def test_given_two_sessions_and_no_change_when_reviewed_then_a_fix_is_due_for_either_and_for_a_third(self):
        self.assert_due(self.item("open", self.BOTH), {"S1": True, "S2": True, "S3": True})

    def test_given_an_item_with_a_change_when_reviewed_then_no_fix_is_due(self):
        cases = {
            "ready": ("waiting", "ready-to-ship"),
            "tests failed": ("waiting", "checks-failed"),
            "blocked": ("blocked", "privacy"),
            "conflicting": ("waiting", "rebase-conflict"),
            "pull request open": ("waiting", "pull-request-open"),
            "merged with a step left": ("merged", "marketplace-not-updated"),
            "open": ("open", None),
        }
        for name, (state, reason) in cases.items():
            with self.subTest(case=name):
                self.assert_due(self.item(state, self.BOTH, change=True, reason=reason), self.NEVER)

    def test_given_an_item_in_another_state_without_a_change_when_reviewed_then_no_fix_is_due(self):
        for state in ("waiting", "merged"):
            with self.subTest(state=state):
                self.assert_due(self.item(state, self.BOTH), self.NEVER)

    def test_given_a_pull_request_closed_unmerged_when_reviewed_then_the_kept_sessions_decide(self):
        closed = {"number": 41, "url": "https://github.com/me/plugin-a/pull/41", "state": "CLOSED", "by_loop": True,
                  "opened_at": "2026-12-21T10:00:00+00:00"}
        cases = {("S1",): {"S1": False, "S2": True}, self.BOTH: {"S1": True, "S2": True}}
        for sessions, expected in cases.items():
            with self.subTest(sessions=sessions):
                self.assert_due(self.item("open", sessions, pr=closed), expected)

    def test_given_a_done_item_when_reviewed_then_no_fix_is_due(self):
        for reason in ("shipped", "gone"):
            for change in (True, False):
                with self.subTest(reason=reason, change=change):
                    self.assert_due(self.item("done", self.BOTH, change=change, reason=reason), self.NEVER)

    def test_given_a_dismissed_item_when_reviewed_then_no_fix_is_due_for_any_session(self):
        for sessions in (["S1"], self.BOTH):
            for change in (True, False):
                with self.subTest(sessions=sessions, change=change):
                    self.assert_due(self.item("dismissed", sessions, change=change), {**self.NEVER, "S3": False})

    def test_given_an_item_with_no_sessions_when_reviewed_then_no_fix_is_due(self):
        self.assert_due(self.item("open", []), self.NEVER)


class WorkerLockContentTests(unittest.TestCase):
    def setUp(self):
        self.state = make_temp_dir(self)
        isolated_environment(self, self.state)
        self.path = self.state / "worker.lock"

    def acquire(self, what="review", started_by="user"):
        lock = load("common").acquire_worker_lock(self.state, what, started_by)
        if lock is not None:
            self.addCleanup(lock.close)
        return lock

    def test_given_a_free_lock_when_taken_then_the_file_names_its_holder(self):
        for what, started_by in (("review", "timer"), ("ship", "user"), ("cleanup", "user")):
            with self.subTest(what=what):
                # Given
                before = datetime.now(timezone.utc)

                # When
                lock = self.acquire(what, started_by)

                # Then
                self.assertIsNotNone(lock)
                content = json.loads(self.path.read_text(encoding="utf-8"))
                self.assertEqual({name: content[name] for name in ("pid", "what", "started_by")},
                                 {"pid": os.getpid(), "what": what, "started_by": started_by})
                started = datetime.fromisoformat(content["started_at"])
                self.assertIsNotNone(started.tzinfo)
                # One second of slack, because the stored time may be cut to whole seconds.
                self.assertLessEqual(before - timedelta(seconds=1), started)
                self.assertLessEqual(started, datetime.now(timezone.utc))
                self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
                lock.close()

    def holders_seen(self, change):
        """Run `change` and return each holder a reader without the lock finds, before and after every call it makes
        into C, which is where a file changes. The reader opens worker.lock anew each time."""
        read, seen = load("common").read_lock_holder, []

        def look(_frame, event, function):
            if event not in ("c_call", "c_return"):
                return
            if event == "c_call" and function.__name__ == "truncate":
                function.__self__.flush()  # As truncate itself does first, so the state between the two is seen.
            holder = read(self.state)
            if not seen or seen[-1] != holder:
                seen.append(holder)

        previous = sys.getprofile()
        sys.setprofile(look)
        try:
            change()
        finally:
            sys.setprofile(previous)
        return seen

    def test_given_a_holder_that_rewrites_its_line_when_read_meanwhile_then_it_is_the_old_line_or_the_new(self):
        common = load("common")
        lock = self.acquire()
        for name, pid in (("a longer line", 4194304), ("a shorter line", 7), ("one as long", 8)):
            with self.subTest(name):
                before = common.read_lock_holder(self.state)
                self.assertEqual(self.holders_seen(lambda: common.set_agent_pid(lock, pid)),
                                 [before, {**before, "agent_pid": pid}])

    def test_given_a_line_a_crash_left_when_the_lock_is_taken_and_read_then_it_is_the_old_line_or_the_new(self):
        # Given
        common = load("common")
        left = self.acquire("cleanup", "timer")
        common.set_agent_pid(left, 4194304)
        left.close()
        before = common.read_lock_holder(self.state)

        # When
        seen = self.holders_seen(lambda: self.acquire("ship", "user"))

        # Then
        after = common.read_lock_holder(self.state)
        self.assertEqual((after["what"], after["agent_pid"]), ("ship", None))
        self.assertEqual(seen, [before, after])

    def test_given_a_held_lock_when_a_second_caller_tries_then_it_gets_none_and_the_content_is_unchanged(self):
        # Given
        self.assertIsNotNone(self.acquire("review", "timer"))
        content = self.path.read_bytes()

        # When
        second = self.acquire("ship", "user")

        # Then
        self.assertIsNone(second)
        self.assertEqual(self.path.read_bytes(), content)

    def test_given_a_taken_lock_when_its_holder_is_read_then_the_written_fields_are_returned(self):
        # Given
        self.assertIsNotNone(self.acquire("ship", "user"))

        # When
        holder = load("common").read_lock_holder(self.state)

        # Then
        written = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual({name: holder[name] for name in ("pid", "what", "started_at", "started_by")},
                         {name: written[name] for name in ("pid", "what", "started_at", "started_by")})

    def test_given_a_file_that_also_names_the_agent_when_read_then_every_field_is_returned(self):
        # Given
        content = {"pid": 4242, "agent_pid": 4250, "what": "review", "started_at": "2026-12-23T13:05:00-08:00",
                   "started_by": "timer"}
        self.path.write_text(json.dumps(content) + "\n", encoding="utf-8")

        # When
        holder = load("common").read_lock_holder(self.state)

        # Then
        self.assertEqual({name: holder[name] for name in content}, content)

    def test_given_an_empty_or_missing_file_when_the_holder_is_read_then_it_is_none(self):
        for content in ("", None):
            with self.subTest(content=content):
                # Given
                self.path.unlink(missing_ok=True)
                if content is not None:
                    self.path.write_text(content, encoding="utf-8")

                # When / Then
                self.assertIsNone(load("common").read_lock_holder(self.state))
                self.assertEqual(self.path.exists(), content is not None)

    def test_given_a_bare_pid_when_the_holder_is_read_then_it_is_a_review_from_a_session_at_the_files_time(self):
        for content in ("4242\n", "4242"):
            with self.subTest(content=content):
                # Given
                written_at = 1_780_000_000
                self.path.write_text(content, encoding="utf-8")
                os.utime(self.path, (written_at, written_at))

                # When
                holder = load("common").read_lock_holder(self.state)

                # Then
                self.assertEqual({name: holder[name] for name in ("pid", "what", "started_by")},
                                 {"pid": 4242, "what": "review", "started_by": "session-end"})
                started = datetime.fromisoformat(holder["started_at"])
                self.assertIsNotNone(started.tzinfo)
                self.assertEqual(started.timestamp(), written_at)

    def test_given_malformed_content_when_the_holder_is_read_then_it_is_none(self):
        for content in (b"not json\n", b'{"pid": 4242, "what"', b"[]", b'"review"', b"null", b"true", b"\xff\xfe"):
            with self.subTest(content=content):
                # Given
                self.path.write_bytes(content)

                # When / Then
                self.assertIsNone(load("common").read_lock_holder(self.state))

    def test_given_a_cleanup_that_ends_before_its_name_is_read_when_ship_takes_the_lock_then_it_gets_it(self):
        """The cleanup empties the file and lets go between the failed attempt and the read of who holds the lock."""
        # Given
        common = load("common")
        cleanup = self.acquire("cleanup", "user")
        read_holder = common.read_lock_holder

        def read_after_the_cleanup_ends(state):
            common.release_worker_lock(cleanup)
            return read_holder(state)

        # When
        with mock.patch.object(common, "read_lock_holder", read_after_the_cleanup_ends):
            lock = common.acquire_worker_lock_after_cleanup(self.state, "ship", "user", seconds=1)

        # Then
        self.assertIsNotNone(lock, "ship was turned away from a free lock")
        self.addCleanup(lock.close)
        self.assertEqual(read_holder(self.state)["what"], "ship")


class TouchesLoopFilesTests(unittest.TestCase):
    ORDINARY = [("M", "README.md"), ("A", "docs/new.md")]

    def test_given_a_loop_or_guard_file_when_checked_then_it_counts_at_any_position(self):
        paths = ("loop/worker.py", "loop/prompt.md", "hooks/hooks.json", "hooks/hook_end.py", "hooks/hook_start.py",
                 "skills/improvement-loop-setup/SKILL.md", "claude/skills/improvement-loop-setup/SKILL.md",
                 "hooks/shell_guard.py", "hooks/read_gate.py", "hooks/gate_rules.py",
                 "hooks/routing.py", "nested/plugin/hooks/routing.py")
        for path in paths:
            for position in range(len(self.ORDINARY) + 1):
                with self.subTest(path=path, position=position):
                    # Given
                    changed = [*self.ORDINARY[:position], ("M", path), *self.ORDINARY[position:]]

                    # When / Then
                    self.assertIs(load("privacy").touches_loop_files(changed), True)

    def test_given_another_protected_path_first_when_checked_then_a_later_loop_file_still_counts(self):
        # Given the manual-merge rules report only the first match, here an agent definition.
        changed = [("M", "agents/designer.md"), ("M", ".mcp.json"), ("M", "loop/worker.py")]

        # When / Then
        self.assertIs(load("privacy").touches_loop_files(changed), True)

    def test_given_a_loop_file_on_either_side_of_a_rename_or_deleted_when_checked_then_it_counts(self):
        cases = {
            "rename source": "R100\tloop/worker.py\tscripts/worker.py",
            "rename destination": "R100\tscripts/worker.py\tloop/worker.py",
            "deleted": "D\tloop/worker.py",
        }
        for name, name_status in cases.items():
            with self.subTest(case=name):
                # Given
                privacy = load("privacy")
                changed = privacy.parse_name_status_z("M\0README.md\0" + name_status.replace("\t", "\0") + "\0")

                # When / Then
                self.assertIs(privacy.touches_loop_files(changed), True)

    def test_given_no_loop_file_when_checked_then_the_result_is_false(self):
        cases = {
            "no change": [],
            "ordinary files": self.ORDINARY,
            "other protected paths": [("M", "agents/designer.md"), ("M", "hooks/record.py"), ("M", ".mcp.json"),
                                      ("D", "tests/test_x.py"), ("M", ".github/workflows/ci.yml")],
            "similar names": [("M", "loopback/worker.py"), ("M", "docs/loop/x.md"), ("M", "docs/shell_guard.py.md"),
                              ("M", "skills/improvement-loop-setup-notes/SKILL.md")],
        }
        for name, changed in cases.items():
            with self.subTest(case=name):
                self.assertIs(load("privacy").touches_loop_files(changed), False)


if __name__ == "__main__":
    unittest.main()
