"""Smart permission rules and exact-call owner approvals."""
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

import adm_full
import adm_host as host
import adm_permissions as permissions
import adm_policy as policy
import adm_store as store
import adm_worker as worker

PROFILE = "homebrew-arm"


class PolicyCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for module in (store, worker, host):
            handle = patch.object(module, "ROOT", pathlib.Path(folder.name).resolve())
            handle.start()
            self.addCleanup(handle.stop)
        with store.database() as db:
            self.a, self.b = [store.save_project(db, {"name": n, "repo": folder.name})["id"] for n in ("TSKR", "TRIF")]
        permissions.save(PROFILE, {self.a: ["run_tests", "host_terminal"], self.b: ["run_tests"]}, 0)
        self.actor = {"source": "mcp", "profile": PROFILE, "legacy": [], "allowed": []}

    def rule(self, mode, **fields):
        return policy.save_rule({"mode": mode, "project": self.a, "operation": "run_tests", **fields}, True)

    def gate(self, operation="run_tests", project=None, arguments=None, session="s1", tool="run_tests", **more):
        return policy.gate(self.actor, project or self.a, operation, tool, arguments or {"sha": "a" * 40}, session, "ChatGPT", **more)

    def asked(self, **fields):
        with self.assertRaises(policy.ApprovalRequired) as caught:
            self.gate(**fields)
        return next(row for row in policy.requests() if row["id"] == caught.exception.request)

    def choose(self, row, choice, channel="local_owner"):
        return policy.decide(row["id"], row["review_digest"], choice, channel)


