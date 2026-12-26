"""Exercise ADM against actual Git repositories and subprocesses in an isolated data directory."""
import json
import os
import pathlib
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile

WORKER = pathlib.Path(__file__).resolve().parents[1] / "adm_worker.py"
ALONE = pathlib.Path(__file__).resolve().parent / "alone.py"
sys.path.insert(0, str(WORKER.parent))
import adm_android
import adm_expo
import adm_process
import adm_store

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.local = tempfile.TemporaryDirectory(prefix="adm-tests-")
        self.addCleanup(self.local.cleanup)
        self.repo = pathlib.Path(self.local.name) / "origin"
        self.repo.mkdir()
        self.data = pathlib.Path(self.local.name) / "state"
        self.env = {**os.environ, "ADM_DATA_DIR": str(self.data), "GIT_AUTHOR_NAME": "ADM fixture",
                    "GIT_COMMITTER_NAME": "ADM fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                    "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}
        self.git("init", "-q", "-b", "main")
        self.sha = self.commit("one")
        self.processes = []
        self.addCleanup(self.stop_workers)

    def stop_workers(self):
        for process in self.processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

    def git(self, *args):
        return subprocess.check_output(["git", *args], env=self.env, cwd=self.repo, text=True).strip()

    def commit(self, value):
        (self.repo / "app.py").write_text(f"print({value!r})\n")
        self.git("add", "app.py")
        self.git("commit", "-qm", value)
        return self.git("rev-parse", "HEAD")

    def call(self, action, **data):
        result = subprocess.run([sys.executable, str(WORKER), "call"], env=self.env, text=True, check=True,
                                input=json.dumps({"action": action, "data": data}), capture_output=True, timeout=15)
        payload = json.loads(result.stdout)
        if "error" in payload:
            raise ValueError(payload["error"])
        return payload["ok"]

    def save(self, **settings):
        template = {
            "name": "Fixture", "repo": str(self.repo), "branch": "main", "retries": 0,
            "commands": {
                "unit": [sys.executable, "-m", "py_compile", "app.py"],
                "build": [sys.executable, "-c",
                          "import pathlib,py_compile; pathlib.Path('dist').mkdir();"
                          "py_compile.compile('app.py','dist/app.pyc',doraise=True)"],
            },
            "artifacts": ["dist"],
        }
        return self.call("save", project={**template, **settings})

    def once(self):
        subprocess.run([sys.executable, str(ALONE), "worker", "--once"], env=self.env, check=True, timeout=20)

    def start_worker(self):
        process = subprocess.Popen([sys.executable, str(ALONE), "worker"], env=self.env)
        self.processes.append(process)
        return process

    def get_job(self, number):
        return next(job for job in self.call("overview")["jobs"] if job["id"] == number)

    def enqueue(self, project, kind="build", **request):
        if not self.call("overview")["worker"]:
            self.start_worker()
            self.wait_for(lambda: self.call("overview")["worker"])
        return self.call("queue", project=project["id"], kind=kind, **request)

    def wait_for(self, predicate, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if item := predicate():
                return item
            time.sleep(.12)
        self.fail("Worker did not reach the expected state")

    def test_git_gives_up_on_a_server_that_stops_sending(self):
        """GitHub sometimes accepts a connection and then sends nothing. One such poll once waited 32 minutes."""
        import socket
        import adm_worker as worker
        runner = mock.Mock(text=lambda cwd, argv, label, **_: subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=20))
        with socket.socket() as silent, mock.patch.object(worker, "GIT_SILENCE", 1):
            silent.bind(("127.0.0.1", 0))
            silent.listen(1)
            result = worker.git(runner, self.repo, ["ls-remote", f"http://127.0.0.1:{silent.getsockname()[1]}/x.git"], "Fetch")
        self.assertIn("too slow", result.stderr)
        error = adm_process.Failed("Fetch failed")
        error.diagnostics = result.stderr
        self.assertTrue(worker.preflight.failure(error)["retryable"])

    def test_device_lab_uses_durable_worker_and_fails_wrong_avd(self):
        sdk=pathlib.Path(self.local.name)/"sdk"
        (sdk/"platform-tools").mkdir(parents=True)
        (sdk/"emulator").mkdir()
        adb=sdk/"platform-tools"/"adb"
        adb.write_text("""#!/usr/bin/env python3
import sys
args=sys.argv[1:]
if args==["devices"]:
    print("List of devices attached\\nemulator-5554\\tdevice\\nemulator-5556\\tdevice")
elif args[0:1]==["-s"]:
    serial=args[1]
    cmd=args[2:]
    if cmd==["get-state"]: print("device")
    elif cmd==["emu","avd","name"]: print(("Client" if serial=="emulator-5554" else "Tasker")+"\\nOK")
    elif cmd==["shell","getprop","sys.boot_completed"]: print("1")
    else: sys.exit(2)
else: sys.exit(2)
""")
        adb.chmod(0o700)
        emulator=sdk/"emulator"/"emulator"
        emulator.write_text("#!/bin/sh\nprintf 'Client\\nTasker\\nWrong\\n'\n")
        emulator.chmod(0o700)
        project=self.save(adapter="android",env={"ANDROID_HOME":str(sdk),"ANDROID_SDK_ROOT":str(sdk)})
        p=project["id"]
        pair={"client":{"avd":"Client","serial":"emulator-5554"},"tasker":{"avd":"Tasker","serial":"emulator-5556"}}
        self.call("device_lab_save_pair",project=p,pair=pair)
        steps=[{"role":"client","action":"boot"},{"role":"tasker","action":"boot"}]
        with self.assertRaisesRegex(ValueError,"Enable dedicated"):
            self.call("queue",project=p,kind="device_lab",steps=steps,approved=True)
        self.call("device_lab_enable",project=p,enabled=True)
        job=self.enqueue(project,kind="device_lab",steps=steps,approved=True)
        state=self.wait_for(lambda:(j:=self.get_job(job))["state"] in ("success","failed") and j)
        self.assertEqual(state["state"],"success",state["detail"])
        result=self.call("device_lab_result",project=p,job=job)
        self.assertEqual([s["status"] for s in result["report"]["steps"]],["passed","passed"])
        pair["client"]["avd"]="Wrong"
        self.call("device_lab_save_pair",project=p,pair=pair)
        self.call("device_lab_enable",project=p,enabled=True)
        job=self.enqueue(project,kind="device_lab",steps=steps,approved=True)
        state=self.wait_for(lambda:(j:=self.get_job(job))["state"] in ("success","failed") and j)
        self.assertEqual(state["state"],"failed")
        self.assertIn("not running the selected AVD",state["detail"])

    def test_self_update_holds_queue_until_target_starts(self):
        project = self.save()
        self.call("self_update_begin", current="0.2.0", target="0.2.1")
        self.assertTrue(self.call("overview")["settings"]["paused"])
        with self.assertRaisesRegex(ValueError, "holding the queue"):
            self.call("queue", project=project["id"], kind="fetch")
        with self.assertRaisesRegex(ValueError, "holding the queue"):
            self.call("settings", paused=False)
        self.assertFalse(self.call("self_update_complete", current="0.2.0"))
        self.assertTrue(self.call("overview")["self_update_pending"])
        self.assertTrue(self.call("self_update_complete", current="0.2.1"))
        self.assertFalse(self.call("overview")["settings"]["paused"])
        self.assertIsNone(self.call("overview")["self_update_pending"])

    def test_self_update_refuses_queued_work_and_downgrade(self):
        project = self.save()
        self.call("settings", paused=True)
        job = self.enqueue(project, kind="fetch")
        with self.assertRaisesRegex(ValueError, "queued and active"):
            self.call("self_update_begin", current="0.2.0", target="0.2.1")
        self.call("cancel", id=job)
        with self.assertRaisesRegex(ValueError, "newer"):
            self.call("self_update_begin", current="0.2.0", target="0.1.0")
        self.call("self_update_begin", current="0.2.0", target="0.2.1")
        self.call("self_update_complete", current="0.2.1")
        self.assertTrue(self.call("overview")["settings"]["paused"])

    def test_exact_commit_and_artifact(self):
        second = self.commit("two")
        project = self.save()
        self.assertNotEqual(second, self.sha)
        job = self.enqueue(project, sha=self.sha)
        status = self.wait_for(lambda: (j := self.get_job(job))["state"] in ("success", "failed") and j)
        self.assertEqual(status["state"], "success", status["detail"])
        self.assertEqual(status["sha"], self.sha)
        artifact, = self.call("overview")["artifacts"]
        path = self.call("artifact_path", id=artifact["id"])
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.namelist(), ["app.pyc"])
            archive.extract("app.pyc", self.local.name)
        output = subprocess.check_output([sys.executable, pathlib.Path(self.local.name) / "app.pyc"], text=True)
        self.assertEqual(output, "one\n")
        self.assertEqual(self.git("rev-parse", "HEAD"), second)
        with self.assertRaisesRegex(ValueError, "approval"):
            self.enqueue(project, kind="publish", sha=self.sha)
        with self.assertRaisesRegex(ValueError, "Credentials"):
            self.save(env={"EXPO_TOKEN": "a value"})

    def test_state_root_alias_preserves_artifact_build(self):
        # Reproduce macOS's symlinked temporary-directory prefix on any host.
        real_state = pathlib.Path(self.local.name) / "real-state"
        real_state.mkdir()
        self.data.symlink_to(real_state, target_is_directory=True)
        project = self.save()
        job = self.enqueue(project, sha=self.sha)
        status = self.wait_for(lambda: (j := self.get_job(job))["state"] in ("success", "failed") and j)
        self.assertEqual(status["state"], "success", status["detail"])
        artifact, = self.call("overview")["artifacts"]
        self.assertTrue(pathlib.Path(artifact["path"]).is_file())
        self.assertTrue(pathlib.Path(artifact["path"]).is_relative_to(real_state.resolve()))

    def test_automatic_build_exports_boolean_ci(self):
        project = self.save(auto=True, commands={
            "unit": [sys.executable, "-c", "import os; assert os.environ['CI']=='true'"],
            "build": [sys.executable, "-c",
                      "import os,pathlib; assert os.environ['CI']=='true';"
                      "pathlib.Path('dist').mkdir();pathlib.Path('dist/ok').write_text('ok')"],
        })
        self.once()
        self.once()
        result = next(job for job in self.call("overview")["jobs"] if job["project"] == project["id"])
        self.assertEqual(result["state"], "success", result["detail"])

    def test_automatic_commit_deduplication(self):
        project = self.save(auto=True)
        self.once()
        self.once()
        with sqlite3.connect(self.data / "jobs.sqlite") as db:
            db.execute("UPDATE projects SET next_poll=0,poll_error='Git failed' WHERE id=?", (project["id"],))
        self.once()
        results = self.call("overview")
        self.assertEqual([job["state"] for job in results["jobs"]], ["skipped", "success"], [job["detail"] for job in results["jobs"]])
        self.assertIsNone(self.call("overview")["projects"][0]["poll_error"])  # A later good poll ends an earlier failure.
        self.assertEqual(len(results["artifacts"]), 1)

    def test_a_status_check_does_not_stop_a_starting_worker(self):
        """Checks held the worker lock for an instant. A worker that started then found it taken and gave up without a word."""
        import fcntl
        import adm_worker as worker
        path = pathlib.Path(self.local.name) / "worker.lock"
        path.touch()
        with path.open() as check, path.open() as start:
            fcntl.flock(check, fcntl.LOCK_SH)
            self.assertFalse(worker.lock_held(path))  # Two checks at once do not mistake each other for a worker.
            threading.Timer(.1, fcntl.flock, (check, fcntl.LOCK_UN)).start()
            adm_store.take_lock(start)
            self.assertTrue(worker.lock_held(path))
            with path.open() as second, self.assertRaises(BlockingIOError):
                adm_store.take_lock(second)

    def test_worker_lock_and_running_cancellation(self):
        project = self.save(commands={"unit": [sys.executable, "-u", "-c", "import time; print('started'); time.sleep(90)"]})
        worker = self.start_worker()
        self.wait_for(lambda: self.call("overview")["worker"])
        self.once()
        job = self.enqueue(project, kind="tests")
        self.wait_for(lambda: any(line["message"] == "started" for line in self.call("logs", id=job)))
        self.call("cancel", id=job)
        self.wait_for(lambda: self.get_job(job)["state"] == "cancelled")
        self.assertIsNone(worker.poll())

    def test_retry_and_timeout(self):
        project = self.save(timeout=5, retries=1, commands={
            "unit": [sys.executable, "-c", "import time; time.sleep(90)"],
        })
        job = self.enqueue(project, kind="tests")
        self.wait_for(lambda: (status := self.get_job(job))["state"] == "queued" and status["attempt"] == 1)
        with sqlite3.connect(self.data / "jobs.sqlite") as db:
            db.execute("UPDATE jobs SET available=0 WHERE id=?", (job,))
        status = self.wait_for(lambda: (status := self.get_job(job))["state"] == "failed" and status, timeout=15)
        self.assertEqual(status["attempt"], 2)
        self.assertIn("timed out", status["detail"])

    def test_crash_releases_lock_and_recovers(self):
        marker = str(pathlib.Path(self.local.name) / "child.pid")
        project = self.save(commands={"unit": [sys.executable, "-u", "-c", f"import os,time,pathlib; pathlib.Path({marker!r}).write_text(str(os.getpid())); time.sleep(90)"]})
        worker = self.start_worker()
        self.wait_for(lambda: self.call("overview")["worker"])
        job = self.enqueue(project, kind="tests")
        self.wait_for(lambda: pathlib.Path(marker).exists())
        child = int(pathlib.Path(marker).read_text())
        worker.send_signal(signal.SIGKILL)
        worker.wait()
        self.wait_for(lambda: not self.call("overview")["worker"])
        self.once()
        self.assertIn("interrupted", self.get_job(job)["detail"])
        states = subprocess.run(["ps", "-o", "stat=", "-p", str(child)], capture_output=True, text=True)
        self.assertTrue(not states.stdout.strip() or states.stdout.strip().startswith("Z"))

    def test_failed_validation_never_accepts_output(self):
        project = self.save(commands={"unit": [sys.executable, "-c", "raise SystemExit(2)"],
                                     "build": [sys.executable, "-c", "raise SystemExit('should never run')"]})
        job = self.enqueue(project, sha=self.sha)
        status = self.wait_for(lambda: (item := self.get_job(job))["state"] == "failed" and item)
        self.assertIn("unit validation failed", status["detail"])
        self.assertEqual(self.call("overview")["artifacts"], [])
        self.assertNotIn("Compile local artifact", [line["message"] for line in self.call("logs", id=job)])

