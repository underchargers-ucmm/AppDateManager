"""Many Claude chats at the same time: each sees who has what, and none can change what another works on."""
import asyncio
import json
import pathlib
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

import adm_autopilot as tasks
import adm_chats as chats
import adm_devices as devices
import adm_full as full
import adm_host as host
import adm_sandbox as sandbox
import adm_store as store
import mcp_server as mcp
from test_tasks import TaskCase


class ChatCase(TaskCase):
    def setUp(self):
        super().setUp()
        self.replace(chats, "WAIT", 0)
        self.replace(chats, "_devices", {"at": time.monotonic() + 9999, "rows": [{"id": "avd:Shared-D", "serial": "emulator-5584"}, {"id": "avd:Shared-E", "serial": "emulator-5586"}]})
        self.one, self.two = self.chat, chats.new()
        self.repo = self.work / "app"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def use(self, chat, tool, on=False, project=None, **arguments):
        with self.call(tool, chat, project=project or self.a, **arguments):
            chats.guard(project or self.a, tool, arguments, on)
            return chats.NOW.get()

    def holds(self, holder):
        return sorted(key for key, row in chats.held().items() if row["by"] == holder)


class WhoTests(ChatCase):
    def test_a_chat_gets_its_code_once_and_a_wrong_one_is_not_taken(self):
        for given in (None, "", "9-abcdef", "hello", 5):
            with self.assertRaisesRegex(ValueError, r"This chat's code is \d+-[0-9a-f]{6}"):
                mcp.begin("host_run", {"project": self.a}, given, "claude-ai")
        self.assertEqual(mcp.begin("host_list", {"project": self.a}, None, "claude-ai")[0]["id"], None)  # Looking works at once.
        who, _, _ = mcp.begin("host_run", {"project": self.a}, self.one + " Testing the login", "claude-ai")
        self.assertEqual(who["id"], "chat:" + self.one)
        self.assertEqual(chats.title(who["id"]), f"Chat {self.one.split('-')[0]} (Testing the login)")

    def test_what_the_owner_allows_holds_for_every_claude_chat_and_not_for_others(self):
        mcp.begin("host_list", {}, None, "claude-ai")
        self.assertEqual(mcp.policy.SESSION, "claude-app")
        self.replace(mcp.policy, "SESSION", mcp.SESSION)
        self.who = "tunnel"
        self.assertEqual(mcp.begin("host_run", {}, self.one, "openai-mcp")[0]["id"], "other:chatgpt/" + mcp.SESSION)
        self.assertEqual(mcp.policy.SESSION, mcp.SESSION)

    def test_every_tool_asks_for_the_code_and_the_code_is_no_part_of_an_approval(self):
        found = asyncio.run(mcp.mcp.list_tools())
        self.assertTrue(all("chat" in tool.inputSchema["properties"] for tool in found))
        self.assertFalse(any("chat" in tool.parameters["properties"] for tool in mcp.mcp._tool_manager.list_tools()))

    def test_a_slow_tool_does_not_hold_up_another_chat(self):
        server = mcp.AdmServer("Test")
        gate = threading.Event()

        @server.tool()
        def slow() -> bool:
            return gate.wait(20)

        @server.tool()
        def quick() -> bool:
            gate.set()
            return True

        async def both():
            waiting = asyncio.create_task(server._tool_manager.call_tool("slow", {}))
            await asyncio.sleep(.1)
            await server._tool_manager.call_tool("quick", {})
            return await waiting
        began = time.monotonic()
        self.assertTrue(asyncio.run(both()))
        self.assertLess(time.monotonic() - began, 5)


