"""Two AIs in one project: who leads, who does what, and which files are taken."""
import time
import unittest
from unittest.mock import patch

import adm_handoff as handoff
import adm_store as store
import adm_team as team
from test_policy import PolicyCase


class TeamTests(PolicyCase):
    claude, chatgpt = "local-agent-mode-AppDateManager", "openai-mcp (ChatGPT)"

    def do(self, client, operation, **fields):
        return team.operate(self.a, client, operation, fields)

    def add(self, client, title, *files):
        return self.do(client, "add", title=title, files=list(files), note="")["tasks"][-1]["id"]

    def write(self, client, path, tool="write_project_file"):
        team.guard(self.a, client, tool, {"path": path} if path is not None else {})

    def test_one_task_has_one_holder_and_its_files_are_closed_to_others(self):
        one, two = self.add(self.claude, "Fix login", "src/login.tsx", "worker/auth"), self.add(self.chatgpt, "Clean auth", "worker/auth/token.py")
        self.assertEqual(self.do(self.claude, "take", task=one)["tasks"][0]["agent"], "claude")
        with self.assertRaisesRegex(ValueError, "claude.*Fix login"):
            self.do(self.chatgpt, "take", task=one)
        with self.assertRaisesRegex(ValueError, "worker/auth.*claude"):
            self.do(self.chatgpt, "take", task=two)
        for path in ("src/login.tsx", "worker/auth/session.py", "./worker/auth/../auth/x.py", "WORKER/Auth/x.py"):
            with self.subTest(path), self.assertRaisesRegex(ValueError, "Fix login"):
                self.write(self.chatgpt, path)
        self.write(self.chatgpt, "worker/authentic.py")
        self.write(self.claude, "src/login.tsx")
        self.do(self.claude, "update", task=one, state="done", note="Fixed in abc")
        self.write(self.chatgpt, "src/login.tsx")
        self.do(self.chatgpt, "take", task=two)

    def test_a_handover_passes_the_task_and_its_note(self):
        one = self.add(self.claude, "Fix login", "src/login.tsx")
        self.do(self.claude, "take", task=one)
        with self.assertRaisesRegex(ValueError, "only claude"):
            self.do(self.chatgpt, "update", task=one, state="done", note="")
        with self.assertRaisesRegex(ValueError, "what is done"):
            self.do(self.claude, "hand_over", task=one, to="chatgpt", note=" ")
        self.do(self.claude, "hand_over", task=one, to="chatgpt", note="Tests are green, needs the Mac")
        with self.assertRaisesRegex(ValueError, "for chatgpt"):
            self.do(self.claude, "take", task=one)
        view = team.read(self.a, self.chatgpt)
        self.assertEqual([t["note"] for t in view["for_you"]], ["Tests are green, needs the Mac"])
        self.assertEqual(self.do(self.chatgpt, "take", task=one)["tasks"][0]["agent"], "chatgpt")
        self.assertEqual([row["agent"] for row in view["log"]], ["claude"] * 3)

    def test_only_the_owner_names_a_lead_and_others_then_need_a_task(self):
        with self.assertRaises(ValueError):
            self.do(self.claude, "lead", agent="claude")
        team.lead(self.a, "claude")
        one = self.add(self.chatgpt, "Idea", "src/a.tsx")
        with self.assertRaisesRegex(ValueError, "claude leads"):
            self.do(self.chatgpt, "take", task=one)
        with self.assertRaisesRegex(ValueError, "claude leads"):
            self.write(self.chatgpt, "src/a.tsx")
        with self.assertRaisesRegex(ValueError, "claude leads"):
            self.write(self.chatgpt, None, "dev_run")
        self.write(self.claude, "src/b.tsx")
        self.do(self.claude, "assign", task=one, to="chatgpt")
        self.do(self.chatgpt, "take", task=one)
        self.write(self.chatgpt, "src/a.tsx")
        self.write(self.chatgpt, None, "dev_run")
        with self.assertRaisesRegex(ValueError, "claude leads"):
            self.write(self.chatgpt, "src/b.tsx")
        with self.assertRaisesRegex(ValueError, "Only the lead"):
            self.do(self.chatgpt, "assign", task=one, to="claude")
        team.lead(self.a, "")
        self.write(self.chatgpt, "src/b.tsx")

    def test_a_task_for_the_whole_project_also_closes_the_terminal(self):
        one = self.add(self.claude, "Upgrade everything")
        self.do(self.claude, "take", task=one)
        for tool in ("dev_run", "dev_job_start"):
            with self.assertRaisesRegex(ValueError, "Upgrade everything"):
                self.write(self.chatgpt, None, tool)
        self.write(self.chatgpt, None, "read_project_file")
        self.write(self.claude, None, "dev_run")
        team.guard(self.b, self.chatgpt, "dev_run", {})  # Another project is not affected.

    def test_an_abandoned_task_can_be_taken_over_and_the_owner_can_free_it(self):
        one = self.add(self.claude, "Fix login", "src/login.tsx")
        self.do(self.claude, "take", task=one)
        with patch.object(team.time, "time", lambda now=time.time(): now + team.STALE + 1):
            self.write(self.chatgpt, "src/login.tsx")
            self.assertEqual(self.do(self.chatgpt, "take", task=one)["tasks"][0]["agent"], "chatgpt")
        self.assertIsNone(team.free(self.a, one)["tasks"][0]["agent"])

    def test_bad_paths_secrets_and_long_lists_are_refused(self):
        for files in (["../x"], ["/etc/passwd"], [""], ["a"] * 41, [5]):
            with self.subTest(files), self.assertRaises(ValueError):
                self.add(self.claude, "X", *files)
        with self.assertRaisesRegex(ValueError, "credentials"):
            self.do(self.claude, "add", title="use ghp_" + "a" * 36, files=[], note="")

    def test_the_agent_tools_go_through_the_guard_before_an_approval_is_used(self):
        import mcp_server as server
        one = self.add(self.claude, "Fix login", "src/login.tsx")
        self.do(self.claude, "take", task=one)

        def permit(client, tool, **arguments):
            token = server.CALL.set({"tool": tool, "arguments": {"project": self.a, **arguments}, "client": client, "passed": {}})
            try:
                server.permit("write_project_file", self.a)
            finally:
                server.CALL.reset(token)
        with patch.object(server.policy, "gate", return_value=None) as gate:
            with self.assertRaisesRegex(ValueError, "Fix login"):
                permit(self.chatgpt, "write_project_file", path="src/login.tsx")
            gate.assert_not_called()
            permit(self.claude, "write_project_file", path="src/login.tsx")
            permit(self.chatgpt, "write_project_file", path="src/other.tsx")
            permit(self.chatgpt, "update_project_tasks", operation="add")
            self.assertEqual(gate.call_count, 3)

    def test_the_handoff_shows_the_shared_tasks(self):
        one = self.add(self.claude, "Fix login")
        self.do(self.claude, "take", task=one)
        view = handoff.read(self.a, self.actor, "s1", self.chatgpt)
        self.assertEqual((view["team"]["you"], view["team"]["tasks"][0]["agent"]), ("chatgpt", "claude"))
        with store.database() as db:
            self.assertIsNone(store.setting(db, "team:" + self.b, None))


if __name__ == "__main__":
    unittest.main()
