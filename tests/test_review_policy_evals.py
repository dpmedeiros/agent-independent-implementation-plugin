"""The review policy resolver also layers `evals.max_cost_usd`, the most a fix's evals may spend in US dollars."""
import json
import unittest

from test_review_policy import (
    DEFAULT_MAXIMUMS, DEFAULT_NETWORK, EXAMPLE_FILE, RESOLVED_KEYS, ReviewPolicyTestCase, policy,
)


DEFAULT_EVALS = {"max_cost_usd": {"value": 5, "source": "default"}}


def limit(value, source):
    return {"max_cost_usd": {"value": value, "source": source}}


def evals_policy(value):
    """Return the text of a policy file that sets only the evals limit."""
    return json.dumps({"evals": {"max_cost_usd": value}})


# Each entry is (name, file content, a substring that some reported problem must contain).
INVALID_EVALS_FILES = (
    ("limit of zero", evals_policy(0), "max_cost_usd"),
    ("negative limit", evals_policy(-1), "max_cost_usd"),
    ("limit of 101", evals_policy(101), "max_cost_usd"),
    ("limit is a string", evals_policy("5"), "max_cost_usd"),
    ("limit has a fraction", evals_policy(2.5), "max_cost_usd"),
    ("limit is a whole float", evals_policy(5.0), "max_cost_usd"),
    ("limit is true", evals_policy(True), "max_cost_usd"),
    ("limit is null", evals_policy(None), "max_cost_usd"),
    ("evals is a number", '{"evals": 5}', "JSON object"),
    ("evals is an array", '{"evals": [5]}', "JSON object"),
    ("evals is null", '{"evals": null}', "JSON object"),
    ("unknown evals key", '{"evals": {"extra_limit": 5}}', "extra_limit"),
    ("duplicate limit", '{"evals": {"max_cost_usd": 5, "max_cost_usd": 5}}', "max_cost_usd"),
)


class EvalsLimitTest(ReviewPolicyTestCase):
    def assert_limit(self, completed, expected):
        output = self.resolved(completed)
        self.assertEqual(set(output), RESOLVED_KEYS | {"evals"})
        self.assertEqual(output["evals"], expected)
        self.assertIs(type(output["evals"]["max_cost_usd"]["value"]), int)
        return output

    def test_no_files_give_a_limit_of_five_from_the_default(self):
        self.assert_limit(self.run_policy(rev="HEAD"), DEFAULT_EVALS)

    def test_files_without_the_key_give_the_default_and_resolve_the_rest_as_before(self):
        self.commit_project_file(policy(network="web", security=5))
        self.write_user_file(policy(design=3))

        output = self.assert_limit(self.run_policy(rev="HEAD"), DEFAULT_EVALS)

        self.assertEqual(output["network"], {"value": "web", "source": "project"})
        self.assertEqual(output["max_reviews"], {
            **DEFAULT_MAXIMUMS,
            "design": {"value": 3, "source": "user"},
            "security": {"value": 5, "source": "project"},
        })

    def test_an_empty_evals_object_sets_nothing(self):
        self.commit_project_file('{"evals": {}}')
        self.write_user_file('{"evals": {}}')

        self.assert_limit(self.run_policy(rev="HEAD"), DEFAULT_EVALS)

    def test_the_user_file_alone_sets_the_limit(self):
        self.write_user_file(evals_policy(12))

        output = self.assert_limit(self.run_policy(rev="HEAD"), limit(12, "user"))

        self.assertEqual(output["network"], DEFAULT_NETWORK)
        self.assertEqual(output["max_reviews"], DEFAULT_MAXIMUMS)

    def test_the_project_file_alone_sets_the_limit(self):
        self.commit_project_file(evals_policy(20))

        self.assert_limit(self.run_policy(rev="HEAD"), limit(20, "project"))

    def test_the_project_limit_wins_over_the_user_limit_whether_higher_or_lower(self):
        for project, user in ((40, 2), (2, 40)):
            with self.subTest(project=project, user=user):
                self.commit_project_file(evals_policy(project))
                self.write_user_file(evals_policy(user))

                self.assert_limit(self.run_policy(rev="HEAD"), limit(project, "project"))

    def test_a_limit_equal_to_the_default_still_names_its_file(self):
        self.write_user_file(evals_policy(5))

        self.assert_limit(self.run_policy(rev="HEAD"), limit(5, "user"))

    def test_limits_of_one_and_one_hundred_are_valid(self):
        for value in (1, 100):
            with self.subTest(value=value):
                self.write_user_file(evals_policy(value))

                self.assert_limit(self.run_policy(rev="HEAD"), limit(value, "user"))

    def test_without_a_revision_the_project_limit_is_not_read(self):
        self.commit_project_file(evals_policy(50))
        self.write_user_file(evals_policy(7))

        self.assert_limit(self.run_policy(), limit(7, "user"))

    def test_the_limit_and_the_review_settings_are_set_side_by_side(self):
        self.commit_project_file('{"review": {"network": "web"}, "evals": {"max_cost_usd": 8}}')
        self.write_user_file('{"review": {"max_reviews": {"design": 4}}, "evals": {"max_cost_usd": 9}}')

        output = self.assert_limit(self.run_policy(rev="HEAD"), limit(8, "project"))

        self.assertEqual(output["network"], {"value": "web", "source": "project"})
        self.assertEqual(output["max_reviews"], {**DEFAULT_MAXIMUMS, "design": {"value": 4, "source": "user"}})

    def test_an_invalid_evals_setting_discards_every_value(self):
        valid = '{"review": {"network": "web", "max_reviews": {"security": 5}}, "evals": {"max_cost_usd": 30}}'

        for kind in ("user", "project"):
            for name, content, mention in INVALID_EVALS_FILES:
                with self.subTest(name, file=kind):
                    if kind == "user":
                        self.commit_project_file(valid)
                        self.write_user_file(content)
                    else:
                        self.commit_project_file(content)
                        self.write_user_file(valid)

                    completed = self.run_policy(rev="HEAD")

                    issues = self.invalid(completed)
                    self.assertEqual({issue["file"] for issue in issues}, {kind})
                    self.assert_mentions(issues, mention)
                    # The file is refused for this setting, not because "evals" itself is unknown.
                    for issue in issues:
                        self.assertNotIn("The top level", issue["problem"])
                    self.assertEqual(json.loads(completed.stdout).get("evals"), DEFAULT_EVALS)

    def test_an_invalid_review_setting_also_discards_the_limit(self):
        self.commit_project_file(evals_policy(30))
        self.write_user_file(policy(network="open"))

        completed = self.run_policy(rev="HEAD")

        issues = self.invalid(completed)
        self.assertEqual({issue["file"] for issue in issues}, {"user"})
        self.assertEqual(json.loads(completed.stdout).get("evals"), DEFAULT_EVALS)

    def test_the_documented_example_sets_the_limit(self):
        document = json.loads(EXAMPLE_FILE.read_text(encoding="utf-8"))
        self.assertIn("max_cost_usd", document.get("evals", {}))

        self.assert_limit(
            self.run_policy(user_file=EXAMPLE_FILE), limit(document["evals"]["max_cost_usd"], "user"),
        )


if __name__ == "__main__":
    unittest.main()
