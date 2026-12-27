"""Continuity between AI sessions, and updating ADM when its repository is private."""
import subprocess
import time
import unittest
from unittest.mock import patch

import adm_handoff as handoff
import adm_policy as policy
import adm_self_update as updater
import adm_store as store
from test_policy import PolicyCase

EMPTY = {name: [] for name in handoff.LISTS}


class HandoffTests(PolicyCase):
    def save(self, expected, summary="Checkout fixed", **lists):
        return handoff.save(self.a, self.actor, "Claude", expected, None, summary, {**EMPTY, **lists})

    def test_a_newer_handoff_is_never_overwritten(self):
        self.assertEqual(handoff.read(self.a, self.actor, "s1")["revision"], 0)
        self.save(0, remaining=["Retest on Pixel"])
        with self.assertRaisesRegex(ValueError, "revision 1"):
            self.save(0, "Other session")
        self.save(1, "Merged")
        self.assertEqual(handoff.read(self.a, self.actor, "s1")["handoff"]["summary"], "Merged")
        self.assertIsNone(handoff.read(self.b, self.actor, "s1")["handoff"])
        for number in range(2, 15):
            self.save(number)
        with store.database() as db:
            self.assertEqual(len(store.setting(db, "handoff:" + self.a)), handoff.KEEP)

    def test_credentials_and_oversized_notes_are_refused(self):
        for bad in ("token ghp_" + "a" * 36, "", "x" * 4001):
            with self.assertRaises(ValueError):
                self.save(0, bad)
        with self.assertRaises(ValueError):
            self.save(0, done=["x" * 501])

    def test_a_reconnected_session_sees_its_requests_jobs_and_stale_source(self):
        self.rule("ask")
        self.asked()
        with store.database() as db:
            number = store.queue(db, store.project_row(db, self.a), "tests")
            db.execute("UPDATE projects SET remote_sha=? WHERE id=?", ("b" * 40, self.a))
        handoff.save(self.a, self.actor, "Claude", 0, "a" * 40, "Before", EMPTY)
        view = handoff.read(self.a, self.actor, "new-session")
        self.assertEqual([row["tool"] for row in view["your_open_requests"]], ["run_tests"])
        self.assertEqual([job["id"] for job in view["jobs"]], [number])
        self.assertTrue(view["handoff_is_for_older_source"])
        self.assertEqual((view["handoff_age_hours"], view["finished_since_handoff"]), (0, []))
        with store.database() as db:
            db.execute("UPDATE jobs SET state='success',finished=? WHERE id=?", (time.time() + 1, number))
        handoff.save(self.a, self.actor, "Claude", 1, None, "No source named", EMPTY)
        with store.database() as db:
            db.execute("UPDATE jobs SET finished=finished+60 WHERE id=?", (number,))
        view = handoff.read(self.a, self.actor, "new-session")
        self.assertIsNone(view["handoff_is_for_older_source"])
        self.assertEqual([job["id"] for job in view["finished_since_handoff"]], [number])
        self.assertEqual(handoff.read(self.a, {**self.actor, "profile": "homebrew-intel"}, "x")["your_open_requests"], [])

    def test_the_installed_commit_is_named_only_when_it_is_known(self):
        import adm_host
        done = {"state": "succeeded", "target": "1.2.3", "sha": "c" * 40}
        for last, version, commit in ((done, "1.2.3", "c" * 40), (done, "1.2.4", None), ({**done, "state": "rolled_back"}, "1.2.3", None), ({"state": "idle"}, "1.2.3", None)):
            with patch.object(adm_host, "installed_version", return_value=version), patch.object(updater, "state", return_value=last):
                self.assertEqual(handoff.installed_adm(), {"version": version, "commit": commit})

    def test_sessions_see_each_other_for_fifteen_minutes(self):
        with patch.dict(handoff._noted, clear=True):
            handoff.note_activity(self.a, self.actor, "s1", "Claude", "dev_run")
            handoff.note_activity(self.a, self.actor, "s2", "ChatGPT", "read_project_file")
        view = handoff.read(self.a, self.actor, "s1")
        self.assertEqual([other["client"] for other in view["others_active"]], ["ChatGPT"])
        self.assertIn("Agree on files", view["advice"])
        self.assertEqual(handoff.read(self.b, self.actor, "s1")["others_active"], [])
        with patch.object(handoff.time, "time", return_value=time.time() + handoff.RECENT + 1):
            self.assertIsNone(handoff.read(self.a, self.actor, "s1")["advice"])


class PrivateRepositoryTests(PolicyCase):
    def setUp(self):
        super().setUp()
        handle = patch.object(updater, "ROOT", store.ROOT)
        handle.start()
        self.addCleanup(handle.stop)

    def test_unreadable_repository_fails_fast_with_the_next_step(self):
        run = updater.Run({"mode": "update", "ref": "main", "repo": str(store.ROOT / "missing.git")})
        started = time.monotonic()
        with self.assertRaisesRegex(ValueError, "signed in to GitHub"):
            run.source()
        self.assertLess(time.monotonic() - started, 10)

    def test_access_check_changes_nothing_and_reports_both_directions(self):
        self.assertIsNone(updater.source_access()["credential"])
        origin, source = store.ROOT / "origin.git", updater.folder() / "src"
        git = ["git", "-c", "user.name=F", "-c", "user.email=f@example.test"]
        subprocess.run([*git, "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run([*git, "clone", "-q", str(origin), str(source)], check=True, capture_output=True)
        subprocess.run([*git, "-C", str(source), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        subprocess.run([*git, "-C", str(source), "push", "-q", "origin", "HEAD:main"], check=True)
        good = updater.source_access(str(origin))
        self.assertEqual((good["fetch"], good["credential"]), (True, True))
        refs = subprocess.run(["git", "-C", str(origin), "for-each-ref", "--format=%(refname)"], capture_output=True, text=True).stdout.split()
        self.assertEqual(refs, ["refs/heads/main"])
        bad = updater.source_access(str(store.ROOT / "missing.git"))
        self.assertEqual((bad["fetch"], bad["credential"]), (False, False))
        self.assertIn("before making it private", bad["note"])


if __name__ == "__main__":
    unittest.main()
