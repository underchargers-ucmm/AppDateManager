"""Several GitHub accounts: signing in with a stand-in gh, one account per project, and never the wrong one."""
import base64
import os
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

import adm_github as github
import adm_host as host
import adm_keychain as keychain
import adm_keys as keys
import adm_logins as logins
import adm_store as store
import adm_worker as worker
from test_storage import StorageCase

GH = """#!/bin/sh
[ -z "$GH_TOKEN$GITHUB_TOKEN" ] || exit 9
if [ "$2" = token ]; then cat "$GH_CONFIG_DIR/token"; exit; fi
echo "! One-time code (AB12-CD34) copied to clipboard"
while [ ! -e "$HOME/answer" ]; do sleep 0.05; done
[ -s "$HOME/answer" ] || exit 1
cat "$HOME/answer" > "$GH_CONFIG_DIR/token"
"""


class GithubTests(StorageCase):
    def setUp(self):
        super().setUp()
        self.vault = {}
        self.replace(keychain, "get", lambda project, slot: self.vault[project, slot])
        self.replace(keychain, "change", lambda project, slot, value=None: self.vault.pop((project, slot), None) if value is None else self.vault.update({(project, slot): value}))
        for module in (github, logins):
            self.replace(module, "ROOT", self.base / "state")
        self.replace(logins, "_seen", {})
        self.names = {"gho_one": "client-one", "gho_new": "client-one", "gho_two": "client-two"}
        self.replace(logins, "account", lambda service, value: self.names[value])
        self.rights = {("gho_one", "one/app"): "write", ("gho_new", "one/app"): "write", ("gho_two", "two/app"): "read"}
        self.replace(github, "access", lambda token, name: self.rights.get((token, name), "none"))
        with store.database() as db:
            self.one, self.two = [store.save_project(db, {"name": name, "repo": f"https://github.com/{name}/app"})["id"] for name in ("one", "two")]

    def add(self, *values):
        for value in values:
            github.keep(value)
        return {account["name"]: account["id"] for account in github.status()["accounts"]}

    def used(self, project):
        return next(row["account"] for row in github.status()["projects"] if row["id"] == project)

    def test_each_project_works_with_its_own_account(self):
        ids = self.add("gho_one", "gho_two")
        self.assertEqual(github.overview(), {self.one: {ids["client-one"]: "write", ids["client-two"]: "none"}, self.two: {ids["client-one"]: "none", ids["client-two"]: "read"}})
        github.choose(self.one, ids["client-one"])
        github.choose(self.two, ids["client-two"])
        with store.database() as db:
            store.put_setting(db, "environment_profile:" + self.two, "production")  # In every environment.
        self.assertEqual([logins.environment(project, "gh pr list")["GH_TOKEN"] for project in (self.one, self.two)], ["gho_one", "gho_two"])

        class Runner:
            id, credential_ids, credential_files, hidden = 1, set(), [], []
            add_secret = hidden.append
        with store.database() as db:
            project = store.project_row(db, self.two)
        sent = worker.git_credentials(Runner(), project)["GIT_CONFIG_VALUE_0"]
        self.assertEqual(base64.b64decode(sent.rsplit(" ", 1)[1]).decode(), "x-access-token:gho_two")
        self.assertIn("gho_two", Runner.hidden)
        # The login now belongs to somebody else: builds stop too, not only commands.
        self.names["gho_two"], logins._seen = "stranger", {}
        with self.assertRaisesRegex(ValueError, "uses client-two, but the login is stranger"):
            worker.git_credentials(Runner(), project)

    def test_a_local_repository_with_an_ssh_origin_uses_the_chosen_account_too(self):
        self.git(self.work, "remote", "add", "origin", "git@github.com:two/app.git")
        self.assertEqual(next(row["repository"] for row in github.status()["projects"] if row["id"] == self.a), "two/app")
        github.choose(self.a, self.add("gho_two")["client-two"])
        env = {**os.environ, **logins.environment(self.a, "git push")}
        for address in ("git@github.com:two/app.git", "ssh://git@github.com/two/app.git"):
            with self.subTest(address):
                self.git(self.work, "remote", "set-url", "origin", address)
                said = subprocess.run(["git", "-C", str(self.work), "remote", "get-url", "--push", "origin"], env=env, capture_output=True, text=True).stdout
                self.assertEqual(said.strip(), "https://github.com/two/app.git")

    def test_an_account_without_access_changes_nothing(self):
        ids = self.add("gho_one", "gho_two")
        github.choose(self.one, ids["client-one"])
        with self.assertRaisesRegex(ValueError, "client-two cannot open one/app"):
            github.choose(self.one, ids["client-two"])
        with patch.object(github.profiles, "row", lambda db, project: {"expected": {"github": "boss"}}), self.assertRaisesRegex(ValueError, "browser profile"):
            github.choose(self.two, ids["client-two"])
        for wrong in ("nope", 1):
            with self.assertRaises(ValueError):
                github.choose(self.one, wrong)
        self.assertEqual((self.used(self.one), self.used(self.two)), (ids["client-one"], None))

    def test_changing_and_going_back_to_the_macs_login(self):
        manual = keys.mutate("add", {"label": "Mine", "provider": "GitHub", "kind": "access_token", "env_name": "GITHUB_TOKEN", "environment": "development",
                                     "value": "ghp_mine", "project": self.one})
        self.assertTrue(next(row["own_token"] for row in github.status()["projects"] if row["id"] == self.one))
        ids = self.add("gho_one")
        github.choose(self.one, ids["client-one"])
        self.assertEqual(self.used(self.one), ids["client-one"])
        self.assertIn(manual, [row["id"] for row in keys.listing()])  # Only no longer used here.
        github.choose(self.one, None)
        self.assertEqual((self.used(self.one), logins.environment(self.one, "gh pr list")), (None, {}))

    def test_signing_in_again_keeps_the_projects_and_removing_waits_for_them(self):
        ids = self.add("gho_one")
        github.choose(self.one, ids["client-one"])
        self.assertEqual(self.add("gho_new"), ids)
        self.assertEqual(logins.environment(self.one, "git push")["GH_TOKEN"], "gho_new")
        self.assertEqual(list(self.vault.values()), ["gho_new"])
        with self.assertRaisesRegex(ValueError, "First choose another login for one"):
            github.remove(ids["client-one"], True)
        github.choose(self.one, None)
        with self.assertRaises(ValueError):
            github.remove(ids["client-one"], False)
        self.assertEqual((github.remove(ids["client-one"], True)["accounts"], self.vault), ([], {}))

    def sign_in(self, mark="m"):
        program = self.base / "bin/gh"
        program.parent.mkdir(exist_ok=True)
        program.write_text(GH)
        program.chmod(0o755)
        real = host.environment
        self.replace(host, "environment", lambda extra=None: {**real(extra), "PATH": f"{program.parent}:/usr/bin:/bin", "GH_TOKEN": "x"})
        self.replace(github.sys, "platform", "linux")  # The stand-in has no Keychain to stay away from, and macOS does not nest sandboxes.
        github.note(mark, True, state="waiting")
        self.errors = []

        def run():
            try:
                github.sign_in(mark)
            except ValueError as error:
                self.errors.append(str(error))
        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(thread.join, 10)
        end = time.monotonic() + 10
        while github.status()["sign_in"]["code"] is None and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(github.status()["sign_in"]["code"], "AB12-CD34")
        return thread

    def answer(self, value):
        (self.home / "part").write_text(value)
        os.replace(self.home / "part", self.home / "answer")

    def test_signing_in_shows_the_code_and_leaves_no_file(self):
        thread = self.sign_in()
        self.answer("gho_one")
        thread.join(10)
        now = github.status()
        self.assertEqual((now["sign_in"]["state"], now["sign_in"]["account"], now["accounts"][0]["name"]), ("done", "client-one", "client-one"))
        self.assertEqual(list((github.ROOT / "tmp").iterdir()), [])
        self.assertNotIn("gho_one", str(now) + str(keys.listing()))

    def test_a_cancelled_or_refused_sign_in_adds_nothing(self):
        thread = self.sign_in()
        github.cancel()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        thread = self.sign_in("second")
        self.answer("")
        thread.join(10)
        self.assertEqual((self.errors, github.status()["accounts"]), (["GitHub did not finish the sign-in. Start again."], []))

    def test_gh_cannot_reach_the_macs_own_login(self):
        with patch.object(github.sys, "platform", "darwin"):
            argv, env = github.gh("/x", "auth", "login")
        self.assertEqual(argv[:2], ["/usr/bin/sandbox-exec", "-p"])
        self.assertIn('deny process-exec* (literal "/usr/bin/security")', argv[2])
        self.assertEqual((env["GH_CONFIG_DIR"], env["GIT_CONFIG_GLOBAL"]), ("/x", "/dev/null"))

    def test_only_the_owner_in_the_app(self):
        for action in ("github_status", "github_sign_in", "github_choose", "github_remove"):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "local desktop settings"):
                worker.call(action, {"_actor": {"source": "mcp"}, "project": self.one, "account": None})
        self.assertEqual(worker.call("github_status", {})["accounts"], [])


if __name__ == "__main__":
    unittest.main()
