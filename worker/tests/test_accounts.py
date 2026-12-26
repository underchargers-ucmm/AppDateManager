"""Several GitHub and Supabase accounts: signing in with a stand-in gh, one account per project, and never the wrong one."""
import base64
import os
import pathlib
import subprocess
import threading
import time
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import patch

import adm_accounts as accounts
import adm_environment as environments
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


class RefusedTests(unittest.TestCase):
    def test_a_refused_token_says_what_to_do(self):
        """A token from Supabase's dashboard only does what was ticked there, so 403 is not a wrong token."""
        for service, code, words in (("supabase", 403, "Organizations and Project settings"), ("supabase", 401, "Copy the whole token"), ("github", 403, "Try again later")):
            refuse = SimpleNamespace(open=lambda request, timeout: (_ for _ in ()).throw(urllib.error.HTTPError("", code, "", {}, None)))
            with self.subTest(service=service, code=code), patch.object(urllib.request, "build_opener", lambda *_: refuse), self.assertRaisesRegex(ValueError, words) as caught:
                logins.account(service, "sbp_fc_private")
            self.assertNotIn("private", str(caught.exception))


class AccountTests(StorageCase):
    def setUp(self):
        super().setUp()
        self.vault = {}
        self.replace(keychain, "get", lambda project, slot: self.vault[project, slot])
        self.replace(keychain, "change", lambda project, slot, value=None: self.vault.pop((project, slot), None) if value is None else self.vault.update({(project, slot): value}))
        for module in (accounts, logins):
            self.replace(module, "ROOT", self.base / "state")
        self.replace(logins, "_seen", {})
        self.names = {"gho_one": "client-one", "gho_new": "client-one", "gho_two": "client-two"}
        self.replace(logins, "account", lambda service, value: self.names[value])
        self.rights = {("gho_one", "one/app"): "write", ("gho_new", "one/app"): "write", ("gho_two", "two/app"): "read"}
        self.replace(accounts, "access", lambda service, token, name: self.rights.get((token, name), "none"))
        with store.database() as db:
            self.one, self.two = [store.save_project(db, {"name": name, "repo": f"https://github.com/{name}/app"})["id"] for name in ("one", "two")]

    def add(self, *values):
        for value in values:
            accounts.keep("github", value)
        return {account["name"]: account["id"] for account in accounts.status("github")["accounts"]}

    def used(self, project):
        return next(row["account"] for row in accounts.status("github")["projects"] if row["id"] == project)

    def test_each_project_works_with_its_own_account(self):
        ids = self.add("gho_one", "gho_two")
        self.assertEqual(accounts.overview("github"), {self.one: {ids["client-one"]: "write", ids["client-two"]: "none"}, self.two: {ids["client-one"]: "none", ids["client-two"]: "read"}})
        accounts.choose("github", self.one, ids["client-one"])
        accounts.choose("github", self.two, ids["client-two"])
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
        self.assertEqual(next(row["place"] for row in accounts.status("github")["projects"] if row["id"] == self.a), "two/app")
        accounts.choose("github", self.a, self.add("gho_two")["client-two"])
        env = {**os.environ, **logins.environment(self.a, "git push")}
        for address in ("git@github.com:two/app.git", "ssh://git@github.com/two/app.git"):
            with self.subTest(address):
                self.git(self.work, "remote", "set-url", "origin", address)
                said = subprocess.run(["git", "-C", str(self.work), "remote", "get-url", "--push", "origin"], env=env, capture_output=True, text=True).stdout
                self.assertEqual(said.strip(), "https://github.com/two/app.git")

    def test_an_account_without_access_changes_nothing(self):
        ids = self.add("gho_one", "gho_two")
        accounts.choose("github", self.one, ids["client-one"])
        with self.assertRaisesRegex(ValueError, "client-two cannot open one/app"):
            accounts.choose("github", self.one, ids["client-two"])
        with patch.object(accounts.profiles, "row", lambda db, project: {"expected": {"github": "boss"}}), self.assertRaisesRegex(ValueError, "browser profile"):
            accounts.choose("github", self.two, ids["client-two"])
        for wrong in ("nope", 1):
            with self.assertRaises(ValueError):
                accounts.choose("github", self.one, wrong)
        self.assertEqual((self.used(self.one), self.used(self.two)), (ids["client-one"], None))

    def test_changing_and_going_back_to_the_macs_login(self):
        manual = keys.mutate("add", {"label": "Mine", "provider": "GitHub", "kind": "access_token", "env_name": "GITHUB_TOKEN", "environment": "development",
                                     "value": "ghp_mine", "project": self.one})
        self.assertTrue(next(row["own_token"] for row in accounts.status("github")["projects"] if row["id"] == self.one))
        ids = self.add("gho_one")
        accounts.choose("github", self.one, ids["client-one"])
        self.assertEqual(self.used(self.one), ids["client-one"])
        self.assertIn(manual, [row["id"] for row in keys.listing()])  # Only no longer used here.
        accounts.choose("github", self.one, None)
        self.assertEqual((self.used(self.one), logins.environment(self.one, "gh pr list")), (None, {}))

    def test_signing_in_again_keeps_the_projects_and_removing_waits_for_them(self):
        ids = self.add("gho_one")
        accounts.choose("github", self.one, ids["client-one"])
        self.assertEqual(self.add("gho_new"), ids)
        self.assertEqual(logins.environment(self.one, "git push")["GH_TOKEN"], "gho_new")
        self.assertEqual(list(self.vault.values()), ["gho_new"])
        with self.assertRaisesRegex(ValueError, "First choose another login for one"):
            accounts.remove("github", ids["client-one"], True)
        accounts.choose("github", self.one, None)
        with self.assertRaises(ValueError):
            accounts.remove("github", ids["client-one"], False)
        self.assertEqual((accounts.remove("github", ids["client-one"], True)["accounts"], self.vault), ([], {}))

    def sign_in(self, mark="m"):
        program = self.base / "bin/gh"
        program.parent.mkdir(exist_ok=True)
        program.write_text(GH)
        program.chmod(0o755)
        real = host.environment
        self.replace(host, "environment", lambda extra=None: {**real(extra), "PATH": f"{program.parent}:/usr/bin:/bin", "GH_TOKEN": "x"})
        self.replace(accounts.sys, "platform", "linux")  # The stand-in has no Keychain to stay away from, and macOS does not nest sandboxes.
        accounts.note(mark, True, state="waiting")
        self.errors = []

        def run():
            try:
                accounts.sign_in(mark)
            except ValueError as error:
                self.errors.append(str(error))
        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(thread.join, 10)
        end = time.monotonic() + 10
        while accounts.status("github")["sign_in"]["code"] is None and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(accounts.status("github")["sign_in"]["code"], "AB12-CD34")
        return thread

    def answer(self, value):
        (self.home / "part").write_text(value)
        os.replace(self.home / "part", self.home / "answer")

    def test_signing_in_shows_the_code_and_leaves_no_file(self):
        thread = self.sign_in()
        self.answer("gho_one")
        thread.join(10)
        now = accounts.status("github")
        self.assertEqual((now["sign_in"]["state"], now["sign_in"]["account"], now["accounts"][0]["name"]), ("done", "client-one", "client-one"))
        self.assertEqual(list((accounts.ROOT / "tmp").iterdir()), [])
        self.assertNotIn("gho_one", str(now) + str(keys.listing()))

    def test_a_cancelled_or_refused_sign_in_adds_nothing(self):
        thread = self.sign_in()
        accounts.cancel()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        thread = self.sign_in("second")
        self.answer("")
        thread.join(10)
        self.assertEqual((self.errors, accounts.status("github")["accounts"]), (["GitHub did not finish the sign-in. Start again."], []))

    def test_gh_cannot_reach_the_macs_own_login(self):
        with patch.object(accounts.sys, "platform", "darwin"):
            argv, env = accounts.gh("/x", "auth", "login")
        self.assertEqual(argv[:2], ["/usr/bin/sandbox-exec", "-p"])
        self.assertIn('deny process-exec* (literal "/usr/bin/security")', argv[2])
        self.assertEqual((env["GH_CONFIG_DIR"], env["GIT_CONFIG_GLOBAL"]), ("/x", "/dev/null"))

    def test_supabase_accounts_with_a_pasted_token(self):
        first, second = "sbp_" + "a" * 40, "sbp_" + "b" * 40
        self.names.update({first: "Client One", second: "Client Two"})
        ref = "abcdefghijklmnopqrst"
        link = self.work / "supabase/.temp/project-ref"
        link.parent.mkdir(parents=True)
        link.write_text(ref + "\n")
        self.rights[first, ref] = "open"
        for wrong in ("", None, "ghp_x", first + "\nX: y", "sbp_short"):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "starts with sbp_"):
                accounts.add("supabase", wrong)
        with self.assertRaises(ValueError):
            accounts.add("github", first)
        accounts.add("supabase", first)
        ids = {item["name"]: item["id"] for item in accounts.add("supabase", f" {second} ")["accounts"]}
        self.assertEqual(accounts.status("github")["accounts"], [])
        self.assertEqual(accounts.overview("supabase")[self.a], {ids["Client One"]: "open", ids["Client Two"]: "none"})
        with self.assertRaisesRegex(ValueError, "Client Two cannot open " + ref):
            accounts.choose("supabase", self.a, ids["Client Two"])
        accounts.choose("supabase", self.a, ids["Client One"])
        self.assertEqual(logins.environment(self.a, "supabase db diff"), {"SUPABASE_ACCESS_TOKEN": first})

        # It opens everything the owner has at Supabase, so neither build scripts nor an exported file get it. A key of the project still does.
        keys.mutate("add", {"label": "K", "provider": "X", "kind": "api_key", "env_name": "SOME_KEY", "environment": "development", "value": "v", "project": self.a})
        with store.database() as db:
            project = store.project_row(db, self.a)
        runner = SimpleNamespace(id=1, add_secret=lambda value: None, credential_ids=set(), credential_files=[])
        self.assertEqual(worker.secrets_for(runner, project), {"SOME_KEY": "v"})
        with patch.object(environments, "ROOT", self.base / "state"):
            self.assertNotIn("sbp_", pathlib.Path(environments.export_local(self.a, "development")).read_text())

        # A new organization renames the account. The owner accepts it once, and the list follows.
        self.names[first], logins._seen = "Client One, New", {}
        with self.assertRaisesRegex(ValueError, "Wrong Supabase account"):
            logins.environment(self.a, "supabase db diff")
        logins.accept(self.a, "supabase")
        self.assertIn("Client One, New", [item["name"] for item in accounts.status("supabase")["accounts"]])

    def test_the_supabase_project_comes_from_the_environment_without_a_link(self):
        with store.database() as db:
            root = self.work / "supabase/.temp/project-ref"
            root.parent.mkdir(parents=True)
            root.write_text("rrcdefghijklmnopqrst")
            self.assertEqual(accounts.backend(db, {**store.project_row(db, self.a), "directory": "apps/mobile"}), "rrcdefghijklmnopqrst")  # At the top of a monorepo.
            project = {**store.project_row(db, self.one), "env": {"EXPO_PUBLIC_SUPABASE_URL": "https://abcdefghijklmnopqrst.supabase.co"}}
            self.assertEqual(accounts.backend(db, project), "abcdefghijklmnopqrst")
            project["env"]["OTHER"] = "https://bbcdefghijklmnopqrst.supabase.co/x"
            self.assertIsNone(accounts.backend(db, project))  # Two of them: ADM does not guess.

    def test_only_the_owner_in_the_app(self):
        for action in ("accounts_status", "accounts_sign_in", "accounts_choose", "accounts_remove", "accounts_add"):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "local desktop settings"):
                worker.call(action, {"_actor": {"source": "mcp"}, "project": self.one, "account": None})
        self.assertEqual(worker.call("accounts_status", {})["accounts"], [])


if __name__ == "__main__":
    unittest.main()
