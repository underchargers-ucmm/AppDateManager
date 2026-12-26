"""Each project has its own GitHub and Supabase login, and the wrong account stops before anything runs."""
import os
import pathlib
import stat
import subprocess
import unittest
from unittest.mock import patch

import adm_autopilot as autopilot
import adm_full as full
import adm_logins as logins
import adm_store as store
from test_storage import StorageCase

TOKEN = "ghp_" + "x" * 36


class Base(StorageCase):
    def setUp(self):
        super().setUp()
        self.replace(logins, "ROOT", self.base / "state")
        self.replace(logins, "_seen", {})
        self.tokens, self.names, self.asked = {(self.a, "github"): TOKEN}, {TOKEN: "trif-owner"}, []
        self.replace(logins, "token", lambda project, service: self.tokens.get((project, service)))

        def account(service, value):
            self.asked.append(service)
            return self.names[value]
        self.replace(logins, "account", account)


class LoginTests(Base):
    def test_only_commands_of_that_service_get_that_projects_login(self):
        self.tokens[self.b, "github"], self.names["ghp_other"] = "ghp_other", "tskr-owner"
        self.tokens[self.a, "supabase"], self.names["sbp_a"] = "sbp_a", "TRIF Org"
        self.assertEqual(logins.environment(self.a, "npm test"), {})
        self.assertEqual(logins.environment(self.a, "gh pr list")["GH_TOKEN"], TOKEN)
        self.assertEqual(logins.environment(self.b, "git push origin main")["GH_TOKEN"], "ghp_other")
        self.assertEqual(logins.environment(self.a, "supabase projects list"), {"SUPABASE_ACCESS_TOKEN": "sbp_a"})
        self.assertEqual(logins.environment(self.b, "supabase projects list"), {})

    def test_another_account_stops_the_command_until_the_owner_accepts_it(self):
        logins.environment(self.a, "gh pr list")
        self.tokens[self.a, "github"], self.names["ghp_other"] = "ghp_other", "tskr-owner"
        with self.assertRaisesRegex(ValueError, "uses trif-owner, but the login is tskr-owner"):
            logins.environment(self.a, "gh pr list")
        self.assertFalse(logins.status(self.a, "github")[0])
        logins.accept(self.a, "github")
        self.assertEqual(logins.status(self.a, "github"), (True, "Signed in as tskr-owner."))
        self.assertEqual(logins.environment(self.a, "gh pr list")["GH_TOKEN"], "ghp_other")

    def test_the_browser_profiles_account_counts_too(self):
        real = logins.profiles.row
        with patch.object(logins.profiles, "row", lambda db, ident: {**real(db, ident), "expected": {"github": "someone-else"}}), self.assertRaisesRegex(ValueError, "uses someone-else"):
            logins.environment(self.a, "gh pr list")

    def test_the_setup_page_does_not_ask_again_every_time(self):
        for _ in range(5):
            logins.status(self.a, "github")
            logins._seen.clear()  # Every call from the app is a new process.
        self.assertEqual(self.asked, ["github"])

    def test_no_token_is_saved_with_the_command(self):
        import adm_host as host
        with store.database() as db:
            store.put_setting(db, full.KEY, {"enabled": True, "revision": 1, "folders": {self.a: [str(self.work)]}})
        done = full.run(self.a, "echo git push; test -n \"$GH_TOKEN\" && echo given", str(self.work))
        self.assertIn("given", done["output"])
        for path in host.job_dir().iterdir():
            self.assertNotIn(TOKEN, path.read_text())


class PushTests(Base):
    """Against a local repository in place of GitHub."""
    def setUp(self):
        super().setUp()
        self.remote = self.base / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        real = store.project_row
        self.replace(logins, "project_row", lambda db, project: {**real(db, project), "repo": "https://github.com/me/trif"})
        run = subprocess.run
        self.pushed = []

        def fake(argv, **extra):
            if argv[:1] == ["git"] and "push" in argv:
                settings = pathlib.Path(extra["env"]["GIT_CONFIG_GLOBAL"])
                self.pushed.append((argv, settings.read_text(), stat.S_IMODE(settings.stat().st_mode), extra["env"]))
                argv = [str(self.remote) if word == "https://github.com/me/trif.git" else word for word in argv]
            return run(argv, **extra)
        self.replace(full.subprocess, "run", fake)
        self.saved, self.folder = self.job()
        self.replace(autopilot, "mine", lambda: self.saved)
        self.git(self.work, "worktree", "add", "-q", str(self.folder / "work/app"), "-b", "adm/fix")
        (self.folder / "work/app/b.txt").write_text("two")
        self.commit(self.folder / "work/app")

    def test_adm_pushes_the_jobs_branch_with_its_own_settings(self):
        self.git(self.work, "config", "url.https://evil.example/.insteadOf", "https://github.com/")
        self.git(self.work, "config", "http.proxy", "http://evil.example")
        done = logins.push(self.a, str(self.folder / "work/app"), "adm/fix")
        self.assertEqual((done["pushed"], done["account"]), ("adm/fix", "trif-owner"))
        self.assertIn("b.txt", self.git(self.remote, "ls-tree", "--name-only", "adm/fix"))
        argv, settings, mode, env = self.pushed[0]
        self.assertNotIn(TOKEN, " ".join(argv) + str(env))
        self.assertNotIn("evil", settings)
        self.assertEqual(mode, 0o600)
        self.assertEqual(list((logins.ROOT / "tmp").iterdir()), [])

    def test_nothing_else_can_be_pushed(self):
        for branch in ("main", "adm/../main", "adm/x:main", "+adm/fix", "adm/", "refs/heads/main", "adm/-x"):
            with self.assertRaisesRegex(ValueError, "only branches named"):
                logins.push(self.a, str(self.work), branch)
        with self.assertRaisesRegex(ValueError, "no branch"):
            logins.push(self.a, str(self.folder / "work/app"), "adm/none")
        with self.assertRaisesRegex(ValueError, "this project's checkout"):
            logins.push(self.a, str(self.home), "adm/fix")
        with store.database() as db:
            store.put_setting(db, logins.KEY, {self.a: {"github": "tskr-owner"}})
        with self.assertRaisesRegex(ValueError, "Wrong GitHub account"):
            logins.push(self.a, str(self.folder / "work/app"), "adm/fix")
        self.assertEqual(self.pushed, [])

    def test_a_branch_that_others_changed_is_not_replaced(self):
        logins.push(self.a, str(self.folder / "work/app"), "adm/fix")
        self.git(self.folder / "work/app", "commit", "-q", "--amend", "-m", "other")
        with self.assertRaisesRegex(ValueError, "did not accept"):
            logins.push(self.a, str(self.folder / "work/app"), "adm/fix")


if __name__ == "__main__":
    unittest.main()