class TurnTests(ChatCase):
    def test_a_device_has_one_user_under_all_its_names(self):
        self.use(self.one, "host_run", command="adb -s emulator-5584 shell input tap 1 1", cwd=str(self.home))
        for tool, arguments in (("control_device", {"device": "avd:Shared-D", "operation": "click"}), ("host_run", {"command": "emulator -avd Shared-D -no-snapshot-load"}),
                                ("host_run", {"command": "./gradlew test", "env": {"ANDROID_SERIAL": "emulator-5584"}})):
            with self.subTest(tool=tool), self.assertRaisesRegex(chats.Busy, r"Shared-D is in use by Chat \d+"):
                self.use(self.two, tool, **arguments)
        self.use(self.two, "control_device", device="avd:Shared-D", operation="screenshot")  # Looking changes nothing.
        self.use(self.two, "control_device", device="avd:Shared-E", operation="click")
        self.assertEqual(self.holds("chat:" + self.two), ["device:avd:Shared-E"])

    def test_a_number_in_a_folders_name_is_not_a_device(self):
        number = "3B7B8706-FB0E-4892-813B-567904C84130"
        for command, devices_ in ((f"cat '/Users/a/{number}/app/x.txt'", []), (f"cd ~/work/copy-{number} && ls", []), (f"xcrun simctl launch {number.lower()} app", [number]),
                                  (f"xcodebuild -destination 'platform=iOS Simulator,id={number}'", [number]), (f"rm -rf ~/Library/Developer/CoreSimulator/Devices/{number}/data/tmp", [number])):
            with self.subTest(command):
                self.assertEqual(chats.named(command), [("device", name) for name in devices_])

    def test_it_says_which_device_is_free(self):
        with store.database() as db:
            store.put_setting(db, devices.KEY + self.a, {"devices": ["avd:Shared-D", "avd:Shared-E"], "agents": True})
        self.use(self.one, "control_device", device="avd:Shared-D", operation="click")
        with self.assertRaisesRegex(chats.Busy, "Free now: avd:Shared-E"):
            self.use(self.two, "control_device", device="avd:Shared-D", operation="click")

    def test_a_command_that_names_no_device_is_stopped_only_when_someone_has_one(self):
        loose = ("adb shell input tap 1 1", "./gradlew installDebug", "npx react-native run-android", "maestro test flow.yaml", "xcrun simctl install booted App.app")
        for command in loose:
            self.use(self.two, "host_run", command=command)
        self.use(self.one, "control_device", device="avd:Shared-D", operation="click")
        for command in loose:
            with self.subTest(command=command), self.assertRaisesRegex(chats.Busy, "Name the device"):
                self.use(self.two, "host_run", command=command)
        self.use(self.two, "host_run", command="adb devices")
        self.use(self.one, "host_run", command="adb shell input tap 1 1")
        for command in ("adb kill-server", "pkill -f gradle", "./gradlew --stop"):
            with self.subTest(command=command), self.assertRaisesRegex(chats.Busy, "other chats"):
                self.use(self.two, "host_run", command=command)

    def test_a_browser_profile_and_a_tab_have_one_user(self):
        self.use(self.one, "control_browser", operation="click", fields={})
        self.use(self.two, "control_browser", operation="screenshot")
        with self.assertRaisesRegex(chats.Busy, "browser profile"):
            self.use(self.two, "control_browser", operation="navigate")
        self.use(self.one, "host_shell", operation="command", session="t1", text="ls")
        self.use(self.two, "host_shell", operation="read", session="t1")
        with self.assertRaisesRegex(chats.Busy, "terminal tab"):
            self.use(self.two, "host_shell", operation="input", session="t1", text="y")

    def test_a_folder_has_one_user_and_reading_is_free(self):
        self.use(self.one, "host_write", path=str(self.repo / "src/a.txt"))
        self.assertEqual(self.holds("chat:" + self.one), ["folder:" + str(self.repo)])
        for tool, arguments in (("host_write", {"path": str(self.repo / "b.txt")}), ("host_run", {"command": "npm test", "cwd": str(self.repo)}),
                                ("host_run", {"command": f"cd '{self.repo}' && rm a", "cwd": str(self.home)}), ("host_file_operation", {"operation": "delete", "path": str(self.work)})):
            with self.subTest(tool=tool, **arguments), self.assertRaisesRegex(chats.Busy, "is in use by Chat"):
                self.use(self.two, tool, **arguments)
        self.use(self.two, "host_run", command="git status", cwd=str(self.repo))
        self.use(self.two, "host_file_operation", operation="copy", path=str(self.repo / "src"), destination=str(self.work / "copy"))
        with self.assertRaisesRegex(chats.Busy, "worktree add"):
            self.use(self.two, "host_run", command="npm test", cwd=str(self.repo))

    def test_a_call_that_only_waits_for_the_owner_takes_nothing(self):
        self.use(self.one, "control_device", device="avd:Shared-D", operation="click")
        for device in ("avd:Shared-D", "avd:Shared-E"):
            with self.call("control_device", self.one, project=self.a, device=device, operation="click"):
                chats.guard(self.a, "control_device", {"device": device, "operation": "click"})
                chats.not_run()
        self.assertEqual(self.holds("chat:" + self.one), ["device:avd:Shared-D"])

    def test_the_home_folder_belongs_to_nobody(self):
        for chat in (self.one, self.two):
            self.use(chat, "host_run", command="npm ls -g", cwd=str(host.HOME))
        self.assertEqual(chats.held(), {})

    def test_in_the_full_terminal_the_second_chat_reads_there_and_macos_keeps_it_from_writing(self):
        self.use(self.one, "host_run", on=True, command="npm test", cwd=str(self.repo))
        who = self.use(self.two, "host_run", on=True, command="npm test", cwd=str(self.repo))
        self.assertEqual(chats.closed(who["id"]), [self.repo])
        self.assertEqual(chats.closed("chat:" + self.one), [])
        profile = sandbox.full_profile(self.home / "state", self.home, held=[self.repo])
        self.assertIn(f'(deny file-write* (require-all (subpath "{self.repo}") (require-not (subpath "{self.repo}/.git"))))', profile)
        self.assertIn(f'(literal "{self.repo}/.git/index.lock")', profile)
        self.assertEqual(sandbox.full_profile(self.home / "state", self.home).rstrip(), profile.split("(deny file-write* (require-all (subpath")[0].rstrip())

    def test_a_worktrees_own_git_files_are_closed_too(self):
        (self.work / "tree").mkdir()
        (self.work / "tree/.git").write_text(f"gitdir: {self.repo}/.git/worktrees/tree\n")
        self.assertIn(f'(subpath "{self.repo}/.git/worktrees/tree")', sandbox.held_rule(self.work / "tree"))

    def test_the_second_chat_waits_until_it_is_free(self):
        self.replace(chats, "WAIT", 10)
        self.use(self.one, "control_device", device="avd:Shared-D", operation="click")
        threading.Timer(.8, chats.release, ["chat:" + self.one]).start()
        self.use(self.two, "control_device", device="avd:Shared-D", operation="click")
        self.assertEqual(self.holds("chat:" + self.two), ["device:avd:Shared-D"])

    def test_two_at_the_same_moment_never_both_get_it(self):
        for number in range(8):
            results, start = [], threading.Barrier(2)

            def take(chat):
                start.wait()
                results.append(chats.claim("chat:" + chat, self.a, [("device", f"d{number}"), ("device", f"e{number}")], []))
            threads = [threading.Thread(target=take, args=(chat,)) for chat in (self.one, self.two)]
            [thread.start() for thread in threads], [thread.join() for thread in threads]
            self.assertEqual(sum(result is None for result in results), 1)

    def later(self, seconds):
        now = time.time()
        return patch.object(chats.time, "time", lambda: now + seconds)

    def test_a_chat_that_is_gone_keeps_nothing_except_unsaved_work_and_what_still_runs(self):
        self.use(self.one, "control_device", device="avd:Shared-D", operation="click")
        self.use(self.one, "host_write", path=str(self.repo / "a.txt"))
        with self.later(20 * 60):
            self.assertEqual(self.holds("chat:" + self.one), [])
            (self.repo / "a.txt").write_text("not committed")
            self.assertEqual(self.holds("chat:" + self.one), ["folder:" + str(self.repo)])
            with patch.object(chats, "running", lambda: {"chat:" + self.one: {"device:avd:Shared-D"}}):
                self.assertIn("device:avd:Shared-D", self.holds("chat:" + self.one))
        with self.later(5 * 3600):
            self.assertEqual(self.holds("chat:" + self.one), [])

    def test_free_things_frees_only_your_own(self):
        self.use(self.one, "control_device", device="avd:Shared-D", operation="click")
        self.use(self.two, "control_device", device="avd:Shared-E", operation="click")
        with self.call("free_things", self.two):
            self.assertEqual(mcp.free_things(["folder"]), {"freed": []})
            self.assertEqual(mcp.free_things(), {"freed": ["The device Shared-E"]})
        self.assertEqual(list(chats.held()), ["device:avd:Shared-D"])

    def test_one_chat_cannot_stop_the_commands_of_another(self):
        with self.call("host_job_start", self.one, project=self.a):
            job = host.start_job(self.a, "sleep 30", str(self.home))
        self.assertEqual(job["by"], "chat:" + self.one)
        with self.assertRaisesRegex(chats.Busy, "belongs to Chat"):
            self.use(self.two, "host_job_cancel", job=job["id"])
        self.use(self.one, "host_job_cancel", job=job["id"])
        chats.stop("chat:" + self.one, True)
        self.assertNotIn(host.job(job["id"])["state"], host.LIVE)


    def test_a_chat_has_its_own_work_folder_which_goes_only_with_the_owners_yes(self):
        import adm_storage as storage
        mine = chats.place("chat:" + self.one)
        subprocess.run(["git", "clone", "-q", str(self.repo), str(mine / "x")], check=True, capture_output=True)
        listed = lambda: [item["path"] for item in storage.surplus()["items"]]
        self.assertEqual(listed(), [])
        with self.later(2 * 86400):
            self.assertEqual(listed(), [str(mine)])
            (mine / "x/new.txt").write_text("not committed")
            self.assertEqual(listed(), [])


