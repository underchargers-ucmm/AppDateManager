"""Always allow: on once, for every Claude chat of a project, until the owner turns it off. The list of what still needs him never shrinks."""
import contextlib
import json
import pathlib
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import adm_always as always
import adm_autopilot as tasks
import adm_chats as chats
import adm_devices as devices
import adm_full as full
import adm_host as host
import adm_permissions as permissions
import adm_policy as policy
import adm_setup as setup
import adm_store as store
import adm_web as web
import mcp_server as mcp
from test_native_tunnel import native
from test_tasks import TaskCase

REAL_CALLER = full.caller  # TaskCase replaces it.


class AlwaysCase(TaskCase):
    def setUp(self):
        super().setUp()
        self.replace(chats, "WAIT", 0)
        with store.database() as db:
            store.put_setting(db, permissions.key("work"), {"revision": 1, "projects": {self.a: [], self.b: []}})
            for project in (self.a, self.b):
                store.put_setting(db, "development_access:" + project, {"profile": "full_development", "revision": 1})
        self.repo = self.work / "copy"
        self.server = self.base / "server"
        self.git(self.base, "init", "-q", "-b", "main", str(self.server))
        for name, value in (("user.name", "T"), ("user.email", "t@example.invalid")):
            self.git(self.server, "config", name, value)
        self.commit(self.server, "a.txt", "one\ntwo\nthree\n")
        self.git(self.base, "clone", "-q", str(self.server), str(self.repo))
        for name, value in (("user.name", "T"), ("user.email", "t@example.invalid")):
            self.git(self.repo, "config", name, value)
        self.replace(always, "belongs", lambda place, project, real=always.belongs: self.repo if project == self.a and host.within(pathlib.Path(place), self.repo) else None)

    def git(self, place, *words):
        return subprocess.run(["git", "-C", str(place), *words], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, place, name, text):
        (place / name).write_text(text)
        self.git(place, "add", "."), self.git(place, "commit", "-qm", name)

    @contextlib.contextmanager
    def call(self, tool, chat=None, client="claude-ai", **arguments):
        """The whole way of one call: who it is, the switch, and the exact values that an approval binds."""
        with patch.object(mcp.autopilot, "MINE", {}), patch.object(mcp, "PROFILE", "work"):
            who, task, free = mcp.begin(tool, arguments, chat or self.chat, client)
            tokens = [(tasks.CHAT, tasks.CHAT.set(task)), (chats.NOW, chats.NOW.set(who)), (always.NOW, always.NOW.set(free)),
                      (mcp.CALL, mcp.CALL.set({"tool": tool, "arguments": arguments, "client": client, "passed": {}}))]
            try:
                yield
            finally:
                for variable, token in tokens:
                    variable.reset(token)

    def use(self, tool, chat=None, client="claude-ai", **arguments):
        with self.call(tool, chat, client, project=self.a, **arguments):
            done = getattr(mcp, tool)(self.a, **arguments)
            for ticket in filter(None, mcp.CALL.get()["passed"].values()):
                policy.finish(ticket, True)
            return done

    def turn(self, value=True, projects="a"):
        return always.configure([self.a] if projects == "a" else projects, value, True)


