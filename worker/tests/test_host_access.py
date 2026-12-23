"""Owner host access: host files, commands, PTY, project registration and supervised self-update."""
import base64
import contextlib
import hashlib
import json
import os
import pathlib
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import adm_files as files
import adm_host as host
import adm_permissions as permissions
import adm_recover
import adm_self_update as updater
import adm_shell as shell
import adm_store as store
import adm_worker as worker

WORKER = pathlib.Path(__file__).resolve().parents[1]


class HostAccessCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="adm-host-")
        self.addCleanup(self.tmp.cleanup)
        base = pathlib.Path(self.tmp.name).resolve()
        self.home, self.root = base / "home", base / "state"
        self.home.mkdir()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for module in (store, files, worker, shell, host, updater, adm_recover):
            stack.enter_context(mock.patch.object(module, "ROOT", self.root))
        stack.enter_context(mock.patch.object(host, "HOME", self.home))
        stack.enter_context(mock.patch.object(shell, "SOCKET", self.root / "tty.sock"))
        stack.enter_context(mock.patch.dict(os.environ, {"ADM_DATA_DIR": str(self.root), "HOME": str(self.home)}))
        with store.database() as db:
            self.project = store.save_project(db, {"name": "Host", "repo": str(base)})["id"]

    def enable(self):
        return host.configure(True, True, host.status()["revision"])


class HostFileTests(HostAccessCase):
    def test_requires_local_enablement_and_persists(self):
        with self.assertRaisesRegex(ValueError, "Enable Owner Host Access"):
            host.require()
        with self.assertRaises(ValueError):
            host.configure(True, False, 0)
        self.assertTrue(self.enable()["enabled"])
        host.require()
        with self.assertRaisesRegex(ValueError, "changed"):
            host.configure(False, True, 0)
        self.assertIn("host_terminal", permissions.profile_operations("full_development"))
        self.assertNotIn("host_terminal", permissions.profile_operations("standard_development"))

    def test_file_lifecycle_binary_large_transfer_and_boundaries(self):
        self.enable()
        p = lambda *parts: str(self.home.joinpath(*parts))
        created = host.write(self.project, p("work", "a.txt"), "hello\n")
        self.assertEqual(created["sha256"], hashlib.sha256(b"hello\n").hexdigest())
        self.assertEqual(host.read(p("work", "a.txt"))["data"], "hello\n")
        with self.assertRaisesRegex(ValueError, "exists"):
            host.write(self.project, p("work", "a.txt"), "again")
        with self.assertRaisesRegex(ValueError, "changed"):
            host.write(self.project, p("work", "a.txt"), "x", mode="overwrite", expected_sha256="0" * 64)
        host.write(self.project, p("work", "a.txt"), "edited\n", mode="overwrite", expected_sha256=created["sha256"])
        self.assertEqual(host.read(p("work", "a.txt"))["data"], "edited\n")
        # 9 MiB binary upload in resumable chunks, then chunked download.
        payload = os.urandom(9 * 1024 * 1024)
        digest = hashlib.sha256(payload).hexdigest()
        offset = 0
        for start in range(0, len(payload), host.CHUNK):
            chunk = payload[start:start + host.CHUNK]
            final = digest if start + len(chunk) == len(payload) else None
            with self.assertRaisesRegex(ValueError, "Resume at offset"):
                host.write(self.project, p("big.bin"), "AA==", "base64", "offset", offset + 1)
            result = host.write(self.project, p("big.bin"), base64.b64encode(chunk).decode(), "base64", "offset", offset,
                                final_sha256=final)
            offset = result["size"]
        self.assertEqual(result["sha256"], digest)
        received, cursor = b"", 0
        while True:
            part = host.read(p("big.bin"), cursor, host.CHUNK, "base64")
            received += base64.b64decode(part["data"])
            cursor = part["next_offset"]
            if part["eof"]:
                break
        self.assertEqual(hashlib.sha256(received).hexdigest(), part["sha256"])
        self.assertEqual(received, payload)
        # copy, move, archive, extract, list, delete to Trash and permanently.
        host.operate(self.project, "copy", p("work"), p("copy"))
        host.operate(self.project, "move", p("copy", "a.txt"), p("copy", "b.txt"))
        archive = host.operate(self.project, "archive", p("copy"), p("copy.zip"))
        self.assertEqual(len(archive["sha256"]), 64)
        host.operate(self.project, "extract", p("copy.zip"), p("unzipped"))
        self.assertEqual((self.home / "unzipped/copy/b.txt").read_text(), "edited\n")
        tar = host.operate(self.project, "archive", p("work"), p("work.tar.gz"), archive_format="tar.gz")
        host.operate(self.project, "extract", tar["path"], p("untarred"))
        self.assertTrue((self.home / "untarred/work/a.txt").is_file())
        names = {entry["name"] for entry in host.listing(p(), "*.txt", recursive=True)["entries"]}
        self.assertTrue({"a.txt", "b.txt"} <= names)
        trashed = host.operate(self.project, "delete", p("copy"))
        self.assertTrue(pathlib.Path(trashed["trash"]).is_dir())
        host.operate(self.project, "delete", p("big.bin"), permanent=True)
        self.assertFalse((self.home / "big.bin").exists())
        host.operate(self.project, "mkdir", p("Documents"))
        for target in (p("Documents"), p()):
            with self.assertRaisesRegex(ValueError, "Top-level"):
                host.operate(self.project, "delete", target)
        # Credential stores, ADM state and paths outside development locations stay unavailable.
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/id_ed25519").write_text("key")
        for path, message in ((p(".ssh", "id_ed25519"), "Credential"), (str(self.root / "jobs.sqlite"), "private state"),
                              ("/etc/hostname", "outside"), ("relative.txt", "absolute"),
                              (p("signing.keystore"), "Credential")):
            with self.assertRaisesRegex(ValueError, message):
                host.stat(path)
        (self.home / "leak.txt").write_text("password = 'hunter2-fixture'\n")
        with self.assertRaisesRegex(ValueError, "credential"):
            host.read(p("leak.txt"))
        self.assertTrue(any(entry["operation"] == "write" for entry in host.history()))


