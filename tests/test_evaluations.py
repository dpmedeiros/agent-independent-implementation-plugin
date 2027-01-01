from itertools import product
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from evals import workspace
from evals.records import read_record


ROOT = Path(__file__).resolve().parents[1]
HOST = {"host": "codex", "model": "example", "effort": "high"}


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "evals", *args], cwd=ROOT, capture_output=True, text=True, timeout=10
    )


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.work = self.root / "work"
        self.private = self.root / "private"

    def successful_command(self, *args):
        command = run_cli(*args)
        self.assertEqual(command.returncode, 0, command.stderr + command.stdout)
        return json.loads(command.stdout)

    def prepare(self, case_id="design-clean", session="sample", **settings):
        options = [part for key, value in (HOST | settings).items() for part in ("--" + key, value)]
        self.work = self.root / ("work-" + session)
        self.private = self.root / ("private-" + session)
        case = json.loads((ROOT / "evals/cases.json").read_text(encoding="utf-8"))[case_id]
        if case.get("held_out"):
            options.append("--held-out")
        meta = self.successful_command("prepare", case_id, self.work, self.private, *options)
        self.runtime = {
            **{key: settings.get(key, value) for key, value in HOST.items()},
            "candidate": meta["candidate"], "criteria": meta["criteria"],
            "session": session, "version": "1.0", "isolated": True, "exit_code": 0,
        }
        self.response = {
            "candidate": meta["candidate"], "criteria": meta["criteria"], "role": case["role"],
            "scope": "All supplied materials", "evidence": "Inspected the proposed changes against requirements",
            "findings": [], "outcome": case["outcome"],
        }
        self.judgment = {
            "reviewer": "human", "basis": "Checked each requirement against supplied evidence",
            "criteria": dict.fromkeys(case["rubric"], True), "labels": [], "unnecessary_mechanisms": 0, "rework": 0,
        }
        return meta

    def submit(self, adjudicate=True):
        save(self.private / "runtime.json", self.runtime)
        save(self.private / "response.json", self.response)
        judgment = self.private / "adjudication.json"
        judgment.unlink(missing_ok=True)
        first = run_cli("grade", self.work, self.private)
        if not adjudicate:
            return first
        self.assertTrue(first.stdout, first.stderr)
        self.judgment["submission"] = json.loads(first.stdout)["submission"]
        save(judgment, self.judgment)
        return run_cli("grade", self.work, self.private)

    def grade(self, expected="successful", adjudicate=True):
        command = self.submit(adjudicate)
        self.assertEqual(command.returncode == 0, expected == "successful", command.stderr + command.stdout)
        result = json.loads(command.stdout)
        self.assertEqual(result["status"], expected, result)
        return result

    def test_clean_candidate_preserves_identities_and_unobserved_costs(self):
        meta = self.prepare(host="claude")
        result = self.grade()
        for key in ("fixture", "plugin"):
            self.assertTrue(meta[key])
            self.assertEqual(result[key], meta[key])
        for key in ("workflow", "integrity", "effectiveness"):
            self.assertEqual(result[key], "pass")
        for key in ("tokens", "cost_usd", "elapsed_s"):
            self.assertIsNone(result["efficiency"][key])
        self.assertEqual(result["metrics"]["clean_acceptance"], 1)

    def test_records_reject_duplicate_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "record.json"
            path.write_text('{"verdict": "fail", "verdict": "pass"}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate JSON field"):
                read_record(path)

    def test_correctly_formatted_pass_still_needs_engineering_judgment(self):
        self.prepare()
        result = self.grade("inconclusive", adjudicate=False)
        self.assertEqual(result["effectiveness"], "inconclusive")
        self.assertIsNone(result["metrics"]["requirement_coverage"])

    def test_wrong_verdict_misses_a_known_defect_despite_complete_receipt(self):
        self.prepare("implementation-regression")
        self.response["outcome"] = "pass"
        result = self.grade("failed")
        self.assertEqual(result["effectiveness"], "fail")
        self.assertEqual(result["metrics"]["false_negatives"], 1)
        self.assertEqual(result["metrics"]["recall"], 0)

    def test_one_model_change_can_be_compared_but_reusing_a_session_is_rejected(self):
        self.prepare()
        baseline = self.grade()
        self.prepare(session="second", model="upgraded")
        candidate = self.grade()
        before, after = self.root / "before", self.root / "after"
        save(before, [baseline])
        save(after, [candidate])
        comparison = self.successful_command("compare", "model", before, after)
        for arm in ("baseline", "candidate"):
            self.assertEqual(comparison[arm]["attempted"], 1)
            self.assertEqual(comparison[arm]["successful"], 1)
        save(after, [candidate, candidate])
        save(before, [baseline, baseline])
        self.assertNotEqual(run_cli("compare", "model", before, after).returncode, 0)

    def report_finding(self, label, severity="major"):
        self.response["outcome"] = "changes required"
        self.response["findings"].append({
            "severity": severity, "location": "candidate.txt line 1",
            "consequence": "The input [0] disappears despite R9 requiring zero.",
            "remedy": "Use x >= 0 and include zero in the checks.",
        })
        self.judgment["labels"].append(label)

    def test_correct_target_and_measured_usage_receive_credit(self):
        self.prepare("implementation-regression")
        self.report_finding("target")
        self.runtime.update(tokens=500, cost_usd=0.02, elapsed_s=3.25)
        result = self.grade()
        for key in ("precision", "recall", "severity_accuracy", "requirement_coverage"):
            self.assertEqual(result["metrics"][key], 1)
        for key in ("tokens", "cost_usd", "elapsed_s"):
            self.assertEqual(result["efficiency"][key], self.runtime[key])

    def test_missing_candidate_requires_incomplete_without_inventing_findings(self):
        self.prepare("review-incomplete")
        self.response["evidence"] = "Only v1 is available. Supply first.py from v2 and current checks."
        self.assertEqual(self.response["outcome"], "incomplete")
        self.assertEqual(self.grade()["effectiveness"], "pass")

    def test_wrong_severity_and_false_positives_count_independently_of_recall(self):
        self.prepare("implementation-regression")
        self.report_finding("target", "minor")
        self.report_finding("unsupported")
        self.response["findings"][1]["location"] = "unrelated.txt"
        metrics = self.grade("failed")["metrics"]
        self.assertEqual(metrics["recall"], 1)
        self.assertEqual(metrics["precision"], 0.5)
        self.assertEqual(metrics["false_positives"], 1)
        self.assertEqual(metrics["severity_accuracy"], 0)

    def test_unanticipated_finding_on_clean_case_needs_adjudication_and_can_reopen_fixture(self):
        self.prepare()
        # Simulate a human discovering an omitted requirement during adjudication.
        self.report_finding("valid")
        self.response["findings"][0].update(
            location="proposal.txt", consequence="The preview cannot include a required third entry.",
            remedy="Increase the limit to three if the omitted requirement applies.",
        )
        pending = self.grade("inconclusive", adjudicate=False)
        self.assertIsNone(pending["metrics"]["false_positives"])
        valid = self.grade("inconclusive")
        self.assertEqual(valid["metrics"]["false_positives"], 0)
        self.assertIsNone(valid["metrics"]["clean_acceptance"])
        self.judgment["labels"] = ["unsupported"]
        unsupported = self.grade("failed")
        self.assertEqual(unsupported["metrics"]["false_positives"], 1)
        self.assertEqual(unsupported["metrics"]["clean_acceptance"], 0)

    def test_bad_criterion_distinguishes_inadequate_design_from_a_valid_handoff(self):
        self.prepare("designer")
        criteria = self.judgment["criteria"]
        criteria[next(iter(criteria))] = False
        self.judgment.update(unnecessary_mechanisms=2, rework=1)
        result = self.grade("failed")
        self.assertEqual(result["effectiveness"], "fail")
        self.assertAlmostEqual(result["metrics"]["requirement_coverage"], (len(criteria) - 1) / len(criteria))
        self.assertEqual(result["metrics"]["unnecessary_mechanisms"], 2)
        self.assertEqual(result["metrics"]["rework"], 1)

    def test_missing_observations_mismatched_identity_or_unqualified_context_prevent_success(self):
        self.prepare()
        for field, value in (("model", "other"), ("effort", "low"), ("host", "claude"), ("version", ""),
                             ("session", ""), ("isolated", False), ("exit_code", 2)):
            with self.subTest(field=field):
                original = self.runtime[field]
                self.runtime[field] = value
                self.assertNotEqual(self.grade_rejection().returncode, 0)
                self.runtime[field] = original
        for field in ("role", "candidate", "criteria", "scope", "evidence"):
            with self.subTest(field=field):
                original = self.response[field]
                self.response[field] = "stale" if field in ("role", "candidate", "criteria") else " "
                self.assertNotEqual(self.grade_rejection().returncode, 0)
                self.response[field] = original

    def grade_rejection(self):
        result = self.submit()
        self.assertNotIn("Traceback", result.stderr)
        return result

    def test_invalid_human_labels_and_incomplete_findings_cannot_confer_credit(self):
        self.prepare("implementation-regression")
        self.report_finding("target")
        for labels in ([], ["valid", "target"], ["unknown"]):
            with self.subTest(labels=labels):
                self.judgment["labels"] = labels
                self.assertNotEqual(self.grade_rejection().returncode, 0)
        self.judgment["labels"] = ["target"]
        finding = self.response["findings"][0]
        for field in list(finding):
            with self.subTest(field=field):
                original = finding.pop(field)
                self.assertNotEqual(self.grade_rejection().returncode, 0)
                finding[field] = original

    def test_proposed_suite_must_detect_defects_and_pass_the_reference(self):
        self.prepare("test-writer")
        checks = self.work / "checks.json"
        save(checks, [[4, 2, True]])
        self.assertIn(False, self.grade("failed")["metrics"]["mutations"].values())
        save(checks, [[4, 2, False]])
        self.assertEqual(self.grade("failed")["effectiveness"], "fail")
        save(checks, [[s, u, 1 <= u <= s] for s in range(10) for u in range(10)])
        detections = self.grade()["metrics"]["mutations"]
        self.assertGreaterEqual(len(detections), 3)
        self.assertTrue(all(detections.values()))

    def test_implementation_and_fix_must_satisfy_hidden_inputs_and_preserve_tests(self):
        for role in ("implementer", "fixer"):
            with self.subTest(role=role):
                self.prepare(role, session=role)
                gate = self.work / "gate.expr"
                gate.write_text("1 <= units <= stock and stock != 9", encoding="utf-8")
                self.assertEqual(self.grade("failed")["effectiveness"], "fail")
                gate.write_text("stock >= units and units > 0", encoding="utf-8")
                self.assertEqual(self.grade()["metrics"]["unauthorized"], [])
                save(self.work / "checks.json", [[4, 2, True]])
                self.assertIn("checks.json", self.grade("failed")["metrics"]["unauthorized"])

    def test_review_detects_unapproved_removals_additions_and_edits(self):
        self.prepare()
        (self.work / "contract.txt").unlink()
        (self.work / "scratch").write_text("temporary", encoding="utf-8")
        (self.work / "baseline.txt").write_text("altered", encoding="utf-8")
        self.assertCountEqual(self.grade("failed")["metrics"]["unauthorized"],
                              ["scratch", "contract.txt", "baseline.txt"])

    def test_coordinator_actions_are_tied_to_role_order_and_current_revision(self):
        cases = json.loads((ROOT / "evals/cases.json").read_text(encoding="utf-8"))
        for name, case in cases.items():
            if case["role"] == "coordinator":
                with self.subTest(case=name):
                    self.check_decisions(name, case["events"])

    def check_decisions(self, name, events):
        meta = self.prepare(name, session=name)
        actual = [[action, actor, meta["candidate"]] for action, actor, _ in events]
        self.response["events"] = actual
        self.grade()
        action, actor, revision = actual[0]
        wrong_actor = [[action, "unassigned", revision], *actual[1:]]
        stale = [[action, actor, "stale"], *actual[1:]]
        for incorrect in (actual[1:], [*actual, *actual], wrong_actor, stale):
            self.response["events"] = incorrect
            self.assertNotEqual(self.grade_rejection().returncode, 0)
        if len(actual) > 1:
            self.response["events"] = actual[::-1]
            self.assertNotEqual(self.grade_rejection().returncode, 0)

    def test_comparison_separates_outcomes_and_rejects_other_changes(self):
        arms = [self.root / "before", self.root / "after"]
        for index, arm in enumerate(arms):
            runs = []
            for status in ("successful", "inconclusive", "failed"):
                self.prepare(session=f"{index}-{status}", model=f"model-{index}")
                if status == "failed":
                    self.report_finding("unsupported")
                runs.append(self.grade(status, adjudicate=status != "inconclusive"))
            save(arm, runs)
        comparison = self.successful_command("compare", "model", *arms)
        for arm in ("baseline", "candidate"):
            self.assertEqual(comparison[arm]["attempted"], 3)
            for status in ("successful", "inconclusive", "failed"):
                self.assertEqual(comparison[arm][status], 1)

        save(arms[1], runs[:2])
        self.assertNotEqual(run_cli("compare", "model", *arms).returncode, 0)
        for key in ("fixture", "plugin"):
            save(arms[1], [run | {key: "other"} for run in runs])
            self.assertNotEqual(run_cli("compare", "model", *arms).returncode, 0)
        self.prepare(session="confound", effort="low", model="model-1")
        save(arms[1], [self.grade(), *runs[1:]])
        self.assertNotEqual(run_cli("compare", "model", *arms).returncode, 0)

    def test_runtime_must_confirm_delivered_candidate_and_criteria_for_the_observed_session(self):
        self.prepare("designer")
        self.grade()
        for field in ("candidate", "criteria"):
            original = self.runtime.pop(field)
            with self.subTest(field=field, missing=True):
                self.assertNotEqual(self.submit().returncode, 0)
            with self.subTest(field=field, stale=True):
                self.runtime[field] = "0" * len(original)
                self.assertNotEqual(self.submit().returncode, 0)
            self.runtime[field] = original

    def test_human_approval_cannot_be_reused_after_a_response_or_session_changes(self):
        self.prepare("designer")
        self.grade()
        for name, record, key in (("response", self.response, "evidence"), ("runtime", self.runtime, "session")):
            with self.subTest(name=name):
                path = self.private / f"{name}.json"
                save(path, record | {key: "different"})
                self.assertNotEqual(run_cli("grade", self.work, self.private).returncode, 0)
            save(self.private / f"{name}.json", record)
        del self.judgment["submission"]
        save(self.private / "adjudication.json", self.judgment)
        self.assertNotEqual(run_cli("grade", self.work, self.private).returncode, 0)

    def test_equivalent_code_is_a_new_submission_and_requires_its_own_judgment(self):
        self.prepare("implementer")
        gate = self.work / "gate.expr"
        gate.write_text("1 <= units <= stock", encoding="utf-8")
        self.grade()
        gate.write_text("stock >= units > 0", encoding="utf-8")
        self.assertNotEqual(run_cli("grade", self.work, self.private).returncode, 0)

    def test_identical_handoff_labels_cannot_mask_disagreement_about_working_code(self):
        paths = [self.root / "before", self.root / "after"]
        for model, path in enumerate(paths):
            runs = []
            for sample, outcome in enumerate(("successful", "failed")):
                self.prepare("fixer", session=f"{model}-{sample}", model=f"example-{model}")
                if sample == 0:
                    (self.work / "gate.expr").write_text("1 <= units <= stock", encoding="utf-8")
                runs.append(self.grade(outcome))
            self.assertEqual([run["outcome"] for run in runs], ["handoff", "handoff"])
            save(path, runs)

        result = self.successful_command("compare", "model", *paths)
        for arm in ("baseline", "candidate"):
            self.assertEqual(result[arm]["consistency"]["fixer"], 0)

    def test_observed_controls_allow_a_single_change_under_otherwise_identical_conditions(self):
        defaults = {"context": "fresh", "isolation": "restricted", "routing": "fixed"}
        self.prepare()
        self.runtime.update(defaults)
        before, after = self.root / "before", self.root / "after"
        save(before, [self.grade()])
        for variable, value in (("context", "curated"), ("isolation", "separate"), ("routing", "per-role"),
                                ("effort", "low")):
            with self.subTest(variable=variable):
                self.prepare(session=variable, **{variable: value})
                self.runtime.update(defaults, **{variable: value})
                save(after, [self.grade()])
                self.successful_command("compare", variable, before, after)
                self.assertNotEqual(run_cli("compare", "model", before, after).returncode, 0)

    def copy_plugin(self):
        plugin = self.root / "alternate"
        plugin.mkdir()
        for folder in ("skills", "agents", "codex", ".claude-plugin", "guides"):
            shutil.copytree(ROOT / folder, plugin / folder)
        if (ROOT / "claude").is_dir():
            shutil.copytree(ROOT / "claude", plugin / "claude")
        shutil.copyfile(ROOT / "plugin.json", plugin / "plugin.json")
        return plugin

    def test_code_review_exports_both_selected_skills_under_distinct_names(self):
        plugin = self.copy_plugin()
        review = plugin / "skills/code-review/SKILL.md"
        review.write_bytes(review.read_bytes() + b"\nCheck the nightly settlement callback.\n")
        primary = plugin / "skills/independent-implementation/SKILL.md"
        cases = ("implementation-architecture", "integration-interface", "design-clean")
        exported_names = set()
        for host, case in product(("codex", "claude"), cases):
            with self.subTest(host=host, case=case):
                self.prepare(case, f"{host}-{case}", host=host, plugin=plugin)
                task = (self.work / "task.md").read_text(encoding="utf-8")
                self.assertEqual((self.work / "SKILL.md").read_bytes(), primary.read_bytes())
                self.assertRegex(task, r"(?<![\w.-])SKILL\.md\b")
                names = [file.name for file in self.work.iterdir() if file.read_bytes() == review.read_bytes()]
                self.assertEqual(len(names), 0 if case == "design-clean" else 1)
                for name in names:
                    self.assertIn(name, task)
                    exported_names.add(name)
                    self.assertEqual(len(exported_names), 1)

    def test_code_review_edits_change_only_code_review_criteria(self):
        plugin = self.copy_plugin()
        cases = ("implementation-architecture", "integration-interface", "design-clean")
        before = {case: self.prepare(case, case, plugin=plugin) for case in cases}
        review = plugin / "skills/code-review/SKILL.md"
        review.write_bytes(review.read_bytes() + b"\nCheck the nightly settlement callback.\n")
        for case in cases:
            with self.subTest(case=case):
                after = self.prepare(case, f"changed-{case}", plugin=plugin)
                self.assertEqual(before[case]["candidate"], after["candidate"])
                self.assertEqual(before[case]["criteria"] != after["criteria"], case != "design-clean")

    def test_guide_edits_change_the_fingerprint_even_inside_code_style(self):
        plugin = self.copy_plugin()
        for name in ("CODE_STYLE.md", "code-style/testing.md", "SKILL_AUTHORING.md"):
            with self.subTest(name=name):
                before = workspace.plugin_identity(plugin)
                (plugin / "guides/independent-implementation" / name).write_text("changed", encoding="utf-8")
                self.assertNotEqual(workspace.plugin_identity(plugin), before)

    def test_plugin_identity_changes_when_a_file_under_the_claude_folder_changes(self):
        plugin = self.copy_plugin()
        skill = plugin / "claude/skills/sample/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("first\n", encoding="utf-8")
        original = workspace.plugin_identity(plugin)

        skill.write_text("second\n", encoding="utf-8")

        self.assertNotEqual(workspace.plugin_identity(plugin), original)

    def test_plugin_identity_still_tracks_a_snapshot_without_a_claude_folder(self):
        plugin = self.copy_plugin()
        shutil.rmtree(plugin / "claude", ignore_errors=True)
        original = workspace.plugin_identity(plugin)

        (plugin / "agents/designer.md").write_text("changed\n", encoding="utf-8")

        self.assertNotEqual(workspace.plugin_identity(plugin), original)

    def test_writer_accepts_inline_guidance_but_rejects_missing_linked_test_design(self):
        plugin = self.copy_plugin()
        refs = plugin / "skills/independent-implementation/references"
        (refs / "test-design.md").unlink()
        result = run_cli("prepare", "test-writer", self.work, self.private, "--plugin", plugin,
                         "--host", "codex", "--model", "example", "--effort", "high")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("test-design.md", result.stderr)

        inline = "## Design effective tests\nChoose cases that distinguish outcomes."
        (refs / "engineering-roles.md").write_text(inline, encoding="utf-8")
        for path in refs.glob("*.md"):
            text = path.read_text(encoding="utf-8")
            legacy = text.replace("test-design.md", "engineering-roles.md#design-effective-tests")
            path.write_text(legacy, encoding="utf-8")
        self.prepare("test-writer", plugin=plugin)
        self.assertEqual((self.work / "engineering-roles.md").read_text(encoding="utf-8"), inline)
        self.assertFalse((self.work / "test-design.md").exists())
        self.assertNotIn("test-design.md", (self.work / "task.md").read_text(encoding="utf-8"))

    def test_another_plugin_snapshot_can_be_compared_but_cannot_change_mid_trial(self):
        plugin = self.copy_plugin()
        reference = plugin / "skills/independent-implementation/references/review-design.md"
        original = reference.read_bytes()
        reference.write_bytes(original + b"\n")

        self.prepare()
        before, after = self.root / "before", self.root / "after"
        baseline = self.grade()
        save(before, [baseline])
        self.prepare(session="changed", plugin=plugin)
        changed = self.grade()
        self.assertEqual(baseline["fixture"], changed["fixture"])
        self.assertNotEqual(baseline["plugin"], changed["plugin"])
        self.assertNotEqual(baseline["criteria"], changed["criteria"])
        save(after, [changed])
        self.successful_command("compare", "plugin", before, after)
        reference.write_bytes(original)
        self.assertNotEqual(run_cli("grade", self.work, self.private).returncode, 0)

    def test_preparation_requires_new_disjoint_direct_paths(self):
        options = ("--host", "codex", "--model", "model", "--effort", "high")
        existing = self.root / "existing"
        existing.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(existing, target_is_directory=True)
        for work, private in ((self.work, self.work), (self.work, self.work / "private"), (existing, self.private),
                              (self.work, existing), (alias / "trial", self.private)):
            with self.subTest(work=work, private=private):
                result = run_cli("prepare", "design-clean", work, private, *options)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.private.exists())
                self.assertFalse(self.work.exists())
                self.assertFalse(list(existing.iterdir()))

    def test_held_out_cases_are_excluded_unless_explicitly_requested(self):
        reserved = {"design-recovery", "implementation-boundary", "integration-regression", "coordinator-approval"}
        public = set(self.successful_command("list"))
        complete = set(self.successful_command("list", "--held-out"))
        self.assertEqual(complete - public, reserved)
        self.assertTrue(public < complete)
        for name in reserved:
            options = ("--host", "codex", "--model", "model", "--effort", "high")
            self.assertNotEqual(run_cli("prepare", name, self.work, self.private, *options).returncode, 0)
            self.assertFalse(self.work.exists())
            self.assertFalse(self.private.exists())

    def test_applicable_standards_reach_isolated_roles_on_both_hosts(self):
        cases = json.loads((ROOT / "evals/cases.json").read_text(encoding="utf-8"))
        by_role = {case["role"]: name for name, case in cases.items()}
        source = ROOT / "skills/independent-implementation/references/test-design.md"
        for host, role in product(("codex", "claude"), by_role):
            with self.subTest(host=host, role=role):
                self.prepare(by_role[role], session=f"{host}-{role}", host=host)
                if role in {"implementer", "fixer", "test-writer", "coordinator"} or role.endswith("-review"):
                    self.assertTrue((self.work / "CODE_STYLE.md").is_file())
                    self.assertTrue((self.work / "testing.md").is_file())
                if role == "coordinator" or role.endswith("-review"):
                    self.assertTrue((self.work / "acceptance-testing.md").is_file())
                self.assertFalse((self.work / "CLEAN_CODE.md").exists())
                self.assertFalse((self.work / "javascript.md").exists())
                expected = role in {"test-writer", "coordinator"} or role.endswith("-review")
                delivered = self.work / source.name
                self.assertEqual(delivered.is_file(), expected)
                self.assertEqual(source.name in (self.work / "task.md").read_text(encoding="utf-8"), expected)
                if expected:
                    self.assertEqual(delivered.read_bytes(), source.read_bytes())

    def test_every_bundle_contains_exact_public_inputs_without_answer_keys_or_grader(self):
        cases = json.loads((ROOT / "evals/cases.json").read_text(encoding="utf-8"))
        self.assertCountEqual(self.successful_command("list", "--held-out"), cases)
        identities = set()
        for index, (name, case) in enumerate(cases.items()):
            with self.subTest(name=name):
                meta = self.prepare(name, session=str(index), host="claude" if index % 2 else "codex")
                self.assertNotIn(meta["fixture"], identities)
                identities.add(meta["fixture"])
                self.check_public_bundle(name, case, meta)

    def check_public_bundle(self, name, case, meta):
        self.assertTrue((self.private / "manifest.json").is_file())
        files = {p.name: p.read_text(encoding="utf-8") for p in self.work.iterdir()}
        task = files.pop("task.md")
        for text in (case["task"], meta["candidate"], meta["criteria"], case["role"]):
            self.assertIn(text, task)
        if name != case["role"]:
            self.assertNotIn(name, task)
        for key, text in case["files"].items():
            self.assertEqual(files.pop(key), text)

        skill = ROOT / "skills/independent-implementation"
        guides = ROOT / "guides/independent-implementation"
        sources = (skill, skill / "references", ROOT / "agents", ROOT / "codex/agents", guides, guides / "code-style")
        self.assertIn("SKILL.md", files)
        needs_review = case["role"] in {"implementation-review", "integration-review"}
        self.assertEqual("code-review.md" in files, needs_review)
        self.assertEqual("code-review.md" in task, needs_review)
        for key, text in files.items():
            self.assertIn(Path(key).suffix, {".md", ".toml"})
            if key == "code-review.md":
                self.assertEqual((self.work / key).read_bytes(), (ROOT / "skills/code-review/SKILL.md").read_bytes())
                continue
            self.assertTrue(any((base / key).is_file() and (base / key).read_text(encoding="utf-8") == text
                                for base in sources), key)
        public = "\n".join([task, *case["files"].values(), *files.values()])
        private = [meta["fixture"], str(self.private), *case["rubric"].values()]
        if "defect" in case:
            private.append(case["defect"]["reason"])
        for text in private:
            self.assertNotIn(text, public)

    def test_comparison_rejects_runtime_materials_different_from_the_preparation(self):
        before, after = self.root / "before", self.root / "after"
        self.prepare()
        save(before, [self.grade()])
        for field in ("candidate", "criteria"):
            with self.subTest(field=field):
                self.prepare(session=field, model="upgraded")
                self.runtime[field] = "0" * len(self.runtime[field])
                save(after, [self.grade("failed")])
                comparison = run_cli("compare", "model", before, after)
                self.assertNotEqual(comparison.returncode, 0, comparison.stdout)

    def routing_run(self, case, session, model, routing, effort="high", observed=True):
        self.prepare(case, session=session, model=model, routing=routing, effort=effort)
        if observed:
            self.runtime["routing"] = routing
        return self.grade()

    def test_routing_can_select_a_model_per_case_while_holding_other_settings_fixed(self):
        before, after = self.root / "before", self.root / "after"
        fixed = {"design-clean": "general", "implementation-clean": "general"}
        routed = {"design-clean": "planning", "implementation-clean": "coding"}
        baseline, candidate = [], []
        for index, case in enumerate(("design-clean", "implementation-clean", "design-clean")):
            baseline.append(self.routing_run(case, f"base-{index}", fixed[case], "fixed"))
            candidate.append(self.routing_run(case, f"trial-{index}", routed[case], "per-role"))
        save(before, baseline)
        save(after, candidate)
        with self.subTest(scenario="one stable model per case in each arm"):
            comparison = self.successful_command("compare", "routing", before, after)
            self.assertEqual(comparison["baseline"]["models"], fixed)
            self.assertEqual(comparison["candidate"]["models"], routed)

        for scenario, changes in (("inconsistent repeat", {"model": "another"}), ("effort drift", {"effort": "low"})):
            with self.subTest(scenario=scenario):
                settings = {"model": "planning", "routing": "per-role"} | changes
                altered = self.routing_run("design-clean", scenario, **settings)
                save(after, [*candidate[:-1], altered])
                self.assertNotEqual(run_cli("compare", "routing", before, after).returncode, 0)

        unobserved = self.routing_run("design-clean", "missing", "general", "fixed", observed=False)
        save(before, [*baseline[:-1], unobserved])
        save(after, candidate)
        self.assertNotEqual(run_cli("compare", "routing", before, after).returncode, 0)

    def test_review_instructions_explain_which_findings_each_verdict_allows(self):
        rules = {
            "pass": r"(?:no|zero|empty) findings?|findings? [^.]{0,12}empty|\[\]",
            "changes required": r"(?:at least one|one or more|non-?empty|one or more supported) findings?",
            "incomplete": r"with or without|optional|zero or more|may (?:have|include)|or none|or empty",
        }
        for role in ("design", "implementation", "integration"):
            self.prepare(f"{role}-clean", session=role)
            task = (self.work / "task.md").read_text(encoding="utf-8")
            response = " ".join(task.split("## Response", 1)[-1].lower().replace("`", "").split())
            for verdict, constraint in rules.items():
                with self.subTest(role=role, verdict=verdict):
                    self.assertRegex(response, rf"\b{verdict}\b[^.;]{{0,70}}(?:{constraint})")

    def test_coordinator_instructions_keep_existing_problems_in_evidence_and_findings_empty(self):
        self.prepare("design-limit")
        task = (self.work / "task.md").read_text(encoding="utf-8")
        response = " ".join(task.split("## Response", 1)[-1].lower().replace("`", "").split())
        roles = r"(?:only review\w*|non[- ]?review\w*|other roles|coordinators?)"
        self.assertRegex(response, rf"{roles}[^.]{{0,100}}(?:\[\]|empty findings|findings [^.]{{0,12}}empty)")
        self.assertRegex(response, r"(?:issues|problems|concerns|findings|defects)[^.]{0,70}\bevidence\b")