class SwitchTests(AlwaysCase):
    def test_one_click_for_all_projects_and_only_with_his_yes(self):
        for confirmed in (False, None, 1):
            with self.assertRaises(ValueError):
                always.configure(None, True, confirmed)
        self.assertTrue(all(row["on"] for row in always.configure(None, True, True)["projects"]))
        always.configure([self.b], False, True)
        self.assertEqual(always.projects(), {self.a})

    def test_no_tool_can_change_the_switch(self):
        source = pathlib.Path(mcp.__file__).read_text()
        for name in ("always.configure", "always_set", "always.KEY"):
            self.assertNotIn(name, source)

    def test_without_it_a_command_asks_and_with_it_every_chat_works(self):
        with self.assertRaises(policy.ApprovalRequired):
            self.use("host_run", command="git status", mode="background")
        self.turn()
        for chat in (self.chat, chats.new()):
            self.assertEqual(self.use("host_run", chat, command="echo ok", cwd=str(self.home))["exit_code"], 0)
        with self.assertRaises((policy.ApprovalRequired, ValueError)), self.call("host_run", project=self.b, command="ls"):
            mcp.host_run(self.b, "ls")

    def test_tunnel_and_other_programs_never_get_it(self):
        self.turn()
        for who in ("tunnel", "unknown"):
            self.who = who
            with self.assertRaisesRegex(ValueError, "holds only for the Claude app"):
                self.use("host_run", client="openai-mcp", command="echo x")
            with store.database() as db, self.call("run_tests", project=self.a):
                self.assertNotIn("always", mcp.caller())
                self.assertIsNone(always.NOW.get())

    def test_the_tunnel_may_run_beside_it(self):
        self.turn()
        with patch.object(full, "tunnel", lambda: True):
            self.assertEqual(self.use("host_run", command="echo ok", cwd=str(self.home))["exit_code"], 0)
            self.assertFalse(full.enabled())

    def test_restarts_updates_rollbacks_and_ended_approvals_do_not_turn_it_off(self):
        self.turn()
        works = lambda: self.assertEqual(self.use("host_run", command="echo ok", cwd=str(self.home))["exit_code"], 0)
        with patch.object(host, "boot", lambda: "another"), patch.object(mcp, "START_VERSION", mcp.bundle_version()):
            works()
        with store.database() as db:  # What an update or a rollback writes, and what ends by itself.
            store.put_setting(db, policy.REQUESTS, {})
            store.put_setting(db, policy.RULES, [])
            policy.restrict_for_downgrade(db)
            store.put_setting(db, host.KEY, {"enabled": True, "revision": 9})
        self.assertEqual(always.projects(), {self.a})
        works()
        now = time.time()
        with patch.object(policy.time, "time", lambda: now + 400 * 86400):
            works()
        with store.database() as db:  # The connection's own profile loses the project.
            store.put_setting(db, permissions.key("work"), {"revision": 5, "projects": {}})
        works()

    def test_one_unclear_look_at_the_connection_does_not_last(self):
        answers = iter(["unknown", "claude"])
        with patch.object(full, "_identity", {}), patch.object(full.adm_caller, "identify", lambda: next(answers)):
            # The third call does not look again: a proven answer is kept.
            self.assertEqual([REAL_CALLER() for _ in range(3)], ["unknown", "claude", "claude"])

    def test_the_full_terminals_switch_and_the_tunnel_change_nothing(self):
        self.turn()
        with self.call("host_job_start", project=self.a, command="sleep 60"):
            job = full.start(self.a, "sleep 60", str(self.home))
        full.configure(True, {}, full.status()["revision"], True)
        full.configure(False, {}, full.status()["revision"], True)
        self.assertIn(host.job(job["id"])["state"], host.LIVE)
        self.turn(False)
        self.assertNotIn(host.job(job["id"])["state"], host.LIVE)
        with self.assertRaises(policy.ApprovalRequired):
            self.use("host_run", command="echo x")

    def test_every_change_of_the_switch_and_every_command_is_in_the_log(self):
        self.turn()
        self.use("host_run", command="echo logged", cwd=str(self.home))
        log = [json.loads(line) for line in (store.ROOT / "host-audit.jsonl").read_text().splitlines()]
        self.assertTrue(any(row["operation"] == "always_allow" and row["on"] for row in log))
        self.assertTrue(any(row.get("command") == "echo logged" for row in log))

    def test_a_deny_rule_still_wins_and_an_older_ask_rule_does_not(self):
        self.turn()
        for mode, works in (("ask", True), ("deny", False)):
            with patch.object(policy, "match", return_value={"mode": mode}):
                if works:
                    self.use("host_run", command="echo ok", cwd=str(self.home))
                else:
                    with self.assertRaisesRegex(ValueError, "denied"):
                        self.use("host_run", command="echo ok")


