"""A long task of the owner's Claude chat: started and stopped only in ADM, for one project and for a chosen time."""
import contextlib
import pathlib
import sys
import time
import unittest
from unittest.mock import patch

import adm_autopilot as tasks
import adm_chats as chats
import adm_full as full
import adm_host as host
import adm_policy as policy
import adm_store as store
import mcp_server as mcp
from test_autopilot import Case
from test_native_tunnel import native


class TaskCase(Case):
    def setUp(self):
        super().setUp()
        with store.database() as db:
            store.put_setting(db, tasks.KEY + "_enabled", False)
        self.who, self.chat = "claude", chats.new()
        real = full.caller
        self.replace(full, "caller", lambda: "claude" if tasks.mine() else self.who)

    @contextlib.contextmanager
    def call(self, name, chat=None, **arguments):
        """One tool call, the way mcp_server.begin() prepares it."""
        with patch.object(mcp.autopilot, "MINE", {}):
            who, task, _ = mcp.begin(name, arguments, chat or self.chat, "claude-ai")
        tokens = tasks.CHAT.set(task), chats.NOW.set(who)
        try:
            yield
        finally:
            tasks.CHAT.reset(tokens[0])
            chats.NOW.reset(tokens[1])

    def join(self, chat=None, **which):
        with self.call("job_state", chat):
            return tasks.state(**which)

    def task(self, minutes=60, project=None, join=True):
        identifier = tasks.start(project or self.a, "Test all of TRIF", True, minutes)["id"]
        if join:
            self.join(task=identifier)
        return identifier