class HostCommandTests(HostAccessCase):
    def wait(self, check, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            value = check()
            if value:
                return value
            time.sleep(.1)
        self.fail("condition not reached")

    def test_commands_scripts_and_durable_jobs(self):
        self.enable()
        result = host.run(self.project, "echo alpha | tr a-z A-Z && echo $HOME", shell_name="bash")
        self.assertEqual((result["exit_code"], result["output"].split()), (0, ["ALPHA", str(self.home)]))
        script = self.home / "build.sh"
        script.write_text("#!/bin/sh\necho step-$1\nexit 3\n")
        script.chmod(0o755)
        result = host.run(self.project, "./build.sh one", cwd=str(self.home), shell_name="bash")
        self.assertEqual((result["exit_code"], result["output"].strip()), (3, "step-one"))
        self.assertTrue(host.run(self.project, "sleep 5", timeout=1, shell_name="bash")["timed_out"])
        self.assertIn("[REDACTED]", host.run(self.project, "echo ghp_abcdefghijklmnop", shell_name="bash")["output"])
        job = host.start_job(self.project, "echo started; sleep 0.5; echo done; exit 4", shell_name="bash")
        finished = self.wait(lambda: (lambda j: j if j["state"] != "running" else None)(host.job(job["id"])))
        self.assertEqual((finished["state"], finished["exit_code"]), ("exited", 4))
        self.assertEqual(finished["output"].split(), ["started", "done"])
        long = host.start_job(self.project, "echo waiting; sleep 60", shell_name="bash")
        self.wait(lambda: "waiting" in host.job(long["id"])["output"])
        cancelled = host.cancel_job(self.project, long["id"])
        self.wait(lambda: host.job(long["id"])["state"] == "cancelled")
        self.assertIn(long["id"], [item["id"] for item in host.jobs()])
        self.assertIn(cancelled["state"], ("running", "cancelled"))

    def test_persistent_host_pty_reconnect(self):
        self.enable()
        actor = {"source": "local"}
        base = {"project": self.project, "host": True}
        with self.assertRaisesRegex(ValueError, "Enable Owner"):
            host.configure(False, True, host.status()["revision"]) and shell.request("open", {**base, "shell": "bash"}, actor)
        self.enable()
        opened = shell.request("open", {**base, "shell": "bash", "cwd": str(self.home), "name": "Host shell"}, actor)
        def close():
            with contextlib.suppress(ValueError):
                shell.request("close", {**base, "id": opened["id"]}, actor)
        self.addCleanup(close)
        self.assertTrue(opened["host"])
        shell.request("command", {**base, "id": opened["id"], "text": "export ADM_FIXTURE=kept; echo first-$ADM_FIXTURE"}, actor)
        self.wait(lambda: "first-kept" in shell.request("read", {**base, "id": opened["id"], "after": 0}, actor)["output"])
        # Reconnect: a new caller lists sessions and continues the same shell state.
        sessions = shell.request("list", base, actor)
        self.assertEqual([item["id"] for item in sessions], [opened["id"]])
        shell.request("command", {**base, "id": opened["id"], "text": "echo second-$ADM_FIXTURE; pwd"}, actor)
        output = self.wait(lambda: (lambda o: o if "second-kept" in o else None)(
            shell.request("read", {**base, "id": opened["id"], "after": 0}, actor)["output"]))
        self.assertIn(str(self.home), output)
        shell.request("close", {**base, "id": opened["id"]}, actor)


class ProjectRegistrationTests(HostAccessCase):
    def test_remote_registration_inherits_profile_and_scope(self):
        actor = {"source": "mcp", "profile": "work", "legacy": [], "allowed": []}
        with self.assertRaisesRegex(ValueError, "Enable Owner"):
            host.register_project(self.project, actor, {"name": "New", "repo": "https://github.com/example/new"})
        self.enable()
        with store.database() as db:
            store.put_setting(db, permissions.key("work"), {"revision": 1, "projects": {self.project: ["fetch_repository"]}})
        result = host.register_project(self.project, actor, {"name": "New", "repo": "https://github.com/example/new"})
        new = result["project"]["id"]
        with store.database() as db:
            self.assertEqual(permissions.development(db, new)["profile"], "full_development")
            self.assertIn("host_terminal", permissions.mcp_grants(db, new, actor))
            self.assertEqual(store.setting(db, permissions.key("work"))["projects"][new], ["fetch_repository"])


class HardeningTests(HostAccessCase):
    def test_legacy_tunnel_registration_is_scoped_and_revocable(self):
        self.enable()
        actor = {"source": "mcp", "profile": None, "legacy": [self.project], "allowed": ["run_tests"]}
        new = host.register_project(self.project, actor, {"name": "Legacy new", "repo": "https://github.com/example/l"})
        identifier = new["project"]["id"]
        with store.database() as db:
            self.assertIn(identifier, permissions.legacy_projects(db, [self.project]))
            self.assertNotIn(identifier, permissions.legacy_projects(db, ["someone-else"]))
            self.assertIn("host_terminal", permissions.mcp_grants(db, identifier, actor))
        with self.assertRaises(ValueError):
            host.revoke_registration(identifier, False)
        host.revoke_registration(identifier, True)
        with store.database() as db, self.assertRaisesRegex(ValueError, "no longer has access"):
            permissions.mcp_grants(db, identifier, actor)

    def test_audit_is_chained_rotated_and_redacted(self):
        host.audit(self.project, "command", command="export GITHUB_TOKEN=ghp_abcdefghijklmnopqrst")
        host.audit(self.project, "command", command="ls")
        entries = host.history()
        self.assertNotIn("ghp_", json.dumps(entries))
        self.assertEqual(entries[1]["prev"], entries[0]["hash"])
        self.assertTrue(host.verify_audit())
        path = self.root / "host-audit.jsonl"
        path.write_text(path.read_text().replace('"ls"', '"rm -rf ~"'))
        self.assertFalse(host.verify_audit())
        with mock.patch.object(host, "AUDIT_LIMIT", 10):
            host.audit(self.project, "rotate")
        self.assertTrue((self.root / "host-audit.1.jsonl").is_file())
        self.assertEqual(len(host.history()), 1)

    def test_audit_links_after_large_commands_and_rotation(self):
        for length in (8193, 32768, 150000):
            host.audit(self.project, "command", command="x" * length)
        self.assertTrue(host.verify_audit())
        previous = host.history()[-1]["hash"]
        with mock.patch.object(host, "AUDIT_LIMIT", 10):
            host.audit(self.project, "rotate")
        self.assertEqual(host.history()[0]["prev"], previous)
        self.assertTrue(host.verify_audit())

    def test_environment_dump_redaction(self):
        text = "PATH=/bin\nAWS_SECRET_ACCESS_KEY=abc\nexport NPM_TOKEN=xyz\nGH_PASSWORD=p"
        cleaned = host.redact(text)
        self.assertIn("PATH=/bin", cleaned)
        for secret in ("abc", "xyz", "=p"):
            self.assertNotIn(secret, cleaned.replace("=[REDACTED]", ""))

    def test_emergency_stop_ends_active_remote_work(self):
        self.enable()
        actor = {"source": "local"}
        base = {"project": self.project, "host": True}
        opened = shell.request("open", {**base, "shell": "bash"}, actor)
        job = host.start_job(self.project, "sleep 60", shell_name="bash")
        deadline = time.monotonic() + 10
        while host.job(job["id"])["state"] == "running" and not host.job(job["id"]).get("pid") and time.monotonic() < deadline:
            time.sleep(.1)
        result = host.emergency_stop(True)
        self.assertIn(job["id"], result["cancelled_jobs"])
        self.assertFalse(host.status()["enabled"])
        with self.assertRaisesRegex(ValueError, "Enable Owner Host Access"):
            host.run(self.project, "true") if host.require() else None
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            sessions = {item["id"]: item for item in host_sessions(self.project)}
            if sessions.get(opened["id"], {}).get("status") == "revoked":
                break
            time.sleep(.2)
        else:
            self.fail("active host PTY was not revoked")
        self.assertEqual(host.job(job["id"])["state"], "cancelled")


def host_sessions(project):
    with store.database() as db:
        return [json.loads(row["value"]) for row in
                db.execute("SELECT value FROM settings WHERE key LIKE ?", ("shell_receipt:" + project + ":%",))]


def fake_app(path, version):
    worker_dir = path / "Contents/Resources/worker"
    shutil.copytree(WORKER, worker_dir, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (path / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": version}))
    return path


def source_repo(path, version):
    (path / "src-tauri").mkdir(parents=True)
    (path / "src-tauri/tauri.conf.json").write_text(json.dumps({"version": version}))
    (path / "package.json").write_text(json.dumps({"version": version}))
    (path / "src-tauri/Cargo.toml").write_text(f'[package]\nname = "appdatemanager"\nversion = "{version}"\n')
    git = ["git", "-C", str(path), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test"]
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "Source"], check=True)
    return path


@unittest.skipUnless(sys.platform != "darwin" or os.environ.get("ADM_SELF_UPDATE_FIXTURE"),
                     "Uses fixture bundles; the Mac runs the real procedure")
class SelfUpdateTests(HostAccessCase):
    def setUp(self):
        super().setUp()
        base = pathlib.Path(self.tmp.name).resolve()
        self.app = fake_app(base / "Applications/AppDateManager.app", "0.5.6")
        self.new = fake_app(base / "build/AppDateManager.app", "0.5.7")
        self.repo = source_repo(base / "origin", "0.5.7")
        self.addCleanup(self.stop_worker)
        self.enable()
        with store.database() as db:
            store.put_setting(db, permissions.key("work"), {"revision": 1, "projects": {self.project: ["run_tests"]}})
            store.put_setting(db, "development_access:" + self.project, {"profile": "full_development", "revision": 1})
        # The installed 0.5.6 worker is running before the update, as on the Mac.
        self.call(self.app, "wake")
        self.wait_worker("0.5.6")

    def call(self, app, action, data=None):
        script = app / "Contents/Resources/worker/adm_worker.py"
        reply = subprocess.run([sys.executable, str(script), "call"], input=json.dumps({"action": action, "data": data or {}}),
                               text=True, capture_output=True, env={**os.environ, "ADM_DATA_DIR": str(self.root)}, timeout=60)
        return json.loads(reply.stdout)

    def wait_worker(self, version, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            with store.database() as db:
                heartbeat = store.setting(db, "worker", {})
            # A restored database carries the previous worker's heartbeat, so its process must be the live one.
            if heartbeat.get("bundle_version") == version and worker.worker_active() and host.alive(heartbeat.get("pid")):
                return
            time.sleep(.1)
        self.fail(f"worker {version} is not running")

    def stop_worker(self):
        """A second wake can start a worker just after the first one stops, so wait until none is left."""
        quiet, deadline = 0, time.monotonic() + 15
        while quiet < 5 and time.monotonic() < deadline:
            quiet = quiet + 1 if not worker.worker_active() else 0
            with contextlib.suppress(Exception):
                with store.database() as db:
                    pid = store.setting(db, "worker", {}).get("pid")
                if not quiet and pid:
                    os.kill(pid, signal.SIGTERM)
            time.sleep(.1)

    def options(self, **extra):
        return {"mode": "update", "ref": "main", "skip_tests": True, "project": self.project,
                "app": str(self.app), "repo": str(self.repo), "prebuilt": str(self.new), **extra}

    def run_update(self, **extra):
        return updater.Run(self.options(**extra)).execute()

    def assert_previous_operational(self):
        self.assertEqual(updater.installed_version(self.app), "0.5.6")
        with store.database() as db:
            self.assertIsNone(store.setting(db, "self_update_pending"))
            self.assertFalse(store.setting(db, "paused"))
            self.assertEqual(permissions.development(db, self.project)["profile"], "full_development")
            self.assertTrue(store.setting(db, host.KEY)["enabled"])
        self.wait_worker("0.5.6")
        self.assertEqual(adm_recover.journal()["state"], "recovered")

    def test_update_installs_restarts_and_keeps_permissions(self):
        result = self.run_update()
        self.assertEqual(result["state"], "succeeded", (result, updater.log_tail()["output"]))
        self.assertEqual(updater.installed_version(self.app), "0.5.7")
        self.assertGreaterEqual(result["result"]["mcp_tools"], 50)
        with store.database() as db:
            self.assertIsNone(store.setting(db, "self_update_pending"))
            self.assertEqual(store.setting(db, "worker")["bundle_version"], "0.5.7")
            self.assertEqual(permissions.development(db, self.project)["profile"], "full_development")
            self.assertTrue(store.setting(db, host.KEY)["enabled"])
        self.assertTrue(pathlib.Path(result["artifact"]).is_file())
        self.assertEqual(updater.installed_version(pathlib.Path(result["backup"])), "0.5.6")
        self.assertEqual(adm_recover.journal()["state"], "committed")
        self.assertFalse(self.app.with_name(".AppDateManager.app.adm-old").exists())
        with self.assertRaisesRegex(ValueError, "not newer"):
            updater.Run({"mode": "update", "ref": "main", "app": str(self.app)}).version(self.repo)

    def test_source_pins_an_exact_commit_on_the_branch(self):
        git = ["git", "-C", str(self.repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test"]
        rev = lambda: subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        pinned = rev()
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "Later"], check=True)
        latest = rev()
        src, sha = updater.Run(self.options(commit=pinned)).source()
        self.assertEqual(sha, pinned)
        self.assertEqual(subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(), pinned)
        subprocess.run([*git, "checkout", "-q", "-b", "side"], check=True)
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "Unreviewed"], check=True)
        side = rev()
        subprocess.run([*git, "checkout", "-q", "main"], check=True)
        with self.assertRaisesRegex(ValueError, "not on main"):
            updater.Run(self.options(commit=side)).source()
        self.assertEqual(updater.Run(self.options()).source()[1], latest)
        with self.assertRaisesRegex(ValueError, "40-character"):
            updater.start(self.project, "update", commit="abc123", local=True)

    def test_post_install_failures_roll_back_to_an_operational_previous_install(self):
        for failure in ("health", "worker_start", "tunnel"):
            with self.subTest(failure=failure):
                result = self.run_update(simulate_failure=failure)
                self.assertEqual(result["state"], "rolled_back", (result, updater.log_tail()["output"]))
                self.assert_previous_operational()

    def test_failures_before_install_leave_the_installation_untouched(self):
        for failure in ("tests", "copy"):
            with self.subTest(failure=failure):
                result = self.run_update(simulate_failure=failure)
                self.assertEqual(result["state"], "failed")
                self.assertEqual(updater.installed_version(self.app), "0.5.6")
                self.wait_worker("0.5.6")
                with store.database() as db:
                    self.assertIsNone(store.setting(db, "self_update_pending"))

    def test_newer_schema_is_rolled_back_with_the_bundle(self):
        store_file = self.new / "Contents/Resources/worker/adm_store.py"
        store_file.write_text(store_file.read_text().replace("SCHEMA_VERSION = 3", "SCHEMA_VERSION = 5").replace("SEALED = 4", "SEALED = 6"))
        with store.database() as db:
            before = db.execute("PRAGMA user_version").fetchone()[0]
            store.put_setting(db, "owner_marker", "kept")
        result = self.run_update(simulate_failure="health")
        self.assertEqual(result["state"], "rolled_back", (result, updater.log_tail()["output"]))
        self.assertTrue(result["database_restored"])
        self.assert_previous_operational()
        with store.database() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], before)
            self.assertEqual(store.setting(db, "owner_marker"), "kept")
        self.assertTrue(list(self.root.glob("jobs.sqlite.rolled-back-*")))

    def test_supervisor_killed_after_swap_is_recovered_by_the_watchdog_script(self):
        env = {**os.environ, "ADM_DATA_DIR": str(self.root), "PYTHONPATH": str(WORKER)}
        crashed = subprocess.run([sys.executable, str(WORKER / "adm_self_update.py"), "run",
                                  json.dumps(self.options(simulate_failure="crash_after_swap"))], env=env, timeout=120)
        self.assertEqual(crashed.returncode, 9)
        self.assertEqual(updater.installed_version(self.app), "0.5.7")
        self.assertEqual(updater.state()["state"], "interrupted")
        with self.assertRaisesRegex(ValueError, "did not finish"):
            updater.start(self.project)
        # What launchd's watchdog runs: the copy outside the bundle.
        script = self.root / "self-maintain/recover.py"
        self.assertTrue(script.is_file())
        subprocess.run([sys.executable, str(script), "watchdog"], env={**os.environ, "ADM_DATA_DIR": str(self.root)},
                       check=True, timeout=120)
        self.assert_previous_operational()
        self.assertEqual(updater.state()["state"], "rolled_back")

    def test_interrupted_swap_without_installed_bundle_restores_from_backup(self):
        entry = {"state": "open", "phase": "swapping", "app": str(self.app), "previous": "0.5.6",
                 "backup": str(self.root / "kept/AppDateManager.app"), "schema_before": 3,
                 "old": str(self.app.with_name(".AppDateManager.app.adm-old"))}
        shutil.copytree(self.app, entry["backup"], symlinks=True)
        self.stop_worker()
        shutil.rmtree(self.app)  # power cut between the two renames
        adm_recover.write_journal(entry)
        self.assertEqual(adm_recover.recover("test")["state"], "recovered")
        self.assertEqual(updater.installed_version(self.app), "0.5.6")
        self.assertTrue(pathlib.Path(entry["backup"]).is_dir())  # the backup is copied, never consumed
        self.wait_worker("0.5.6")

    def test_concurrent_and_stale_locks(self):
        lock_path = updater.folder() / "run.lock"
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl,sys,time\nf=open(sys.argv[1],'a')\n"
                                   "fcntl.flock(f,fcntl.LOCK_EX)\nprint('held',flush=True)\ntime.sleep(30)", str(lock_path)],
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.kill)
        holder.stdout.readline()
        with self.assertRaisesRegex(ValueError, "already active"):
            updater.start(self.project)
        self.assertIsNone(adm_recover.recover("test"))  # never races a live supervisor (no journal here)
        holder.kill()
        holder.wait()
        # The lock file remains but nobody holds it: not stale-blocking.
        self.assertTrue(lock_path.exists())
        self.assertFalse(updater.lock_held(lock_path))
        with mock.patch.object(updater.subprocess, "Popen") as spawn:
            spawn.return_value.poll.return_value = 1
            with self.assertRaisesRegex(ValueError, "did not start"):
                updater.start(self.project)
            self.assertEqual(spawn.call_count, 1)


