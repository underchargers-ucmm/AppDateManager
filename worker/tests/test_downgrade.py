"""A rollback must never bring back access that the newer version withholds. Uses the real 0.5.21 worker source."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import adm_permissions as permissions
import adm_policy as policy
import adm_recover
import adm_self_update as updater
import adm_store as store
import adm_worker as worker
from test_host_access import SelfUpdateTests, WORKER
from test_policy import PROFILE

OLD = "c4fece6"  # ADM 0.5.21
REPO = WORKER.parent
HISTORY = subprocess.run(["git", "-C", str(REPO), "cat-file", "-e", OLD + "^{commit}"], capture_output=True).returncode == 0


def old_worker(folder):
    archive = subprocess.run(["git", "-C", str(REPO), "archive", OLD, "worker"], capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(folder)], input=archive, check=True)
    return folder / "worker"


@unittest.skipUnless(HISTORY, "needs the 0.5.21 commit in the local history")
class DowngradeTests(SelfUpdateTests):
    """Inherits the disposable app bundles. Only the rollback cases below run here."""

    def setUp(self):
        super().setUp()
        with store.database() as db:
            self.other = store.save_project(db, {"name": "Other", "repo": self.tmp.name})["id"]
        permissions.save(PROFILE, {self.project: ["run_tests", "start_build", "host_terminal"], self.other: ["run_tests"]}, 0)
        policy.save_rule({"mode": "deny", "project": self.project, "operation": "start_build"}, True)
        policy.save_rule({"mode": "ask", "project": self.other, "operation": "run_tests"}, True)
        policy.save_rule({"mode": "allow", "project": self.project, "operation": "retry_build", "expires": time.time() + 3600}, True)

    def old_code(self, script, *args):
        folder = pathlib.Path(self.tmp.name) / "old-source"
        if not folder.exists():
            folder.mkdir()
            old_worker(folder)
        return subprocess.run([sys.executable, "-c", script, *args], capture_output=True, text=True,
                              env={**os.environ, "PYTHONPATH": str(folder / "worker"), "ADM_DATA_DIR": str(self.root)})

    def old_grants(self):
        result = self.old_code("""import json, adm_store as s, adm_permissions as p, adm_host as h
with s.database() as db:
    print(json.dumps([{r['id']: sorted(p.mcp_grants(db, r['id'], {'source':'mcp','profile':'homebrew-arm'})) for r in db.execute('SELECT id FROM projects')},
                      s.setting(db, 'owner_host_access', {}).get('enabled')]))""")
        return result

    def backup(self, old=True):
        """The retained previous bundle: the real old worker, or a newer one that knows about rules."""
        target = updater.folder() / "backups/0.5.5-1/AppDateManager.app"
        shutil.copytree(self.app, target, symlinks=True)
        info = target / "Contents/Info.plist"
        info.write_bytes(info.read_bytes().replace(b"0.5.6", b"0.5.5"))
        if old:
            resources = target / "Contents/Resources/worker"
            shutil.rmtree(resources)
            folder = pathlib.Path(self.tmp.name) / "old-bundle"
            folder.mkdir()
            shutil.move(old_worker(folder), resources)
        return target

    def test_old_version_cannot_open_a_sealed_database(self):
        with store.database() as db:
            self.assertEqual(store.schema_version(db), store.SEALED)
        result = self.old_grants()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("schema 4 is unsupported", result.stderr)

    def test_rollback_keeps_every_restriction_in_the_old_version(self):
        self.backup()
        result = updater.Run({"mode": "rollback", "project": self.project, "app": str(self.app)}).execute()
        self.assertEqual(result["state"], "succeeded", (result, updater.log_tail()["output"]))
        self.assertEqual(updater.installed_version(self.app), "0.5.5")
        reply = self.old_grants()
        self.assertEqual(reply.returncode, 0, reply.stderr)
        grants, host_enabled = json.loads(reply.stdout)
        self.assertIn("run_tests", grants[self.project])
        for withheld in ("start_build", "host_terminal", "host_files", "retry_build", "register_project"):
            self.assertNotIn(withheld, grants[self.project])
        self.assertEqual(grants[self.other], [])
        self.assertFalse(host_enabled)
        self.stop_worker()
        # Back on the new version the owner can restore, once, and rules apply as before.
        policy.restore_access(True)
        with store.database() as db:
            self.assertEqual(permissions.development(db, self.project)["profile"], "full_development")
            self.assertNotIn("start_build", permissions.mcp_grants(db, self.project, {"source": "mcp", "profile": PROFILE}))
        with self.assertRaises(ValueError):
            policy.restore_access(True)

    def test_failed_rollback_restores_the_original_access(self):
        self.backup()
        before = json.dumps(updater.Run({"mode": "rollback"}).snapshot(), sort_keys=True)
        for failure in ("copy", "health"):
            result = updater.Run({"mode": "rollback", "project": self.project, "app": str(self.app), "simulate_failure": failure}).execute()
            self.assertIn(result["state"], ("failed", "rolled_back"), failure)
            self.assertEqual(json.dumps(updater.Run({"mode": "rollback"}).snapshot(), sort_keys=True), before, failure)
            self.assertEqual(updater.installed_version(self.app), "0.5.6")
            self.assertEqual([r["mode"] for r in policy.rules()], ["deny", "ask", "allow"])

    def test_rollback_between_versions_with_rules_changes_nothing(self):
        self.backup(old=False)
        result = updater.Run({"mode": "rollback", "project": self.project, "app": str(self.app)}).execute()
        self.assertEqual(result["state"], "succeeded", (result, updater.log_tail()["output"]))
        self.assertNotIn("access_after_rollback", result)
        with store.database() as db:
            self.assertEqual(permissions.development(db, self.project)["profile"], "full_development")

    def test_access_changed_after_a_rollback_is_not_overwritten(self):
        with store.database() as db:
            db.execute("BEGIN IMMEDIATE")
            policy.restrict_for_downgrade(db)
        permissions.save(PROFILE, {self.project: []}, 2)
        with self.assertRaisesRegex(ValueError, "changed since"):
            policy.restore_access(True)

    def test_sealing_waits_for_an_open_install(self):
        self.stop_worker()
        with store.database() as db:
            db.execute(f"PRAGMA user_version={store.SCHEMA_VERSION}")
        adm_recover.write_journal({"state": "open", "phase": "started"})
        worker.claim(once=True)  # once: do not record this test as the running worker.
        with store.database() as db:
            self.assertEqual(store.schema_version(db), store.SCHEMA_VERSION)
        adm_recover.write_journal({"state": "committed", "phase": "started"})
        worker.claim(once=True)  # once: do not record this test as the running worker.
        with store.database() as db:
            self.assertEqual(store.schema_version(db), store.SEALED)


for name in [n for n in dir(SelfUpdateTests) if n.startswith("test_")]:
    setattr(DowngradeTests, name, None)
del SelfUpdateTests  # Collected in its own module.

if __name__ == "__main__":
    unittest.main()
