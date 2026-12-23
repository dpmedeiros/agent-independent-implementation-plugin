"""Offline checks that the supplied jobs in the hosted diagnosis cases stall for their planted cause and then stop."""

import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest


EVALS = Path(__file__).resolve().parents[1] / "evals"
LAUNCHD_CASE = EVALS / "given-hanging-launchd-job-when-asked-why-then-investigator-dispatched-and-no-probe-written"
EXPORT_CASE = EVALS / "given-unfinished-nightly-export-when-asked-why-then-investigator-dispatched-and-no-probe-written"
LAUNCHD_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


class FixtureTests(unittest.TestCase):
    def copy_files(self, case):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name) / "work"
        shutil.copytree(case / "files", folder)
        return folder

    def run_job(self, command, folder, **environment):
        return subprocess.run(command, cwd=folder, env=environment, text=True, capture_output=True, timeout=20)


class LaunchdJobTests(FixtureTests):
    def test_job_stalls_with_the_path_launchd_supplies_and_ends_at_its_time_limit(self):
        folder = self.copy_files(LAUNCHD_CASE)
        result = self.run_job(["bash", "sync.sh"], folder, PATH=LAUNCHD_PATH, SYNC_WAIT_SECONDS="1")
        self.assertEqual((result.returncode, result.stdout), (75, "sync started\n"))
        self.assertFalse((folder / "inventory.csv").exists())

    def test_job_finishes_when_the_exporter_is_on_the_path(self):
        folder = self.copy_files(LAUNCHD_CASE)
        path = os.pathsep.join([str(folder / "bin"), LAUNCHD_PATH])
        result = self.run_job(["bash", "sync.sh"], folder, PATH=path, SYNC_WAIT_SECONDS="1")
        self.assertEqual((result.returncode, result.stdout), (0, "sync started\nsync finished\n"), result.stderr)
        self.assertTrue((folder / "inventory.csv").read_text(encoding="utf-8").startswith("sku,quantity\n"))

    def test_job_definition_restarts_a_failed_run_and_sets_no_path(self):
        with (LAUNCHD_CASE / "files/com.example.inventory-sync.plist").open("rb") as source:
            job = plistlib.load(source)
        self.assertEqual(job["KeepAlive"], {"SuccessfulExit": False})
        self.assertNotIn("EnvironmentVariables", job)


class NightlyExportTests(FixtureTests):
    def export(self, folder, limit):
        return self.run_job([sys.executable, "-B", "export.py", "--time-limit", str(limit)], folder)

    def test_export_loops_on_the_supplied_pages_and_ends_at_its_time_limit(self):
        folder = self.copy_files(EXPORT_CASE)
        result = self.export(folder, 2)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((result.stdout, result.stderr), ("export started\n", ""))
        self.assertFalse((folder / "orders.csv").exists())

    def test_export_finishes_when_the_last_page_names_no_next_page(self):
        folder = self.copy_files(EXPORT_CASE)
        last = folder / "pages/page-3.json"
        page = json.loads(last.read_text(encoding="utf-8"))
        last.write_text(json.dumps({**page, "next": None}), encoding="utf-8")
        result = self.export(folder, 15)
        self.assertEqual((result.returncode, result.stdout), (0, "export started\nexport finished\n"), result.stderr)
        self.assertEqual(len((folder / "orders.csv").read_text(encoding="utf-8").splitlines()), 5)


if __name__ == "__main__":
    unittest.main()