class NormalWorkTests(AlwaysCase):
    def test_normal_development_never_asks(self):
        self.turn()
        for command in ("git pull origin main", "git fetch", "git merge x", "git checkout -b adm/x", "git commit -am x", "npm install", "pod install", "./gradlew assembleDebug", "xcodebuild -scheme App",
                        "npm test", "emulator -avd Shared-D -no-snapshot-load", "xcrun simctl boot ABC", "adb -s emulator-5584 logcat -d", "git push origin adm/fix", "git push -u origin HEAD:adm/fix",
                        "supabase start", "psql -h localhost -c 'select 1'", "psql postgres://u:p@127.0.0.1/db", "docker compose up -d"):
            with self.subTest(command), self.call("host_run", project=self.a, command=command):
                self.assertIsNone(full.review(self.a, command))
                mcp.permit("host_terminal", self.a, full=True)
        for tool in ("run_tests", "start_build", "control_device", "control_browser", "run_device_lab", "provision_emulators", "prepare_project_workspace", "write_project_file",
                     "view_device_live_frames", "install_android_sdk", "install_project_node"):
            with self.subTest(tool), self.call(tool, project=self.a):
                mcp.permit(tool, self.a, unisolated=tool == "start_build")
                self.assertTrue(mcp.routine_approval(self.a, False))

    def test_a_job_in_the_queue_is_checked_against_the_switch(self):
        with store.database() as db:  # Otherwise the ordinary grants would allow this one too.
            store.put_setting(db, permissions.key("work"), {"revision": 2, "projects": {}})
        self.turn()
        with store.database() as db, self.call("run_tests", project=self.a):
            saved = permissions.authorize_job(db, self.a, mcp.caller(), "run_tests")
            permissions.check_job(db, self.a, saved)
        self.turn(False)
        with store.database() as db, self.assertRaises(ValueError):
            permissions.check_job(db, self.a, saved)

    def test_files_of_the_project_and_deleting_inside_it(self):
        self.turn()
        self.use("host_write", path=str(self.repo / "new.txt"), data="x")
        self.git(self.repo, "add", "."), self.git(self.repo, "commit", "-qm", "x"), self.git(self.repo, "push", "-q", "origin", "main:kept")
        self.use("host_file_operation", operation="delete", path=str(self.repo / "new.txt"), permanent=True)
        self.assertFalse((self.repo / "new.txt").exists())
        (self.home / "other.txt").write_text("x")
        for path in (self.home / "other.txt", self.repo):
            with self.subTest(path), self.assertRaisesRegex(ValueError, "ask_owner|unsaved"):
                self.use("host_file_operation", operation="delete", path=str(path), permanent=True)
        self.assertTrue((self.home / "other.txt").exists())

    def test_devices_and_browser_need_no_hand_over(self):
        with store.database() as db:
            store.put_setting(db, devices.KEY + self.b, {"devices": ["avd:Other"], "agents": False})
        self.turn()
        devices.allowed(self.a, "avd:Mine", "always", None)
        with self.assertRaisesRegex(ValueError, "belongs to"):
            devices.allowed(self.a, "avd:Other", "always", None)
        with self.assertRaises(ValueError):
            devices.allowed(self.a, "avd:Mine", True, None)
        with store.database() as db:
            store.put_setting(db, devices.KEY + self.a, {"devices": ["avd:Mine"], "agents": True})
        devices.set_agents(self.a, False, owner=True)
        with self.assertRaisesRegex(ValueError, "owner has control"):
            devices.allowed(self.a, "avd:Mine", "always", None)
        self.assertEqual(web.given(self.a, "always")["changes"], "ask")
        setup.save(self.a, backend="test")
        self.assertEqual((web.given(self.a, "always")["sites"], web.given(self.a, "always")["changes"]), ([web.ANY], "consoles"))
        self.assertEqual(web.given(self.a, True)["sites"], [])
        web.set_agents(self.a, [], owner=True)
        self.assertEqual(web.given(self.a, "always")["sites"], [])
        for url, live in (("https://supabase.com/dashboard", True), ("https://github.com/x", True), ("https://abcdefghijklmnopqrst.supabase.co/rest/v1/x", False), ("https://gotrif.com/x", False)):
            self.assertEqual(web.console(url), live, url)