try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


@unittest.skipUnless(ClientSession is not None, "MCP package is not installed")
class HostMcpTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_host_tools_over_stdio(self):
        with tempfile.TemporaryDirectory() as folder:
            base = pathlib.Path(folder).resolve()
            state, home = base / "state", base / "home"
            home.mkdir()
            with mock.patch.object(store, "ROOT", state):
                with store.database() as db:
                    project = store.save_project(db, {"name": "Bridge", "repo": folder})["id"]
                    other = store.save_project(db, {"name": "Read only", "repo": folder})["id"]
                    store.put_setting(db, permissions.key("work"), {"revision": 1, "projects": {project: [], other: []}})
                    store.put_setting(db, "development_access:" + project, {"profile": "full_development", "revision": 1})
                    store.put_setting(db, "development_access:" + other, {"profile": "read_only", "revision": 1})
            params = StdioServerParameters(command=sys.executable, args=[str(WORKER / "mcp_server.py"), "--permission-profile", "work"],
                                           env={"ADM_DATA_DIR": str(state), "HOME": str(home), "PATH": os.environ["PATH"],
                                                "PYTHONPATH": os.environ.get("PYTHONPATH", "")})
            async with stdio_client(params) as (receive, send), ClientSession(receive, send) as session:
                await session.initialize()
                tools = {entry.name for entry in (await session.list_tools()).tools}
                self.assertTrue({"host_run", "host_shell", "host_write", "host_read", "host_file_operation", "host_job_start",
                                 "get_adm_health", "restart_adm_service", "start_adm_self_update", "register_project"} <= tools)
                call = lambda name, **args: session.call_tool(name, {"project": project, **args})
                disabled = await call("host_run", command="true")
                self.assertTrue(disabled.isError)
                self.assertIn("Enable Owner Host Access", disabled.content[0].text)
                with mock.patch.object(store, "ROOT", state):
                    with store.database() as db:
                        store.put_setting(db, host.KEY, {"enabled": True, "revision": 1})
                    # Mac-wide access needs a timed owner window. Without one nothing runs.
                    asked = await call("host_run", command="echo early", shell="sh")
                    self.assertIn("Waiting for the owner", asked.content[0].text)
                    import adm_policy
                    for operation in ("host_terminal", "host_files"):
                        adm_policy.save_rule({"mode": "allow", "project": project, "operation": operation, "expires": time.time() + 600}, True)
                ran = await call("host_run", command="echo bridge-$((6*7))", shell="sh")
                self.assertFalse(ran.isError, ran.content)
                self.assertIn("bridge-42", ran.content[0].text)
                wrote = await call("host_write", path="~/notes/a.txt", data="via mcp")
                self.assertFalse(wrote.isError, wrote.content)
                self.assertEqual((home / "notes/a.txt").read_text(), "via mcp")
                read = await call("host_read", path=str(home / "notes/a.txt"))
                self.assertIn("via mcp", read.content[0].text)
                health = await call("get_adm_health")
                self.assertFalse(health.isError, health.content)
                denied = await session.call_tool("host_run", {"project": other, "command": "true"})
                self.assertTrue(denied.isError)
                self.assertIn("host_terminal", denied.content[0].text)