class ReleaseValidationTests(unittest.TestCase):
    def test_certificate_pin_comparison(self):
        sha1, sha256 = "a" * 40, "b" * 64
        cert = {"sha1": sha1, "sha256": sha256}
        output = f"Signer #1 certificate SHA-1 digest: {sha1}\nSigner #1 certificate SHA-256 digest: {sha256}\n"
        adm_android.check_certs(adm_android.apk_certificates(output), cert)
        modern = output.replace("Signer #1", "V2 Signer:")
        verbose = "Number of signers: 1\n" + modern + modern.replace("certificate", "public key")
        adm_android.check_certs(adm_android.apk_certificates(verbose), cert)
        for invalid in (modern, verbose + modern, verbose.replace("signers: 1", "signers: 2")):
            with self.assertRaisesRegex(ValueError, "exactly one"):
                adm_android.apk_certificates(invalid)
        with self.assertRaisesRegex(ValueError, "differs"):
            adm_android.check_certs(adm_android.apk_certificates(output), {**cert, "sha1": "c" * 40})
        with self.assertRaisesRegex(ValueError, "exactly one"):
            adm_android.apk_certificates(output + output.replace("#1", "#2"))

    def test_expo_receipt_binds_target_and_marker(self):
        group = "d4a7cb0e-d90a-4bfd-b51b-1aa0490698da"
        entry = {"group": group, "platform": "android", "runtimeVersion": "runtime",
                 "branch": "production", "message": "ADM marker"}
        self.assertEqual(adm_expo.receipt_from([entry], "ADM marker", "runtime", "production"), group)
        with self.assertRaisesRegex(ValueError, "differs"):
            adm_expo.receipt_from([{**entry, "platform": "ios"}], "ADM marker", "runtime", "production")

