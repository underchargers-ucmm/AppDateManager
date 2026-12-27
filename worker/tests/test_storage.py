"""What goes by itself after a job, what is only listed, and what never goes."""
import json
import os
import pathlib
import subprocess
import time
import unittest
from unittest.mock import patch

import adm_autopilot as autopilot
import adm_storage as storage
import adm_store as store
import adm_worker as worker
from test_autopilot import Case


class StorageCase(Case):
    def setUp(self):
        super().setUp()
        self.replace(storage, "ROOT", self.base / "state")
        self.replace(autopilot, "claude", lambda: "/bin/false")
        self.git(self.work, "init", "-q", "-b", "main")
        (self.work / "a.txt").write_text("one")
        self.commit(self.work)

    def git(self, place, *words):
        return subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-C", str(place), *words], check=True, capture_output=True, text=True).stdout

    def commit(self, place):
        self.git(place, "add", ".")
        self.git(place, "commit", "-qm", "x")

    def job(self):
        saved = autopilot.start(self.a, "Test it", True)
        autopilot.change(saved["id"], state="running")
        return autopilot.row(saved["id"]), pathlib.Path(saved["folder"])

    def build(self, project=None, job=None, kind="build", artifact="apk", state="success", text=None):
        with store.database() as db:
            request = {"_authorization": {"actor": {"job": job}}} if job else {}
            number = db.execute("INSERT INTO jobs(project,kind,sha,state,snapshot,request,queued,available) VALUES(?,?,?,?,?,?,0,0)",
                                (project or self.a, kind, "a" * 40, state, "{}", json.dumps(request))).lastrowid
            place = storage.ROOT / "artifacts" / str(number)
            place.mkdir(parents=True)
            path = place / "1-app.apk"
            path.write_text(text or f"build {number}")
            (place / "mapping.txt").write_text("extra")
            item = db.execute("INSERT INTO artifacts(job,project,kind,path,sha256,metadata) VALUES(?,?,?,?,?,?)",
                              (number, project or self.a, artifact, str(path), f"{number:064d}", json.dumps({"version_code": number, "package": "a", "sha256": "s"}))).lastrowid
        return item, path

    def kind(self, item):
        with store.database() as db:
            return db.execute("SELECT kind FROM artifacts WHERE id=?", (item,)).fetchone()["kind"]