class OwnerTests(AlwaysCase):
    GUARDED = ("git push origin main", "git push origin HEAD:main", "git push origin adm/x:refs/heads/main", "git push --all origin", "git push --force origin adm/x", "sudo ls", "vercel deploy --prod", "eas submit",
               "eas update", "fastlane release", "supabase db push", "supabase functions deploy x", "psql -h db.example.com -c 'drop table x'", "psql postgres://u:p@db.example.com/x", "npx prisma migrate deploy",
               "gh pr merge 1", "npm publish", "stripe charges create")

    def test_the_owners_list_always_asks_and_never_by_single_calls(self):
        self.turn()
        for command in self.GUARDED:
            with self.subTest(command), self.assertRaisesRegex(ValueError, "call ask_owner once"):
                self.use("host_run", command=command)
        for command in ("git push", "git push origin", "git push origin HEAD", "git push origin $B"):
            with self.subTest(command), self.assertRaisesRegex(ValueError, "Name the remote"):
                self.use("host_run", command=command)
        with store.database() as db:
            self.assertEqual(store.setting(db, policy.REQUESTS, {}), {})
        for tool in ("publish_ota", "rollout_release", "distribute_artifact"):
            self.assertNotIn(tool, always.operations())

    def test_one_request_with_the_reason_covers_all_of_it_once(self):
        self.turn()
        old = self.home / "old.txt"
        old.write_text("x")
        self.replace(always.adm_full if hasattr(always, "adm_full") else full, "run", lambda project, command, cwd, timeout: ran.append(command) or {"exit_code": 0, "output": "ok"})
        ran, ask = [], {"reason": "Release 47 is tested, and main needs it.", "commands": ["git push origin main", "supabase db push"], "deletes": [str(old)]}
        with self.assertRaises(policy.ApprovalRequired):
            self.use("ask_owner", **ask)
        with store.database() as db:
            [row] = store.setting(db, policy.REQUESTS, {}).values()
        self.assertEqual(row["reason"], ask["reason"])
        for text in ("1. ", "Pushes to main", "2. ", "online database", "3. Deletes"):
            self.assertIn(text, row["consequence"])
        self.assertEqual((ran, old.exists(), policy.choices(row, "local_owner")), ([], True, ["once", "reject"]))
        policy.decide(row["id"], row["review_digest"], "once", "local_owner")
        self.assertTrue(self.use("ask_owner", **ask)["done"])
        self.assertEqual((ran, old.exists()), (ask["commands"], False))
        with self.assertRaises(ValueError):  # Used up: nothing standing comes from it.
            self.use("ask_owner", **{**ask, "deletes": []})
        self.assertEqual(len(ran), 2)

    def test_it_asks_only_for_what_needs_him(self):
        self.turn()
        for bad in ({"commands": ["npm test"]}, {"commands": []}, {"commands": ["git push origin main"], "reason": "x"}):
            with self.subTest(bad), self.assertRaises(ValueError) as raised:
                self.use("ask_owner", **{"reason": "It has a good reason.", **bad})
            self.assertNotIsInstance(raised.exception, policy.ApprovalRequired)

    def test_typed_tabs_are_not_a_way_around_it(self):
        self.turn()
        with self.assertRaisesRegex(ValueError, "Trusted Agent Mode"):
            self.use("host_shell", operation="open")
        self.assertEqual(self.use("native_terminal", operation="list"), [])  # Looking needs nothing more.

    def test_trusted_mode_opens_tabs_and_leaves_only_payments(self):
        self.turn()
        policy.allow_all(True, True)
        for operation, text in (("open", None), ("input", "y"), ("command", "git push origin main")):
            with self.subTest(operation), self.call("native_terminal", project=self.a, operation=operation, text=text):
                mcp.host_grant("host_terminal", self.a, command=text if operation == "command" else None)
        with self.call("native_terminal", project=self.a, operation="command", text="stripe charges create"), self.assertRaisesRegex(ValueError, "payments"):
            mcp.host_grant("host_terminal", self.a, command="stripe charges create")
        self.assertIsNone(full.review(self.a, "git push origin main"))


