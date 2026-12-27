"""Regression coverage for project authorization, Keychain metadata and recovery."""
import contextlib
import json
import os
import pathlib
import selectors
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest import mock
import zipfile

import adm_android
import adm_device_lab as lab
import adm_environment as env
import adm_files as files
import adm_keys as keys
import adm_permissions as permissions
import adm_recovery as recovery
import adm_release_approval as approvals
import adm_shell as shell
import adm_store as store
import adm_worker as worker
from test_apk_manifest_fallback import manifest, Runner as ManifestRunner


class DevelopmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="adm-dev-")
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name).resolve()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for module in (store, env, worker, files, shell, recovery):
            stack.enter_context(mock.patch.object(module, "ROOT", self.root))
        self.values = {}
        stack.enter_context(mock.patch.object(keys.keychain, "get", side_effect=self.get_key))
        stack.enter_context(mock.patch.object(keys.keychain, "change", side_effect=self.change_key))
        with store.database() as db:
            self.a = store.save_project(db, {"name": "First", "repo": self.tmp.name, "required_env": ["APP_SECRET"]})["id"]
            self.b = store.save_project(db, {"name": "Second", "repo": self.tmp.name})["id"]

    def get_key(self, namespace, slot):
        if (namespace, slot) not in self.values:
            raise ValueError("Fixture Keychain item missing")
        return self.values[namespace, slot]

    def change_key(self, namespace, slot, value=None):
        if value is None:
            self.values.pop((namespace, slot), None)
        else:
            self.values[namespace, slot] = value

    def create_key(self, project=None, name="APP_SECRET", value="fixture-private-value"):
        return keys.mutate("add", {"label": "App credential", "provider": "Fixture", "kind": "api_key",
                                   "env_name": name, "environment": "development", "value": value,
                                   "project": project or self.a})

    def enable_full(self, project):
        return permissions.set_development(project, "full_development", 0, True)

    def test_v1_migration_uses_existing_keychain_account_without_reading_it(self):
        with sqlite3.connect(self.root / "jobs.sqlite") as db:
            db.execute("PRAGMA user_version=1")
            db.execute("INSERT INTO credentials VALUES(?,?,?)", (self.a, "EXPO_TOKEN", 12))
        self.values[self.a, "EXPO_TOKEN"] = "old-expo-fixture"
        with mock.patch.object(keys.keychain, "get", side_effect=AssertionError("migration must not read a value")):
            registered = keys.listing(self.a)
        self.assertEqual(registered[0]["provider"], "Expo")
        self.assertNotIn("legacy_project", registered[0])
        self.assertEqual(keys.resolve(self.a, "EXPO_TOKEN", "production"), "old-expo-fixture")
        self.assertEqual(len(keys.listing(self.a)), 1)

    def test_copy_rotates_and_deletes_independently_with_history(self):
        original = self.create_key()
        [copied] = keys.mutate("copy", {"id": original, "destinations": [
            {"project": self.b, "env_name": "COPIED_API_KEY", "environment": "development"}]})
        keys.mutate("rotate", {"id": copied, "value": "rotated-copy-fixture"})
        self.assertEqual(keys.resolve(self.a, "APP_SECRET"), "fixture-private-value")
        self.assertEqual(keys.resolve(self.b, "COPIED_API_KEY"), "rotated-copy-fixture")
        self.assertEqual(len(keys.listing(self.b)[0]["assignments"]), 1)
        self.assertTrue(any(event["operation"] == "copied_out" for event in keys.listing(ident=original)[0]["history"]))
        self.assertTrue(any(event["operation"] == "rotated" for event in keys.listing(ident=copied)[0]["history"]))
        keys.mutate("delete", {"id": copied, "approved": True})
        self.assertEqual(keys.resolve(self.a, "APP_SECRET"), "fixture-private-value")
        self.assertFalse(keys.listing(self.b))
        self.assertNotIn(b"fixture-private-value", (self.root / "jobs.sqlite").read_bytes())

    def test_copy_conflict_rolls_back_all_destinations(self):
        original = self.create_key()
        self.create_key(self.b)
        with store.database() as db:
            last = store.save_project(db, {"name": "Third", "repo": self.tmp.name})["id"]
        before = self.values.copy()
        with self.assertRaisesRegex(ValueError, "already uses"):
            keys.mutate("copy", {"id": original, "destinations": [
                {"project": last, "env_name": "COPY", "environment": "development"},
                {"project": self.b, "env_name": "APP_SECRET", "environment": "development"}]})
        self.assertEqual(self.values, before)
        self.assertFalse(keys.listing(last))

    def test_environment_import_and_snapshot_stay_private(self):
        env.configure(self.a, "select", {"environment": "staging"})
        env.import_dotenv(self.a, "APP_SECRET='private-staging-value'\n", ".env.local", "staging")
        self.assertEqual(keys.resolve(self.a, "APP_SECRET"), "private-staging-value")
        with self.assertRaises(ValueError):
            keys.resolve(self.b, "APP_SECRET")
        with store.database() as db:
            project = store.project_row(db, self.a)
            base = files.directory(self.a)
            base.mkdir(parents=True)
            store.put_setting(db, "development_source:" + self.a, {"repo": project["repo"], "sha": "a" * 40})
        (base / ".env.example").write_text("SERVICE_URL=https://example.test # required\nOPTIONAL=\n")
        response = worker.call("project_environment", {"project": self.a})
        self.assertEqual(response["missing"], ["SERVICE_URL"])
        self.assertFalse(response["inputs"]["OPTIONAL"]["required"])
        self.assertNotIn("private-staging-value", str(response))
        path = pathlib.Path(env.export_local(self.a, "staging"))
        self.assertFalse(path.is_relative_to(base))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        env.configure(self.a, "restore", {})
        with self.assertRaises(ValueError):
            keys.resolve(self.a, "APP_SECRET")

    def test_project_profiles_and_queued_operation_revocation(self):
        record = self.enable_full(self.a)
        actor = {"source": "mcp", "legacy": [self.a], "allowed": []}
        with store.database() as db:
            self.assertIn("interactive_terminal", permissions.mcp_grants(db, self.a, actor))
            self.assertNotIn("publish_ota", permissions.mcp_grants(db, self.a, actor))
            auth = permissions.authorize_job(db, self.a, actor, "run_tests")
            with self.assertRaises(ValueError):
                permissions.authorize_job(db, self.b, actor, "run_tests")
        permissions.set_development(self.a, "read_only", record["revision"], True)
        with store.database() as db:
            self.assertIn("read_project_files", permissions.mcp_grants(db, self.a, actor))
            with self.assertRaisesRegex(ValueError, "revoked"):
                permissions.check_job(db, self.a, auth)

    def test_exact_release_requires_local_decision_before_queue(self):
        self.enable_full(self.a)
        with store.database() as db:
            project = store.project_row(db, self.a)
            store.save_project(db, {**project, "ota": {"channel": "preview"}})
        actor = {"profile": None, "legacy": [self.a]}
        data = {"sha": "a" * 40, "channel": "preview"}
        request = approvals.submit(self.a, "publish", data, actor)
        self.assertEqual(request["state"], "pending")
        self.assertEqual(approvals.submit(self.a, "publish", data, actor), request)
        with store.database() as db:
            self.assertFalse(db.execute("SELECT 1 FROM jobs").fetchone())
        number = approvals.decide(self.a, request["id"], True)
        self.assertEqual(approvals.status(self.a, request["id"])[0]["job"], number)
        with self.assertRaises(ValueError):
            approvals.decide(self.a, request["id"], True)
        approvals.policy.allow_all(True, True)
        data["sha"] = "b" * 40
        released = approvals.submit(self.a, "publish", data, actor)  # Approve all covers releases too.
        self.assertEqual((released["state"], approvals.status(self.a, released["id"])[0]["job"]), ("approved", released["job"]))

    def test_physical_device_run_without_emulator_assignment(self):
        output = "List of devices attached\nUSB123 device usb:1-1\n192.168.1.12:38111 unauthorized\n"
        with mock.patch.object(lab, "probe", return_value=output):
            self.assertEqual(lab.save_physical(self.a, ["USB123"], {}), ["USB123"])
            with self.assertRaisesRegex(ValueError, "belongs"):
                lab.save_physical(self.b, ["USB123"], {})
        self.assertTrue(lab.set_enabled(self.a, True))
        self.assertEqual(lab.parse_devices(output)[1]["transport"], "wireless")
        with store.database() as db:
            project = {**store.project_row(db, self.a), "adapter": "android"}
            number = store.queue(db, project, "build", {"sha": "a" * 40})
            db.execute("UPDATE jobs SET state='success' WHERE id=?", (number,))
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?,?)", (1, number, self.a, "apk", "/unused.apk", "b" * 64, "{}"))
            request = lab.prepare_request(db, project, {"physical_devices": ["USB123"], "approved": True, "artifact": 1,
                                                       "steps": [{"role": "client", "action": "inspect_installed"}]})
            self.assertEqual(request["pair"], {"client": {"avd": "", "serial": "USB123"}})
            with self.assertRaisesRegex(ValueError, "emulator-only"):
                lab.prepare_request(db, project, {"physical_devices": ["USB123"], "approved": True,
                                                 "steps": [{"role": "client", "action": "boot"}]})

    def test_recovery_verifies_real_compiled_manifest_and_recorded_checksum(self):
        with store.database() as db:
            project = store.project_row(db, self.a)
            store.save_project(db, {**project, "adapter": "android",
                                   "android": {"package": "com.example.release", "sha1": "a" * 40, "sha256": "b" * 64}})
            project = store.project_row(db, self.a)
            number = store.queue(db, project, "build", {"sha": "a" * 40})
            db.execute("UPDATE jobs SET state='failed',attempt=1 WHERE id=?", (number,))
            failed = dict(db.execute("SELECT * FROM jobs WHERE id=?", (number,)).fetchone())
            new = store.queue(db, project, "recover_apk", {"sha": failed["sha"], "source_job": number})
            attempt = dict(db.execute("SELECT * FROM jobs WHERE id=?", (new,)).fetchone())
        original, output = self.root / "compiled-release.apk", self.root / "artifacts" / str(number)
        output.mkdir(parents=True)
        dest = self.root / "artifacts" / str(new)
        dest.mkdir()
        with zipfile.ZipFile(original, "w") as archive:
            archive.writestr("AndroidManifest.xml", manifest())
        staged = recovery.stage(failed, project, original, output)
        self.assertEqual(recovery.inventory(self.a)["candidates"][0]["job"], number)
        runner = ManifestRunner("<manifest><application malformed='a&b'/></manifest>")
        runner.check = lambda: None
        with mock.patch.object(adm_android, "tool", side_effect=lambda _, name: name):
            recovery.run(runner, project, attempt, {"sha": failed["sha"], "source_job": number}, dest,
                         mock.Mock(side_effect=AssertionError("already checked at compilation")), worker.version_guard, worker.record_artifact)
        with store.database() as db:
            row = db.execute("SELECT metadata FROM artifacts WHERE job=?", (new,)).fetchone()
            self.assertEqual(json.loads(row["metadata"])["package"], "com.example.release")
            self.assertEqual(db.execute("SELECT state FROM jobs WHERE id=?", (number,)).fetchone()["state"], "failed")
        staged.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "checksum"):
            recovery.run(runner, project, attempt, {"sha": failed["sha"], "source_job": number}, dest,
                         mock.Mock(), worker.version_guard, worker.record_artifact)

    def test_interrupted_build_keeps_retained_apk_for_independent_validation(self):
        with store.database() as db:
            project = store.project_row(db, self.a)
            number = store.queue(db, project, "build", {"sha": "a" * 40})
            db.execute("UPDATE jobs SET state='running',attempt=1,started=1 WHERE id=?", (number,))
            running = dict(db.execute("SELECT * FROM jobs WHERE id=?", (number,)).fetchone())
        work = self.root / "artifacts" / str(number)
        apk = self.root / "release.apk"
        apk.write_bytes(b"fixture APK bytes")
        staged = recovery.stage(running, project, apk, work)
        runner = mock.Mock()
        runner.redact.side_effect = lambda value: value
        with recovery.stage_receipt(runner, running, "compilation", ["gradlew", "assembleRelease"]):
            pass
        worker.recover()
        with store.database() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (number,)).fetchone()
            self.assertEqual(row["state"], "failed")
        self.assertEqual(worker.call("job_diagnostic", {"id": number})["recovery"], "recover_compiled_apk")
        self.assertEqual(recovery.inventory(self.a)["candidates"][0]["job"], number)
        self.assertEqual(staged.read_bytes(), apk.read_bytes())

    def test_required_regression_checks_are_bound_to_reviewed_head(self):
        import adm_regression as guard
        sha = "a" * 40
        with store.database() as db:
            project = store.project_row(db, self.a)
            store.save_project(db, {**project, "commands": {"unit": ["true"]}})
            db.execute("UPDATE projects SET remote_sha=? WHERE id=?", (sha, self.a))
        record = guard.save(self.a, 0, {"name": "Login", "contract": "Preserve successful login",
            "paths": ["src/login.ts"], "dependencies": ["src/auth/"], "checks": ["unit"],
            "protection": "protected"}, True, local=True)
        self.assertEqual(guard.blockers(record, "src/auth/session.ts")[0]["name"], "Login")
        with self.assertRaisesRegex(ValueError, "required checks"):
            guard.pin_baseline(self.a, sha, record["revision"], True)
        with store.database() as db:
            current = store.project_row(db, self.a)
            review = guard.review_target(db, current, sha, record["revision"], True)
            number = store.queue(db, current, "tests", {"sha": sha, "regression_review": review})
            db.execute("UPDATE jobs SET state='success' WHERE id=?", (number,))
            guard.record_validation(db, self.a, {"id": number, "sha": sha}, review)
        self.assertEqual(guard.pin_baseline(self.a, sha, record["revision"], True)["sha"], sha)
        self.assertEqual({entry["operation"] for entry in guard.status(self.a)["history"]},
                         {"baseline", "feature", "validation"})

    def test_ota_classification_reports_missing_baseline_and_channel_mismatch(self):
        import adm_expo as expo
        with store.database() as db:
            project = store.project_row(db, self.a)
            store.save_project(db, {**project, "adapter": "expo", "ota": {
                "project": "49d6e004-86de-4f62-97e0-9594aed71b28", "profile": "preview",
                "channel": "preview", "environment": "development"}})
            project = store.project_row(db, self.a)
        runner = mock.Mock()
        self.assertEqual(expo.classify(runner, self.root, project)["classification"], "baseline_required")
        actual = {"channel": "preview", "runtime": "a" * 40, "sha1": "b" * 40, "sha256": "c" * 64}
        with mock.patch.object(expo, "candidate", return_value=actual):
            with store.database() as db:
                db.execute("INSERT INTO baselines VALUES(?,?)", (self.a, store.encode({**actual, "source": "adb", "channel": "old"})))
            receipt = expo.classify(runner, self.root, project)
            self.assertEqual(receipt["classification"], "native_rebuild_required")
            self.assertEqual(receipt["mismatches"], ["channel"])
            with store.database() as db:
                db.execute("UPDATE baselines SET metadata=?", (store.encode({**actual, "source": "adb"}),))
            self.assertEqual(expo.classify(runner, self.root, project)["classification"], "ota_compatible")

    def test_real_pty_prompt_and_command_input(self):
        root = files.directory(self.a)
        root.mkdir(parents=True)
        with store.database() as db:
            project = store.project_row(db, self.a)
            store.put_setting(db, "development_source:" + self.a, {"repo": project["repo"], "sha": "a" * 40})
        fixture_sandbox = self.root / "fixture-sandbox"
        fixture_sandbox.write_text("#!/bin/sh\n[ \"$3\" = /usr/bin/true ] && exit 0\nexec /bin/bash --noprofile --norc -i\n")
        fixture_sandbox.chmod(0o700)
        with mock.patch.object(shell, "SANDBOX", str(fixture_sandbox)):
            item = shell.Session(project, {"source": "local"}, 1, {"seconds": 60}, {"PATH": "/bin:/usr/bin"})
        self.addCleanup(item.close, "cancelled")
        shell.resize(item.master, 35, 110)
        with selectors.DefaultSelector() as watcher:
            watcher.register(item.master, selectors.EVENT_READ)
            shell.write(item.master, "read -p 'Fixture prompt: ' answer; printf 'received=%s\\n' \"$answer\"\n")
            self.wait_output(item, watcher, "Fixture prompt: ")
            shell.write(item.master, "interactive response\n")
            self.wait_output(item, watcher, "received=interactive response")
        self.assertFalse(item.history)
        item.close("cancelled")
        self.assertIsNotNone(item.process.poll())
        self.assertEqual(item.status, "cancelled")
        self.assertFalse(item.home.exists())
        for fd in (item.master, item.latch):
            with self.assertRaises(OSError):
                os.fstat(fd)

    @unittest.skipUnless(shell.enabled(), "requires macOS sandbox runtime")
    def test_the_real_sandboxed_shell_runs_its_first_command(self):
        files.directory(self.a).mkdir(parents=True)
        with store.database() as db:
            project = store.project_row(db, self.a)
            store.put_setting(db, "development_source:" + self.a, {"repo": project["repo"], "sha": "a" * 40})
        item = shell.Session(project, {"source": "local"}, 1, {"seconds": 60}, {"PATH": "/bin:/usr/bin"})
        self.addCleanup(item.close, "cancelled")
        with selectors.DefaultSelector() as watcher:
            watcher.register(item.master, selectors.EVENT_READ)
            shell.write(item.master, "echo shell-$((6*7))\n")
            self.wait_output(item, watcher, "shell-42")

    def wait_output(self, item, watcher, text):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if watcher.select(0.1):
                item.receive(os.read(item.master, 8192))
                if text in "".join(value for _, value in item.output):
                    return
        self.fail("PTY prompt or input receipt did not arrive")

    @unittest.skipUnless(shell.enabled(), "requires macOS sandbox runtime")
    def test_macos_sandbox_blocks_cross_project_writes_and_reads(self):
        first = files.directory(self.a)
        second = files.directory(self.b)
        home = self.root / "private-terminal"
        for path in (first, second, home):
            path.mkdir(parents=True, exist_ok=True)
        other = second / "fixture"
        other.write_text("other project")
        policy = shell.policy(first, home, ())
        check = subprocess.run([shell.SANDBOX, "-p", policy, "/bin/sh", "-c",
                                'test "$(cat "$1" 2>/dev/null)" = "" && ! (echo cross > "$1") && echo ready > "$2"',
                                "check", str(other), str(first / "ok")], capture_output=True, timeout=8)
        self.assertEqual(check.returncode, 0, check.stderr.decode(errors="replace"))
        self.assertEqual(other.read_text(), "other project")
        self.assertEqual((first / "ok").read_text().strip(), "ready")


if __name__ == "__main__":
    unittest.main()