class ProcessCleanupTests(unittest.TestCase):
    def test_darwin_empty_group_permission_error_is_benign(self):
        child = mock.Mock(pid=12345)
        with mock.patch.object(adm_process.sys, "platform", "darwin"), \
             mock.patch.object(adm_process.os, "killpg", side_effect=PermissionError(1, "Operation not permitted")), \
             mock.patch.object(adm_process.subprocess, "check_output", return_value="12345 Z\n54321 S\n"):
            adm_process.terminate(child)

    def test_darwin_live_group_permission_error_is_not_hidden(self):
        child = mock.Mock(pid=12345)
        with mock.patch.object(adm_process.sys, "platform", "darwin"), \
             mock.patch.object(adm_process.os, "killpg", side_effect=PermissionError(1, "Operation not permitted")), \
             mock.patch.object(adm_process.subprocess, "check_output", return_value="12345 S\n"):
            with self.assertRaises(PermissionError):
                adm_process.terminate(child)

    def test_darwin_second_signal_after_exit(self):
        child = mock.Mock(pid=12345)
        with mock.patch.object(adm_process.sys, "platform", "darwin"), \
             mock.patch.object(adm_process.os, "killpg", side_effect=[None, PermissionError(1, "Operation not permitted")]), \
             mock.patch.object(adm_process.subprocess, "check_output", return_value="12345 Z\n"), \
             mock.patch.object(adm_process.time, "sleep"):
            adm_process.terminate(child)

if __name__ == "__main__":
    unittest.main()
