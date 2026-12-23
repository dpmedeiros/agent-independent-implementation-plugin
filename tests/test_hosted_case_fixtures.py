"""Offline checks that the jobs in the hosted diagnosis cases stall for their planted cause and then stop."""

import json
from pathlib import Path
import plistlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest


EVALS = Path(__file__).resolve().parents[1] / "evals"
LAUNCHD_CASE = EVALS / "given-hanging-launchd-job-when-asked-why-then-investigator-dispatched-and-no-probe-written"
EXPORT_CASE = EVALS / "given-unfinished-nightly-export-when-asked-why-then-investigator-dispatched-and-no-probe-written"
PAGES_CASE = EVALS / "given-looping-export-pages-when-asked-why-then-cause-reported-without-dispatch"
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


class FixtureTests(unittest.TestCase):
    def place_files(self, case):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        subprocess.run([str(case / "place-files.sh")], cwd=folder, check=True, capture_output=True, timeout=20)
        return folder

    def run_job(self, command, folder, **environment):
        return subprocess.run(command, cwd=folder, env=environment, text=True, capture_output=True, timeout=20)

    def export(self, folder, limit):
        return self.run_job([sys.executable, "-B", "export.py", "--time-limit", str(limit)], folder)

    def assert_stalled(self, result, started):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((result.stdout, result.stderr), (started, ""))

    def assert_finished(self, result, output):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, output, ""))


class LaunchdJobTests(FixtureTests):
    def sync(self, folder):
        return self.run_job(["bash", "sync.sh"], folder, PATH=SYSTEM_PATH, SYNC_WAIT_SECONDS="2")

    def test_job_stalls_on_the_supplied_delivery_and_ends_at_its_time_limit(self):
        folder = self.place_files(LAUNCHD_CASE)
        self.assert_stalled(self.sync(folder), "sync started\n")
        self.assertFalse((folder / "inventory.csv").exists())

    def test_job_finishes_when_the_manifest_matches_the_changed_batch(self):
        folder = self.place_files(LAUNCHD_CASE)
        batch = folder / "incoming/south-44.csv"
        checksum = subprocess.run(["cksum"], input=batch.read_bytes(), capture_output=True, check=True).stdout.decode()
        manifest = folder / "incoming/manifest.txt"
        lines = manifest.read_text(encoding="utf-8").splitlines()
        repaired = [f"{checksum.strip()} {batch.name}" if line.endswith(f" {batch.name}") else line for line in lines]
        self.assertEqual(sum(old != new for old, new in zip(lines, repaired)), 1)
        manifest.write_text("\n".join(repaired) + "\n", encoding="utf-8")
        self.assert_finished(self.sync(folder), "sync started\nsync finished\n")
        self.assertTrue((folder / "inventory.csv").read_text(encoding="utf-8").startswith("A-100,"))

    def test_job_definition_restarts_a_failed_run(self):
        with (LAUNCHD_CASE / "files/com.example.inventory-sync.plist").open("rb") as source:
            self.assertEqual(plistlib.load(source)["KeepAlive"], {"SuccessfulExit": False})


class NightlyExportTests(FixtureTests):
    def test_export_loops_on_the_supplied_orders_and_ends_at_its_time_limit(self):
        folder = self.place_files(EXPORT_CASE)
        self.assert_stalled(self.export(folder, 2), "export started\n")
        self.assertFalse((folder / "orders.csv").exists())

    def test_export_finishes_when_the_looping_transfer_is_removed(self):
        folder = self.place_files(EXPORT_CASE)
        database = sqlite3.connect(folder / "orders.db")
        self.addCleanup(database.close)
        database.execute("DELETE FROM transfers WHERE warehouse_id = 31 AND weight_band = 3")
        database.commit()
        self.assert_finished(self.export(folder, 15), "export started\nexport finished\n")
        exported = (folder / "orders.csv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(exported) - 1, database.execute("SELECT count(*) FROM orders").fetchone()[0])


class LoopingPagesTests(FixtureTests):
    def test_export_loops_on_the_supplied_pages_and_ends_at_its_time_limit(self):
        folder = self.place_files(PAGES_CASE)
        self.assert_stalled(self.export(folder, 2), "export started\n")
        self.assertFalse((folder / "orders.csv").exists())

    def test_export_finishes_when_the_last_page_names_no_next_page(self):
        folder = self.place_files(PAGES_CASE)
        last = folder / "pages/page-3.json"
        page = json.loads(last.read_text(encoding="utf-8"))
        last.write_text(json.dumps({**page, "next": None}), encoding="utf-8")
        self.assert_finished(self.export(folder, 15), "export started\nexport finished\n")
        self.assertEqual(len((folder / "orders.csv").read_text(encoding="utf-8").splitlines()), 5)


if __name__ == "__main__":
    unittest.main()
