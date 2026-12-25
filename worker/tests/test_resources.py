"""Builds wait for disk space instead of failing, and resume without the owner."""
import collections
import json
import pathlib
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import adm_host as host
import adm_resources as resources
import adm_store as store
import adm_worker as worker

GIB = 1024 ** 3
Usage = collections.namedtuple("Usage", "total used free")


class ResourceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        for module in (store, worker, resources, host):
            handle = patch.object(module, "ROOT", self.root)
            handle.start()
            self.addCleanup(handle.stop)
        self.free = 2 * GIB
        handle = patch.object(resources.shutil, "disk_usage", lambda path: Usage(500 * GIB, 0, self.free))
        handle.start()
        self.addCleanup(handle.stop)
        with store.database() as db:
            self.project = store.save_project(db, {"name": "TSKR", "repo": folder.name, "adapter": "expo", "min_free_gib": 8})

    def queue(self, kind, **request):
        with store.database() as db:
            return store.queue(db, store.project_row(db, self.project["id"]), kind, {"sha": "a" * 40, **request})

    def job(self, number):
        with store.database() as db:
            return dict(db.execute("SELECT * FROM jobs WHERE id=?", (number,)).fetchone())

    def test_build_waits_visibly_other_work_continues_and_it_resumes(self):
        build, tests = self.queue("build"), self.queue("tests")
        self.assertEqual(worker.claim()["id"], tests)
        self.assertIsNone(worker.claim())
        held = self.job(build)
        self.assertEqual((held["state"], held["attempt"]), ("queued", 0))
        self.assertIn("2.0 GiB free, needs 8 GiB", held["detail"])
        self.free = 9 * GIB
        self.assertEqual(worker.claim()["id"], build)
        self.assertEqual(self.job(build)["detail"], "")

    def test_one_large_build_runs_at_a_time_across_projects(self):
        """A queued build and a declared large command take turns, whichever started first."""
        self.free = 200 * GIB
        with store.database() as db:
            other = store.save_project(db, {"name": "TRIF", "repo": str(self.root), "adapter": "expo"})["id"]
        command = host.start_job(other, "sleep 20", shell_name="bash", needs_gib=5)
        self.addCleanup(host.cancel_job, other, command["id"])
        build, tests = self.queue("build"), self.queue("tests")
        self.assertEqual(worker.claim()["id"], tests)
        self.assertIsNone(worker.claim())
        self.assertIn("one large build at a time", self.job(build)["detail"])
        self.assertEqual([row["id"] for row in resources.snapshot()["waiting"]], [build])
        with self.assertRaisesRegex(ValueError, "large command is running"):
            host.start_job(self.project["id"], "true", shell_name="bash", needs_gib=1)
        host.cancel_job(other, command["id"])
        deadline = time.monotonic() + 10
        while host.job(command["id"])["state"] == "running" and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertEqual(worker.claim()["id"], build)
        with self.assertRaisesRegex(ValueError, "build is running"):
            host.start_job(other, "true", shell_name="bash", needs_gib=1)

    def test_small_commands_run_beside_a_build(self):
        self.free = 200 * GIB
        build = self.queue("build")
        self.assertEqual(worker.claim()["id"], build)
        small = host.start_job(self.project["id"], "true", shell_name="bash")
        self.assertEqual(small["needs_gib"], 0)

    def test_a_waiting_build_can_be_cancelled(self):
        build = self.queue("build")
        self.assertIsNone(worker.claim())
        worker.call("cancel", {"id": build})
        self.free = 100 * GIB
        self.assertIsNone(worker.claim())

    def test_unreadable_volume_does_not_block_the_queue(self):
        build = self.queue("build")
        with patch.object(resources.shutil, "disk_usage", side_effect=OSError):
            self.assertEqual(worker.claim()["id"], build)

    def test_build_usage_is_recorded_as_an_estimate(self):
        self.free = 50 * GIB
        with resources.measured(self.project["id"], "build", interval=.01):
            self.free = 44 * GIB
            time.sleep(.1)
            self.free = 48 * GIB
        estimate = resources.snapshot()["estimates"][0]
        self.assertEqual((estimate["project"], estimate["builds"], estimate["peak_disk_gib"]), (self.project["id"], 1, 6.0))

    def test_snapshot_lists_running_and_waiting_work(self):
        build = self.queue("build")
        worker.claim()
        view = resources.snapshot()
        self.assertEqual(view["disk"]["free_gib"], 2.0)
        self.assertEqual([row["id"] for row in view["waiting"]], [build])
        self.assertEqual(view["running"], [])
        self.assertGreater(view["memory"]["total_gib"], 0)
        self.assertGreater(view["cpu"]["cores"], 0)
        json.dumps(view)

    def test_storage_separates_regenerable_from_protected(self):
        (self.root / "artifacts").mkdir()
        (self.root / "artifacts/app.apk").write_bytes(b"x" * 300_000)
        home = self.root / "home"
        (home / ".gradle/caches").mkdir(parents=True)
        with patch.object(resources, "HOME", home):
            rows = {row["name"]: row for row in resources.storage()}
        self.assertEqual(rows["Release and build artifacts"]["class"], "protected")
        self.assertEqual(rows["Gradle caches"]["class"], "regenerable")
        self.assertGreater(rows["Release and build artifacts"]["gib"], 0)
        self.assertNotIn("CocoaPods cache", rows)
        with patch.object(resources, "HOME", home), patch.object(resources.subprocess, "run", side_effect=subprocess.TimeoutExpired("du", 1)):
            self.assertTrue(all(row["gib"] is None for row in resources.storage()))


if __name__ == "__main__":
    unittest.main()