class ManyTasksTests(ChatCase):
    def test_the_end_of_one_task_leaves_the_others_on(self):
        with store.database() as db:
            store.put_setting(db, devices.KEY + self.a, {"devices": ["avd:Shared-D"], "agents": False})
        first, second, third = self.task(join=False), self.task(join=False), self.task(project=self.b, join=False)
        agents = lambda: store.setting(db, devices.KEY + self.a, {})["agents"]
        self.join(self.one, task=first), self.join(self.two, task=second)
        with self.call("host_job_start", self.two, project=self.a, command="sleep 60"):
            job = full.start(self.a, "sleep 60", str(self.home))
        tasks.stop(first)
        with self.call("host_run", self.two, project=self.a):
            self.assertTrue(full.available())
        self.assertIn(host.job(job["id"])["state"], host.LIVE)
        with store.database() as db:
            self.assertTrue(agents())
        self.assertEqual(tasks.row(third)["state"], "running")
        tasks.stop(second)
        self.assertNotIn(host.job(job["id"])["state"], host.LIVE)
        with self.call("host_run", self.two, project=self.a):
            self.assertFalse(full.available())
        with store.database() as db:
            self.assertFalse(agents())

    def test_any_chat_continues_a_task_by_the_name_of_its_project(self):
        name = tasks.start(self.a, "Test it", True, 60)["project_name"]
        other = tasks.start(self.b, "Something else", True, 60)["project_name"]
        self.assertNotEqual(name, other)
        with self.call("job_state", self.one):
            tasks.state(name.upper())
        with self.call("job_progress", self.one):
            tasks.progress("Half done")
        self.assertEqual(len(self.join(self.two)["open_tasks"]), 2)
        state = self.join(self.two, project=name)
        self.assertEqual((state["notes"][-1]["text"], state["chat"]), ("Half done", self.two))
        for tool in ("job_progress", "host_run"):  # The first chat may not go on beside it.
            with self.assertRaisesRegex(ValueError, "Another chat goes on"), self.call(tool, self.one, project=self.a):
                pass

    def test_a_chat_without_a_code_gets_it_with_its_first_look_at_the_task(self):
        self.task(join=False)
        token = chats.NOW.set({"id": None, "chat": None})
        try:
            code = tasks.state()["chat"]
        finally:
            chats.NOW.reset(token)
        with self.call("host_run", code, project=self.a):
            self.assertTrue(chats.me().startswith("task:"))

    def test_a_new_chat_takes_over_what_the_task_uses(self):
        self.task()
        self.use(self.one, "control_device", device="avd:Shared-D", operation="click")
        with self.assertRaises(chats.Busy):
            self.use(self.two, "control_device", device="avd:Shared-D", operation="click")
        self.join(self.two)
        self.use(self.two, "control_device", device="avd:Shared-D", operation="click")

    def test_another_chat_in_the_same_project_has_the_full_terminal_too_but_not_the_tasks_things(self):
        identifier = self.task()
        self.use(self.one, "host_write", path=str(self.repo / "a.txt"))
        with self.call("host_run", self.two, project=self.a):
            self.assertTrue(full.available())
            self.assertEqual(chats.me(), "chat:" + self.two)
            self.assertIn(self.repo, chats.closed(chats.me()))
            self.assertIn(pathlib.Path(tasks.row(identifier)["folder"]), chats.closed(chats.me()))
            with self.assertRaisesRegex(ValueError, "job_state first"):
                tasks.done("Not mine")

    def test_a_paused_task_keeps_its_folder_and_frees_the_rest(self):
        identifier = self.task()
        self.use(self.one, "host_write", path=str(self.repo / "a.txt"))
        self.use(self.one, "control_device", device="avd:Shared-D", operation="click")
        tasks.pause(identifier, "Time is over")
        self.assertEqual(self.holds("task:" + identifier), ["folder:" + str(self.repo)])
        tasks.stop(identifier)
        self.assertEqual(chats.held(), {})

    def test_the_owner_sees_who_uses_what_and_stops_one(self):
        identifier = self.task()
        self.use(self.one, "control_device", device="avd:Shared-D", operation="click")
        with self.call("host_job_start", self.two + " Checks the web page", project=self.b):
            job = host.start_job(self.b, "sleep 30", str(self.home), "Web server")
        self.use(self.two, "control_device", project=self.b, device="avd:Shared-E", operation="click")
        rows = {row["id"]: row for row in json.loads(json.dumps(tasks.status()["in_use"]))}
        self.assertEqual(rows["task:" + identifier]["uses"], ["The device Shared-D"])
        self.assertEqual((rows["chat:" + self.two]["uses"], rows["chat:" + self.two]["commands"]), (["The device Shared-E"], ["Web server"]))
        self.assertIn("Checks the web page", rows["chat:" + self.two]["title"])
        with self.assertRaises(ValueError):
            chats.stop("chat:" + self.two, False)
        chats.stop("chat:" + self.two, True)
        self.assertNotIn(host.job(job["id"])["state"], host.LIVE)
        self.assertEqual(list(chats.held()), ["device:avd:Shared-D"])
        self.assertEqual(tasks.row(identifier)["state"], "running")
        with self.assertRaisesRegex(ValueError, "owner stopped this chat"), self.call("host_run", self.two, project=self.b):
            pass
        self.assertTrue(next(row for row in chats.overview() if row["id"] == "chat:" + self.two)["stopped"])
        chats.allow("chat:" + self.two, True)
        with self.call("host_run", self.two, project=self.b):
            pass

    def test_no_tool_can_stop_or_allow_a_chat(self):
        source = pathlib.Path(mcp.__file__).read_text()
        for name in ("chats.stop", "chats.allow", "autopilot_chat"):
            self.assertNotIn(name, source)


if __name__ == "__main__":
    unittest.main()
