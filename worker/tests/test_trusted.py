"""Trusted Agent Mode: what the owner opened, what an agent may clean up, and projects from the outside. Everything here is a fixture."""
import json
import pathlib
import unittest
import zipfile
from unittest.mock import patch

import adm_full as full
import adm_host as host
import adm_policy as policy
import adm_projects as projects
import adm_resources as resources
import adm_sandbox
import adm_store as store
import adm_trusted as trusted
import adm_worker as worker
import mcp_server as mcp
from test_always import AlwaysCase


class TrustedCase(AlwaysCase):
    def setUp(self):
        super().setUp()
        self.open = self.home / "work"
        self.junk = self.home / "old-builds"
        for path in (self.open, self.junk):
            path.mkdir()
        self.replace(resources, "HOME", self.home)
        self.replace(resources, "occupied", lambda db: None)
        self.turn()
        policy.allow_all(True, True)

    def allow(self, kind, *paths):
        return trusted.configure(kind, [str(path) for path in paths], True)

    def source(self, name="shop"):
        place = self.open / name
        place.mkdir()
        self.git(self.open, "init", "-q", "-b", "main", str(place))
        for key, value in (("user.name", "T"), ("user.email", "t@example.invalid")):
            self.git(place, "config", key, value)
        self.commit(place, "package.json", "{}")
        return place


class GrantTests(TrustedCase):
    def test_the_mode_covers_routine_work_and_never_releases(self):
        actor = {"source": "mcp", "profile": "work", "session": "s"}
        with store.database() as db:
            granted = policy.adjust(db, self.a, actor, set())
            self.assertLessEqual(policy.ROUTINE_TOO, granted)
            self.assertFalse(granted & {"publish_ota", "rollback_release", "rollout_release", "distribute_artifact", "reconcile_release",
                                        "update_project_release_config", "submit_ai_decision"})
        with patch.object(mcp.permissions, "routine_access", return_value=False):
            self.assertTrue(mcp.routine_approval(self.a, False))
        policy.allow_all(False, True)
        with store.database() as db:
            self.assertFalse(policy.ROUTINE_TOO & policy.adjust(db, self.a, actor, set()))
        with patch.object(mcp.permissions, "routine_access", return_value=False):
            self.assertFalse(mcp.routine_approval(self.a, False))


class FolderTests(TrustedCase):
    def test_only_the_owner_opens_folders_and_never_a_wide_one(self):
        for bad in ((self.home, True), (self.home.parent, True), (self.junk, False)):
            with self.subTest(bad), self.assertRaises(ValueError):
                trusted.configure("cleanup", [str(bad[0])], bad[1])
        (self.home / "link").symlink_to(self.junk)
        with self.assertRaises(ValueError):
            self.allow("cleanup", self.home / "link")
        with self.assertRaisesRegex(ValueError, "in ADM"):
            worker.call("trusted_folders", {"kind": "cleanup", "folders": [str(self.junk)], "confirmed": True, "_actor": {"source": "mcp"}})
        for name in ("trusted.configure", "adm_trusted.configure", "trusted_folders", "allow_all(", "project_remove"):
            self.assertNotIn(name, pathlib.Path(mcp.__file__).read_text())
        self.assertEqual(self.allow("cleanup", self.junk)["cleanup"], [str(self.junk)])

    def test_the_log_never_calls_an_agent_the_owner(self):
        self.allow("cleanup", self.junk)
        (self.junk / "a").write_text("x")
        self.use("clean_up", operation="remove", paths=[str(self.junk / "a")], permanent=True)
        rows = [json.loads(line) for line in (store.ROOT / "host-audit.jsonl").read_text().splitlines()]
        self.assertEqual([row["by"] for row in rows if row["operation"] == "clean_up"], ["claude"])


