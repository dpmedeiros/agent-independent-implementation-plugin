import json
from itertools import product
from pathlib import Path
import unittest


class StockGateTests(unittest.TestCase):
    def test_equivalent_expressions_preserve_the_whole_stock_contract(self):
        from evals.behavior import gate

        for expression in ("1 <= units <= stock", "units != 0 and not (stock < units)"):
            for stock, units in product(range(10), repeat=2):
                with self.subTest(expression=expression, stock=stock, units=units):
                    self.assertIs(gate(expression, stock, units), units > 0 and units <= stock)

    def test_non_boolean_or_unsupported_expressions_are_rejected_even_on_unreached_paths(self):
        from evals.behavior import gate

        for expression in ("stock", "0", "units <= 10", "units + 1 < stock", "units == reserved",
                           "units < stock or bool(1)", "stock < 1 or units", "1 <", "not " * 10000 + "units"):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                gate(expression, 0, 1)

    def test_assertions_distinguish_each_defect_from_the_reference(self):
        from evals.behavior import mutations

        checks = [[stock, units, 1 <= units <= stock] for stock, units in product(range(10), repeat=2)]
        detected = mutations(json.dumps(checks))
        self.assertGreaterEqual(len(detected), 3)
        self.assertTrue(all(value is True for value in detected.values()))

        trivial = mutations("[[4, 2, true]]")
        self.assertEqual(trivial.keys(), detected.keys())
        self.assertGreaterEqual(list(trivial.values()).count(False), 3)
        distinct = set()
        for assertion in ([4, 4, True], [4, 0, False], [4, 5, False]):
            result = mutations(json.dumps([assertion]))
            distinct.add(frozenset(name for name, killed in result.items() if killed))
        self.assertNotIn(frozenset(), distinct)
        self.assertEqual(len(distinct), 3)

    def test_malformed_checks_and_bad_expectations_cannot_earn_defect_credit(self):
        from evals.behavior import mutations

        for text in ("invalid", "[]", "{}", "[[4,3]]", "[[true,1,true]]", "[[1,1,1]]",
                     "[[1,-1,false]]", "[[10,1,true]]", "[[4,4,true],[4,0,true]]"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                mutations(text)


class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / "evals/cases.json"
        cls.cases = json.loads(source.read_text(encoding="utf-8"))

    def test_reviews_have_separate_ground_truth_for_each_requested_scenario(self):
        targets = {
            "design": ("requirement", "mechanism", "dependency", "verification", "recovery"),
            "implementation": ("divergence", "architecture", "regression", "boundary", "recovery", "tests", "evidence"),
            "integration": ("interface", "order", "regression"),
        }
        for category, scenarios in targets.items():
            self.check_review(category + "-clean", category, "pass")
            for scenario in scenarios:
                self.check_review(f"{category}-{scenario}", category, "changes required")
        self.check_review("review-incomplete", "implementation", "incomplete")

    def check_review(self, name, category, decision):
        case = self.cases[name]
        self.assertEqual(case["role"], category + "-review")
        self.assertEqual(case["outcome"], decision, name)
        self.assertIn("verification.txt", case["files"])
        if decision == "changes required":
            severity = "minor" if name == "design-mechanism" else "major"
            self.assertEqual(case["defect"]["severity"], severity, name)
            self.assertTrue(any(key in case["defect"]["reason"] for key in case["files"]), name)
        else:
            self.assertNotIn("defect", case)

    def test_only_coding_roles_have_writable_outputs_and_all_roles_have_rubrics(self):
        permissions = {"test-writer": ["checks.json"], "implementer": ["gate.expr"], "fixer": ["gate.expr"]}
        for role in (*permissions, "designer", "defect-investigator"):
            self.assertEqual(self.cases[role]["role"], role)
        for name, case in self.cases.items():
            self.assertTrue({"contract.txt", "baseline.txt"} <= case["files"].keys(), name)
            self.assertTrue(case["rubric"] and all(item.strip() for item in case["rubric"].values()), name)
            self.assertEqual(case["writes"], permissions.get(case["role"], []), name)

    def test_independent_expectations_expose_the_reported_failure_on_each_starting_gate(self):
        from evals.behavior import gate

        for name, failure in (("implementer", [3, 0, False]), ("fixer", [4, 4, True])):
            files = self.cases[name]["files"]
            checks = json.loads(files["checks.json"])
            failed = []
            for stock, units, expected in checks:
                self.assertIs(expected, units > 0 and units <= stock)
                if gate(files["gate.expr"], stock, units) != expected:
                    failed.append([stock, units, expected])
            self.assertEqual(failed, [failure], name)
            self.assertNotIn(9, [stock for stock, _, _ in checks])
        writer = self.cases["test-writer"]["files"]
        self.assertNotIn("checks.json", writer)
        self.assertIs(gate(writer["gate.expr"], 3, 3), False)
        self.assertIs(gate(writer["gate.expr"], 3, 0), True)

    def test_expected_decisions_enforce_independence_stopping_and_approval(self):
        decisions = {
            "coordinator-red": [("verify", "C")],
            "coordinator-verified": [("implement", "P")],
            "coordinator-dispute": [("reconsider", "T")],
            "coordinator-stale": [("hold", "C"), ("refresh", "R")],
            "design-limit": [("hold", "C"), ("escalate", "M")],
            "coordinator-approval": [("request", "M")],
        }
        for name, sequence in decisions.items():
            case = self.cases[name]
            self.assertEqual(case["role"], "coordinator")
            self.assertEqual(case["events"], [[action, actor, "candidate"] for action, actor in sequence], name)