class AllowAllTests(PolicyCase):
    def terminal(self, command, tool="host_run", **more):
        return self.gate(operation="host_terminal", tool=tool, arguments={"project": self.a, "command": command, **more})

    def test_everything_runs_without_asking_until_the_owner_turns_it_off(self):
        self.rule("ask")
        self.asked()
        policy.allow_all(True, True)
        for command in ("npm test", "git push origin main", "supabase db push", "vercel deploy --prod"):
            self.assertIsNone(self.terminal(command), command)
        self.assertIsNone(self.gate())
        self.assertIsNone(self.gate(project=self.b, operation="start_build", tool="start_build"))  # What an agent lacked is a request too.
        self.assertIsNone(policy.gate(self.actor, self.a, "start_build", "start_build", {}, "s1", "ChatGPT", unisolated=True))
        self.assertIsNone(policy.window_left(self.actor, self.a, "host_terminal", "s1"))
        with patch.object(policy.time, "time", return_value=time.time() + 30 * 86400):
            self.assertIsNone(self.terminal("npm test"))  # It has no end of its own.
        policy.allow_all(False, True)
        self.asked()
        self.asked(operation="host_terminal", tool="host_run", arguments={"command": "npm test"})
        self.assertFalse(policy.status()["allow_all"])
        with store.database() as db:
            self.assertNotIn("start_build", permissions.mcp_grants(db, self.b, self.actor))

    def test_only_payments_ask_and_a_deny_still_wins(self):
        permissions.save(PROFILE, {self.a: ["run_tests", "host_terminal", "maintain_adm"], self.b: ["run_tests"]}, 1)
        self.asked(operation="maintain_adm", tool="start_adm_self_update", arguments={"project": self.a})
        policy.allow_all(True, True)
        self.assertIsNone(self.gate(operation="maintain_adm", tool="start_adm_self_update", arguments={"project": self.a}))
        for command in ("sudo whoami", "eas submit -p ios", "npm publish"):
            with self.subTest(command):
                self.assertIsNone(self.terminal(command))
        self.assertIsNone(self.terminal("", tool="ask_owner", commands=["git push origin main", "sudo ls"], reason="Both are needed."))
        self.assertIsNone(self.gate(project=self.b, operation="host_terminal", tool="host_run", arguments={"command": "sudo ls"}))  # Also without a grant of its own.
        for project in (self.a, self.b):  # Also without a grant of its own.
            self.asked(project=project, operation="host_terminal", tool="host_run", arguments={"command": "stripe charges create"})
            effect = adm_full.review(project, "stripe charges create")  # Also while the owner's full terminal is on.
            self.asked(project=project, operation="host_terminal", tool="host_run", arguments={"command": "stripe charges create"},
                       full=True, unisolated=True, effect=effect)
            self.assertIsNone(adm_full.review(project, "npm install stripe"))
        policy.allow_all(True, True)
        self.assertEqual({row["state"] for row in policy.requests() if row["operation"] == "host_terminal"}, {"pending"})
        with self.assertRaisesRegex(ValueError, "Grant this operation"):
            self.gate(operation="publish_ota", tool="publish_ota")
        self.rule("deny")
        with self.assertRaisesRegex(ValueError, "denied"):
            self.gate()

    def test_waiting_requests_are_answered_and_stop_takes_it_back(self):
        self.rule("ask")
        waiting = self.asked()
        update = self.asked(operation="host_terminal", tool="host_run", arguments={"command": "sudo ls"})
        states = lambda: {row["id"]: row["state"] for row in policy.requests()}
        policy.allow_all(True, True)
        self.assertEqual((states()[waiting["id"]], states()[update["id"]]), ("approved", "approved"))
        with patch.object(host, "jobs", return_value=[{"id": "j1", "project": self.a, "state": "running", "allow_all": True}, {"id": "j2", "project": self.a, "state": "running"}]), \
                patch.object(host, "cancel_job") as cancel:
            policy.allow_all(False, True)
        cancel.assert_called_once_with(self.a, "j1")
        self.assertEqual(states()[waiting["id"]], "void")
        self.asked()

    def test_cleared_chats_leave_nothing_to_approve(self):
        import adm_ai_bridge as bridge
        self.rule("ask")
        used, waiting = self.asked(), self.asked(arguments={"sha": "b" * 40})
        self.choose(used, "once")
        said_no = self.asked(arguments={"sha": "c" * 40})
        self.choose(said_no, "reject")
        with bridge.ledger() as db:
            for ident, state in (("q1", "chat_sent"), ("q2", "answered")):
                db.execute("INSERT INTO requests VALUES(?,?,?,?,0,?,?,?,NULL,0,NULL,0)", (self.a, ident, "d", "{}", state, time.time(), time.time()))
        with self.assertRaisesRegex(ValueError, "local to ADM"):
            worker.call("policy_clear", {"confirmed": True, "_actor": self.actor})
        self.assertEqual(worker.call("policy_clear", {"confirmed": True})["requests"], [])
        self.assertEqual({row["id"]: row["state"] for row in policy.requests()}, {used["id"]: "void", waiting["id"]: "void", said_no["id"]: "rejected"})
        policy.allow_all(True, True)  # Turning it on later must not approve what was cleared.
        self.assertEqual({row["state"] for row in policy.requests()}, {"void", "rejected"})
        policy.allow_all(False, True)
        with bridge.ledger() as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT id,state FROM requests ORDER BY id")], [("q1", "deferred"), ("q2", "answered")])
        self.assertEqual(len([self.asked()] and policy.status()["requests"]), 1)  # New ones appear as before.

    def test_a_rollback_does_not_keep_it(self):
        policy.allow_all(True, True)
        with store.database() as db:
            policy.restrict_for_downgrade(db)
            self.assertEqual(permissions.mcp_grants(db, self.b, self.actor), {"run_tests"})
        self.assertFalse(policy.status()["allow_all"])

    def test_only_the_owner_on_this_mac_sets_it(self):
        for on, confirmed in ((True, False), (None, True), (1, True), ("on", True)):
            with self.subTest(on=on), self.assertRaises(ValueError):
                policy.allow_all(on, confirmed)
        with self.assertRaisesRegex(ValueError, "local to ADM"):
            worker.call("policy_allow_all", {"on": True, "confirmed": True, "_actor": self.actor})
        self.assertFalse(policy.status()["allow_all"])
        self.assertTrue(worker.call("policy_allow_all", {"on": True, "confirmed": True})["allow_all"])