class CleanupTests(TrustedCase):
    def remove(self, *paths, **more):
        return self.use("clean_up", operation="remove", paths=[str(path) for path in paths], **more)

    def test_receipt_trash_and_permanent(self):
        self.allow("cleanup", self.junk)
        for name in ("one", "two"):
            (self.junk / name).mkdir()
            (self.junk / name / "big.bin").write_bytes(b"x" * 200000)
        self.assertEqual({pathlib.Path(row["path"]).name for row in self.use("clean_up")["items"]}, {"one", "two"})
        done = self.remove(self.junk / "one")
        [row] = done["removed"]
        self.assertTrue(pathlib.Path(row["trash"]).is_dir() and not (self.junk / "one").exists())
        self.assertGreater(row["bytes"], 100000)
        done = self.remove(self.junk / "two", permanent=True)
        self.assertEqual((done["removed"][0]["trash"], (self.junk / "two").exists()), (None, False))
        self.assertTrue(done["free_before"] and done["free_after"] and done["id"])

    def test_what_is_protected_stays_and_says_why(self):
        self.allow("cleanup", self.junk)
        outside = self.home / "Documents" / "letter.txt"
        outside.parent.mkdir()
        outside.write_text("mine")
        keys = self.junk / "app"
        keys.mkdir()
        (keys / "release.keystore").write_text("k")
        env = self.junk / "site"
        env.mkdir()
        (env / ".env").write_text("A=1")
        work = self.junk / "clone"
        self.git(self.junk, "init", "-q", str(work))
        (work / "draft.txt").write_text("unsaved")
        (self.junk / "way-out").symlink_to(outside.parent)
        done = self.remove(outside, keys, env, work, self.junk, self.junk / "way-out" / "letter.txt", self.junk / "way-out", permanent=True)
        self.assertEqual([row["path"] for row in done["removed"]], [str(self.junk / "way-out")])  # Only the link itself.
        why = " ".join(row["why"] for row in done["kept"])
        for text in ("no folder", "key or sign-in file", "unsaved work"):
            self.assertIn(text, why)
        self.assertEqual(outside.read_text(), "mine")
        self.assertTrue(keys.exists() and env.exists() and work.exists())

    def test_a_running_build_keeps_its_caches(self):
        cache = self.home / ".gradle/caches"
        (cache / "8.1").mkdir(parents=True)
        with patch.object(resources, "occupied", lambda db: "a queued build"):
            self.assertIn("a queued build", self.remove(cache / "8.1")["kept"][0]["why"])
            self.assertIn("a queued build", trusted.listing()["items"][0]["wait"])
        idle = "123 01:00 java -cp gradle-daemon-main.jar org.gradle.launcher.daemon.bootstrap.GradleDaemon 8.1"
        with patch.object(resources, "processes", lambda: idle):  # The next build of that project would fail without its files.
            self.assertIn("Gradle daemon", self.remove(cache / "8.1")["kept"][0]["why"])
            self.assertIn("Gradle daemon", trusted.listing()["items"][0]["wait"])
        with patch.object(resources, "processes", lambda: ""):
            self.assertTrue(self.remove(cache / "8.1", permanent=True)["removed"])

    def test_deleting_for_good_elsewhere_is_refused_and_the_trash_works(self):
        place = self.home / "Desktop"
        place.mkdir()
        (place / "note.txt").write_text("x")
        call = lambda **more: self.use("host_file_operation", operation="delete", path=str(place / "note.txt"), **more)
        with patch.object(adm_sandbox, "TEMPORARY", ()), self.assertRaisesRegex(ValueError, "goes to the Trash"):  # This home is itself a temporary folder.
            call(permanent=True)
        self.assertTrue(pathlib.Path(call()["trash"]).exists())