class RuleTests(TaskCase):
    def test_it_works_without_claude_code_which_is_off_by_default(self):
        with patch.object(tasks, "claude", side_effect=AssertionError("Claude Code is not needed")):
            identifier = self.task()
            tasks.tick()
            self.assertEqual(tasks.row(identifier)["state"], "running")
            with self.assertRaisesRegex(ValueError, "Autopilot is off"):
                tasks.start(self.a, "Test it", True)
        self.assertFalse(tasks.status()["autopilot"])

    def test_turning_autopilot_off_stops_only_its_own_jobs(self):
        chat = self.task()
        with patch.object(tasks, "claude", lambda: "/bin/false"):
            tasks.enable(True, True)
            job = tasks.start(self.a, "Test it", True)["id"]
        tasks.enable(False, True)
        self.assertEqual((tasks.row(chat)["state"], tasks.row(job)["state"]), ("running", "stopped"))

    def test_the_owner_chooses_a_time(self):
        for minutes in (0, 4, 1441, "60", True, 1.5):
            with self.assertRaisesRegex(ValueError, "time"):
                tasks.start(self.a, "Test it", True, minutes)
        with patch.object(full, "tunnel", lambda: True), self.assertRaisesRegex(ValueError, "tunnel"):
            self.task()

    def test_only_claude_and_only_its_project(self):
        self.task()
        with self.call("host_run", project=self.a, command="ls"):
            self.assertTrue(full.available())
        for who, project in (("claude", self.b), ("tunnel", self.a), ("unknown", self.a)):
            self.who = who
            with self.call("host_run", project=project, command="ls"):
                self.assertIsNone(tasks.mine())
                self.assertFalse(full.available())

    def test_releases_and_adm_itself_still_ask_the_owner(self):
        self.task()
        with self.call("start_adm_self_update", project=self.a):
            self.assertIs(tasks.gate(self.a, "maintain_adm", "start_adm_self_update", {}, None), False)
            self.assertIs(tasks.gate(self.a, "publish_ota", "publish_ota", {}, None), False)
            self.assertIs(tasks.gate(self.a, "control_device", "control_device", {}, None), True)
            for tool in tasks.TYPED:
                with self.assertRaisesRegex(ValueError, "host_run"):
                    tasks.gate(self.a, "host_terminal", tool, {}, None)

    def test_a_rule_of_the_owner_still_wins(self):
        self.task()
        with self.call("run_tests", project=self.a), patch.object(policy, "match", return_value={"mode": "ask"}), self.assertRaisesRegex(ValueError, "owner's rule"):
            tasks.gate(self.a, "run_tests", "run_tests", {}, None)

    def test_a_task_may_commit_in_the_projects_own_checkout(self):
        import subprocess
        places = lambda: self.places()
        self.task()
        with self.call("host_run", project=self.a, command="ls"):
            self.assertEqual(places(), [])  # Not a Git folder.
            subprocess.run(["git", "init", "-q", str(self.work)], check=True)
            self.assertEqual(places(), [self.work])
        self.assertEqual(places(), [])  # Without the task the owner names the folders himself.

    def places(self):
        with store.database() as db:
            return full.folders(db, self.a)

    def test_a_command_cannot_outlive_the_time(self):
        identifier = self.task()
        tasks.change(identifier, until=time.time() + 30)
        with self.call("host_job_start", project=self.a, command="sleep 100"):
            job = full.start(self.a, "sleep 100", str(self.work))
        self.assertLessEqual(job["timeout"], 30)
        tasks.stop(identifier)
        self.assertNotIn(host.job(job["id"])["state"], host.LIVE)

    def test_the_rights_end_with_the_time_also_before_adm_pauses_the_task(self):
        identifier = self.task()
        with self.call("host_run", project=self.a, command="echo x"):
            self.assertTrue(tasks.mine())
            tasks.change(identifier, until=time.time() - 1)
            self.assertEqual(tasks.row(identifier)["state"], "running")
            with self.assertRaisesRegex(tasks.Ended, "time is up"):
                full.run(self.a, "echo x", str(self.work), 30)

    def test_every_step_is_kept_even_without_a_note(self):
        identifier = self.task()
        for number in range(45):
            with self.call("host_run", project=self.a, command=f"echo {number} TOKEN=abcdefabcdef"):
                pass
        state = self.join()
        self.assertEqual(state["last_steps"][-1]["tool"], "host_run")
        self.assertIn("echo 44", state["last_steps"][-1]["what"])
        self.assertEqual((tasks.row(identifier)["steps"], len(tasks.row(identifier)["trail"])), (45, 40))
        self.assertIn("job_progress", state["rules"])

    def test_paused_and_missing_tasks_say_what_to_do(self):
        with self.assertRaisesRegex(ValueError, "No task is open"):
            self.join()
        identifier = self.task()
        tasks.change(identifier, until=time.time() - 1)
        with self.assertRaisesRegex(ValueError, "time of this task is up"):
            self.join()
        tasks.tick()
        with self.assertRaisesRegex(ValueError, "no longer continues long tasks"):
            self.join()
        with self.assertRaises(ValueError):
            tasks.resume(identifier, 30, False)
        tasks.resume(identifier, 30, True)
        self.assertGreater(self.join()["minutes_left"], 28)
        tasks.stop(identifier)
        with self.assertRaises(tasks.Ended):
            tasks.resume(identifier, 30, True)

    def test_no_tool_can_start_or_continue_a_task(self):
        source = pathlib.Path(mcp.__file__).read_text()
        for name in ("autopilot.start", "autopilot.resume", "autopilot.enable", "autopilot_start", "autopilot_resume", "autopilot_enable", "rehearse("):
            self.assertNotIn(name, source)


@unittest.skipIf(sys.platform == "darwin", "On the Mac the check runs this itself, with macOS's own protection")
class ConnectionTests(Case):
    """The Mac check itself, with real connections. It also runs here, so the owner's run has no surprises."""
    def test_a_whole_task_over_real_connections(self):
        self.replace(native, "results", [])
        self.replace(native, "HOME", self.home)
        native.chat_task(self.base)
        self.assertEqual([row for row in native.results if not row["passed"]], [])
        self.assertEqual(len(native.results), 20)
        self.assertEqual(list((self.home / "ADM-Jobs").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