class AfterAJobTests(StorageCase):
    def test_only_the_report_and_pictures_of_failures_stay(self):
        saved, folder = self.job()
        for name in ("failures/login.png", "failures/run.mp4", "work/video.mp4", "work/deep/build.apk", "tmp/x", "notes.txt"):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text("x")
        os.symlink(self.work, folder / "link")
        self.git(self.work, "worktree", "add", "-q", str(folder / "work/app"), "-b", "adm/fix")
        (folder / "work/app/b.txt").write_text("two")
        self.commit(folder / "work/app")
        locked = folder / "work/cache"
        locked.mkdir()
        (locked / "file").write_text("x")
        locked.chmod(0o500)
        ended = autopilot.finish(saved["id"], "done")
        self.assertEqual(sorted(str(path.relative_to(folder)) for path in folder.rglob("*")), ["failures", "failures/login.png", "report.md"])
        self.assertEqual(ended["kept"], [])
        self.assertTrue((self.work / "a.txt").exists())
        self.assertIn("b.txt", self.git(self.work, "ls-tree", "--name-only", "adm/fix"))
        self.assertNotIn("adm-", self.git(self.work, "worktree", "list").lower())

    def test_work_that_is_saved_nowhere_else_stays_and_is_reported(self):
        saved, folder = self.job()
        for name, change in (("dirty", lambda place: (place / "new.txt").write_text("x")), ("loose", lambda place: (self.git(place, "checkout", "-q", "--detach"),
                             (place / "new.txt").write_text("x"), self.commit(place)))):
            place = folder / name
            self.git(self.work, "worktree", "add", "-q", str(place), "-b", "adm/" + name)
            change(place)
        self.git(self.work, "clone", "-q", str(self.work), str(folder / "clone"))
        (folder / "clone/c.txt").write_text("x")
        self.commit(folder / "clone")
        ended = autopilot.finish(saved["id"], "stopped")
        for name in ("dirty/new.txt", "loose/new.txt", "clone/c.txt"):
            self.assertTrue((folder / name).exists(), name)
        self.assertEqual(len(ended["kept"]), 3)
        self.assertIn("saved nowhere else", (folder / "report.md").read_text())

    def test_only_emulators_with_the_jobs_number_go(self):
        saved, _ = self.job()
        avd = self.home / ".android/avd"
        for name in ("Shared-Android-QA-D", f"ADM-job-{saved['id']}-small", "ADM-job-ffffffff-other"):
            (avd / (name + ".avd")).mkdir(parents=True)
            (avd / (name + ".ini")).write_text("x")
        autopilot.finish(saved["id"], "done")
        self.assertEqual(sorted(path.name for path in avd.iterdir()), ["ADM-job-ffffffff-other.avd", "ADM-job-ffffffff-other.ini", "Shared-Android-QA-D.avd", "Shared-Android-QA-D.ini"])

    def test_only_builds_the_job_asked_for_go_and_their_version_numbers_stay_known(self):
        saved, _ = self.job()
        mine, path = self.build(job=saved["id"])
        other, theirs = self.build()
        another, foreign = self.build(job="ffffffff")
        released, kept = self.build(job=saved["id"])
        evidence, shot = self.build(job=saved["id"], kind="device_lab", artifact="lab-screen")
        with store.database() as db:
            db.execute("INSERT INTO jobs(project,kind,state,snapshot,request,queued,available) VALUES(?,'distribute','success','{}',?,0,0)", (self.a, json.dumps({"artifact": released})))
        ended = autopilot.finish(saved["id"], "done")
        self.assertFalse(path.parent.exists())
        self.assertTrue(all(item.exists() for item in (theirs, foreign, kept, shot)))
        self.assertEqual([self.kind(item) for item in (mine, other, another, released)], ["apk-deleted", "apk", "apk", "apk"])
        self.assertIn("released or in use", ended["kept"][0])
        with store.database() as db, self.assertRaisesRegex(ValueError, "already used"):
            worker.version_guard(db, {"android": {"version_floor": 0}}, "b" * 40, [{"version_code": 1, "package": "a", "sha256": "s"}])

    def test_a_used_version_code_is_seen_before_compiling(self):
        gradle = self.work / "android/app/build.gradle"
        gradle.parent.mkdir(parents=True)
        project = {"android": {"package": "a.b", "sha256": "s", "version_floor": 0}}
        early = lambda text: (gradle.write_text(text), worker.early_version(self.work, self.work, project))[1]
        self.assertEqual(early("defaultConfig {\n applicationId 'a.b'\n versionCode 1 // was 7\n}"), {"version_code": 1, "package": "a.b", "sha256": "s"})
        for unclear in ("versionCode 1", "applicationId 'a.b'\nversionCode project.number", "applicationId 'a.c'\nversionCode 1", "applicationId 'a.b'\nversionCode 1\nversionCode 2"):
            self.assertIsNone(early(unclear))
        old = json.dumps({"version_code": 4, "package": "a.b", "sha256": "s"})
        with store.database() as db:
            job = db.execute("INSERT INTO jobs(project,kind,state,snapshot,request,queued,available,sha) VALUES(?,'build','success','{}','{}',0,0,?)", (self.a, "a" * 40)).lastrowid
            db.execute("INSERT INTO artifacts(job,project,kind,path,sha256,metadata) VALUES(?,?,'apk','x','y',?)", (job, self.a, old))
            at = lambda number, sha: worker.version_guard(db, project, sha, [{"version_code": number, "package": "a.b", "sha256": "s"}])
            at(4, "a" * 40)
            at(5, "b" * 40)
            with self.assertRaisesRegex(ValueError, "4 was already used for another commit, aaaaaaaaaaaa. Set it to 5"):
                at(4, "b" * 40)
            with self.assertRaisesRegex(ValueError, "3 is too low. It must be at least 4"):
                at(3, "b" * 40)

    def test_a_folder_that_is_not_the_jobs_own_is_never_touched(self):
        saved, _ = self.job()
        for wrong in (str(self.work), str(self.home / "ADM-Jobs"), str(self.home)):
            autopilot.change(saved["id"], folder=wrong)
            self.assertIn("could not remove", storage.tidy(autopilot.row(saved["id"]))[0])
        self.assertTrue((self.work / "a.txt").exists())