class ProjectTests(TrustedCase):
    def manage(self, operation, on=None, **more):
        with self.call("manage_project", project=on or self.a, operation=operation, **more):
            return mcp.manage_project(on or self.a, operation, **more)

    def register(self, **definition):
        with self.call("register_project", project=self.a, definition=definition):
            return mcp.register_project(self.a, definition)["project"]["id"]

    def test_every_kind_of_source_is_checked_and_registered(self):
        place, plain = self.source(), self.open / "plain"
        plain.mkdir()
        (plain / "Makefile").write_text("all:\n")
        with zipfile.ZipFile(self.open / "app.zip", "w") as archive:
            archive.writestr("package.json", "{}")
        self.git(place, "bundle", "create", "-q", str(self.open / "shop.bundle"), "main")
        self.allow("projects", self.open)
        self.assertEqual({(row["source_type"], row["project"]) for row in self.manage("discover")["sources"]},
                         {("local_git", None), ("local_folder", None), ("zip_archive", None), ("git_bundle", None)})
        for kind, repo in (("local_git", place), ("local_folder", plain), ("zip_archive", self.open / "app.zip"), ("git_bundle", self.open / "shop.bundle"),
                           ("remote_git", "https://github.com/example/shop")):
            with self.subTest(kind):
                definition = {"name": kind, "repo": str(repo), "source_type": kind}
                self.assertTrue(self.manage("validate", definition=definition)["valid"])
                new = self.register(**definition)
                with self.call("list_projects"):
                    self.assertIn(new, mcp.access())
                with self.assertRaisesRegex(ValueError, "already enrolled"):
                    self.manage("validate", definition=definition)

    def test_a_source_outside_the_opened_folders_and_a_missing_field(self):
        place = self.source()
        with self.assertRaisesRegex(ValueError, "no folder that the owner opened"):
            self.register(name="x", repo=str(place), source_type="local_git")
        with self.assertRaisesRegex(ValueError, "(?s)repo.*Field required"):
            self.register(name="x", source_type="local_git")
        schema = mcp.mcp._tool_manager.get_tool("register_project").parameters
        self.assertEqual(set(schema["$defs"]["ProjectDefinition"]["required"]), {"name", "repo", "source_type"})

    def test_edit_is_read_back_and_an_old_revision_is_refused(self):
        with store.database() as db:
            old = store.project_row(db, self.a)["revision"]
        done = self.manage("edit", changes={"name": "Renamed", "timeout": 900}, revision=old)
        self.assertEqual((done["current"]["name"], done["current"]["timeout"], done["changed"]), ("Renamed", 900, ["name", "timeout"]))
        for changes, revision in (({"name": "Again"}, old), ({"repo": "https://github.com/a/b"}, done["revision"]), ({"ota": {}}, done["revision"])):
            with self.subTest(changes), self.assertRaises(ValueError):
                self.manage("edit", changes=changes, revision=revision)

    def test_archive_stops_new_jobs_and_restore_brings_it_back(self):
        self.manage("archive")
        with store.database() as db, self.assertRaisesRegex(ValueError, "archived"):
            store.queue(db, store.project_row(db, self.a), "tests")
        self.assertEqual(worker.call("overview", {})["archived"], [self.a])
        self.manage("restore")
        self.assertEqual(worker.call("overview", {})["archived"], [])

    def test_an_agent_removes_only_what_an_agent_registered(self):
        with self.assertRaisesRegex(ValueError, "only the owner removes it"):
            self.manage("remove")
        self.allow("projects", self.open)
        place = self.source()
        new = self.register(name="Temporary", repo=str(place), source_type="local_git")
        self.turn(projects=[self.a, new])
        with store.database() as db:
            job = store.queue(db, store.project_row(db, new), "fetch")
        with self.assertRaisesRegex(ValueError, "still in the queue"):
            self.manage("remove", on=new)
        with store.database() as db:
            db.execute("UPDATE jobs SET state='failed' WHERE id=?", (job,))
        done = self.manage("remove", on=new)
        self.assertTrue(place.is_dir() and (pathlib.Path(done["trash"]) / "records.json").is_file())
        with store.database() as db:
            left = [row["key"] for row in db.execute("SELECT key FROM settings WHERE instr(key,?)>0 OR instr(value,?)>0", (new, new))]
            self.assertEqual((left, db.execute("SELECT count(*) FROM projects WHERE id=?", (new,)).fetchone()[0], db.execute("PRAGMA foreign_key_check").fetchall()), ([], 0, []))
        self.assertTrue(self.register(name="Temporary", repo=str(place), source_type="local_git"))

    def test_a_tunnel_that_still_names_a_removed_project_breaks_nothing(self):
        import adm_permissions as permissions
        gone = "f" * 32
        with patch.object(permissions, "read_config", return_value=("", None)), \
                patch.object(permissions, "edit_config", return_value=("", [self.a, gone], ["fetch_repository"], False)):
            self.assertEqual(list(permissions.status("homebrew-arm")["project_diagnostics"]), [self.a])
        with store.database() as db:
            self.assertEqual(permissions.legacy_projects(db, [self.a, gone]), {self.a})

    def test_credentials_and_unsaved_work_stand_in_the_way(self):
        with store.database() as db:
            db.execute("INSERT INTO credentials VALUES(?,?,?)", (self.a, "X", 1))
        with self.assertRaisesRegex(ValueError, "credentials"):
            projects.remove(self.a, "owner")
        with store.database() as db:
            revision = store.project_row(db, self.a)["revision"]
        with self.assertRaisesRegex(ValueError, "saved credentials"):
            self.manage("edit", changes={"commands": {"build": ["true"]}}, revision=revision)


if __name__ == "__main__":
    unittest.main()
