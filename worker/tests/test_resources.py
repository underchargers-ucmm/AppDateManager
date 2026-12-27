"""Builds wait for disk space instead of failing, and resume without the owner."""
import collections
import json
import os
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
        handle = patch.object(resources, "processes", lambda: "")  # This computer may be building something.
        handle.start()
        self.addCleanup(handle.stop)
        handle = patch.object(host, "__file__", str(pathlib.Path(__file__).with_name("alone.py")))  # The same for a job's own process.
        handle.start()
        self.addCleanup(handle.stop)
        handle = patch.object(resources.shutil, "disk_usage", lambda path: Usage(500 * GIB, 0, self.free))
        handle.start()
        self.addCleanup(handle.stop)
        if os.environ.get("ADM_TEST_INSIDE_SANDBOX"):  # macOS does not nest sandboxes. ADM's approved terminal already contains these commands.
            handle = patch.object(host, "guarded", lambda argv, *a, **k: list(argv))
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
        self.assertIn("2.0 GiB free, needs 15 GiB", held["detail"])
        self.free = 14.9 * GIB  # More than this project's own 8, and still less than the owner's rule for every build.
        self.assertIsNone(worker.claim())
        self.free = 15 * GIB
        self.assertEqual(worker.claim()["id"], build)
        self.assertEqual(self.job(build)["detail"], "")

    def wait_for(self, identifier, state):
        deadline = time.monotonic() + 15
        while (found := host.job(identifier))["state"] != state and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertEqual(found["state"], state, found)
        return found

    def other(self):
        with store.database() as db:
            return store.save_project(db, {"name": "TRIF", "repo": str(self.root), "adapter": "expo"})["id"]

    def large(self, project, command="sleep 20", **extra):
        job = host.start_job(project, command, shell_name="bash", needs_gib=1, **extra)
        self.addCleanup(host.cancel_job, project, job["id"])
        return job

    def finish(self, number):
        with store.database() as db:
            db.execute("UPDATE jobs SET state='success' WHERE id=?", (number,))

    def test_large_builds_take_turns_across_projects_and_start_by_themselves(self):
        self.free = 200 * GIB
        other = self.other()
        first = self.large(other)
        build, tests = self.queue("build"), self.queue("tests")
        self.assertEqual(worker.claim()["id"], tests)
        self.finish(tests)
        self.assertIsNone(worker.claim())
        self.assertIn("one large build at a time", self.job(build)["detail"])
        self.assertEqual([row["id"] for row in resources.snapshot()["waiting"]], [build])
        host.cancel_job(other, first["id"])
        self.assertEqual(worker.claim()["id"], build)
        second = self.large(self.project["id"], "echo started")
        self.assertEqual(second["state"], "waiting")
        self.assertIn("queued build", host.job(second["id"])["detail"])
        self.assertEqual([row["id"] for row in resources.snapshot()["waiting_commands"]], [second["id"]])
        self.assertEqual(resources.snapshot({other})["waiting_commands"], [])  # Another project's command stays private.
        self.finish(build)
        self.assertIn("started", self.wait_for(second["id"], "exited")["output"])

    def test_a_waiting_command_can_be_cancelled_and_never_runs(self):
        self.free = 200 * GIB
        build = self.queue("build")
        worker.claim()
        marker = self.root / "ran"
        job = self.large(self.project["id"], f"touch {marker}")
        self.assertEqual(host.cancel_job(self.project["id"], job["id"])["state"], "cancelled")
        self.finish(build)
        time.sleep(1.5)
        self.assertFalse(marker.exists())

    def test_waiting_does_not_stretch_the_owners_time_window(self):
        """An approved host command must end when the owner's hour ends, also when it spent that hour waiting."""
        self.free = 200 * GIB
        self.queue("build")
        worker.claim()
        marker = self.root / "ran"
        job = self.large(self.project["id"], f"touch {marker}", timeout=1)
        self.wait_for(job["id"], "timed_out")
        self.assertFalse(marker.exists())

    def test_builds_nobody_declared_are_recognized_from_the_command(self):
        for text in ("xcodebuild -scheme App build", "cd ios && xcodebuild archive", "./gradlew assembleRelease", "cd android; ./gradlew :app:bundleRelease --info",
                     "npx expo run:ios", "exec nice -n 10 cargo build --release", "CI=1 npm run tauri build", "eas build --local -p ios", "pod install", "npx --no-install expo run:android"):
            with self.subTest(text):
                self.assertTrue(resources.heavy_command(text))
        for text in ("xcodebuild -version", "xcodebuild test-without-building -xctestrun x", "grep xcodebuild log.txt", "ps ax | grep gradlew", "./gradlew --status",
                     "npm test", "echo 'pod install'", "git commit -m 'cargo build'", "npx vite --port 5173", "eas build:list"):
            with self.subTest(text):
                self.assertFalse(resources.heavy_command(text))
        self.free = 200 * GIB
        self.queue("build")
        worker.claim()
        job = host.start_job(self.project["id"], "false && ./gradlew assembleRelease", shell_name="bash")
        self.assertEqual(job["state"], "waiting")
        host.cancel_job(self.project["id"], job["id"])
        with self.assertRaisesRegex(ValueError, "host_job_start"):
            host.run(self.project["id"], "false && ./gradlew assembleRelease", shell_name="bash")

    def test_builds_started_outside_adm_are_seen_on_the_mac(self):
        listing = lambda *rows: subprocess.CompletedProcess([], 0, stdout="\n".join(rows).encode())
        build = "  812 05:10 /Applications/Xcode.app/Contents/Developer/usr/bin/xcodebuild -scheme TSKR build"
        with patch.object(resources, "processes", lambda: listing(build).stdout.decode()):
            self.assertEqual(resources.outside_build(), "Xcode")
        for row in ("9204 06:22:25 /usr/bin/xcodebuild test-without-building -project x",  # Appium's helper runs for hours.
                    "  77 09:00:00 /usr/bin/xcodebuild -scheme Old build", "  78 2-01:00:00 /usr/bin/xcodebuild build",
                    "  90 01:00 java org.gradle.launcher.daemon.bootstrap.GradleDaemon 9.4.1", "  91 00:01 vim xcodebuild.md"):
            with self.subTest(row), patch.object(resources, "processes", lambda: row):
                self.assertIsNone(resources.outside_build())
        for row, name in (("5 00:09 java -cp w.jar org.gradle.wrapper.GradleWrapperMain assembleRelease", "Gradle"), ("6 00:09 /Users/a/.cargo/bin/rustc --crate-name x", "Rust")):
            with patch.object(resources, "processes", lambda: row):
                self.assertEqual(resources.outside_build(), name)
        self.free = 200 * GIB
        number = self.queue("build")
        with patch.object(resources, "processes", lambda: build):
            self.assertIsNone(worker.claim())
            self.assertIn("Xcode build outside ADM", self.job(number)["detail"])
        self.assertEqual(worker.claim()["id"], number)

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
        self.assertEqual(view["estimates"][0]["forecast"], {"starts_now": False, "short_gib": 13, "free_at_its_peak_gib": None})
        self.assertIn("about 0.4 GiB would be left", resources.forecast(15, 15, 14.6)["warning"])
        self.assertNotIn("warning", resources.forecast(30, 15, 14.6))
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