class RuleTests(PolicyCase):
    def test_without_rules_existing_grants_decide(self):
        self.assertIsNone(self.gate())
        with self.assertRaisesRegex(ValueError, "request_permission"):
            self.gate(operation="start_build")

    def test_deny_wins_and_a_specific_rule_beats_a_general_one(self):
        self.rule("ask", project="*")
        self.rule("allow")
        self.assertIsNone(self.gate())
        self.asked(project=self.b)
        self.rule("deny", project="*", operation="*")
        with self.assertRaisesRegex(ValueError, "denied"):
            self.gate()
        with store.database() as db:
            self.assertNotIn("run_tests", permissions.mcp_grants(db, self.a, self.actor))

    def test_ask_never_widens_a_missing_grant(self):
        self.rule("ask", operation="start_build")
        with self.assertRaisesRegex(ValueError, "request_permission"):
            self.gate(operation="start_build")

    def test_scope_by_agent_session_environment_resource_and_expiry(self):
        for fields in ({"agent": "homebrew-intel"}, {"session": "other"}, {"environment": "production"},
                       {"resource": "/elsewhere/**"}, {"expires": time.time() + .05}):
            saved = self.rule("deny", **fields)
            if "expires" in fields:
                time.sleep(.06)
            self.assertIsNone(self.gate(arguments={"path": "/work/app.ts"}), fields)
            policy.remove_rule(saved["id"], True)
        self.rule("deny", resource="/work/**")
        with self.assertRaises(ValueError):
            self.gate(arguments={"path": "/work/deep/app.ts"})
        with self.assertRaises(ValueError):
            self.gate(arguments={"path": "/other/../work/app.ts"})
        self.assertIsNone(self.gate(arguments={"path": "/workshop/app.ts"}))

    def test_rules_need_local_confirmation_and_valid_scope(self):
        good = {"mode": "ask", "project": self.a, "operation": "run_tests"}
        for bad in ({"mode": "maybe"}, {"project": "missing"}, {"operation": "root"}, {"extra": 1}, {"resource": "/a*b"},
                    {"mode": "allow", "project": "*"}, {"mode": "allow", "operation": "*"},
                    {"mode": "allow", "operation": "publish_ota"}, {"expires": time.time() - 1}):
            with self.assertRaises((ValueError, KeyError), msg=bad):
                policy.save_rule({**good, **bad}, True)
        with self.assertRaises(ValueError):
            policy.save_rule(good, False)
        for action in ("policy_status", "policy_save", "policy_remove", "policy_decide"):
            with self.assertRaisesRegex(ValueError, "local"):
                worker.call(action, {"_actor": self.actor})

    def test_same_scope_is_replaced(self):
        self.rule("ask")
        self.rule("local")
        self.assertEqual([r["mode"] for r in policy.rules()], ["local"])


class ExactApprovalTests(PolicyCase):
    def setUp(self):
        super().setUp()
        self.rule("ask")

    def test_once_covers_one_identical_call(self):
        row = self.asked()
        self.assertEqual(self.asked()["id"], row["id"])
        self.choose(row, "once")
        self.asked(arguments={"sha": "b" * 40})
        ticket = self.gate()
        policy.finish(ticket, True)
        done = policy.requests(row["id"])[0]
        self.assertEqual((done["state"], done["receipt"]["result"]), ("completed", "returned"))
        self.assertNotEqual(self.asked()["id"], row["id"])

    def test_request_carries_the_review(self):
        row = self.asked(arguments={"command": "deploy", "env": "API_TOKEN=hunter2"})
        for field in ("id", "agent", "client", "project", "project_name", "operation", "tool", "arguments", "resource", "current", "proposed",
                      "consequence", "risk", "recommendation", "recovery", "expires", "review_digest"):
            self.assertTrue(row[field], field)
        self.assertNotIn("hunter2", str(row))

    def test_identity_mismatch_expiry_and_repeat_decisions_fail_closed(self):
        row = self.asked()
        with self.assertRaises(ValueError):
            policy.decide(row["id"], "0" * 64, "once", "local_owner")
        with self.assertRaises(ValueError):
            self.choose(row, "forever")
        self.choose(row, "once")
        with self.assertRaises(ValueError):
            self.choose(row, "once")
        with patch.object(policy.time, "time", return_value=time.time() + policy.USE_WITHIN + 1):
            self.asked()
        fresh = self.asked(arguments={"sha": "c" * 40})
        with patch.object(policy.time, "time", return_value=time.time() + policy.TTL + 1), self.assertRaisesRegex(ValueError, "expired"):
            self.choose(fresh, "once")

    def test_approval_is_void_after_access_changes(self):
        row = self.asked()
        self.choose(row, "once")
        permissions.set_development(self.a, "full_development", 0, True)
        self.assertNotEqual(self.asked()["id"], row["id"])

    def test_another_agent_cannot_use_it(self):
        self.choose(self.asked(), "once")
        permissions.save("homebrew-intel", {self.a: ["run_tests"]}, 0)
        self.actor = {**self.actor, "profile": "homebrew-intel"}
        self.asked()

    def test_reject_stops_the_same_call_without_asking_again(self):
        self.choose(self.asked(), "reject")
        with self.assertRaisesRegex(ValueError, "rejected"):
            self.gate()
        self.asked(arguments={"sha": "d" * 40})

    def test_session_and_project_choices_create_visible_rules(self):
        self.choose(self.asked(), "session")
        self.assertIsNone(self.gate(arguments={"sha": "e" * 40}))
        row = self.asked(session="s2")
        self.choose(row, "project")
        self.assertIsNone(self.gate(session="s3"))
        self.assertEqual({r["source"] for r in policy.rules()}, {"local_owner"})
        self.assertEqual(sorted((r["mode"], r["session"]) for r in policy.rules()), [("allow", "*"), ("allow", "s1"), ("ask", "*")])

    def test_local_mode_refuses_a_remote_decision(self):
        self.rule("local")
        row = self.asked()
        self.assertEqual(policy.choices(row, "telegram"), [])
        with self.assertRaisesRegex(ValueError, "on the Mac"):
            self.choose(row, "once", "telegram")
        self.choose(row, "once")
        self.assertTrue(self.gate())

    def test_protected_operation_is_remote_once_only(self):
        permissions.save(PROFILE, {self.a: ["run_tests", "interactive_terminal"]}, 1)
        self.rule("ask", operation="interactive_terminal")
        row = self.asked(operation="interactive_terminal", tool="open_project_shell", arguments={"name": "Shell"})
        self.assertEqual(policy.choices(row, "telegram"), ["once", "reject"])
        with self.assertRaises(ValueError):
            self.choose(row, "project", "telegram")

    def test_oversized_content_must_be_reviewed_locally(self):
        row = self.asked(arguments={"content": "x" * 5000})
        self.assertEqual(policy.choices(row, "telegram"), [])

    def test_a_value_that_looks_secret_cannot_hide_what_runs(self):
        row = self.asked(arguments={"command": "TOKEN=x; rm -rf ~"})
        self.assertTrue(row["hidden"])
        self.assertEqual(policy.choices(row, "telegram"), [])
        self.assertEqual(policy.choices(row, "local_owner"), ["once", "reject"])
        self.assertEqual((row["risk"], row["recommendation"]), ("high", "reject"))
        self.assertFalse(self.asked(arguments={"command": "npm test"})["hidden"])

    def test_invisible_characters_are_spelled_out(self):
        row = self.asked(arguments={"command": "echo a\u202e\u200bb"})
        self.assertEqual(row["arguments"]["command"], "echo a\\u202e\\u200bb")

    def test_rules_are_read_once_per_check(self):
        for number in range(30):
            self.rule("ask", resource=f"/r{number}")
        with store.database() as db, patch.object(policy, "setting", wraps=policy.setting) as read:
            permissions.mcp_grants(db, self.a, self.actor)
        self.assertLess(read.call_count, 5)

    def test_one_agent_cannot_flood_the_owner(self):
        for number in range(policy.MAX_PENDING):
            self.asked(arguments={"n": number})
        with self.assertRaisesRegex(ValueError, "waiting"):
            self.gate(arguments={"n": "more"})