class ListTests(StorageCase):
    def backups(self):
        made = []
        for number, name in enumerate(("ADM-backup-0.5.22-20261226-0955", "ADM-backup-0.5.22-20261226-101905", "ADM-backup-0.5.22-20261226-102724")):
            place = self.home / name
            place.mkdir()
            (place / "records.json").write_text("{}")
            os.utime(place, (1000 + number, 1000 + number))
            made.append(place)
        for number in range(3):
            place = storage.ROOT / f"self-maintain/backups/0.5.{number}-1/AppDateManager.app"
            place.mkdir(parents=True)
            os.utime(place.parent, (1000 + number, 1000 + number))
            path = storage.ROOT / "database-backups" / f"jobs-{number}.sqlite"
            path.parent.mkdir(exist_ok=True)
            path.write_text("x")
            os.utime(path, (1000 + number, 1000 + number))
        (self.home / "ADM-backup-keys").mkdir()  # Not one of ADM's own backups.
        return made

    def test_the_newest_backup_of_each_kind_and_two_builds_per_app_stay(self):
        made = self.backups()
        builds = [self.build()[1] for _ in range(4)] + [self.build(self.b)[1] for _ in range(3)]
        listed = storage.surplus()
        paths = {item["path"] for item in listed["items"]}
        self.assertEqual({pathlib.Path(path).name for path in paths if "backup" in path}, {made[0].name, made[1].name, "0.5.0-1", "0.5.1-1", "jobs-0.sqlite", "jobs-1.sqlite"})
        self.assertEqual({path for path in paths if "artifacts" in path}, {str(builds[0]), str(builds[1]), str(builds[4])})
        self.assertTrue(all(path.exists() for path in (*made, *builds)), "Listing deletes nothing.")

    def test_nothing_goes_without_a_yes_to_exactly_this_list(self):
        self.backups()
        listed = storage.surplus()
        for digest, confirmed in ((listed["digest"], False), ("0" * 64, True)):
            with self.assertRaises(ValueError):
                storage.remove(digest, confirmed)
        self.build(), self.build(), self.build()
        with self.assertRaisesRegex(ValueError, "changed"):
            storage.remove(listed["digest"], True)
        listed = storage.surplus()
        done = storage.remove(listed["digest"], True)
        self.assertEqual((done["items"], done["problems"]), ([], []))
        self.assertFalse(any(pathlib.Path(item["path"]).exists() for item in listed["items"]))
        self.assertTrue((self.home / "ADM-backup-0.5.22-20261226-102724/records.json").exists())
        self.assertTrue((self.home / "ADM-backup-keys").exists())

    def test_released_and_active_builds_are_not_listed(self):
        released, first = self.build()
        installed, second = self.build()
        _, active = self.build(state="running")
        for _ in range(2):
            self.build()
        with store.database() as db:
            db.execute("INSERT INTO jobs(project,kind,state,snapshot,request,queued,available) VALUES(?,'distribute','success','{}',?,0,0)", (self.a, json.dumps({"artifact": released})))
            db.execute("INSERT INTO baselines VALUES(?,?)", (self.a, json.dumps({"apk": db.execute("SELECT sha256 FROM artifacts WHERE id=?", (installed,)).fetchone()["sha256"]})))
        self.assertEqual(storage.surplus()["items"], [])

    def test_nothing_is_listed_during_an_update(self):
        with store.database() as db:
            store.put_setting(db, "self_update_pending", {"phase": "reserved"})
        with self.assertRaisesRegex(ValueError, "update is running"):
            storage.surplus()


if __name__ == "__main__":
    unittest.main()
