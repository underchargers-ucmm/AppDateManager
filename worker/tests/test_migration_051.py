"""Schema regression fixtures are isolated from the user's database and Keychain."""
import concurrent.futures
import contextlib
import fcntl
import pathlib
import sqlite3
import tempfile
import unittest
from unittest import mock

import adm_permissions as permissions
import adm_store as store
import adm_worker as worker


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name).resolve()
        patcher = mock.patch.object(store, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = self.root / "jobs.sqlite"

    def previous(self, version):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.executescript(store.SCHEMA)
            if version == 2:
                db.executescript(store.DEVELOPMENT_SCHEMA)
            db.execute(f"PRAGMA user_version={version}")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO projects(id,config) VALUES('fixture','{}')")
            db.executemany("""INSERT INTO jobs(id,project,kind,sha,state,snapshot,request,queued,available)
                               VALUES(?,'fixture','build',?,'success','{}','{}',0,0)""",
                           [(index, f"{index:040x}") for index in range(1, 47)])
            db.execute("INSERT INTO logs VALUES(10,43,'BUILD SUCCESSFUL')")
            db.execute("INSERT INTO artifacts VALUES(1,43,'fixture','apk','/fixture.apk','hash','{}')")
            db.execute("INSERT INTO releases VALUES(1,'fixture',43,'app','channel','main','runtime','commit',"
                       "'publish','marker','published','group',0)")
            if version == 2:
                db.execute("INSERT INTO development_approvals VALUES('review','fixture','publish','{}','rev',0,'approved',43)")
            store.put_setting(db, "development_access:fixture", {"profile": "full_development", "revision": 1})
            db.executemany("INSERT INTO credentials VALUES('fixture',?,1)",
                           [(name,) for name in ("EXPO_TOKEN", "GITHUB_TOKEN", "ADM_STORE_PASSWORD", "ADM_KEY_PASSWORD")])
            if version == 2:
                db.row_factory = sqlite3.Row
                store.migrate_keychain(db)
                db.execute("DROP INDEX key_legacy_identity")
            db.commit()

    def downgrade_exactly_as_old_worker(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            db.execute("ALTER TABLE jobs RENAME TO legacy_jobs")
            for statement in store.SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute("PRAGMA user_version=1")

    def test_old_worker_downgrade_recovers_46_jobs_and_four_keys(self):
        self.previous(2)
        self.downgrade_exactly_as_old_worker()
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
            # Reproduce the v0.5.0 migration failure after the downgrade. The
            # same provider account was already assigned in schema 2.
            db.execute("INSERT INTO key_entries SELECT 'duplicate',slot,legacy_project,legacy_name,label,provider,kind,"
                       "env_name,environment,description,expires,created,updated,validation,validated,last_used "
                       "FROM key_entries WHERE legacy_name='EXPO_TOKEN'")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO key_assignments VALUES('duplicate','fixture','EXPO_TOKEN','legacy',0)")
            db.rollback()
        with store.database() as db:
            self.assertEqual(store.schema_version(db), store.SCHEMA_VERSION)
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 46)
            self.assertNotIn("legacy_jobs", store.tables(db))
            for name in ("logs", "artifacts", "releases", "development_approvals"):
                self.assertEqual(db.execute(f"SELECT job FROM {name}").fetchone()[0], 43)
                targets = [row["table"] for row in db.execute(f"PRAGMA foreign_key_list({name})") if row["from"] == "job"]
                self.assertEqual(targets, ["jobs"])
            for name in ("credentials", "key_entries", "key_assignments", "key_history"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {name}").fetchone()[0], 4)
            self.assertEqual(store.setting(db, "development_access:fixture")["profile"], "full_development")
            receipt = store.setting(db, "schema_migration")
            self.assertTrue(receipt["recovered_jobs"])
            store.check_integrity(db)
        backup = self.root / "database-backups" / receipt["backup"]
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        with contextlib.closing(sqlite3.connect(backup)) as db:
            store.check_integrity(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM legacy_jobs").fetchone()[0], 46)

    def test_schema_1_upgrade_serializes_concurrent_callers(self):
        self.previous(1)
        def read():
            with store.database() as db:
                return db.execute("SELECT count(*) FROM key_history").fetchone()[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(list(pool.map(lambda _: read(), range(16))), [4] * 16)
        self.assertEqual(len(list((self.root / "database-backups").glob("jobs-*.sqlite"))), 1)

    def test_unsupported_version_leaves_database_bytes_unchanged(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE future(id)")
            db.execute("PRAGMA user_version=99")
            db.commit()
        original = self.path.read_bytes()
        with self.assertRaisesRegex(store.MigrationError, "schema 99"):
            with store.database():
                self.fail("unsupported schema was opened")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse((self.root / "worker.lock").exists())

    def test_active_worker_blocks_backup_and_migration(self):
        self.previous(1)
        with (self.root / "worker.lock").open("a") as worker:
            fcntl.flock(worker, fcntl.LOCK_EX)
            with self.assertRaisesRegex(store.MigrationError, "worker or supervised command is active"):
                with store.database():
                    self.fail("migration ran while the worker lock was held")
        self.assertFalse((self.root / "database-backups").exists())
        with store.database() as db:
            self.assertEqual(store.schema_version(db), store.SCHEMA_VERSION)

    def test_ambiguous_recovery_preserves_both_job_tables(self):
        self.previous(2)
        self.downgrade_exactly_as_old_worker()
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO jobs SELECT * FROM legacy_jobs WHERE id=43")
        with self.assertRaisesRegex(store.MigrationError, "Both jobs tables.*Verified pre-upgrade backup"):
            with store.database():
                self.fail("migration guessed which record was authoritative")
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM legacy_jobs").fetchone()[0], 46)
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_update_keeps_queue_held_until_target_worker_and_tunnel_pass(self):
        target = "0.5.2"
        with store.database():
            pass
        def start_worker(**_):
            with store.database() as db:
                store.put_setting(db, "worker", {"bundle_version": target, "schema": store.SCHEMA_VERSION, "pid": 42})
        with mock.patch.object(worker, "ROOT", self.root), \
                mock.patch.object(worker, "launch_agent_path", return_value=self.root / "not-loaded.plist"), \
                mock.patch.object(worker, "installed_tunnel", return_value="homebrew-arm"), \
                mock.patch.object(worker, "launchctl", return_value=mock.Mock(returncode=1)), \
                mock.patch.object(worker, "shutdown_worker"), \
                mock.patch.object(worker, "START_WORKER_VERSION", "0.5.1"):
            self.assertTrue(worker.call("self_update_prepare", {"current": "0.5.1", "target": target}))
            pending = worker.call("self_update_status", {})["pending"]
            self.assertEqual(pending["phase"], "ready_to_install")
            self.assertTrue((self.root / "database-backups" / pending["backup"]).is_file())
            with mock.patch.object(worker, "ensure_worker", side_effect=start_worker), \
                    mock.patch.object(worker, "worker_active", return_value=True), \
                    mock.patch.object(worker, "worker_identity", return_value=True), \
                    mock.patch.object(permissions, "service_running", side_effect=[False, False, True]), \
                    mock.patch.object(permissions, "restart", side_effect=[False, True]):
                with self.assertRaisesRegex(ValueError, "could not restart"):
                    worker.finish_update(target, pending)
                self.assertEqual(worker.call("self_update_status", {})["pending"]["phase"], "health_check_failed")
                with store.database() as db:
                    self.assertTrue(store.setting(db, "paused"))
                worker.finish_update(target, pending)
            receipt = worker.call("self_update_status", {})
            self.assertIsNone(receipt["pending"])
            self.assertEqual(receipt["health"]["version"], target)
            self.assertTrue(receipt["health"]["tunnel_restarted"])
            with store.database() as db:
                self.assertFalse(store.setting(db, "paused"))

    def test_failed_integrity_check_rolls_back_ddl_and_version(self):
        self.previous(1)
        verify = store.check_integrity
        def fail_target(db):
            if "key_entries" in store.tables(db):
                raise store.MigrationError("fixture post-migration integrity failure")
            verify(db)
        with mock.patch.object(store, "check_integrity", side_effect=fail_target):
            with self.assertRaisesRegex(store.MigrationError, "post-migration integrity failure"):
                with store.database():
                    self.fail("migration committed without verification")
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            self.assertNotIn("key_entries", store.tables(db))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