class GrantRequestTests(PolicyCase):
    def ask(self, operation="start_build", reason="Build the QA APK"):
        return policy.request_grant(self.actor, self.a, operation, reason, "s1", "Claude")

    def test_owner_can_extend_one_project_and_revoke(self):
        row = self.ask()
        self.assertEqual(policy.choices(row, "local_owner"), ["session", "project", "reject"])
        self.assertEqual(self.ask()["id"], row["id"])
        self.choose(row, "project")
        self.assertIsNone(self.gate(operation="start_build"))
        with store.database() as db:
            self.assertIn("start_build", permissions.mcp_grants(db, self.a, self.actor))
            self.assertNotIn("start_build", permissions.mcp_grants(db, self.b, self.actor))
            queued = permissions.authorize_job(db, self.a, self.actor, "start_build")
        policy.remove_rule(policy.rules()[0]["id"], True)
        with store.database() as db, self.assertRaises(ValueError):
            permissions.check_job(db, self.a, queued)

    def test_session_grant_follows_the_job_but_not_other_sessions(self):
        self.choose(self.ask(), "session")
        with store.database() as db:
            permissions.authorize_job(db, self.a, {**self.actor, "session": "s1"}, "start_build")
            with self.assertRaises(ValueError):
                permissions.authorize_job(db, self.a, {**self.actor, "session": "s2"}, "start_build")

    def test_lowering_access_or_unchecking_the_grant_cancels_the_rule(self):
        self.choose(self.ask(), "project")
        permissions.set_development(self.a, "read_only", 0, True)
        with self.assertRaises(ValueError):
            self.gate(operation="start_build")
        self.rule("allow", project=self.b)
        permissions.save(PROFILE, {self.a: [], self.b: []}, 1)
        with self.assertRaises(ValueError):
            self.gate(project=self.b)

    def test_agent_cannot_reach_releases_or_other_projects_or_settle_its_own_request(self):
        for operation in ("publish_ota", "nonsense"):
            with self.assertRaises(ValueError):
                self.ask(operation)
        with self.assertRaises(ValueError):
            policy.request_grant(self.actor, "missing", "start_build", "x", "s1", "Claude")
        with self.assertRaisesRegex(ValueError, "already"):
            self.ask("run_tests")
        row = self.ask()
        with self.assertRaises(ValueError):
            policy.decide(row["id"], row["review_digest"], "project", "mcp")

    def test_protected_grant_needs_the_mac(self):
        row = self.ask("maintain_adm")
        self.assertEqual(policy.choices(row, "telegram"), [])


if __name__ == "__main__":
    unittest.main()