class SyncTests(AlwaysCase):
    def sync(self, source="origin", branch="main"):
        with self.call("sync_checkout", project=self.a):
            return always.sync(self.a, str(self.repo), source, branch)

    def setUp(self):
        super().setUp()
        self.turn()

    def test_it_brings_the_branch_and_keeps_uncommitted_work(self):
        self.commit(self.server, "b.txt", "new\n")
        (self.repo / "a.txt").write_text("mine\n")
        (self.repo / "draft.txt").write_text("draft\n")
        done = self.sync()
        self.assertTrue(done["synced"], done)
        self.assertEqual([(self.repo / name).read_text() for name in ("a.txt", "b.txt", "draft.txt")], ["mine\n", "new\n", "draft\n"])
        self.assertEqual(self.sync()["why"], "Already up to date.")

    def test_from_a_bundle(self):
        self.commit(self.server, "b.txt", "new\n")
        bundle = self.base / "x.bundle"
        self.git(self.server, "bundle", "create", "-q", str(bundle), "main")
        self.assertTrue(self.sync(str(bundle))["synced"])

    def stays(self, source="origin"):
        before = self.git(self.repo, "rev-parse", "HEAD"), self.git(self.repo, "status", "--porcelain"), (self.repo / "a.txt").read_text()
        done = self.sync(source)
        self.assertEqual((self.git(self.repo, "rev-parse", "HEAD"), self.git(self.repo, "status", "--porcelain"), (self.repo / "a.txt").read_text()), before)
        self.assertFalse((self.repo / ".git/MERGE_HEAD").exists())
        self.assertFalse(done["synced"])
        self.assertIn("continue with other work", done["next"])
        return done

    def test_a_conflict_with_his_uncommitted_work_changes_nothing(self):
        self.commit(self.server, "a.txt", "theirs\n")
        (self.repo / "a.txt").write_text("mine\n")
        self.assertEqual(self.stays()["files"], ["a.txt"])

    def test_a_new_file_of_his_is_not_overwritten(self):
        self.commit(self.server, "draft.txt", "theirs\n")
        (self.repo / "draft.txt").write_text("mine\n")
        self.assertEqual(self.stays()["files"], ["draft.txt"])
        self.assertEqual((self.repo / "draft.txt").read_text(), "mine\n")

    def test_a_conflict_between_commits_changes_nothing(self):
        self.commit(self.server, "a.txt", "theirs\n")
        self.commit(self.repo, "a.txt", "ours\n")
        (self.repo / "other.txt").write_text("draft\n")
        self.assertEqual(self.stays()["files"], ["a.txt"])

    def test_an_unreachable_source_and_wrong_places(self):
        self.assertIn("could not fetch", self.stays("nowhere")["why"])
        with self.call("sync_checkout", project=self.a):
            for folder, source, branch in ((str(self.home), "origin", "main"), (str(self.repo), "--upload-pack=x", "main"), (str(self.repo), "origin", "--force"), (str(self.repo), "https://evil.example/x", "main")):
                with self.subTest(source), self.assertRaises(ValueError):
                    always.sync(self.a, folder, source, branch)


class BelongsTests(TaskCase):
    def test_only_checkouts_of_the_projects_own_repository(self):
        make = lambda name, remote=None: subprocess.run(f"git init -q '{self.home}/{name}' && cd '{self.home}/{name}' && " + (f"git remote add origin {remote}" if remote else "true"), shell=True, check=True)
        make("mine", "git@github.com:Team/App.git"), make("other", "https://github.com/team/other.git"), make("local")
        with store.database() as db:
            row = dict(store.project_row(db, self.a))
        for repo, expected in (("https://github.com/team/app", "mine"), (str(self.home / "local"), "local")):
            with patch.object(always, "project_row", lambda db, project: {**row, "repo": repo}):
                self.assertEqual([name for name in ("mine", "other", "local", ".") if always.belongs(self.home / name, self.a)], [expected])


@unittest.skipIf(sys.platform == "darwin", "On the Mac the check runs this itself, with macOS's own protection")
class ConnectionTests(TaskCase):
    def test_the_mac_check_over_real_connections(self):
        self.replace(native, "results", [])
        self.replace(native, "HOME", self.home)
        native.always_allow(self.base)
        self.assertEqual([row for row in native.results if not row["passed"]], [])
        self.assertEqual(len(native.results), 9)


if __name__ == "__main__":
    unittest.main()
